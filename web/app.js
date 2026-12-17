'use strict';

// ---------------------------------------------------------------------------
// Scene geometry. World units are pixels along the isometric axes, so a 5-unit
// bar footprint is 5 px wide on screen at 1:1 zoom.
// ---------------------------------------------------------------------------
const W = 960, H = 810;               // scene size in px at 1:1
const C = Math.cos(Math.PI / 6), S = 0.5;
const OX = 478, OY = 74;              // screen position of world origin
const MAXH = 150;                     // tallest bar, px
const BX = 540, BY = 536;             // world origin of the 1–1024 block
const HI_COLS = 256, HI_ROWS = 252;   // 1025–65535 field: 2 px cells
const MIN_RATE = 100;                 // bits/s at the floor of the log scale
const RATE_WINDOW = 0.5;              // seconds of samples averaged into each rate
const STATS_SECONDS = 0.25;           // the header numbers redraw 4 times a second
const LIST_SECONDS = [1, 2, 3, 4, 5];  // how often the busiest-ports list can redraw (its menu), seconds
// Pinned to start with, on every machine's Ports page: SSH and the web.
const DEFAULT_PINS = [22, 80, 443];
// What the traffic on some common ports usually is: [short name, what it's for].
const PORT_NOTES = {
  22: ['SSH', 'Secure remote shell, SFTP and SCP file copies'],
  23: ['Telnet', 'Remote shell with no encryption: passwords go as plain text'],
  80: ['HTTP', 'Web pages and downloads, unencrypted'],
  135: ['MS RPC', 'Windows RPC endpoint mapper: DCOM, WMI, remote management'],
  137: ['NetBIOS name', 'Windows computer names on the local network'],
  138: ['NetBIOS datagram', 'Network browsing and announcements'],
  139: ['NetBIOS session', 'Older Windows file and printer sharing (SMB over NetBIOS)'],
  443: ['HTTPS', 'Encrypted web, and QUIC over UDP'],
  445: ['SMB', 'Windows file and printer sharing'],
  3389: ['RDP', 'Remote Desktop'],
  5900: ['VNC', 'Remote desktop (VNC)'],
  5985: ['WinRM', 'PowerShell remoting and remote management over HTTP'],
  5986: ['WinRM HTTPS', 'PowerShell remoting and remote management over HTTPS'],
};
const TELNET = 23;
const RATES = [20, 10, 5, 2, 1];      // samples a second the server can be set to
const MAX_ZOOM = 16;
const LEGEND_MIN = 34;                // room left under the scene for a one-line legend
const OWN = [255, 255, 255];          // this app's own traffic is drawn white
const PROBE_LIGHT = 1;                // seconds a scanned port's square stays lit
// A port, or the ports of one process, whose traffic jumps well above its own
// usual level and stands out against everything else flashes until 3 s after
// it settles. Usual levels are averages over about 30 s; while a jump lasts
// they follow ten times slower, so a jump that keeps going becomes the new
// usual level after a minute or two.
const JUMP = { tau: 30, tauHot: 300, ratio: 4, clear: 2.5, floor: 2e6, share: 0.25, hold: 3, warm: 15 };

let tick = 0.05;                      // seconds between samples (the server says)
let windowTicks = 10, statsEvery = 5, listEvery = 20;
let listSeconds = 1;                  // how often the busiest-ports list redraws (its menu)
let statsIn = 0, listIn = 0;          // samples until the next redraw of each
let rateRestored = false;

const state = {
  side: 'both', proto: 'all', max: 1e9, paused: false, hideOwn: false,
  mode: null, connected: false, services: {}, hover: null, pins: [...DEFAULT_PINS], mouse: null,
  focus: null,                        // port whose details bubble the pointer is on
  dyn: { start: 49152, end: 65535 },  // the ephemeral port range of the machine shown
  os: 'windows',                      // and its system
};
const isDyn = p => p >= state.dyn.start && p <= state.dyn.end;
// port -> { c, hist, proc, rate, base, own, target, btarget, h, hb }
// base is traffic this app didn't cause, own is traffic it did, and rate is
// what's shown: base plus own, unless own traffic is hidden.
const ports = new Map();
const dts = [];                       // last windowTicks sample lengths
const dirHist = [];                   // last windowTicks [in, out, own in, own out]
let tickNo = 0;

const $ = id => document.getElementById(id);
// An element's size as laid out, not as shown: while a zoom (zoom.js) scales its page, the
// shown size is the scaled one, and a canvas sized to that would be drawn squashed.
function boxSize(el) {
  const r = el.getBoundingClientRect(), w = el.offsetWidth, h = el.offsetHeight;
  return Math.abs(r.width - w) < 1 && Math.abs(r.height - h) < 1 ? { width: r.width, height: r.height } : { width: w, height: h };
}
const stage = $('stage'), cv = $('cv'), ctx = cv.getContext('2d'), tip = $('tip');
const sysListeners = [];              // memory.js: called with each memory/GPU sample
const rmemListeners = [];             // memory.js: and with each remote machine's
const perfListeners = { perf: [], perfmeta: [], lat: [], found: [], procio: [], gpu: [] };   // perf.js; found: remote.js; procio: disk.js; gpu: gpu.js
const listListeners = [];             // watch.js: called after the busiest-ports list redraws
const scanListeners = [];             // watch.js: called with each port scan update
const telnetListeners = [];           // watch.js: called with each telnet update
const portTickListeners = [];         // views.js: called with each port sample and its machine, whatever the Ports page shows
const tabListeners = [];              // watch.js: called with the tab's name when one is opened
const probeLit = new Map();           // port -> when (s, page clock) its scan-probe light goes out
const procJump = new Map();           // process name -> { avg, hot, seen } for traffic jumps
let jumpClock = 0, jumpWarm = JUMP.warm, totalAvg = 0;
let activeTab = '';                   // the page showing (shell.js)

// Settings that survive a restart. Storage can be off; then they just don't.
const PREF = 'portTraffic.';
function loadPref(k) { try { return JSON.parse(localStorage.getItem(PREF + k)); } catch { return null; } }
function savePref(k, v) { try { localStorage.setItem(PREF + k, JSON.stringify(v)); } catch { /* not kept */ } }

// ---------------------------------------------------------------------------
// Theme (darkQuery: theme.js)
// ---------------------------------------------------------------------------
let T;
function readTheme() {
  const cs = getComputedStyle(document.documentElement);
  const v = n => cs.getPropertyValue(n).trim();
  const base = { bg: v('--bg'), ink: v('--text'), ink2: v('--text-2'), muted: v('--muted'), font: v('--font'), hl: v('--highlight') };
  T = Object.assign(base, darkQuery.matches ? {
    floor: '#2C2C2A', gap: '#1E1E1D', check: 'rgba(255,255,255,0.04)', dyn: '#383836',
    grid: 'rgba(255,255,255,0.08)', sideL: '#232321', sideR: '#151514',
    // Light traffic blue, heavy traffic red, through violet (OKLCH: lightness, chroma, hue)
    stops: [[0.58, 0.17, 258], [0.56, 0.19, 285], [0.58, 0.22, 332], [0.62, 0.23, 374], [0.64, 0.23, 388]],
    shadeL: 0.22, shadeR: 0.38, lead: 'rgba(255,255,255,0.35)',
    // Ports 1–1024: amber for light traffic, red for heavy
    stopsLow: [[0.74, 0.15, 78], [0.70, 0.17, 62], [0.66, 0.19, 46], [0.63, 0.22, 34], [0.64, 0.23, 28]],
    flash: [79, 216, 255], probe: [255, 92, 92],
  } : {
    floor: '#F1EFE8', gap: '#D9D7CE', check: 'rgba(0,0,0,0.035)', dyn: '#E3E1D8',
    grid: 'rgba(0,0,0,0.07)', sideL: '#D3D1C7', sideR: '#B4B2A9',
    stops: [[0.62, 0.17, 258], [0.56, 0.19, 285], [0.56, 0.22, 332], [0.57, 0.23, 374], [0.56, 0.23, 388]],
    shadeL: 0.16, shadeR: 0.3, lead: 'rgba(0,0,0,0.35)',
    stopsLow: [[0.70, 0.15, 75], [0.66, 0.17, 60], [0.62, 0.19, 45], [0.58, 0.22, 34], [0.56, 0.23, 28]],
    flash: [0, 132, 199], probe: [214, 40, 40],
  });
  T.lut = makeRamp(T.stops);
  T.lutLow = makeRamp(T.stopsLow);
  const sw = f => [0.1, 0.3, 0.5, 0.7, 0.9].map(t => `<span style="background:${rgb(f(t))}"></span>`).join('');
  $('swatches').innerHTML = sw(ramp);
  $('swatches-low').innerHTML = sw(rampLow);
}

// OKLCH -> sRGB 0-255, lowering chroma until the color fits in sRGB.
function oklch(L, C, h) {
  const hr = h * Math.PI / 180;
  for (; ; C = Math.max(0, C - 0.004)) {
    const a = C * Math.cos(hr), b = C * Math.sin(hr);
    const l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3;
    const m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3;
    const s = (L - 0.0894841775 * a - 1.2914855480 * b) ** 3;
    const lin = [4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
                 -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
                 -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s];
    if (C === 0 || lin.every(x => x >= -1e-4 && x <= 1.0001)) {
      return lin.map(x => {
        x = Math.min(1, Math.max(0, x));
        return 255 * (x <= 0.0031308 ? 12.92 * x : 1.055 * x ** (1 / 2.4) - 0.055);
      });
    }
  }
}
// 256-step lookup table interpolated through evenly spaced OKLCH stops.
function makeRamp(stops) {
  const lut = [], n = stops.length - 1;
  for (let i = 0; i < 256; i++) {
    const t = i / 255 * n, k = Math.min(n - 1, Math.floor(t)), f = t - k;
    const [a, b] = [stops[k], stops[k + 1]];
    lut.push(oklch(a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f));
  }
  return lut;
}
const ramp = t => T.lut[Math.max(0, Math.min(255, Math.round(t * 255)))];
const rampLow = t => T.lutLow[Math.max(0, Math.min(255, Math.round(t * 255)))];
const rampFor = p => p <= 1024 ? rampLow : ramp;
const rgba = (c, a) => `rgba(${c[0]},${c[1]},${c[2]},${Math.max(0, Math.min(1, a)).toFixed(3)})`;
const rgb = (c, k = 0) => `rgb(${Math.round(c[0] * (1 - k))},${Math.round(c[1] * (1 - k))},${Math.round(c[2] * (1 - k))})`;

// ---------------------------------------------------------------------------
// Ports, rates, formatting
// ---------------------------------------------------------------------------
function cellOf(p) {
  if (p <= 1024) {
    const i = p - 1;
    return { x: BX + (i % 32) * 5, y: BY + Math.floor(i / 32) * 5, s: 5, low: true };
  }
  const i = p - 1025;
  return { x: (i % HI_COLS) * 2, y: Math.floor(i / HI_COLS) * 2, s: 2, low: false };
}

function svcName(p) {
  return state.services[p] || (isDyn(p) ? 'ephemeral' : '');
}

function zoneName(p) {
  if (isDyn(p)) return 'Ephemeral port';
  return p <= 1023 ? 'Well-known port' : 'Registered port';
}

// Pick the bytes that match the current filters out of [tcpL, tcpR, udpL, udpR].
function pick(v) {
  const tcp = state.proto !== 'udp', udp = state.proto !== 'tcp';
  const local = state.side !== 'remote', remote = state.side !== 'local';
  return (tcp && local ? v[0] : 0) + (tcp && remote ? v[1] : 0) + (udp && local ? v[2] : 0) + (udp && remote ? v[3] : 0);
}

// Bytes where the port was this machine's end: what the process using it moved.
function pickLocal(v) {
  return (state.proto !== 'udp' ? v[0] : 0) + (state.proto !== 'tcp' ? v[2] : 0);
}

function norm(rate) {
  if (rate <= 0) return 0;
  const t = Math.log10(rate / MIN_RATE) / Math.log10(state.max / MIN_RATE);
  return Math.min(1, Math.max(0.03, t));   // any traffic gets at least a stub
}

function fmtRate(bps) {
  for (const [unit, div] of [['Gb/s', 1e9], ['Mb/s', 1e6], ['kb/s', 1e3]]) {
    if (bps >= div) {
      const v = bps / div;
      return `${v >= 100 ? v.toFixed(0) : v >= 10 ? v.toFixed(1) : v.toFixed(2)} ${unit}`;
    }
  }
  return `${Math.round(bps)} b/s`;
}

const esc = s => String(s).replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
const pinned = p => state.pins.includes(p);

function windowSpan() {
  return dts.reduce((a, b) => a + b, 0) || 1;
}

function recompute() {
  const span = windowSpan();
  for (const [p, e] of ports) {
    while (e.hist.length && e.hist[0].n <= tickNo - windowTicks) e.hist.shift();
    let base = 0, own = 0, loc = 0;
    for (const s of e.hist) {
      base += pick(s.v);
      loc += pickLocal(s.v);
      if (s.o) own += pick(s.o);
    }
    e.base = base * 8 / span;
    e.loc = loc * 8 / span;
    e.own = own * 8 / span;
    e.rate = e.base + (state.hideOwn ? 0 : e.own);
    e.target = norm(e.rate) * MAXH;
    e.btarget = norm(e.base) * MAXH;
    if (!e.hist.length && e.h < 0.3 && !pinned(p) && !flashing(e)) ports.delete(p);
  }
}

function entry(p) {
  if (p < 1 || p > 65535) return null;
  let e = ports.get(p);
  if (!e) {
    e = { c: cellOf(p), hist: [], proc: '', rate: 0, base: 0, own: 0, loc: 0, target: 0, btarget: 0, h: 0, hb: 0,
          avg: 0, hot: false, flashUntil: 0 };
    ports.set(p, e);
  }
  return e;
}

// The server's sample length sets how many samples make up each average and
// how often the text redraws.
function setTick(t) {
  tick = t;
  windowTicks = Math.max(1, Math.round(RATE_WINDOW / t));
  statsEvery = Math.max(1, Math.round(STATS_SECONDS / t));
  listEvery = Math.max(1, Math.round(listSeconds / t));
  statsIn = Math.min(statsIn, statsEvery);
  listIn = Math.min(listIn, listEvery);
  $('ctl-rate').value = String(Math.round(1 / t));
}

function onTick(m) {
  if (m.t && m.t !== tick) setTick(m.t);
  if (state.paused) return;
  tickNo++;
  dts.push(m.dt);
  dirHist.push([m.in, m.out, m.si || 0, m.so || 0]);
  while (dts.length > windowTicks) { dts.shift(); dirHist.shift(); }
  for (const [p, tl, tr, ul, ur, proc] of m.p) {
    const e = entry(p);
    if (!e) continue;
    e.hist.push({ n: tickNo, v: [tl, tr, ul, ur], o: null });
    if (proc) e.proc = proc;
  }
  for (const [p, tl, tr, ul, ur] of m.s || []) {   // this app's own traffic
    const e = entry(p);
    if (!e) continue;
    const last = e.hist[e.hist.length - 1];
    if (last && last.n === tickNo) last.o = [tl, tr, ul, ur];
    else e.hist.push({ n: tickNo, v: [0, 0, 0, 0], o: [tl, tr, ul, ur] });
  }
  recompute();
  detectJumps(m.dt);
  // Bars follow every sample; text redraws less often so it stays readable.
  if (--statsIn <= 0) {
    statsIn = statsEvery;
    renderStats();
    if (state.hover != null && state.mouse) showTip();
  }
  if (--listIn <= 0) {
    listIn = listEvery;
    renderTop();
  }
}

// ---------------------------------------------------------------------------
// Traffic jumps and scan probes
// ---------------------------------------------------------------------------
const flashing = e => e.flashUntil > jumpClock;

// Each sample: compare every port, and every process's ports together, with
// their usual level. Ports and processes seen for the first time have no
// usual level yet, so a big new flow counts as a jump. This app's own traffic
// never does. The first seconds after starting, or after a filter changes,
// only learn the levels.
function detectJumps(dt) {
  if (!(dt > 0)) return;
  jumpClock += dt;
  const warm = jumpWarm > 0;
  if (warm) jumpWarm -= dt;
  const fast = 1 - Math.exp(-dt / (warm ? 1 : JUMP.tau));
  const slow = 1 - Math.exp(-dt / JUMP.tauHot);
  let total = 0;
  const groups = new Map();
  for (const e of ports.values()) {
    total += e.base;
    if (e.proc && e.loc > 0) {
      let g = groups.get(e.proc);
      if (!g) groups.set(e.proc, g = { sum: 0, members: [] });
      g.sum += e.loc;
      g.members.push(e);
    }
  }
  // While something is jumping, the level of everything else follows slowly too,
  // so the jump itself doesn't raise the bar for others straight away.
  let anyHot = false;
  for (const e of ports.values()) if (e.hot) { anyHot = true; break; }
  for (const o of procJump.values()) if (o.hot) { anyHot = true; break; }
  totalAvg += (total - totalAvg) * (anyHot ? slow : fast);
  const thr = Math.max(JUMP.floor, JUMP.share * totalAvg);   // big next to everything else
  const judge = (o, r) => {
    if (!warm) {
      const d = r - o.avg;
      o.hot = o.hot ? !(r < JUMP.clear * o.avg || d < 0.6 * thr) : r >= JUMP.ratio * o.avg && d >= thr;
    }
    o.avg += (r - o.avg) * (o.hot ? slow : fast);
    return o.hot;
  };
  for (const e of ports.values()) {
    if (judge(e, e.base)) e.flashUntil = jumpClock + JUMP.hold;
  }
  for (const [name, g] of groups) {
    let o = procJump.get(name);
    if (!o) procJump.set(name, o = { avg: 0, hot: false, seen: 0 });
    o.seen = jumpClock;
    if (judge(o, g.sum)) {
      // Of the process's ports, the ones that rose too (at least double their
      // usual level): its steady connections aren't part of the jump.
      for (const e of g.members) if (e.loc >= 0.05 * g.sum && e.base >= 2 * e.avg) e.flashUntil = jumpClock + JUMP.hold;
    }
  }
  for (const [name, o] of procJump) if (jumpClock - o.seen > 120) procJump.delete(name);
}

// Filters change every rate at once, which isn't a jump: learn the new levels.
function resetJumps() {
  jumpWarm = 5;
  for (const e of ports.values()) { e.hot = false; e.flashUntil = 0; }
  procJump.clear();
}

// A scanning address probed these ports: light their squares for a second.
function onProbe(m) {
  if ((m.m || 'local') !== portsOf) return;
  const until = performance.now() / 1000 + PROBE_LIGHT;
  for (const p of m.h || []) if (p >= 1 && p <= 65535) probeLit.set(p, until);
}

// ---------------------------------------------------------------------------
// Drawing primitives
// ---------------------------------------------------------------------------
// K is the zoom; offX/offY place the scene's top-left corner in the canvas.
let K = 1, dpr = 1, offX = 0, offY = 0, viewW = 0, viewH = 0, userView = false;
let layerBig = null, layerSmall = null, layersDirty = true, checkTile = null;

const proj = (x, y, z = 0) => [OX + (x - y) * C, OY + (x + y) * S - z];
const quad = (x, y, w, d, z = 0) => [[x, y, z], [x + w, y, z], [x + w, y + d, z], [x, y + d, z]];

function path(g, pts) {
  for (let i = 0; i < pts.length; i++) {
    const [a, b] = proj(pts[i][0], pts[i][1], pts[i][2] || 0);
    if (i) g.lineTo(a, b); else g.moveTo(a, b);
  }
  g.closePath();
}
function poly(g, pts, fill) { g.beginPath(); path(g, pts); g.fillStyle = fill; g.fill(); }
function outline(g, pts, stroke, width) { g.beginPath(); path(g, pts); g.strokeStyle = stroke; g.lineWidth = width / K; g.stroke(); }

function slab(g, x, y, w, d, t, top) {
  poly(g, [[x, y + d, 0], [x + w, y + d, 0], [x + w, y + d, -t], [x, y + d, -t]], T.sideL);
  poly(g, [[x + w, y, 0], [x + w, y + d, 0], [x + w, y + d, -t], [x + w, y, -t]], T.sideR);
  poly(g, quad(x, y, w, d), top);
}

// A bar from height z0 up to h.
function box(g, x, y, s, h, col, z0 = 0) {
  poly(g, [[x, y + s, z0], [x + s, y + s, z0], [x + s, y + s, h], [x, y + s, h]], rgb(col, T.shadeL));
  poly(g, [[x + s, y, z0], [x + s, y + s, z0], [x + s, y + s, h], [x + s, y, h]], rgb(col, T.shadeR));
  poly(g, quad(x, y, s, s, h), rgb(col));
}

// Other traffic in color at the bottom, this app's own stacked on top in white.
function drawBar(g, e) {
  const c = e.c, hb = Math.min(e.hb, e.h);
  if (hb > 0.3) box(g, c.x, c.y, c.s, hb, (c.low ? rampLow : ramp)(hb / MAXH));
  if (e.h - hb > 0.3) box(g, c.x, c.y, c.s, e.h, OWN, hb > 0.3 ? hb : 0);
}

// Text sizes are in screen px, so labels stay readable at any zoom.
function font(g, size, weight = 400) { g.font = `${weight} ${size / K}px ${T.font}`; }
function text(g, str, x, y, size, color, align = 'left', weight = 400, halo = false) {
  font(g, size, weight);
  g.textAlign = align;
  g.textBaseline = 'middle';
  if (halo) {   // background-colored outline keeps labels readable over bars and grid text
    g.lineJoin = 'round';
    g.lineWidth = 4 / K;
    g.strokeStyle = T.bg;
    g.strokeText(str, x, y);
  }
  g.fillStyle = color;
  g.fillText(str, x, y);
}

function setScene(g) { g.setTransform(K * dpr, 0, 0, K * dpr, offX * dpr, offY * dpr); }

function makeLayer() {
  const c = document.createElement('canvas');
  c.width = cv.width;
  c.height = cv.height;
  const g = c.getContext('2d');
  setScene(g);
  return [c, g];
}

// The faint checkerboard on the big field, filled as a pattern laid onto the
// floor plane so it costs the same at any zoom. The tile is drawn 8x larger
// than one 2 px cell so it stays sharp when zoomed in.
function checker(g, x, y, w, d) {
  if (!checkTile) {
    checkTile = document.createElement('canvas');
    checkTile.width = checkTile.height = 32;
  }
  const t = checkTile.getContext('2d');
  t.clearRect(0, 0, 32, 32);
  t.fillStyle = T.check;
  t.fillRect(0, 0, 16, 16);
  t.fillRect(16, 16, 16, 16);
  const pat = g.createPattern(checkTile, 'repeat');
  pat.setTransform(new DOMMatrix().scale(1 / 8));
  g.save();
  g.transform(C, S, -C, S, OX, OY);   // world floor (x, y) -> scene
  g.fillStyle = pat;
  g.fillRect(x, y, w, d);
  g.restore();
}

// Printed along the front edge of the ephemeral band, like a label on the floor.
// Zoomed out it shrinks with the floor, so it never runs past the edge.
function ephemeralNote(g) {
  const [x, y] = proj(4, HI_ROWS * 2);
  const size = 12 * Math.min(1, K);
  g.save();
  g.translate(x, y);
  g.rotate(Math.atan2(S, C));   // the world x axis runs 30° below horizontal
  const dy = 5 / C + size * 0.85 / K;   // clear of the floor's 5 px edge
  const head = `Ephemeral ports ${state.dyn.start}–${state.dyn.end}`;
  font(g, size, 600);
  const w = g.measureText(head).width;
  text(g, head, 0, dy, size, T.ink2, 'left', 600);
  text(g, `  ·  ${{ linux: 'Linux', macos: 'macOS' }[state.os] || 'Windows'} assigns them to outgoing connections`, w, dy, size, T.muted);
  g.restore();
}

// Grid titles run along an edge of each floor, like the ephemeral note: the
// big field's along its back-left edge (outside the row numbers), reading up
// toward port 1025, and the small block's along its front-right edge.
function edgeTitle(g, x, y, str, dy) {
  const size = 13 * Math.min(1, K);
  const [sx, sy] = proj(x, y);
  g.save();
  g.translate(sx, sy);
  g.rotate(-Math.atan2(S, C));   // the world y axis, going toward smaller y, runs 30° above horizontal
  text(g, str, 0, dy(size), size, T.ink, 'left', 600);
  g.restore();
}

// Floors are static, so they're drawn into two layers whenever the view
// changes: the big field (behind everything) and the small block (in front of
// the big field's bars).
function buildLayers() {
  let g;
  [layerBig, g] = makeLayer();
  slab(g, 0, 0, HI_COLS * 2, HI_ROWS * 2, 5, T.floor);
  // This PC's ephemeral range, shaded cell by cell: a part row, whole rows, a part row
  const i0 = Math.max(1025, state.dyn.start) - 1025, i1 = Math.min(1025 + HI_ROWS * HI_COLS - 1, state.dyn.end) - 1025;
  const r0 = Math.floor(i0 / HI_COLS), c0 = i0 % HI_COLS, r1 = Math.floor(i1 / HI_COLS), c1 = i1 % HI_COLS;
  if (i1 >= i0) {
    if (r0 === r1) poly(g, quad(c0 * 2, r0 * 2, (c1 - c0 + 1) * 2, 2), T.dyn);
    else {
      poly(g, quad(c0 * 2, r0 * 2, (HI_COLS - c0) * 2, 2), T.dyn);
      if (r1 > r0 + 1) poly(g, quad(0, (r0 + 1) * 2, HI_COLS * 2, (r1 - r0 - 1) * 2), T.dyn);
      poly(g, quad(0, r1 * 2, (c1 + 1) * 2, 2), T.dyn);
    }
  }
  checker(g, 0, 0, HI_COLS * 2, HI_ROWS * 2);
  g.beginPath();
  for (let k = 32; k < 512; k += 32) { const a = proj(k, 0), b = proj(k, 504); g.moveTo(a[0], a[1]); g.lineTo(b[0], b[1]); }
  for (let k = 32; k < 504; k += 32) { const a = proj(0, k), b = proj(512, k); g.moveTo(a[0], a[1]); g.lineTo(b[0], b[1]); }
  g.strokeStyle = T.grid;
  g.lineWidth = 1 / K;
  g.stroke();
  // Row numbers every 32 rows, and the first ephemeral port where its row starts
  const dynRow = c0 ? r0 + 1 : r0;
  for (let r = 0; r < HI_ROWS; r += 32) {
    if (Math.abs(r - dynRow) < 14) continue;
    const [a, b] = proj(0, r * 2 + 1);
    text(g, String(1025 + 256 * r), a - 8 / K, b, 11, T.muted, 'right');
  }
  if (i1 >= i0) {
    const [a, b] = proj(0, dynRow * 2);
    text(g, String(1025 + i0), a - 8 / K, b, 11, T.ink2, 'right', 600);
  }
  edgeTitle(g, 0, HI_ROWS * 2 - 40, 'Ports 1025–65535', size => -(38 / K + size * 0.6 / K));
  ephemeralNote(g);

  [layerSmall, g] = makeLayer();
  slab(g, BX, BY, 160, 160, 5, T.gap);
  g.beginPath();
  for (let r = 0; r < 32; r++) for (let c = 0; c < 32; c++) path(g, quad(BX + c * 5 + 0.5, BY + r * 5 + 0.5, 4, 4));
  g.fillStyle = T.floor;
  g.fill();
  let [a, b] = proj(BX, BY + 2.5);
  text(g, '1', a - 8 / K, b, 11, T.muted, 'right');
  [a, b] = proj(BX + 160, BY + 160);
  text(g, '1024', a, b + 5 + 12 / K, 11, T.muted, 'center');
  edgeTitle(g, BX + 160, BY + 160 - 24, 'Ports 1–1024', size => 5 / C + size * 0.85 / K);
}

// ---------------------------------------------------------------------------
// View: zoom with the mouse wheel, move by dragging
// ---------------------------------------------------------------------------
// Room under the scene for the legend, which wraps onto more lines in a narrow window.
const legendRoom = () => Math.max(LEGEND_MIN, (stage.querySelector('.legend')?.offsetHeight || 0) + 16);
const startScale = () => Math.min(1, viewW / W, (viewH - legendRoom()) / H);

function resetView() {
  K = startScale();
  offX = Math.round((viewW - W * K) / 2);
  offY = Math.max(0, Math.round((viewH - legendRoom() - H * K) / 2));
  userView = false;
  layersDirty = true;
}

// Keep at least a corner of the scene on screen.
function clampView() {
  const m = 60;
  offX = Math.min(viewW - m, Math.max(m - W * K, offX));
  offY = Math.min(viewH - m, Math.max(m - H * K, offY));
}

function zoomAt(mx, my, f) {
  const k = Math.min(MAX_ZOOM, Math.max(startScale() / 2, K * f));
  if (k === K) return;
  offX = mx - (mx - offX) * k / K;   // keep the point under the mouse where it is
  offY = my - (my - offY) * k / K;
  K = k;
  clampView();
  userView = true;
  layersDirty = true;
}

// Fit both grids into the view with boxes (in stage px, such as the scan
// alert and the legend) kept clear: as large as the starting view allows,
// centered if that works, else nudged up and left, else a little smaller,
// until nothing of either grid is under a box.
function fitAround(boxes) {
  if (!viewW || !viewH) return false;
  const m = 12, k0 = startScale();
  for (let k = k0; k >= k0 * 0.3; k *= 0.95) {
    const cx = (viewW - W * k) / 2, cy = Math.max(m, (viewH - legendRoom() - H * k) / 2);
    for (const [ox, oy] of [[cx, cy], [cx, m], [m, cy], [m, m]]) {
      if (!boxes.some(box => sceneUnder(box, k, ox, oy))) {
        K = k; offX = Math.round(ox); offY = Math.round(oy);
        userView = true;
        layersDirty = true;
        return true;
      }
    }
  }
  resetView();
  return false;
}

// Would either grid (with room for its labels) be under the box at zoom k, offset (ox, oy)?
function sceneUnder(box, k, ox, oy) {
  const rect = [[box.x, box.y], [box.x + box.w, box.y], [box.x + box.w, box.y + box.h], [box.x, box.y + box.h]];
  const floors = [quad(-16, -16, HI_COLS * 2 + 32, HI_ROWS * 2 + 40), quad(BX - 12, BY - 12, 160 + 44, 160 + 44)];
  return floors.some(q => convexOverlap(q.map(([x, y]) => { const [sx, sy] = proj(x, y); return [ox + sx * k, oy + sy * k]; }), rect));
}

// Separating-axis test for two convex polygons.
function convexOverlap(a, b) {
  for (const poly of [a, b]) {
    for (let i = 0; i < poly.length; i++) {
      const [x1, y1] = poly[i], [x2, y2] = poly[(i + 1) % poly.length];
      const nx = y2 - y1, ny = x1 - x2;
      let amin = Infinity, amax = -Infinity, bmin = Infinity, bmax = -Infinity;
      for (const [x, y] of a) { const d = x * nx + y * ny; amin = Math.min(amin, d); amax = Math.max(amax, d); }
      for (const [x, y] of b) { const d = x * nx + y * ny; bmin = Math.min(bmin, d); bmax = Math.max(bmax, d); }
      if (amax < bmin || bmax < amin) return false;
    }
  }
  return true;
}

function layout() {
  const r = boxSize(stage);
  if (!r.width || !r.height) return;
  const oldW = viewW, oldH = viewH;
  viewW = r.width;
  viewH = r.height;
  dpr = window.devicePixelRatio || 1;
  cv.width = Math.round(r.width * dpr);
  cv.height = Math.round(r.height * dpr);
  cv.style.width = r.width + 'px';
  cv.style.height = r.height + 'px';
  if (!userView || !oldW) {
    resetView();
  } else {   // keep what was in the middle in the middle
    offX += (viewW - oldW) / 2;
    offY += (viewH - oldH) / 2;
    clampView();
  }
  layersDirty = true;
}

let drag = null;
cv.addEventListener('mousedown', ev => {
  if (ev.button !== 0 && ev.button !== 1) return;   // left or middle (the wheel)
  ev.preventDefault();                               // the middle one's autoscroll too
  drag = { x: ev.clientX, y: ev.clientY, ox: offX, oy: offY };
  cv.classList.add('dragging');
  state.hover = null;
  tip.hidden = true;
});
window.addEventListener('mousemove', ev => {
  if (!drag) return;
  offX = drag.ox + ev.clientX - drag.x;
  offY = drag.oy + ev.clientY - drag.y;
  clampView();
  userView = true;
  layersDirty = true;
});
window.addEventListener('mouseup', () => {
  if (!drag) return;
  drag = null;
  cv.classList.remove('dragging');
});
cv.addEventListener('auxclick', ev => { if (ev.button === 1) ev.preventDefault(); });   // no paste or new tab
cv.addEventListener('wheel', ev => {
  ev.preventDefault();
  const r = cv.getBoundingClientRect();
  const dy = ev.deltaMode === 1 ? ev.deltaY * 33 : ev.deltaMode === 2 ? ev.deltaY * viewH : ev.deltaY;
  zoomAt(ev.clientX - r.left, ev.clientY - r.top, Math.pow(1.2, -dy / 100));   // 1.2x per notch
}, { passive: false });

// ---------------------------------------------------------------------------
// Frame
// ---------------------------------------------------------------------------
function label(g, p, e, x, y, align) {
  const head = `${p} ${svcName(p)}`.trim(), tail = `  ${flashing(e) ? '↑ ' : ''}${fmtRate(e.rate)}`;
  font(g, 12, 600);
  const w1 = g.measureText(head).width;
  font(g, 12);
  const w2 = g.measureText(tail).width;
  const x0 = align === 'center' ? x - (w1 + w2) / 2 : x;
  text(g, head, x0, y, 12, T.ink, 'left', 600, true);
  text(g, tail, x0 + w1, y, 12, T.muted, 'left', 400, true);
  return [x0, w1 + w2];
}

function drawLabels(g, bars) {
  const chosen = bars.filter(b => b.e.h > 6).sort((a, b) => b.e.rate - a.e.rate).slice(0, 3);
  for (const b of bars.filter(b => flashing(b.e)).sort((a, b) => b.e.rate - a.e.rate).slice(0, 3)) {
    if (!chosen.some(c => c.p === b.p)) chosen.push(b);
  }
  for (const p of state.pins) {
    const e = ports.get(p);
    if (e && (e.rate > 0 || !DEFAULT_PINS.includes(p)) && !chosen.some(b => b.p === p)) chosen.push({ p, e });
  }
  const placed = [], hh = 18 / K;
  for (const b of chosen) {
    const c = b.e.c;
    const [tx, ty] = proj(c.x + c.s / 2, c.y + c.s / 2, b.e.h);
    font(g, 12, 600);
    const w = g.measureText(`${b.p} ${svcName(b.p)}  ${flashing(b.e) ? '↑ ' : ''}${fmtRate(b.e.rate)}`).width + 8 / K;
    const x0 = tx - w / 2;
    let y = ty - 12 / K;
    while (placed.some(r => x0 < r[0] + r[2] && x0 + w > r[0] && y - hh / 2 < r[1] + r[3] && y + hh / 2 > r[1])) y -= hh;
    placed.push([x0, y - hh / 2, w, hh]);
    if (ty - y > 14 / K) {
      g.beginPath(); g.moveTo(tx, ty); g.lineTo(tx, y + 7 / K);
      g.strokeStyle = T.lead; g.lineWidth = 1 / K; g.stroke();
    }
    label(g, b.p, b.e, tx, y, 'center');
  }
}

function drawHighlight(g, p, strong) {
  const e = ports.get(p), c = e ? e.c : cellOf(p);
  const w = strong ? 2 : 1.5;
  outline(g, quad(c.x, c.y, c.s, c.s), T.hl, w);
  if (e && e.h > 0.5) outline(g, quad(c.x, c.y, c.s, c.s, e.h), T.hl, w);
}

// Ports in a traffic jump: a pulsing patch of floor around each group of
// nearby ones, under their bars.
function drawFlashes(g, low, pulse) {
  const near = low ? 15 : 14, clusters = [];
  for (const e of ports.values()) {
    if (e.c.low !== low || !flashing(e)) continue;
    const c = e.c;
    let k = clusters.find(k => c.x < k.x1 + near && c.x + c.s > k.x0 - near && c.y < k.y1 + near && c.y + c.s > k.y0 - near);
    if (!k) clusters.push(k = { x0: c.x, y0: c.y, x1: c.x + c.s, y1: c.y + c.s });
    k.x0 = Math.min(k.x0, c.x); k.y0 = Math.min(k.y0, c.y);
    k.x1 = Math.max(k.x1, c.x + c.s); k.y1 = Math.max(k.y1, c.y + c.s);
  }
  if (!clusters.length) return;
  const pad = Math.max(low ? 4 : 5, 7 / K);
  const [gx0, gy0, gx1, gy1] = low ? [BX, BY, BX + 160, BY + 160] : [0, 0, HI_COLS * 2, HI_ROWS * 2];
  for (const k of clusters) {
    const x0 = Math.max(gx0, k.x0 - pad), y0 = Math.max(gy0, k.y0 - pad);
    const x1 = Math.min(gx1, k.x1 + pad), y1 = Math.min(gy1, k.y1 + pad);
    const q = quad(x0, y0, x1 - x0, y1 - y0);
    poly(g, q, rgba(T.flash, 0.10 + 0.28 * pulse));
    outline(g, q, rgba(T.flash, 0.45 + 0.55 * pulse), 2);
  }
}

// Ports a scanning address just probed: their squares lit for a second,
// fading at the end. A 2 px square is tiny, so the big field's get a ring too.
function drawProbes(g, low, now) {
  for (const [p, until] of probeLit) {
    if (until <= now) { probeLit.delete(p); continue; }
    const c = cellOf(p);
    if (c.low !== low) continue;
    const a = Math.min(1, (until - now) / 0.35);
    poly(g, quad(c.x, c.y, c.s, c.s), rgba(T.probe, 0.95 * a));
    if (!low) {
      const r = Math.max(1.5, 3 / K);
      outline(g, quad(c.x - r, c.y - r, c.s + 2 * r, c.s + 2 * r), rgba(T.probe, 0.75 * a), 1.5);
    }
  }
}

function draw() {
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.clearRect(0, 0, cv.width, cv.height);
  if (!layerBig) return;
  const bars = [];
  for (const [p, e] of ports) if (e.h > 0.3) bars.push({ p, e, d: e.c.x + e.c.y });
  bars.sort((a, b) => a.d - b.d);   // back to front
  const now = performance.now() / 1000;
  const pulse = 0.5 + 0.5 * Math.sin(now * Math.PI * 3);   // 1.5 flashes a second

  ctx.drawImage(layerBig, 0, 0);
  setScene(ctx);
  drawFlashes(ctx, false, pulse);
  drawProbes(ctx, false, now);
  for (const b of bars) if (!b.e.c.low) drawBar(ctx, b.e);
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.drawImage(layerSmall, 0, 0);
  setScene(ctx);
  drawFlashes(ctx, true, pulse);
  drawProbes(ctx, true, now);
  for (const b of bars) if (b.e.c.low) drawBar(ctx, b.e);

  for (const b of bars) {   // the tops of bars in a jump pulse too, for tall bars hiding the floor
    if (flashing(b.e)) { const c = b.e.c; outline(ctx, quad(c.x, c.y, c.s, c.s, b.e.h), rgba(T.flash, 0.4 + 0.6 * pulse), 2); }
  }
  for (const p of state.pins) drawHighlight(ctx, p, true);
  if (state.focus != null && !pinned(state.focus)) drawHighlight(ctx, state.focus, true);
  if (state.hover != null && !pinned(state.hover)) drawHighlight(ctx, state.hover, false);
  drawLabels(ctx, bars);
}

function ease(h, target, dt) {
  const tau = target > h ? 0.12 : 0.45;   // rise fast, fall slower
  h += (target - h) * (1 - Math.exp(-dt / tau));
  return Math.abs(target - h) < 0.05 ? target : h;
}

let lastFrame = performance.now();
function frame(t) {
  const dt = Math.min(0.1, (t - lastFrame) / 1000);
  lastFrame = t;
  requestAnimationFrame(frame);
  if (activeTab !== 'net') return;   // nothing to draw while another tab is showing
  if ((window.devicePixelRatio || 1) !== dpr) layout();
  if (layersDirty) {
    layersDirty = false;
    buildLayers();
  }
  for (const e of ports.values()) {
    e.h = ease(e.h, e.target, dt);
    e.hb = ease(e.hb, e.btarget, dt);
  }
  draw();
}

// ---------------------------------------------------------------------------
// Hover and tooltip
// ---------------------------------------------------------------------------
function floorPort(mx, my) {
  const a = (mx - OX) / C, b = (my - OY) / S;   // a = x − y, b = x + y
  const x = (a + b) / 2, y = (b - a) / 2;
  if (x >= BX && x < BX + 160 && y >= BY && y < BY + 160) {
    return 1 + Math.floor((y - BY) / 5) * 32 + Math.floor((x - BX) / 5);
  }
  if (x >= 0 && x < HI_COLS * 2 && y >= 0 && y < HI_ROWS * 2) {
    const p = 1025 + Math.floor(y / 2) * HI_COLS + Math.floor(x / 2);
    return p <= 65535 ? p : null;
  }
  return null;
}

function hitTest(mx, my) {
  const pad = 3 / K;
  let best = null;
  for (const [p, e] of ports) {
    if (e.h < 0.5) continue;
    const c = e.c;
    const x0 = proj(c.x, c.y + c.s)[0], x1 = proj(c.x + c.s, c.y)[0];
    const y0 = proj(c.x, c.y, e.h)[1], y1 = proj(c.x + c.s, c.y + c.s)[1];
    if (mx >= x0 - pad && mx <= x1 + pad && my >= y0 - pad && my <= y1 + pad) {
      const d = c.x + c.y;
      if (!best || d > best.d) best = { p, d };
    }
  }
  return best ? best.p : floorPort(mx, my);
}

function showTip() {
  const p = state.hover;
  if (p == null || drag) { tip.hidden = true; return; }
  const e = ports.get(p);
  const name = svcName(p);
  const span = windowSpan(), r = b => fmtRate(b * 8 / span);
  const note = PORT_NOTES[p];
  let html = `<div class="head"><span class="port">${p}</span>${note ? ' · ' + esc(note[0]) : name ? ' · ' + esc(name) : ''}</div>`;
  if (note) html += `<div class="desc">${esc(note[1])}</div>`;
  if (e && e.rate > 0) {
    let tcp = 0, udp = 0, loc = 0, rem = 0;
    for (const s of e.hist) {
      for (const v of s.o && !state.hideOwn ? [s.v, s.o] : [s.v]) {
        tcp += v[0] + v[1]; udp += v[2] + v[3];
        loc += v[0] + v[2]; rem += v[1] + v[3];
      }
    }
    html += `<div>${fmtRate(e.rate)}</div>`;
    if (e.proc) html += `<div class="sub">${esc(e.proc)}</div>`;
    html += `<div class="faint">TCP ${r(tcp)} · UDP ${r(udp)}</div>`;
    html += `<div class="faint">As local port ${r(loc)} · as remote ${r(rem)}</div>`;
  }
  if (e && e.own > 0) {
    html += `<div class="faint"><span class="sw own"></span>${portsOwnName()} ${fmtRate(e.own)}${state.hideOwn ? ' (hidden)' : ''}</div>`;
  }
  if (!e || (e.rate <= 0 && e.own <= 0)) {
    html += `<div class="faint">No traffic in the last ${+windowSpan().toFixed(1)} s</div>`;
  }
  html += `<div class="faint">${zoneName(p)}</div>`;
  tip.innerHTML = html;
  tip.hidden = false;
  const sr = stage.getBoundingClientRect();
  let x = state.mouse[0] - sr.left + 14, y = state.mouse[1] - sr.top + 14;
  if (x + tip.offsetWidth > sr.width - 8) x -= tip.offsetWidth + 28;
  if (y + tip.offsetHeight > sr.height - 8) y -= tip.offsetHeight + 28;
  tip.style.left = Math.max(4, x) + 'px';
  tip.style.top = Math.max(4, y) + 'px';
}

function portAt(ev) {
  const r = cv.getBoundingClientRect();
  return hitTest((ev.clientX - r.left - offX) / K, (ev.clientY - r.top - offY) / K);
}
cv.addEventListener('mousemove', ev => {
  state.mouse = [ev.clientX, ev.clientY];
  state.hover = drag ? null : portAt(ev);
  showTip();
});
cv.addEventListener('mouseleave', () => { state.hover = null; state.mouse = null; tip.hidden = true; });

// ---------------------------------------------------------------------------
// Header stats and the busiest-ports list
// ---------------------------------------------------------------------------
function renderStats() {
  const span = windowSpan();
  let bin = 0, bout = 0;
  for (const [i, o, oi, oo] of dirHist) {
    bin += state.hideOwn ? i - oi : i;
    bout += state.hideOwn ? o - oo : o;
  }
  $('st-in').textContent = fmtRate(bin * 8 / span);
  $('st-out').textContent = fmtRate(bout * 8 / span);
  tputBar('bar-in', bin * 8 / span);
  tputBar('bar-out', bout * 8 / span);
  let n = 0;
  for (const e of ports.values()) if (e.rate > 0) n++;
  $('st-act').textContent = n.toLocaleString();
}

// The In and Out bars: the grid's log scale, fixed at 1 Gb/s, in the big field's colors.
const TPUT_MAX = 1e9;
function tputBar(id, bps) {
  const t = bps > 0 ? Math.min(1, Math.max(0.02, Math.log10(bps / MIN_RATE) / Math.log10(TPUT_MAX / MIN_RATE))) : 0;
  const el = $(id);
  el.style.width = (t * 100).toFixed(1) + '%';
  el.style.backgroundColor = rgb(ramp(t));
}

function listRow(p, e) {
  const rate = e ? e.rate : 0;
  const t = norm(rate), tb = e && e.base > 0 ? Math.min(t, norm(e.base)) : 0;
  const who = e && e.proc ? e.proc : e && e.base <= 0 && e.own > 0 ? (portsOf === 'local' ? 'this app' : 'its agent') : '';
  const ownBar = t - tb > 0.001 ? `<i class="own" style="width:${((t - tb) * 100).toFixed(1)}%"></i>` : '';
  const note = PORT_NOTES[p];
  const cls = [pinned(p) ? 'pin' : '', e && flashing(e) ? 'jump' : '', p === TELNET && rate > 0 ? 'alarm' : ''].join(' ').trim();
  return `<li data-port="${p}" class="${cls}"${note ? ` title="${esc(`${p} ${note[0]}: ${note[1]}`)}"` : ''}>` +
    `<span class="p">${p}</span>` +
    `<span class="n">${esc((note && note[0]) || svcName(p) || '—')}${who ? `<small>${esc(who)}</small>` : ''}</span>` +
    `<span class="r">${rate > 0 ? fmtRate(rate) : 'idle'}</span>` +
    (note ? `<span class="d">${esc(note[1])}</span>` : '') +
    `<span class="m"><i style="width:${(tb * 100).toFixed(1)}%;background:${rgb(rampFor(p)(tb))}"></i>${ownBar}</span></li>`;
}

// Telnet first while there's any, then pinned ports in the order they were pinned, then the busiest others.
function renderTop() {
  const tel = ports.get(TELNET), telnet = tel && tel.rate > 0 && !pinned(TELNET);   // telnet: at the top, however little
  const rest = [...ports].filter(([p, e]) => e.rate > 0 && !pinned(p) && p !== TELNET)
    .sort((a, b) => b[1].rate - a[1].rate).slice(0, 16);
  const rows = (telnet ? [listRow(TELNET, tel)] : []).concat(state.pins.map(p => listRow(p, ports.get(p))), rest.map(([p, e]) => listRow(p, e)));
  $('top').innerHTML = rows.length ? rows.join('')
    : `<li class="empty">${state.connected ? 'No traffic yet' : 'Waiting for the server…'}</li>`;
  for (const f of listListeners) f();
}

function togglePin(p) {
  const i = state.pins.indexOf(p);
  if (i >= 0) state.pins.splice(i, 1);
  else state.pins.push(p);
  renderTop();
}

// mousedown, not click: the list can be rebuilt between press and release,
// and then a click would land on the list instead of the row.
$('top').addEventListener('mousedown', ev => {
  const li = ev.target.closest('li[data-port]');
  if (li) togglePin(Number(li.dataset.port));
});

// ---------------------------------------------------------------------------
// Controls
// ---------------------------------------------------------------------------
function refresh() {
  recompute();
  renderStats();
  renderTop();
}

function segmented(id, key) {
  const el = $(id);
  el.addEventListener('click', ev => {
    const b = ev.target.closest('button[data-v]');
    if (!b) return;
    state[key] = b.dataset.v;
    for (const x of el.querySelectorAll('button')) x.classList.toggle('on', x === b);
    refresh();
    resetJumps();
  });
}
segmented('ctl-side', 'side');
segmented('ctl-proto', 'proto');

// How often the busiest-ports list redraws: slower gives time to click a row before it moves.
function setListSeconds(s) {
  listSeconds = LIST_SECONDS.includes(s) ? s : 1;
  $('ctl-list').value = String(listSeconds);
  listEvery = Math.max(1, Math.round(listSeconds / tick));
  listIn = Math.min(listIn, listEvery);
}
setListSeconds(Number(loadPref('ports.listSeconds')) || 1);
$('ctl-list').addEventListener('change', ev => {
  setListSeconds(Number(ev.target.value));
  savePref('ports.listSeconds', listSeconds);
  renderTop();
});

$('ctl-scale').addEventListener('change', ev => {
  state.max = Number(ev.target.value);
  $('scale-max').textContent = ev.target.selectedOptions[0].textContent;
  recompute();
  renderTop();
});

async function postRate(hz) {
  const res = await fetch('/api/rate', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ hz }),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
}

// The samples that arrive next carry the new rate and update the controls.
$('ctl-rate').addEventListener('change', async ev => {
  const hz = Number(ev.target.value);
  savePref('rate', hz);
  try {
    await postRate(hz);
  } catch {
    ev.target.value = String(Math.round(1 / tick));
  }
});

function renderOwn() {
  $('ctl-own').checked = state.hideOwn;
  $('own-text').textContent = state.hideOwn ? `${portsOwnName()}: hidden` : portsOwnName();
}
$('ctl-own').addEventListener('change', ev => {
  state.hideOwn = ev.target.checked;
  savePref('hideOwn', state.hideOwn);
  renderOwn();
  refresh();
  resetJumps();
});

$('ctl-zoom').addEventListener('click', resetView);

$('ctl-pause').addEventListener('click', ev => {
  state.paused = !state.paused;
  ev.target.textContent = state.paused ? 'Resume' : 'Pause';
  renderStatus();
});

function renderStatus() {
  const el = $('status');
  let cls = '', txt = 'Connecting…';
  if (!state.connected) { cls = 'down'; txt = state.mode ? 'Disconnected' : 'Connecting…'; }
  else if (state.paused) { cls = 'paused'; txt = 'Paused'; }
  else if (state.mode === 'demo') { cls = 'demo'; txt = 'Demo data'; }
  else { cls = 'live'; txt = 'Live'; }
  el.className = 'pill ' + cls;
  el.textContent = txt;
  el.title = state.mode === 'demo' ? 'Simulated traffic. Run server.py without --demo for live capture.' : '';
}

// ---------------------------------------------------------------------------
// Which machine the page shows: this PC ('local') or a remote one, by its id
// ---------------------------------------------------------------------------
let portsOf = 'local';
const portsPins = new Map();          // machine -> its pinned ports
const portsListeners = [];            // watch.js: called with the machine when it changes
const portsLocal = { dyn: { start: 49152, end: 65535 } };   // this PC's, from /api/info

const portsOwnName = () => portsOf === 'local' ? "This app's own traffic" : "Its agent's own traffic";

function portsInfo(id = portsOf) {
  const s = typeof pm !== 'undefined' ? pm.get(id) : null;   // the local machine's meta arrives too
  return s && s.info;
}

// The machine's ephemeral range, and what the page says about it.
function portsLook() {
  const info = portsInfo();
  const dyn = portsOf === 'local' ? portsLocal.dyn
    : info && info.ports.dynamic ? { start: info.ports.dynamic[0], end: info.ports.dynamic[1] }
      : info && info.os === 'linux' ? { start: 32768, end: 60999 } : { start: 49152, end: 65535 };
  const os = info ? info.os : portsOf === 'local' ? 'windows' : 'linux';
  if (dyn.start !== state.dyn.start || dyn.end !== state.dyn.end || os !== state.os) {
    state.dyn = dyn;
    state.os = os;
    layersDirty = true;
  }
  const note = $('ports-note');
  let say = '';
  if (portsOf !== 'local') {
    if (!info) say = 'Waiting for this machine…';
    else if (info.state === 'down') say = `Connection Issues: ${info.status || 'no answer'}`;
    else if (info.state !== 'ok') say = 'Connecting…';
    else if (!info.ports.can) say = info.ports.note || 'Its agent doesn’t send port traffic.';
    else if (info.ports.error) say = `Its agent can’t watch the network: ${info.ports.error}`;
  }
  note.textContent = say;
  note.hidden = !say;
}

// Nothing of what was showing carries over: another machine, or another adapter.
function portsFresh() {
  ports.clear();
  dts.length = 0;
  dirHist.length = 0;
  probeLit.clear();
  procJump.clear();
  jumpWarm = JUMP.warm;
  totalAvg = 0;
  state.hover = state.focus = null;
}

// Start the page afresh for another machine: nothing of the last one's traffic carries over.
function portsShow(id) {
  if (id === portsOf) { portsLook(); portsNetLook(); return; }
  portsPins.set(portsOf, state.pins);
  portsOf = id;
  state.pins = portsPins.get(id) || [...DEFAULT_PINS];
  portsFresh();
  $('ctl-rate').closest('label').hidden = id !== 'local';   // remote machines send at a set pace
  portsLook();
  portsNetLook();
  renderOwn();
  for (const f of portsListeners) f(id);
  refresh();
}
addEventListener('DOMContentLoaded', () => perfMetaListeners.push(() => { if (portsOf !== 'local') portsLook(); portsNetLook(); }));

// ---------------------------------------------------------------------------
// Which adapter's traffic the page shows: all of them, or one the person chose, remembered for
// each machine (by its adapter's key). While the one chosen isn't connected, all of them, and it
// again once it's back.
// ---------------------------------------------------------------------------
const portsNets = (() => { const v = loadPref('ports.adapter'); return v && typeof v === 'object' ? v : {}; })();
const portsNetSent = new Map();       // machine -> the adapter the server was told to show ('' for all)

function portsNetList(id = portsOf) {
  const s = typeof pm !== 'undefined' ? pm.get(id) : null;
  return s && s.info ? s.info.nets.filter(n => !n.lost) : [];
}

// Fill the list, show what's chosen, and tell the server if what it shows changes.
function portsNetLook(force = false) {
  const sel = $('ctl-net'), id = portsOf, list = portsNetList(id);
  const s = typeof pm !== 'undefined' ? pm.get(id) : null;
  const can = id === 'local' || !!(s && s.info && s.info.ports && s.info.ports.nets);
  const want = portsNets[id] || '', here = list.some(n => n.key === want);
  const options = [['', 'All adapters'], ...list.map(n => [n.key, n.name])];
  if (want && !here) options.push([want, `${portsNetName(id, want)} (not connected)`]);
  const html = options.map(([k, name]) => `<option value="${esc(k)}">${esc(name)}</option>`).join('');
  if (sel.dataset.html !== html) { sel.innerHTML = html; sel.dataset.html = html; }
  sel.value = want;
  sel.disabled = !can;
  $('ctl-net-box').title = can ? 'Show the traffic of one network adapter, or of them all. Remembered for each machine.'
    : "Its agent shows every adapter's traffic together. Install this version's agent there to choose one.";
  const show = can && here ? want : '';
  if (force || portsNetSent.get(id) !== show) {
    const changed = portsNetSent.has(id) && portsNetSent.get(id) !== show;
    portsNetSent.set(id, show);
    fetch('/api/ports', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                          body: JSON.stringify({ machine: id, adapter: show || null }) }).catch(() => { /* told again on reconnect */ });
    if (changed) { portsFresh(); refresh(); }
  }
}

// The name an adapter had, for one that isn't connected now: remembered with the choice.
function portsNetName(id, key) {
  const n = portsNetList(id).find(x => x.key === key);
  if (n) (portsNets.names ||= {})[`${id}|${key}`] = n.name;
  return n ? n.name : (portsNets.names && portsNets.names[`${id}|${key}`]) || key;
}

$('ctl-net').addEventListener('change', ev => {
  const key = ev.target.value;
  if (key) { portsNets[portsOf] = key; portsNetName(portsOf, key); } else delete portsNets[portsOf];
  savePref('ports.adapter', portsNets);
  portsNetLook();
});

// ---------------------------------------------------------------------------
// Startup (shell.js connects to the server once everything is loaded)
// ---------------------------------------------------------------------------
state.hideOwn = loadPref('hideOwn') === true;
renderOwn();
readTheme();
darkQuery.addEventListener('change', () => { readTheme(); layersDirty = true; });
new ResizeObserver(layout).observe(stage);
layout();
requestAnimationFrame(frame);
