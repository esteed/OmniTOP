'use strict';

// ---------------------------------------------------------------------------
// The GPU page of one machine, this PC or a remote one: for each GPU, graphs of
// every figure it has over time (engines, load, memory, temperature, power, clocks,
// fan, PCIe, video, voltage), its processes, and every reading now. The server
// sends a machine's GPUs at the Samples rate while this page shows it ("gpu" events:
// gpumon.py's readings). Drawn by views.js on its canvas with perf.js's graphs.
// Every top-level name here starts with gp or GP, so none can clash with the other
// scripts (they all share one global scope).
// ---------------------------------------------------------------------------
const GP = { head: 26, label: 20, chart: 104, gap: 16, colGap: 24, row: 18, listHead: 24 };
const GP_ENGINES = ['3D', 'Compute', 'Copy', 'Video decode', 'Video encode', 'Video processing', 'Tiler', 'Renderer'];
// What each GPU's ring holds; "e:" ones are its engines' utilization, by type
const GP_CH = ['util', 'memUtil', 'used', 'shared', 'wired', 'alloc', 'temp', 'tempHot', 'memTemp', 'powerW', 'powerPct', 'clockGr',
  'clockSm', 'clockVideo', 'clockMem', 'fanPct', 'fanRpm', 'pcieRx', 'pcieTx', 'pcieBw', 'memBw', 'voltage', 'enc', 'dec',
  ...GP_ENGINES.map(e => `e:${e}`)];
const gpIx = Object.fromEntries(GP_CH.map((k, i) => [k, i]));

// Numbers
const gpPct = v => `${v >= 99.5 ? Math.round(v) : v.toFixed(v >= 10 ? 0 : 1)}%`;
const GP_GIB = 1073741824, GP_MIB = 1048576;   // as Windows counts memory: 1 GB = 1024 MB
const gpGB = b => (b >= GP_GIB ? `${(b / GP_GIB).toFixed(b >= 10 * GP_GIB ? 1 : 2)} GB` : `${Math.round(b / GP_MIB)} MB`);
const gpMHz = v => (v >= 1000 ? `${(v / 1000).toFixed(2)} GHz` : `${Math.round(v)} MHz`);
const GP_FMT = {
  pct: gpPct, bytes: gpGB, c: v => `${v.toFixed(v >= 100 ? 0 : 1)} °C`, w: v => `${v.toFixed(v >= 100 ? 0 : 1)} W`,
  mhz: gpMHz, rpm: v => `${Math.round(v).toLocaleString()} rpm`, Bps: pBytes, mv: v => `${Math.round(v)} mV`,
};
const GP_AXIS = { ...GP_FMT, pct: v => `${Math.round(v)}%`, Bps: pAxisBytes, bytes: v => (v >= GP_GIB ? `${trim2(v / GP_GIB)} GB` : `${Math.round(v / GP_MIB)} MB`),
  mhz: v => (v >= 1000 ? `${trim2(v / 1000)} GHz` : `${Math.round(v)} MHz`) };

// The graphs, each of one unit; one is drawn when its GPU has any of its lines.
// top(a, m): the scale's top from what's known of the GPU (else its figures decide);
// mark(m): a level drawn dashed; when(seen): whether it stands in for another.
const GP_CHARTS = [
  { key: 'eng', title: 'Engines', unit: 'pct', lines: GP_ENGINES.map(e => [`e:${e}`, e]), top: () => 100 },
  { key: 'load', title: 'Load', unit: 'pct', lines: [['util', 'GPU'], ['memUtil', 'Memory controller']], top: () => 100 },
  { key: 'mem', title: 'Memory', unit: 'bytes', lines: [['used', 'Dedicated'], ['shared', 'Shared']], top: a => a.vram },
  { key: 'gmem', title: 'GPU memory', unit: 'bytes', lines: [['wired', 'Wired'], ['alloc', 'Allocated']] },   // a Mac's unified memory
  { key: 'temp', title: 'Temperature', unit: 'c', lines: [['temp', 'GPU'], ['tempHot', 'Hot spot'], ['memTemp', 'Memory']],
    top: (a, m) => Math.max(100, m.tempMax || 0, m.tempShut || 0), mark: m => m.tempWarn || m.tempSlow },
  { key: 'pw', title: 'Power', unit: 'w', lines: [['powerW', 'Draw']], top: (a, m) => m.powerLimitW },
  { key: 'pp', title: 'Power', unit: 'pct', lines: [['powerPct', 'Of the most it draws']], top: () => 100, when: seen => !seen.has('powerW') },
  { key: 'clk', title: 'Clocks', unit: 'mhz', lines: [['clockGr', 'Graphics'], ['clockSm', 'SM'], ['clockVideo', 'Video']],
    top: (a, m) => Math.max(m.clockGrMax || 0, m.clockSmMax || 0, m.clockVideoMax || 0) || null },
  { key: 'mclk', title: 'Memory clock', unit: 'mhz', lines: [['clockMem', 'Memory']], top: (a, m) => m.clockMemMax },
  { key: 'fan', title: 'Fan', unit: 'pct', lines: [['fanPct', 'Speed']], top: () => 100 },
  { key: 'rpm', title: 'Fan', unit: 'rpm', lines: [['fanRpm', 'Speed']], top: (a, m) => m.fanRpmMax, when: seen => !seen.has('fanPct') },
  { key: 'pcie', title: 'PCIe', unit: 'Bps', lines: [['pcieRx', 'Received'], ['pcieTx', 'Sent'], ['pcieBw', 'Transferred']] },
  { key: 'video', title: 'Encoder and decoder', unit: 'pct', lines: [['enc', 'Encoder'], ['dec', 'Decoder']], top: () => 100 },
  { key: 'volt', title: 'Voltage', unit: 'mv', lines: [['voltage', 'Core']] },
  { key: 'mbw', title: 'Memory bandwidth', unit: 'Bps', lines: [['memBw', 'Transferred']] },
];
const GP_LEAST = { pct: 100, bytes: 1073741824, c: 100, w: 50, mhz: 1000, rpm: 1000, Bps: 1e6, mv: 1000 };

// OKLCH, a hue for each line of a graph, in this order
const GP_PAL = {
  light: [[0.55, 0.15, 255], [0.62, 0.15, 155], [0.70, 0.15, 70], [0.56, 0.17, 335], [0.60, 0.11, 205], [0.62, 0.16, 35]],
  dark: [[0.70, 0.14, 255], [0.76, 0.15, 155], [0.82, 0.14, 75], [0.72, 0.16, 335], [0.76, 0.10, 205], [0.74, 0.15, 40]],
};
let gpColors = [];
function gpReadColors() { gpColors = GP_PAL[darkQuery.matches ? 'dark' : 'light'].map(c => rgb(oklch(...c))); }
gpReadColors();
darkQuery.addEventListener('change', gpReadColors);

// ---------------------------------------------------------------------------
// From the server: s.gpu = { at, e, list: [latest reading of each GPU], rings: key -> PRing, seen: key -> Set,
// slow: key -> the reading the lists show, slowT: when that was }
// ---------------------------------------------------------------------------
const GP_LIST_EVERY = 0.9;   // seconds: the processes and readings lists change about once a second, the graphs at every sample

function gpOnGpu(msg) {
  const s = pStore(msg.m);
  const g = s.gpu || (s.gpu = { at: 0, e: '', list: [], rings: new Map(), seen: new Map(), slow: new Map(), slowT: null });
  g.at = performance.now();
  g.e = msg.e || '';
  g.list = msg.a || [];
  if (g.slowT == null || Math.abs(msg.t - g.slowT) >= GP_LIST_EVERY || g.list.some(a => !g.slow.has(a.key))) {
    g.slow = new Map(g.list.map(a => [a.key, a]));
    g.slowT = msg.t;
  }
  for (const a of g.list) {
    const seen = g.seen.get(a.key) || new Set();
    g.seen.set(a.key, seen);
    const eng = Object.fromEntries((a.engines || []).map(([k, v]) => [k, v]));
    const vals = GP_CH.map(k => {
      const v = k.startsWith('e:') ? eng[k.slice(2)] : k === 'used' || k === 'shared' ? a[k] : a.m[k];
      if (v == null || typeof v !== 'number' || !Number.isFinite(v)) return 0;
      seen.add(k);
      return v;
    });
    let ring = g.rings.get(a.key);
    if (!ring) g.rings.set(a.key, ring = new PRing(GP_CH.length));
    if (!ring.n || msg.t > ring.T(ring.n - 1)) ring.push(msg.t, vals);
  }
  for (const f of perfDrawers) f();
}
perfListeners.gpu.push(gpOnGpu);

// The graphs a GPU has, with the lines of each it has figures for
function gpCharts(g, a) {
  const seen = g.seen.get(a.key) || new Set();
  return GP_CHARTS.filter(c => !c.when || c.when(seen))
    .map(c => ({ ...c, shown: c.lines.map((l, i) => [...l, i]).filter(([k]) => seen.has(k)) }))
    .filter(c => c.shown.length);
}

const gpCols = w => (w >= 1300 ? 3 : w >= 800 ? 2 : 1);

// What a GPU's section needs: its graphs' rows, then its lists
function gpSection(g, a, w) {
  const charts = gpCharts(g, a), cols = gpCols(w), rows = Math.ceil(charts.length / cols);
  const two = w >= 800, half = two ? (w - GP.colGap) / 2 : w;
  const block = n => GP.listHead + (n + 1) * GP.row;   // a list's title, its header line and rows
  const l = gpSlow(g, a);                               // the lists' reading, so the page's height changes with them
  const procH = block(gpProcRows(l)), readH = block(gpReadings(l).length);
  const nodes = (l.nodes || []).length, engH = nodes ? block(nodes) : 0;
  const rightH = half >= 520 ? Math.max(readH, engH) : readH + engH;
  const listH = two ? Math.max(procH, rightH) : procH + rightH;
  return { charts, cols, rows, procH, h: GP.head + rows * (GP.label + GP.chart + GP.gap) + listH + GP.gap };
}
const gpProcRows = a => Math.max(1, (a.procs || []).length);
const gpSlow = (g, a) => g.slow.get(a.key) || a;   // a GPU's reading as the lists show it (once a second)

function gpHeight(s, w) {
  const g = s.gpu;
  if (!g || !g.list.length) return 200;
  return g.list.reduce((h, a) => h + gpSection(g, a, w).h + GP.gap, 0);
}

// ---------------------------------------------------------------------------
// Drawing
// ---------------------------------------------------------------------------
function gpPage(s, a0, span) {
  const info = s.info, g = s.gpu;
  if (info.gpu && !info.gpu.can) { pText(info.gpu.note, a0.x, a0.y + 22, 13, T.muted, 400, 'left', a0.w); return; }
  if (!g || performance.now() - g.at > 15000) {
    pText(pLive(s) ? 'Waiting for GPU figures…' : '', a0.x, a0.y + 22, 13, T.muted, 400, 'left', a0.w);
    return;
  }
  if (!g.list.length) { pText(g.e || 'No GPU was found.', a0.x, a0.y + 22, 13, T.muted, 400, 'left', a0.w); return; }
  let y = a0.y;
  for (const a of g.list) {
    const sec = gpSection(g, a, a0.w);
    gpDrawSection(s, g, a, { x: a0.x, y, w: a0.w }, span, sec);
    y += sec.h + GP.gap;
  }
}

function gpDrawSection(s, g, a, box, span, sec) {
  const m = a.m || {}, ring = g.rings.get(a.key);
  // Its name, and what doesn't change much
  const link = m.pcieGen ? `PCIe ${gpGen(m.pcieGen)} x${m.pcieWidth || '?'}` : '';
  const detail = [a.vendor, a.vram ? `${capacity(a.vram)} GB` : '', a.driver ? `driver ${a.driver}` : '', link,
    m.pstate || '', m.throttle && m.throttle[0] !== 'none' ? `held back: ${m.throttle.join(', ')}` : ''].filter(Boolean).join('  ·  ');
  const base = box.y + 16;
  const util = gpMain(a, ring);
  const vw = util ? pWidth(util, 15, 600) : 0;
  if (util) pText(util, box.x + box.w, base, 15, PC.line, 600, 'right');
  const room = box.w - vw - 12, nw = Math.min(pWidth(a.name, 15, 600), room);
  pText(a.name, box.x, base, 15, T.ink, 600, 'left', room);
  if (room - nw - 10 > 40) pText(detail, box.x + nw + 10, base, 12.5, m.throttle && m.throttle[0] !== 'none' && m.throttle[0] !== 'idle' ? PC.warn : T.ink2, 400, 'left', room - nw - 10);
  // The graphs
  const cw = (box.w - (sec.cols - 1) * GP.colGap) / sec.cols;
  const from = ring ? ring.after(pp.tEnd - span - 2) : 0, to = ring ? ring.after(pp.tEnd) : 0;
  sec.charts.forEach((c, i) => {
    const col = i % sec.cols, row = Math.floor(i / sec.cols);
    const top = box.y + GP.head + row * (GP.label + GP.chart + GP.gap);
    const p = { x: box.x + col * (cw + GP.colGap), y: top + GP.label, w: cw, h: GP.chart };
    gpChart(s, a, ring, c, p, span, from, to);
  });
  // Processes on the left, every reading and the engines on the right: once a second
  const ly = box.y + GP.head + sec.rows * (GP.label + GP.chart + GP.gap);
  const two = box.w >= 800, half = two ? (box.w - GP.colGap) / 2 : box.w;
  const l = gpSlow(g, a);
  gpProcs(l, { x: box.x, y: ly, w: two ? half : box.w });
  gpReadList(l, { x: two ? box.x + half + GP.colGap : box.x, y: two ? ly : ly + sec.procH, w: half });
}

const gpGen = n => ({ 1: '1.1', 2: '2.0', 3: '3.0', 4: '4.0', 5: '5.0', 6: '6.0' }[n] || String(n));

// The big number by its name: GPU load (its own, or its busiest engine's), 3-second average
function gpMain(a, ring) {
  if (!ring || !ring.n) return '';
  const v = ring.avg(a.m && a.m.util != null ? gpIx.util : gpIx['e:3D'], pp.tEnd);
  return v == null ? '' : gpPct(v);
}

function gpTop(a, c, ring, from, to) {
  const known = c.top ? c.top(a, a.m || {}) : null;
  if (known) return known;
  let hi = 0;
  for (const [k] of c.shown) for (let i = from; i < to; i++) hi = Math.max(hi, ring.V(gpIx[k], i));
  return niceCeil(Math.max(GP_LEAST[c.unit] * 0.05, hi * 1.1)) || GP_LEAST[c.unit];
}

function gpChart(s, a, ring, c, p, span, from, to) {
  const top = ring && ring.n ? gpTop(a, c, ring, from, to) : 1;
  pframe(p, 4, span, true);
  if (ring && ring.n) {
    clipTo(p);
    c.shown.forEach(([k, , i], n) => drawSeries(ring, gpIx[k], from, to, p, span, top, gpColors[i % gpColors.length], n === 0));
    const mark = c.mark && c.mark(a.m || {});
    if (mark && mark < top) {   // where it starts holding itself back
      const y = Math.round(p.y + p.h - mark / top * p.h) + 0.5;
      pctx.setLineDash([4, 3]);
      pctx.strokeStyle = PC.warn;
      pctx.lineWidth = 1;
      pctx.beginPath(); pctx.moveTo(p.x, y); pctx.lineTo(p.x + p.w, y); pctx.stroke();
      pctx.setLineDash([]);
    }
    pctx.restore();
  }
  border(p);
  pText(GP_AXIS[c.unit](top), p.x + 6, p.y + 13, 11, T.muted);
  // Its title, then each line's name and 3-second average, by its color
  const ly = p.y - 6;
  const parts = c.shown.map(([k, name, i]) => {
    const v = ring ? ring.avg(gpIx[k], pp.tEnd) : null;
    return { v: v ?? -1, i, text: `${c.shown.length > 1 ? `${name} ` : ''}${v == null || !pLive(s) ? '--' : GP_FMT[c.unit](v)}`,
             color: gpColors[i % gpColors.length] };
  });
  if (parts.length > 3) parts.sort((a, b) => b.v - a.v);   // many lines: the busiest ones' numbers
  const room = p.w - pWidth(c.title, 12.5, 600) - 16, fit = [];
  let used = 0;
  for (const part of parts) {
    const w = pWidth(part.text, 12) + 18;
    if (used + w > room) break;
    fit.push({ ...part, w });
    used += w;
  }
  fit.sort((a, b) => a.i - b.i);
  let x = p.x + p.w - used;
  for (const part of fit) {
    pctx.fillStyle = part.color;
    pctx.fillRect(x + 8, ly - 7, 7, 7);
    pText(part.text, x + 18, ly, 12, T.ink2);
    x += part.w;
  }
  pText(c.title, p.x, ly, 12.5, T.ink, 600, 'left', Math.max(20, p.w - used - 8));
  PS.plots.push({ ...p, kind: 'gpu', s, item: { key: `${a.key}|${c.key}`, name: a.name }, ring, chart: c, top });
}

function gpTip(p, t) {
  const ring = p.ring, k = nearest(ring, t), c = p.chart;
  if (k < 0) return `<div class="head">${esc(c.title)}</div><div class="faint">No figures yet</div>`;
  const ago = Math.max(0, pp.tEnd - ring.T(k));
  const rows = c.shown.map(([key, name, i]) => `<div><span class="sw" style="background:${gpColors[i % gpColors.length]};border-color:${gpColors[i % gpColors.length]}"></span>` +
    `${esc(name)} ${GP_FMT[c.unit](ring.V(gpIx[key], k))}</div>`).join('');
  return `<div class="head">${esc(c.title)} <span class="faint">${esc(p.item.name)}</span></div>${rows}` +
    `<div class="faint">${ago < 0.5 ? 'now' : `${ago.toFixed(ago < 10 ? 1 : 0)} s ago`}</div>`;
}

// Its processes: what each has the GPU doing (its busiest engine's share), and its memory there
function gpProcs(a, b) {
  const procs = a.procs || [];
  const cols = [['Process', 0, 'left'], ['PID', 0.40, 'right'], ['GPU', 0.53, 'right'], ['Engine', 0.56, 'left'], ['Dedicated', 0.86, 'right'], ['Shared', 1, 'right']];
  const X = f => b.x + f * b.w;
  pText('Processes', b.x, b.y + 14, 12.5, T.ink, 600);
  const hy = b.y + GP.listHead + 10;
  if (b.w >= 420) for (const [name, f, al] of cols.slice(1)) pText(name, X(f), hy, 11, T.muted, 400, al);
  if (!procs.length) { pText('None using it now', b.x, hy + GP.row, 12, T.muted); return; }
  procs.forEach((r, i) => {
    const y = hy + (i + 1) * GP.row;
    const [name, pid, util, ded, sh, eng] = r;
    if (b.w < 420) {
      pText(`${name}  ${util == null ? '' : gpPct(util)}  ${gpGB(ded)}`, b.x, y, 12, T.ink2, 400, 'left', b.w);
      return;
    }
    pText(name, b.x, y, 12, T.ink, 400, 'left', X(0.33) - b.x);
    pText(String(pid), X(0.40), y, 12, T.muted, 400, 'right');
    pText(util == null ? '–' : gpPct(util), X(0.53), y, 12, T.ink2, 400, 'right');
    pText(eng || '', X(0.56), y, 12, T.muted, 400, 'left', X(0.74) - X(0.56));
    pText(ded ? gpGB(ded) : '–', X(0.86), y, 12, T.ink2, 400, 'right');
    pText(sh ? gpGB(sh) : '–', X(1), y, 12, T.ink2, 400, 'right');
  });
  PS.plots.push({ x: b.x, y: b.y, w: b.w, h: GP.listHead + (procs.length + 1) * GP.row, kind: 'gpulist' });
}

// Every reading now, in words: [label, value]
function gpReadings(a) {
  const m = a.m || {}, out = [], F = GP_FMT;
  const add = (label, v, fmt = x => String(x)) => { if (v != null && v !== '') out.push([label, fmt(v)]); };
  if (a.used != null) add('Dedicated memory', `${gpGB(a.used)}${a.vram ? ` of ${gpGB(a.vram)}` : ''}`);
  if (a.shared != null) add('Shared memory', `${gpGB(a.shared)}${a.sharedMax ? ` of ${gpGB(a.sharedMax)}` : ''}`);
  add('Committed memory', a.committed, gpGB);
  if (m.wired != null) add('Wired memory', m.wired, gpGB);
  if (m.alloc != null) add('Allocated memory', m.alloc, gpGB);
  if (m.vramUsed != null && a.used == null) add('Memory in use', `${gpGB(m.vramUsed)}${a.vram ? ` of ${gpGB(a.vram)}` : ''}`);
  add('GPU load', m.util, F.pct); add('Memory controller load', m.memUtil, F.pct);
  add('Temperature', m.temp, F.c); add('Hot spot', m.tempHot, F.c); add('Memory temperature', m.memTemp, F.c);
  add('Throttling starts at', m.tempWarn, F.c); add('Hardware slowdown at', m.tempSlow, F.c); add('Most it can take', m.tempMax, F.c);
  add('Shuts down at', m.tempShut, F.c);
  add('Power', m.powerW, F.w); add('Power, of the most it draws', m.powerPct, F.pct); add('Power limit', m.powerLimitW, F.w);
  for (const [k, label] of [['clockGr', 'Graphics clock'], ['clockSm', 'SM clock'], ['clockVideo', 'Video clock'], ['clockMem', 'Memory clock']]) {
    if (m[k] != null) add(label, `${gpMHz(m[k])}${m[`${k}Max`] ? ` of ${gpMHz(m[`${k}Max`])}` : ''}`);
  }
  add('Core voltage', m.voltage, F.mv);
  add('Fan', m.fanPct, F.pct);
  if (m.fanRpm != null) add('Fan speed', `${F.rpm(m.fanRpm)}${m.fanRpmMax ? ` of ${F.rpm(m.fanRpmMax)}` : ''}`);
  else add('Fan speed, most', m.fanRpmMax, F.rpm);
  if (m.pcieGen != null) add('PCIe link', `${gpGen(m.pcieGen)} x${m.pcieWidth || '?'}${m.pcieGenMax ? ` (most ${gpGen(m.pcieGenMax)} x${m.pcieWidthMax || '?'})` : ''}`);
  add('PCIe received', m.pcieRx, F.Bps); add('PCIe sent', m.pcieTx, F.Bps); add('PCIe transferred', m.pcieBw, F.Bps);
  add('Memory transferred', m.memBw, F.Bps);
  add('Encoder', m.enc, F.pct); add('Decoder', m.dec, F.pct); add('Encoder sessions', m.encSessions);
  if (m.encSessions) { add('Encoder frame rate', m.encFps, v => `${v} fps`); add('Encoder latency', m.encLatency, v => `${v} µs`); }
  add('Performance state', m.pstate);
  if (m.throttle) add('Clocks held back by', m.throttle.join(', '));
  return out;
}

function gpReadList(a, b) {
  const list = gpReadings(a), nodes = a.nodes || [];
  pText('Readings now', b.x, b.y + 14, 12.5, T.ink, 600);
  const engX = b.w >= 520 ? b.x + b.w * 0.62 : null;
  const readW = engX ? engX - b.x - 16 : b.w;
  list.forEach(([label, value], i) => {
    const y = b.y + GP.listHead + 10 + i * GP.row;
    pText(label, b.x, y, 12, T.muted, 400, 'left', readW * 0.55);
    pText(value, b.x + readW, y, 12, T.ink2, 400, 'right', readW * 0.45);
  });
  // Each engine on its own, with its clock where the driver says
  const ex = engX ?? b.x, ey = engX ? b.y : b.y + GP.listHead + (list.length + 1) * GP.row;
  if (!nodes.length) return;
  pText('Engines', ex, ey + 14, 12.5, T.ink, 600);
  nodes.forEach(([label, util, mhz], i) => {
    const y = ey + GP.listHead + 10 + i * GP.row, right = b.x + b.w;
    pText(label, ex, y, 12, T.muted, 400, 'left', (right - ex) * 0.5);
    pText(`${gpPct(util)}${mhz ? `  ·  ${gpMHz(mhz)}` : ''}`, right, y, 12, T.ink2, 400, 'right');
  });
}
