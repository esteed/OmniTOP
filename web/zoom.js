'use strict';

// ---------------------------------------------------------------------------
// Zooming between a summary and what it sums up, like a camera: an Overview panel's title into
// its tab, a machine's card in the Remote list into its Overview, and back out of a machine into
// its card. Going in, the page left behind flies past as the new one grows out of the panel or
// card; coming back, the page shrinks into the card as the list settles around it.
//
// One camera move does it all: a zoom about a fixed point, its scale changing by the same factor
// each moment (so it neither lurches nor drags), eased in and out. Only transforms and opacity
// change, which the compositor animates by itself, so it stays smooth while the pages draw.
// Every top-level name here starts with zm or ZM: all the scripts share one global scope.
// ---------------------------------------------------------------------------
const ZM = { ms: 640, frames: 40 };
const zmStill = matchMedia('(prefers-reduced-motion: reduce)');
let zmNow = null;            // ends the zoom under way at once (go() calls it), or null

const zmPageFor = page => $(page === 'remotes' ? 'tab-remotes' : VPAGES.includes(page) ? 'tab-perf' : page === 'mem' ? 'tab-mem' : 'tab-net');
const zmShowing = () => ['tab-remotes', 'tab-perf', 'tab-mem', 'tab-net'].map(id => $(id)).find(el => !el.hidden);
const zmBox = r => ({ x: r.left, y: r.top, w: r.width, h: r.height });
const zmEase = t => (t < 0.5 ? 4 * t * t * t : 1 - (-2 * t + 2) ** 3 / 2);   // cubic, in and out
const zmSmooth = (a, b, x) => { const t = Math.min(1, Math.max(0, (x - a) / (b - a))); return t * t * (3 - 2 * t); };

let zmListTop = null;        // where the Remote list was scrolled to when a machine was opened from it

// Where a machine's card shows its graphs (or the whole card, as numbers). Coming back to the list,
// it's scrolled to where it was, and to the card if that's out of view.
function zmCardRect(id, back = false) {
  const c = rCards.get(id);
  if (!c) return null;
  if (back && zmListTop != null) rScroll.scrollTop = zmListTop;
  if (!back) zmListTop = rScroll.scrollTop;
  const graphs = c.box.getBoundingClientRect();
  const el = graphs.width > 20 && graphs.height > 10 ? c.box : c.el;
  if (back) el.scrollIntoView({ block: 'nearest' });
  const r = el.getBoundingClientRect();
  return r.width > 4 && r.height > 4 ? zmBox(r) : null;
}

// An Overview panel, as the window shows it: in the client's coordinates, and only what's in view
function zmPanelRect(panel) {
  if (!panel) return null;
  const c = vS.cv.getBoundingClientRect(), v = vstage.getBoundingClientRect();
  const x = Math.max(c.left + panel.x, v.left), y = Math.max(c.top + panel.y, v.top);
  const w = Math.min(c.left + panel.x + panel.w, v.right) - x, h = Math.min(c.top + panel.y + panel.h, v.bottom) - y;
  return w > 4 && h > 4 ? { x, y, w, h } : null;
}

// What the machine's pages showed, as a picture over them: their canvas is drawn again for the next page
function zmSnapshot() {
  const r = vstage.getBoundingClientRect(), c = vS.cv.getBoundingClientRect(), d = vS.cv.width / (c.width || 1) || 1;
  const wrap = document.createElement('div'), cv = document.createElement('canvas');
  wrap.className = 'zm-snap';
  Object.assign(wrap.style, { left: `${r.left}px`, top: `${r.top}px`, width: `${r.width}px`, height: `${r.height}px` });
  cv.width = Math.max(1, Math.round(r.width * d));
  cv.height = Math.max(1, Math.round(r.height * d));
  Object.assign(cv.style, { width: `${r.width}px`, height: `${r.height}px` });
  cv.getContext('2d').drawImage(vS.cv, (r.left - c.left) * d, (r.top - c.top) * d, r.width * d, r.height * d, 0, 0, cv.width, cv.height);
  wrap.appendChild(cv);
  document.body.appendChild(wrap);
  return { wrap, el: cv, rect: zmBox(r) };
}

// Go to `want` with a zoom. In: `at` is the client rect of the panel or card clicked, which the new
// page grows out of. Out: `at` is a function that finds the card to shrink into once `want` shows.
function zoomGo(want, at, inward = true) {
  if (zmNow) zmNow();
  const from = zmShowing();
  const fromRect = from && zmBox(from.getBoundingClientRect());
  const same = inward && from && from.id === 'tab-perf' && VPAGES.includes(want.page);
  if (zmStill.matches || !from || (inward && !at)) { go(want); return; }

  const snap = same ? zmSnapshot() : null;        // before the canvas is drawn again
  const saved = from.style.cssText;
  go(want);
  const to = zmShowing();
  if (!same && to === from) { snap && snap.wrap.remove(); return; }
  if (VPAGES.includes(nav.page)) vDraw();        // the new page drawn now, not a frame late
  if (!same) {                                     // the page left stays where it was, out of the flow, so nothing moves it
    from.hidden = false;
    Object.assign(from.style, { position: 'fixed', left: `${fromRect.x}px`, top: `${fromRect.y}px`,
                                width: `${fromRect.w}px`, height: `${fromRect.h}px`, margin: '0' });
  }

  // The summary (outer) and the page it sums up (inner), each where it is at rest
  const outer = inward ? (snap ? snap.el : from) : to;
  const inner = inward ? (snap ? vstage : to) : from;
  const E = inward ? (snap ? snap.rect : fromRect) : zmBox(to.getBoundingClientRect());
  const N = inward ? zmBox(inner.getBoundingClientRect()) : fromRect;
  const R = inward ? at : at();
  const end = () => {
    if (snap) snap.wrap.remove();
    if (!same) { from.style.cssText = saved; from.hidden = from !== zmPageFor(nav.page); }
  };
  if (!R || !(R.w > 4 && R.h > 4)) { end(); return; }

  // The camera: at p = 0 the summary at rest; at p = 1 zoomed by s about X, so the panel or card fills the page
  const s = Math.max(N.w / R.w, N.h / R.h);
  if (!(s > 1.05) || !Number.isFinite(s)) { end(); return; }
  const P = [R.x + R.w / 2, R.y + R.h / 2], D = [N.x + N.w / 2, N.y + N.h / 2];
  const X = [0, 1].map(i => (D[i] - s * P[i]) / (1 - s));
  const outerAt = k => `translate(${(k - 1) * (E.x - X[0])}px, ${(k - 1) * (E.y - X[1])}px) scale(${k})`;
  const innerAt = k => `translate(${(1 - k / s) * (X[0] - N.x)}px, ${(1 - k / s) * (X[1] - N.y)}px) scale(${k / s})`;
  const outerFrames = [], innerFrames = [];
  for (let i = 0; i <= ZM.frames; i++) {
    const t = i / ZM.frames, e = zmEase(t), p = inward ? e : 1 - e, k = s ** p;
    outerFrames.push({ offset: t, transform: outerAt(k) });
    innerFrames.push({ offset: t, transform: innerAt(k), opacity: zmSmooth(0.03, 0.42, p) });
  }

  document.documentElement.classList.add('zooming');
  outer.classList.add('zm-outer');
  inner.classList.add('zm-inner');
  const timing = { duration: ZM.ms, easing: 'linear', fill: 'both' };
  const anims = [outer.animate(outerFrames, timing), inner.animate(innerFrames, timing)];
  const sub = $('subtabs');
  if (inward && from.id === 'tab-remotes' && !sub.hidden) {   // the machine's tabs come in as it does
    anims.push(sub.animate([{ opacity: 0 }, { opacity: 0, offset: 0.35 }, { opacity: 1 }], timing));
  }
  let over = false;
  const finish = () => {
    if (over) return;
    over = true;
    zmNow = null;
    for (const a of anims) a.cancel();
    outer.classList.remove('zm-outer');
    inner.classList.remove('zm-inner');
    document.documentElement.classList.remove('zooming');
    end();
    if (VPAGES.includes(nav.page)) vInvalidate();
    if (nav.page === 'remotes' && typeof rInvalidate === 'function') rInvalidate();
  };
  anims[1].onfinish = finish;
  setTimeout(finish, ZM.ms + 500);   // in case the window was hidden and the animation held back
  zmNow = finish;
}
