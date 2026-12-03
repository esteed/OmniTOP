'use strict';

// ---------------------------------------------------------------------------
// The pages of one machine, this PC or a remote one: Overview, CPU, Disk, Network
// and GPU, drawn on one canvas. (Memory is memory.js's, Ports app.js's.) Uses
// perf.js's graphs, disk.js's panels, gpu.js's page, memory.js's bar, and viewMachine() and activeTab.
// Every top-level name here starts with v or V, so none can clash with the
// other scripts (they all share one global scope).
// ---------------------------------------------------------------------------
const VPAGES = ['overview', 'cpu', 'disk', 'network', 'gpu'];
const vstage = $('vstage'), vtip = $('vtip'), vS = makeSurface($('vcv'));
const V = { margin: 16, top: 30, gap: 16, title: 26, strip: 96, stripMin: 64, foot: 24,
  netRow: 148, netGap: 12, netCol: 28, barsGap: 18 };   // the Network page: each adapter's graph, then its bars
let vQueued = false, vMem = null, vMemHover = null, vMouse = null;

function vInvalidate() {
  if (vQueued || !VPAGES.includes(activeTab)) return;
  vQueued = true;
  requestAnimationFrame(() => { vQueued = false; if (VPAGES.includes(activeTab)) vDraw(); });
}
perfDrawers.push(vInvalidate);

const vColumns = (items, w) => (w >= 1500 && items > 8 ? 3 : w >= 860 && items > 3 ? 2 : 1);

function vDraw() {
  const r = boxSize(vstage);
  if (!r.width || !r.height) return;
  const s = pm.get(viewMachine()), info = s && s.info;
  const w = vstage.clientWidth, view = r.height, x = V.margin, inner = w - 2 * V.margin, span = pVisible();
  const right = w - V.margin;

  // How tall it is: the window, or more if the strips need it
  let h = view, cols = 1, rows = 0, lay = null;
  const detailed = info && info.io !== false;
  if (info && activeTab === 'disk') {
    const foot = vSilent(info) ? V.foot : 0;
    lay = dkLayout(info.disks.length, inner, view - V.top - V.margin - foot, detailed);
    h = Math.max(view, V.top + lay.rows * lay.h + (lay.rows - 1) * V.gap + V.margin + foot);
  } else if (info && activeTab === 'network') {
    const n = info.nets.length;
    cols = vColumns(n, inner);
    rows = Math.ceil(n / cols);
    h = Math.max(view, V.top + rows * V.netRow + (rows - 1) * V.netGap + V.margin);
  } else if (info && activeTab === 'gpu') {
    h = Math.max(view, V.top + gpHeight(s, inner) + V.margin);
  } else if (info && activeTab === 'overview') {
    h = Math.max(view, V.top + voLayout(inner, view - V.top - V.margin).h + V.margin);
  }
  startSurface(vS, w, h);
  vMem = null;
  if (!info) {
    pText('Waiting for the first sample…', w / 2, view / 2, 13, T.muted, 400, 'center');
    return;
  }
  if (!pLive(s)) pctx.globalAlpha = pAlpha = pDim = 0.4;
  const local = info.id === 'local', source = pp.meta && pp.meta.source === 'utility' ? 'Processor utility' : 'CPU time';
  const cpuText = local && activeTab !== 'disk' && activeTab !== 'network' && activeTab !== 'gpu' ? source : '';
  const numbers = activeTab === 'disk' ? 'numbers are the latest sample'
    : activeTab === 'overview' ? 'numbers are 3-second averages, disks’ the latest sample' : undefined;
  drawTopBar(x, right, 20, span, cpuText, numbers, ...vNote(info));
  if (activeTab === 'overview') voPage(s, { x, y: V.top, w: inner, h: h - V.top - V.margin }, span);
  else if (activeTab === 'cpu') {
    drawCpuTitle(s, x, V.top + 16, inner, info.name, info.detail);
    drawCpuGrid(s, { x, y: V.top + V.title, w: inner, h: h - V.top - V.title - V.margin }, span, pp.threads);
  } else if (activeTab === 'disk') {
    dkProcTell();                                  // the machine shown may be another now
    if (info.disks.length) dkPage(s, { x, y: V.top, w: inner }, span, lay, detailed);
    else drawStrips(s, 'disk', { x, y: V.top, w: inner, h: 120 }, span);
    if (vSilent(info)) pText(vSilent(info), x, h - 10, 12, T.muted, 400, 'left', inner);
  } else if (activeTab === 'gpu') {
    gpPage(s, { x, y: V.top, w: inner }, span);
  } else {
    const room = h - V.top - V.margin;
    const most = rows * 260 + (rows - 1) * V.netGap;   // a lone strip needn't be taller than this
    vNetPage(s, { x, y: V.top, w: inner, h: rows ? Math.min(room, most) : room }, span, cols);
  }
  pctx.globalAlpha = pAlpha = pDim = 1;
  if (!pLive(s)) veil(info.status, { x, y: V.top, w: inner, h: view - V.top });
  drawCrosshair(span);
  if (vS.fading) vInvalidate();
}

function vNote(info) {
  if (pp.meta && pp.meta.sourceNote && info.id === 'local') return [pp.meta.sourceNote, PC.warn];
  if (activeTab === 'disk' && info.io === false && info.state === 'ok') {
    return ["Its agent sends only throughput and busy time. Install this version's agent there to see the rest.", PC.warn];
  }
  if (activeTab === 'network' && pLive(pm.get(info.id))) {
    const lat = pLat(pm.get(info.id));
    if (info.lat && !info.lat.can) return [info.lat.note, PC.warn];
    if (lat && lat.e) return [`Latency: ${lat.e}`, PC.warn];
  }
  if (performance.now() - pp.started > 20000) return ['', ''];
  const keys = activeTab === 'cpu' ? `C  A${info.id === 'local' ? '  M' : ''}` : 'A';
  return [`Keys: Space  ↑ ↓  ← →  ${keys}  Esc`, T.muted];
}

const vSilent = info => (info.silent && info.silent.length ? `No activity figures for ${info.silent.join(', ')}` : '');

// ---------------------------------------------------------------------------
// A machine's Overview, this PC's or a remote one's: every page in small, sized to fit the
// window. CPU, disks and network over time; the GPU and the busiest ports; the memory bar
// along the bottom. Narrower windows get two columns, then one. A panel's title opens its
// page. (The server sends a remote machine's GPU and port figures while its Overview shows.)
// ---------------------------------------------------------------------------
// rowMin: the least a row gets (then the page scrolls); below rowFit, the memory bar drops its labels
const VO = { title: 22, gap: 14, colGap: 20, rowMin: 110, rowFit: 170, row: 17, sum: 18, memBar: 22 };

function voLayout(w, room) {
  const rows = w >= 1100 ? [['cpu', 'disk', 'network'], ['gpu', 'ports']]
    : w >= 700 ? [['cpu', 'network'], ['disk', 'gpu'], ['ports']]
      : [['cpu'], ['network'], ['disk'], ['gpu'], ['ports']];
  const each = memH => Math.floor((room - memH - rows.length * VO.gap) / rows.length);
  let memLook = 'labels', memH = VO.title + MEMBAR_LABELS;
  if (each(memH) < VO.rowFit) { memLook = 'bar'; memH = VO.title + VO.memBar + 4; }   // hovering still names each part
  const rowH = Math.max(VO.rowMin, each(memH));
  return { rows, rowH, memH, memLook, h: rows.length * (rowH + VO.gap) + memH };
}

function voPage(s, a, span) {
  const L = voLayout(a.w, a.h);
  let y = a.y;
  for (const row of L.rows) {
    const cw = (a.w - (row.length - 1) * VO.colGap) / row.length;
    row.forEach((k, i) => VO_PANELS[k](s, { x: a.x + i * (cw + VO.colGap), y, w: cw, h: L.rowH }, span));
    y += L.rowH + VO.gap;
  }
  voMemory(s, { x: a.x, y, w: a.w, h: L.memH }, L.memLook);
}

// A panel's title, which opens its page; what it is beside it; its main figure on the right
function voTitle(b, title, detail, value, page, valueColor = PC.line) {
  const base = b.y + 15, tw = pWidth(title, 13, 600), vw = value ? pWidth(value, 13, 600) : 0;
  pText(title, b.x, base, 13, T.ink, 600);
  if (value) pText(value, b.x + b.w, base, 13, valueColor, 600, 'right');
  if (detail) pText(detail, b.x + tw + 8, base, 12, T.muted, 400, 'left', Math.max(1, b.w - tw - 8 - vw - 14));
  PS.plots.push({ x: b.x, y: b.y + 1, w: tw + 4, h: VO.title - 4, kind: 'ovtitle', page, title, panel: { x: b.x, y: b.y, w: b.w, h: b.h } });
}
const voBody = (b, skip = VO.title) => ({ x: b.x, y: b.y + skip, w: b.w, h: b.h - skip });
const voCols = (n, b) => (n > 2 && b.h / n < 34 && b.w >= 560 ? 2 : 1);   // many disks or adapters in little room
const voNote = (b, text) => pText(text, b.x, b.y + VO.title + 16, 12.5, T.ink2, 400, 'left', b.w);

const VO_PANELS = {
  cpu(s, b, span) {
    const v = s.cpu && pLive(s) ? s.cpu.avg(0, pp.tEnd) : null;
    voTitle(b, 'CPU', s.info.detail || '', v == null ? '' : pPct(v), 'cpu');
    drawCpuGrid(s, voBody(b), span, false);
  },
  disk(s, b, span) {
    const n = s.info.disks.length, body = voBody(b);
    voTitle(b, 'Disk', n > 1 ? `${n} disks` : '', '', 'disk');
    drawStrips(s, 'disk', body, span, voCols(n, body));
  },
  network(s, b, span) {
    const n = s.info.nets.length, body = voBody(b);
    voTitle(b, 'Network', n > 1 ? `${n} adapters` : '', '', 'network');
    drawStrips(s, 'net', body, span, voCols(n, body));
  },
  gpu(s, b, span) {
    const info = s.info, g = s.gpu;
    if (info.gpu && !info.gpu.can) { voTitle(b, 'GPU', '', '', 'gpu'); voNote(b, info.gpu.note); return; }
    if (!g || performance.now() - g.at > 15000 || !g.list.length) {
      voTitle(b, 'GPU', '', '', 'gpu');
      voNote(b, g && g.list && !g.list.length && performance.now() - g.at <= 15000 ? g.e || 'No GPU was found.' : 'Waiting for GPU figures…');
      return;
    }
    const a = g.list[0], ring = g.rings.get(a.key), l = gpSlow(g, a), m = l.m || {};
    voTitle(b, 'GPU', a.name + (g.list.length > 1 ? `  ·  ${g.list.length - 1} more on its tab` : ''), gpMain(a, ring), 'gpu');
    // Its main readings, once a second like the GPU page's lists
    const used = l.used != null ? l.used : m.vramUsed;
    const sum = [used != null ? `${gpGB(used)}${a.vram ? ` of ${gpGB(a.vram)}` : ''}` : '', m.temp != null ? GP_FMT.c(m.temp) : '',
      m.powerW != null ? GP_FMT.w(m.powerW) : m.powerPct != null ? `power ${gpPct(m.powerPct)}` : '',
      m.clockGr != null ? gpMHz(m.clockGr) : ''].filter(Boolean).join('  ·  ');
    const roomy = b.h >= 130 && sum;
    if (roomy) pText(sum, b.x, b.y + VO.title + 12, 12, T.ink2, 400, 'left', b.w);
    // Its engines over time (or the first graph it has)
    const charts = gpCharts(g, a), c = charts.find(x => x.key === 'eng') || charts[0];
    if (!c || !ring) return;
    const top = b.y + VO.title + (roomy ? VO.sum : 0) + GP.label;
    const p = { x: b.x, y: top, w: b.w, h: Math.max(20, b.y + b.h - top) };
    gpChart(s, a, ring, c, p, span, ring.after(pp.tEnd - span - 2), ring.after(pp.tEnd));
  },
  ports(s, b) {
    voPorts(s, b);
  },
};

// Each machine's port traffic, whatever its Ports page shows: totals and the busiest ports over each
// second. This PC's comes all the time; a remote machine's while its Overview or its Ports page shows.
const VO_PORTS = new Map();   // machine -> its tally
const VO_STALE = 3000;        // ms: a list older than this is from before the page was last left

function voTally(id) {
  let P = VO_PORTS.get(id);
  if (!P) VO_PORTS.set(id, P = { secs: 0, inB: 0, outB: 0, acc: new Map(), own: new Set(), procs: new Map(),
                                 list: [], inBps: 0, outBps: 0, active: 0, at: -Infinity, fed: -Infinity });
  return P;
}
const voReady = P => performance.now() - P.at < VO_STALE;

portTickListeners.push((m, id) => {
  if (!(m.dt > 0)) return;
  const P = voTally(id), t = performance.now();
  if (t - P.fed > VO_STALE) { P.acc = new Map(); P.own = new Set(); P.secs = P.inB = P.outB = 0; }   // a second begun long ago
  P.fed = t;
  const own = !state.hideOwn;              // the Ports page's Hide own traffic
  P.secs += m.dt;
  P.inB += own ? m.in : m.in - (m.si || 0);
  P.outB += own ? m.out : m.out - (m.so || 0);
  const add = (p, bytes) => { if (bytes > 0) P.acc.set(p, (P.acc.get(p) || 0) + bytes); };
  for (const [p, tl, tr, ul, ur, proc] of m.p || []) {
    add(p, tl + tr + ul + ur);
    if (proc) P.procs.set(p, proc);
  }
  if (own) for (const [p, tl, tr, ul, ur] of m.s || []) { add(p, tl + tr + ul + ur); P.own.add(p); }
  if (P.secs < 0.95) return;               // once a second: the list, the totals and the count
  const mine = id === 'local' ? 'this app' : 'its agent';
  P.list = [...P.acc].sort((x, y) => y[1] - x[1]).slice(0, 40)
    .map(([p, bytes]) => ({ p, bps: bytes * 8 / P.secs, proc: P.procs.get(p) || (P.own.has(p) ? mine : '') }));
  P.active = P.acc.size;
  P.inBps = P.inB * 8 / P.secs;
  P.outBps = P.outB * 8 / P.secs;
  P.at = performance.now();
  P.acc = new Map();
  P.own = new Set();
  P.secs = P.inB = P.outB = 0;
  if (P.procs.size > 5000) P.procs.clear();
  if (activeTab === 'overview' && viewMachine() === id) vInvalidate();
});
perfMetaListeners.push(meta => {           // removed machines
  for (const id of [...VO_PORTS.keys()]) if (id !== 'local' && !meta.machines.some(m => m.id === id)) VO_PORTS.delete(id);
});

// A machine's ephemeral range, as its Ports page has it
function voDyn(id) {
  if (id === 'local') return portsLocal.dyn;
  const info = portsInfo(id);
  return info && info.ports && info.ports.dynamic ? { start: info.ports.dynamic[0], end: info.ports.dynamic[1] }
    : info && info.os === 'linux' ? { start: 32768, end: 60999 } : { start: 49152, end: 65535 };
}
function voPortName(p, id) {
  const dyn = voDyn(id);
  return (PORT_NOTES[p] ? PORT_NOTES[p][0] : state.services[p]) || (p >= dyn.start && p <= dyn.end ? 'ephemeral' : '');
}

// Why a remote machine's ports can't show, if they can't
function voPortsCant(info) {
  if (info.id === 'local' || !info.ports) return '';
  if (!info.ports.can) return info.ports.note || 'Its agent doesn’t send port traffic.';
  if (info.ports.error) return `Its agent can’t watch the network: ${info.ports.error}`;
  return '';
}

function voPorts(s, b) {
  const id = s.info.id, P = voTally(id), ready = voReady(P), cant = voPortsCant(s.info);
  voTitle(b, 'Ports', ready && !cant ? `${P.active.toLocaleString()} active` : '', '', 'net');
  if (ready && !cant) {   // in and out, on the right of the title
    const out = `↑ ${fmtRate(P.outBps)}`, ow = pWidth(out, 12.5, 600);
    pText(out, b.x + b.w, b.y + 15, 12.5, PC.tx, 600, 'right');
    pText(`↓ ${fmtRate(P.inBps)}`, b.x + b.w - ow - 14, b.y + 15, 12.5, PC.rx, 600, 'right');
  }
  let y = b.y + VO.title;
  const bottom = b.y + b.h, list = ready ? P.list : [];
  const alerts = [scanAlert(id) ? 'A port scan is going on: see the Ports tab' : '',
    telAlert(id) || list.some(r => r.p === TELNET) ? 'Telnet is in use: its passwords cross the network as plain text' : ''].filter(Boolean);
  for (const text of alerts) {
    pText(`⚠ ${text}`, b.x, y + 13, 12, PC.warn, 600, 'left', b.w);
    y += VO.row;
  }
  if (cant) { pText(cant, b.x, y + 16, 12.5, T.ink2, 400, 'left', b.w); return; }
  if (!ready) { pText(pLive(s) ? 'Waiting for traffic…' : '', b.x, y + 16, 12.5, T.ink2); return; }
  if (!list.length) { pText('No traffic in the last second', b.x, y + 16, 12.5, T.ink2); return; }
  // The busiest ports: a bar for each one's share of the busiest, its name, process and rate
  const X = { port: b.x + 46, name: b.x + 56, proc: b.x + Math.max(150, b.w * 0.36), rate: b.x + b.w };
  const wide = b.w >= 360;
  pText('Port', X.port, y + 13, 11, T.muted, 400, 'right');
  pText('Service', X.name, y + 13, 11, T.muted);
  if (wide) pText('Process', X.proc, y + 13, 11, T.muted);
  pText('Traffic', X.rate, y + 13, 11, T.muted, 400, 'right');
  y += VO.row;
  const fit = Math.max(0, Math.floor((bottom - y) / VO.row)), top = list[0].bps || 1;
  list.slice(0, fit).forEach((r, i) => {
    const ry = y + i * VO.row, alarm = r.p === TELNET;
    pctx.globalAlpha = pAlpha = 0.16 * pDim;
    pctx.fillStyle = PC.rx;
    pctx.fillRect(b.x, ry + 2, Math.max(2, b.w * r.bps / top), VO.row - 3);
    pctx.globalAlpha = pAlpha = pDim;
    const ink = alarm ? PC.warn : T.ink;
    pText(String(r.p), X.port, ry + 13, 12, ink, alarm ? 600 : 400, 'right');
    pText(voPortName(r.p, id), X.name, ry + 13, 12, alarm ? PC.warn : T.ink2, 400, 'left', (wide ? X.proc : X.rate - 70) - X.name - 8);
    if (wide) pText(r.proc, X.proc, ry + 13, 12, T.muted, 400, 'left', X.rate - 80 - X.proc);
    pText(fmtRate(r.bps), X.rate, ry + 13, 12, T.ink2, 400, 'right');
    PS.plots.push({ x: b.x, y: ry, w: b.w, h: VO.row, kind: 'ovport', row: r, id });
  });
}

function voPortTip(p) {
  const r = p.row, note = PORT_NOTES[r.p], name = voPortName(r.p, p.id);
  return `<div class="head">Port ${r.p}${name ? ` · ${esc(name)}` : ''}</div>` +
    (note ? `<div>${esc(note[1])}</div>` : '') +
    `<div>${r.proc ? `${esc(r.proc)} · ` : ''}${fmtRate(r.bps)}</div><div class="faint">Over the last second · the Ports tab has more</div>`;
}

function voMemory(s, b, look) {
  const info = s.info, own = memFor(info.id), r = own.last && own.last.ram;
  let detail = '', value = '';
  if (r && r.installed) {
    const inUse = own.segs.reduce((t, g) => t + (IN_USE.has(g.key) ? g.bytes : 0), 0);
    detail = `${fmtSize(inUse)} in use of ${capacity(r.installed)} GB`;
    value = pPct(100 * inUse / r.installed);
  }
  voTitle(b, 'Memory', detail, value, 'mem');
  vMem = drawMemBar(pctx, info.id, b.x + 6, b.y + VO.title, b.w - 12, look, vMemHover, { edge: 16, barH: VO.memBar });
  if (!vMem) voNote(b, !pLive(s) ? '' : info.id !== 'local' && !info.memory ? info.note : 'Waiting for the first sample…');
}

// ---------------------------------------------------------------------------
// The Network page: each adapter's graph, and at its end two bars for the last few
// seconds (latency.py): the latency to Google, Microsoft and AT&T, stacked, with
// their average on top, and the jitter, averaged over the three.
// ---------------------------------------------------------------------------
const VL = { latW: 150, stackW: 34, ticks: 27, labelGap: 8, gap: 14 };
const V_LAT_PAL = {
  light: { jit: [0.56, 0.15, 305], google: [0.52, 0.14, 255], microsoft: [0.62, 0.14, 155], att: [0.74, 0.14, 75], gateway: [0.6, 0.02, 250] },
  dark: { jit: [0.76, 0.14, 305], google: [0.66, 0.13, 255], microsoft: [0.74, 0.14, 155], att: [0.84, 0.13, 80], gateway: [0.72, 0.02, 250] },
};
let vLatColors = {};
function vReadLatColors() {
  vLatColors = Object.fromEntries(Object.entries(V_LAT_PAL[darkQuery.matches ? 'dark' : 'light']).map(([k, c]) => [k, rgb(oklch(...c))]));
}
vReadLatColors();
darkQuery.addEventListener('change', vReadLatColors);
const vSiteColor = name => vLatColors[name] || vLatColors.gateway;

function vNetPage(s, a, span, cols) {
  const items = s.info.nets;
  if (!items.length) { drawStrips(s, 'net', a, span, cols); return; }
  const rows = Math.ceil(items.length / cols), lat = pLat(s);
  const h = (a.h - (rows - 1) * V.netGap) / rows, w = (a.w - (cols - 1) * V.netCol) / cols, barsW = VL.latW + VL.gap + DK.bar;
  items.forEach((item, i) => {
    const p = { x: a.x + (i % cols) * (w + V.netCol), y: a.y + Math.floor(i / cols) * (h + V.netGap), w, h };
    const strip = { ...p, w: Math.max(80, p.w - barsW - V.barsGap) }, ring = s.nets.get(item.key);
    const gw = lat && lat.g[item.key];
    drawNetStrip(s, item, ring, strip, span, true, gw ? `gateway ${gw}` : '');
    PS.plots.push({ ...strip, kind: 'net', s, item, ring });
    vLatBars(s, item, { x: strip.x + strip.w + V.barsGap, y: p.y, w: barsW, h: p.h }, lat);
  });
}

// What the bars of an adapter say: { avg, jitter, lost, pings, gw, why, sites: [{ name, label, host, avg, jitter, lost, n, method }] }.
// avg is the sites' averages averaged, jitter their jitters; why is the caption when there's no figure.
function vLatOf(s, item, lat) {
  const one = lat && lat.n[item.key], gw = lat ? lat.g[item.key] || '' : '';
  const out = { avg: null, jitter: null, lost: 0, pings: 0, gw, why: '', sites: [] };
  if (!s.info.lat || !s.info.lat.can) out.why = 'not measured';
  else if (!pLive(s) || item.lost) out.why = item.lost ? 'no link' : '';
  else if (!lat) out.why = 'measuring…';
  else if (lat.e && !one) out.why = "can't measure";
  else if (!gw && !one) out.why = 'no gateway';
  else if (!one) out.why = 'measuring…';
  else {
    Object.assign(out, { avg: one.avg, jitter: one.jitter, lost: one.lost, pings: one.pings });
    const known = new Map((lat.sites || []).map(([name, label, host]) => [name, { label, host }]));
    const order = [...known.keys()].filter(n => one.sites[n]).concat(Object.keys(one.sites).filter(n => !known.has(n)));
    out.sites = order.map(name => {
      const [avg, jitter, lost, n, method] = one.sites[name], k = known.get(name);
      return { name, label: k ? k.label : name === 'gateway' ? 'Gateway' : name, host: k ? k.host : name === 'gateway' ? gw : '', avg, jitter, lost, n, method };
    });
    if (out.avg == null) out.why = 'no replies';
  }
  return out;
}

// The top of a bar's scale: 1, 2 or 5 times a power of ten (at least 1 ms), so that the last minute's figures fit,
// with room above them.
function vLatTop(s, key, now, at, room = 1) {
  let most = (now || 0) * room;
  for (const x of (s.latHist && s.latHist.get(key)) || []) if (x[at] * room > most) most = x[at] * room;
  return niceCeil(Math.max(1, most));
}

function vLatBars(s, item, b, lat) {
  const v = vLatOf(s, item, lat), w = lat ? lat.w : 3;
  const ticks = top => [0, 0.25, 0.5, 0.75, 1].map(f => [f, trim2(top * f)]);
  const lostText = v.lost ? `${Math.round(100 * v.lost / v.pings)}% lost` : '';
  vLatStack({ x: b.x, y: b.y, w: VL.latW, h: b.h }, s, item, v, w);
  const jt = vLatTop(s, item.key, v.jitter, 2);
  dkBar({ x: b.x + VL.latW + VL.gap, y: b.y, w: DK.bar, h: b.h }, 'Jitter', v.jitter == null ? '--' : dkMs(v.jitter), (v.jitter || 0) / jt,
        vLatColors.jit, ticks(jt), v.why || lostText || `${w} s average`, lostText && !v.why ? PC.warn : T.muted);
  PS.plots.push({ ...b, kind: 'netbars', s, item, lat: v, secs: w });   // not w: that's its width
}

// The sites' latencies stacked, a gap between each, the average of them on top, and each named
// beside the bar with a line to its part.
function vLatStack(b, s, item, v, w) {
  const top0 = b.y + 18, bottom = b.y + b.h - 32, h = Math.max(10, bottom - top0), bx = b.x + VL.ticks, bw = VL.stackW;
  const total = v.sites.reduce((t, x) => t + (x.avg || 0), 0), top = vLatTop(s, item.key, total, 3, 1.2);
  pText('Latency', bx, b.y + 10, 11.5, T.ink, 600, 'left');
  pctx.fillStyle = PC.plot;
  pctx.fillRect(bx, top0, bw, h);
  for (const [f, label] of [0, 0.25, 0.5, 0.75, 1].map(f => [f, trim2(top * f)])) {
    const y = Math.round(bottom - h * f) + 0.5;
    pctx.beginPath();
    pctx.moveTo(bx - 4, y);
    pctx.lineTo(bx + bw, y);
    pctx.strokeStyle = T.grid;
    pctx.lineWidth = 1;
    pctx.stroke();
    pText(label, bx - 6, y + 3.5, 9.5, T.muted, 400, 'right');
  }
  // the parts, bottom up
  let y = bottom;
  const mids = [];
  v.sites.forEach((x, i) => {
    const sh = Math.min(y - top0, h * (x.avg || 0) / top);
    if (sh > 0.5) {
      const last = i === v.sites.length - 1 || v.sites.slice(i + 1).every(o => !o.avg);
      pctx.fillStyle = vSiteColor(x.name);
      pctx.beginPath();
      pctx.roundRect(bx + 4, y - sh + (last ? 0 : 1), bw - 8, Math.max(0.5, sh - (last ? 0 : 2)), last ? [Math.min(4, sh), Math.min(4, sh), 0, 0] : 0);
      pctx.fill();
    }
    mids.push(y - sh / 2);
    y -= sh;
  });
  border({ x: bx, y: top0, w: bw, h });
  // the average of them, on top
  if (v.avg != null && total > 0) {
    const text = `avg ${dkMs(v.avg)}`, tw = pWidth(text, 11, 600) + 8, ty = Math.max(top0 + 2, y - 15);
    pctx.fillStyle = PC.bg;
    pctx.globalAlpha = 0.85 * pDim;
    pctx.fillRect(bx + bw / 2 - tw / 2, ty, tw, 13);
    pctx.globalAlpha = pDim;
    pText(text, bx + bw / 2, ty + 10.5, 11, T.ink, 600, 'center');
  }
  // the names, beside, spread out so they don't overlap
  const lx = bx + bw + VL.labelGap, row = 22, shelves = vSpread(mids.map(m => m + 4), top0 + 12, bottom + 4, row);
  v.sites.forEach((x, i) => {
    const sy = shelves[i];
    pctx.strokeStyle = vSiteColor(x.name);
    pctx.lineWidth = 1.25;
    pctx.beginPath();
    pctx.moveTo(bx + bw - 3, mids[i]);
    pctx.lineTo(lx, sy - 4);
    pctx.lineTo(lx + 6, sy - 4);
    pctx.stroke();
    const room = b.x + b.w - lx - 9;
    pText(x.label, lx + 9, sy - 6, 10.5, T.ink, 600, 'left', room);
    pText(x.avg == null ? 'no replies' : `${dkMs(x.avg)}${x.method === 'tcp' ? ' TCP' : ''}`, lx + 9, sy + 5.5, 10.5, T.ink2, 400, 'left', room);
  });
  const lost = v.lost ? `${Math.round(100 * v.lost / v.pings)}% lost` : '';
  pText(v.why || `${w} s average`, bx + bw, bottom + 15, 10, v.why ? T.muted : T.ink2, 400, 'right');
  if (lost && !v.why) pText(lost, bx + bw, bottom + 28, 9.5, PC.warn, 400, 'right');
}

// Places for labels that want to be at `want` (each), at least `gap` apart, inside [lo, hi], in the same order.
function vSpread(want, lo, hi, gap) {
  const n = want.length, out = want.map(y => Math.max(lo, Math.min(hi, y)));
  for (let i = 1; i < n; i++) out[i] = Math.min(out[i], out[i - 1] - gap);   // bottom up: each above the one before
  const short = n ? lo - out[n - 1] : 0;
  if (short > 0) for (let i = 0; i < n; i++) out[i] += short;                 // past the top: all down a little
  return out;
}

function vBarsTip(p) {
  const v = p.lat, head = `<div class="head">${esc(p.item.name)} <span class="faint">${esc(p.s.info.name)}</span></div>`;
  const what = '<div class="faint">Latency: round trips from this adapter to each site, averaged over the last ' +
    `${p.secs} s; on top, the average of the sites. Jitter: how much one round trip to a site differs from the next, on average over the sites.</div>`;
  if (v.avg != null) {
    const lost = v.lost ? `${v.lost} of ${v.pings} lost` : 'none lost';
    const rows = v.sites.map(x => `<div><span class="sw" style="background:${vSiteColor(x.name)};border:0"></span>${esc(x.label)} ` +
      `<span class="faint">${esc(x.host)}</span> <b>${x.avg == null ? 'no replies' : dkMs(x.avg)}</b>` +
      `${x.jitter == null ? '' : ` · jitter ${dkMs(x.jitter)}`}${x.lost ? ` · ${x.lost} of ${x.n} lost` : ''}${x.method === 'tcp' ? ' · by TCP handshake: it doesn\'t answer pings' : ''}</div>`).join('');
    return `${head}${rows}<div class="sub">Average <b>${dkMs(v.avg)}</b> · jitter <b>${v.jitter == null ? '--' : dkMs(v.jitter)}</b> · ` +
      `${v.pings} round trips, ${lost}${v.gw ? ` · gateway ${esc(v.gw)}` : ''}</div>${what}`;
  }
  const why = { 'not measured': (p.s.info.lat && p.s.info.lat.note) || 'Not measured',
    'no gateway': "It has no default gateway (IPv4): it isn't the way to the internet, so there's nothing to time from it.",
    'no replies': `No site has answered in the last ${p.secs} s.`,
    "can't measure": esc(pLat(p.s) ? pLat(p.s).e : ''), 'measuring…': 'Measuring: the first round trips are on their way.',
    'no link': 'It has no link.' }[v.why] || '';
  return `${head}<div class="faint">${why}</div>${what}`;
}

// ---------------------------------------------------------------------------
// Hover
// ---------------------------------------------------------------------------
function vHover() {
  const ev = vMouse;
  if (!ev) return;
  const r = vS.cv.getBoundingClientRect(), mx = ev.clientX - r.left, my = ev.clientY - r.top;
  vMemHover = vMem && activeTab === 'overview' ? memBarAt(vMem, mx, my) : null;
  const p = vMemHover ? null : plotAt(vS, mx, my);
  if (vMemHover) vS.hover = null;
  dkHot = p && p.kind === 'disklabel' ? { id: p.id, key: p.key } : null;   // its line stands out
  const label = p && ['disklabel', 'diskdot', 'diskback'].includes(p.kind);
  const html = vMemHover ? memBarTip(viewMachine(), vMemHover) : !p ? '' : label ? dkLabelTip(p)
    : p.kind === 'netbars' ? vBarsTip(p) : p.kind === 'ovport' ? voPortTip(p)
      : p.kind === 'ovtitle' ? `<div class="faint">Open the ${esc(p.title)} tab</div>` : plotTip(p, vS.hover.t);
  vS.cv.style.cursor = label || (p && p.kind === 'ovtitle') ? 'pointer' : '';
  vtip.hidden = !html;
  if (html) {
    vtip.innerHTML = html;
    placeTip(vtip, vstage, ev);
  }
  vInvalidate();
}
vS.cv.addEventListener('mousemove', ev => { vMouse = ev; vHover(); });
vS.cv.addEventListener('mouseleave', () => { vLeave(); vInvalidate(); });
// A disk's labels: the dot hides its line or shows it again, the name shows it by process (or all of
// them again), and so does the way back.
vS.cv.addEventListener('click', ev => {
  const r = vS.cv.getBoundingClientRect(), p = plotAt(vS, ev.clientX - r.left, ev.clientY - r.top);
  if (p && p.kind === 'ovtitle') { vLeave(); zoomGo({ ...nav, page: p.page }, zmPanelRect(p.panel)); return; }   // an Overview panel's title: into its page
  if (!p || !['disklabel', 'diskdot', 'diskback'].includes(p.kind)) return;
  if (p.kind === 'diskdot') dkToggle(p.id, p.key);
  else if (p.kind === 'diskback') { dkProc.delete(p.id); dkProcTell(); } else dkProcToggle(p.id, p.key);
  vMouse = ev;
  vDraw();      // now, so the label's new state is what the tip describes
  vHover();
});
function vLeave() {
  vMouse = vMemHover = vS.hover = dkHot = null;
  vtip.hidden = true;
  vS.cv.style.cursor = '';
}

// Which controls the page has
function vControls() {
  const local = viewMachine() === 'local', cpu = activeTab === 'cpu';
  $('pctl-source').hidden = !(local && cpu);
  $('pctl-threads').hidden = !cpu;
  $('pctl-avg-box').hidden = !(cpu || activeTab === 'overview');
}
tabListeners.push(name => {
  vLeave();
  if (!VPAGES.includes(name)) return;
  vControls();
  vstage.scrollTop = 0;
  vInvalidate();
});
new ResizeObserver(vInvalidate).observe(vstage);
