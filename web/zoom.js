'use strict';

// ---------------------------------------------------------------------------
// Every switch from one view to another zooms, like a camera over a map.
//
// A machine's Overview is the map of its pages, each in its panel there. From the Overview to a
// page, the camera zooms into its panel and the page grows out of it as the Overview flies past;
// back to the Overview, the page shrinks into its panel. From one page to another, the camera
// pulls back out of one panel to the whole Overview and dives into the other.
// The Remote list is the map of the machines: each lives in its card, and this PC in the middle.
//
// The camera's zoom changes by the same factor each moment (so it neither lurches nor drags), eased
// in and out. Only transforms and opacity change, which the compositor animates by itself, so it
// stays smooth while the pages draw. What was showing is copied first (zmFreeze), the app goes to
// the new view at once, and the copies and the new view do the moving; the copies go at the end.
// Every top-level name here starts with zm or ZM: all the scripts share one global scope.
// ---------------------------------------------------------------------------
// ms: a zoom into or out of a panel; across: from one panel to another, out and in again.
// middle: where a view has no panel of its own, it grows out of a third of the one before.
const ZM = { ms: 640, across: 1000, frames: 48, middle: 3 };
const zmStill = matchMedia('(prefers-reduced-motion: reduce)');
let zmNow = null;            // ends the zoom under way at once (go() calls it), or null
let zmListTop = null;        // where the Remote list was scrolled to when a machine was opened from it

const ZM_PAGES = ['tab-remotes', 'tab-perf', 'tab-mem', 'tab-net'];
const zmPageFor = page => $(page === 'remotes' ? 'tab-remotes' : VPAGES.includes(page) ? 'tab-perf' : page === 'mem' ? 'tab-mem' : 'tab-net');
const zmWhere = n => (n.page === 'remotes' ? 'list' : n.machine);   // the machine looked at, or the list of them
const zmBox = r => ({ x: r.left, y: r.top, w: r.width, h: r.height });
const zmRect = el => zmBox(el.getBoundingClientRect());
const zmOk = r => !!r && r.w > 4 && r.h > 4;
const zmEase = t => (t < 0.5 ? 4 * t * t * t : 1 - (-2 * t + 2) ** 3 / 2);   // cubic, in and out
const zmSmooth = (a, b, x) => { const t = Math.min(1, Math.max(0, (x - a) / (b - a))); return t * t * (3 - 2 * t); };

// The window laid out as it is for `page`, without going there: fn runs, then all is put back
function zmAs(page, fn) {
  const els = [...ZM_PAGES.map(id => $(id)), $('subtabs')], was = els.map(el => el.hidden), tab = activeTab;
  for (const id of ZM_PAGES) $(id).hidden = $(id) !== zmPageFor(page);
  $('subtabs').hidden = page === 'remotes';
  activeTab = page;
  try { return fn(); } finally { els.forEach((el, i) => { el.hidden = was[i]; }); activeTab = tab; }
}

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
  const r = zmRect(el);
  return zmOk(r) ? r : null;
}

// A page's panel on the Overview drawn now, as the window shows it: only what's in view
function zmPanel(page) {
  const p = vS.plots.find(q => q.kind === 'ovtitle' && q.page === page);
  if (!p) return null;
  const c = vS.cv.getBoundingClientRect(), v = vstage.getBoundingClientRect(), b = p.panel;
  const x = Math.max(c.left + b.x, v.left), y = Math.max(c.top + b.y, v.top);
  const r = { x, y, w: Math.min(c.left + b.x + b.w, v.right) - x, h: Math.min(c.top + b.y + b.h, v.bottom) - y };
  return zmOk(r) ? r : null;
}

// A third of `size`, in the middle of what `el` shows: where a view with no panel of its own lives
function zmMiddle(el, size) {
  const s = el.querySelector && el.querySelector('.stage'), sr = s && zmRect(s), a = zmOk(sr) ? sr : zmRect(el);
  const w = size.w / ZM.middle, h = size.h / ZM.middle;
  return { x: a.x + (a.w - w) / 2, y: a.y + (a.h - h) / 2, w, h };
}

// A still copy of what shows, laid over it: the machine's pages' canvas ('stage'), or a whole page.
// el is what moves; wrap is what's taken away at the end.
function zmFreeze(unit) {
  if (unit === 'stage') {
    const r = zmRect(vstage), c = vS.cv.getBoundingClientRect(), d = vS.cv.width / (c.width || 1) || 1;
    const wrap = document.createElement('div'), cv = document.createElement('canvas');
    wrap.className = 'zm-snap';
    Object.assign(wrap.style, { left: `${r.x}px`, top: `${r.y}px`, width: `${r.w}px`, height: `${r.h}px` });
    cv.width = Math.max(1, Math.round(r.w * d));
    cv.height = Math.max(1, Math.round(r.h * d));
    Object.assign(cv.style, { width: `${r.w}px`, height: `${r.h}px` });
    cv.getContext('2d').drawImage(vS.cv, (r.x - c.left) * d, (r.y - c.top) * d, r.w * d, r.h * d, 0, 0, cv.width, cv.height);
    wrap.appendChild(cv);
    document.body.appendChild(wrap);
    return { wrap, el: cv, rect: r };
  }
  const page = unit, rect = zmRect(page), copy = page.cloneNode(true);
  const pair = sel => [page.querySelectorAll(sel), copy.querySelectorAll(sel)];
  const [cvs, cvs2] = pair('canvas');
  cvs.forEach((c, i) => {                        // a copy's canvases are blank: draw them as they are
    if (!c.width || !c.height) return;
    cvs2[i].width = c.width;
    cvs2[i].height = c.height;
    cvs2[i].getContext('2d').drawImage(c, 0, 0);
  });
  const [sels, sels2] = pair('select');
  sels.forEach((s, i) => { sels2[i].value = s.value; });
  copy.inert = true;
  copy.setAttribute('aria-hidden', 'true');
  Object.assign(copy.style, { position: 'fixed', left: `${rect.x}px`, top: `${rect.y}px`,
                              width: `${rect.w}px`, height: `${rect.h}px`, margin: '0' });
  document.body.appendChild(copy);               // after the page, so its ids still find the page
  const [all, all2] = pair('*');
  all.forEach((el, i) => { if (el.scrollTop || el.scrollLeft) { all2[i].scrollTop = el.scrollTop; all2[i].scrollLeft = el.scrollLeft; } });
  return { wrap: copy, el: copy, rect };
}

// The tabs under the Local and Remote ones, still, to fade out over the new ones
function zmFreezeBar() {
  const bar = $('subtabs'), rect = zmRect(bar), copy = bar.cloneNode(true);
  copy.inert = true;
  copy.setAttribute('aria-hidden', 'true');
  Object.assign(copy.style, { position: 'fixed', left: `${rect.x}px`, top: `${rect.y}px`, width: `${rect.w}px`,
                              height: `${rect.h}px`, margin: '0', zIndex: '21', pointerEvents: 'none' });
  document.body.appendChild(copy);
  return copy;
}

// ---------------------------------------------------------------------------
// The camera takes a point p of the map (the outer view, as it is at rest) to z·p + o on the screen.
// A page fills its rect N when the camera has zoomed by s into the panel or card R it lives in;
// it's fitted into R, at F, as the map sees it.
// ---------------------------------------------------------------------------
function zmView(N, R) {
  if (!zmOk(N) || !zmOk(R)) return null;
  const s = Math.max(N.w / R.w, N.h / R.h), P = [R.x + R.w / 2, R.y + R.h / 2];
  if (!(s > 1.05) || !Number.isFinite(s)) return null;
  return { s, o: [N.x + N.w / 2 - s * P[0], N.y + N.h / 2 - s * P[1]], F: [P[0] - N.w / 2 / s, P[1] - N.h / 2 / s] };
}

// From the map at rest into a view: a zoom about the one point that stays put. e runs 0 to 1.
function zmInto(v) {
  const X = v.o.map(o => o / (1 - v.s));
  return e => { const z = v.s ** e; return { z, o: X.map(x => (1 - z) * x) }; };
}

// The camera's moves, t running 0 to 1, eased in and out: in, out, and from one view to another.
// Across, it pulls back out of one to the whole map as it is at rest and dives into the other, the
// two halves meeting where both stand still, so the move never jolts.
const zmIn = v => { const into = zmInto(v); return t => into(zmEase(t)); };
const zmOut = v => { const into = zmInto(v); return t => into(1 - zmEase(t)); };
const zmAcross = (a, b) => { const out = zmInto(a), into = zmInto(b);
                             return t => (t < 0.5 ? out(1 - zmEase(2 * t)) : into(zmEase(2 * t - 1))); };

// Run the camera along path: the map (outer) and the pages in it (inners), each { el, rect, v }, and
// across, when: the half of the move it shows in. A page shows as the camera nears it: its opacity
// follows the zoom, not the time.
function zmRun(outer, inners, path, ms, extra, made) {
  const frames = [[], ...inners.map(() => [])];
  for (let i = 0; i <= ZM.frames; i++) {
    const t = i / ZM.frames, { z, o } = path(t);
    frames[0].push({ offset: t, transform: `translate(${(z - 1) * outer.rect.x + o[0]}px, ${(z - 1) * outer.rect.y + o[1]}px) scale(${z})` });
    inners.forEach((n, j) => frames[j + 1].push({
      offset: t, opacity: n.when && (t < n.when[0] || t > n.when[1]) ? 0 : zmSmooth(0.03, 0.42, Math.log(z) / Math.log(n.v.s)),
      transform: `translate(${z * n.v.F[0] + o[0] - n.rect.x}px, ${z * n.v.F[1] + o[1] - n.rect.y}px) scale(${z / n.v.s})`,
    }));
  }
  document.documentElement.classList.add('zooming');
  outer.el.classList.add('zm-outer');
  for (const n of inners) {
    n.el.classList.add('zm-inner');
    if (n.wrap && n.wrap !== n.el) n.wrap.style.zIndex = '11';   // a still canvas, over the map's
  }
  const timing = { duration: ms, easing: 'linear', fill: 'both' };
  const anims = [outer.el.animate(frames[0], timing), ...inners.map((n, j) => n.el.animate(frames[j + 1], timing))];
  for (const [el, keys] of extra) anims.push(el.animate(keys, timing));
  let over = false;
  const finish = () => {
    if (over) return;
    over = true;
    zmNow = null;
    for (const a of anims) a.cancel();
    for (const n of [outer, ...inners]) n.el.classList.remove('zm-outer', 'zm-inner');
    document.documentElement.classList.remove('zooming');
    for (const w of made) w.remove();
    if (VPAGES.includes(nav.page)) vInvalidate();
    if (nav.page === 'remotes' && typeof rInvalidate === 'function') rInvalidate();
  };
  anims[0].onfinish = finish;
  setTimeout(finish, ms + 500);   // in case the window was hidden and the animation held back
  zmNow = finish;
}

// ---------------------------------------------------------------------------
// Go to `want` (as go() takes it), zooming the way the two views are related:
//   in:     the Overview into a page's panel; the Remote list into a machine's card, or into this PC
//   out:    the reverse
//   across: one page of a machine to another, over its Overview; a remote machine to this PC, over the list
// ---------------------------------------------------------------------------
function zoomTo(want) {
  if (zmNow) zmNow();
  const a = { ...nav }, b = navFor(want), was = zmWhere(a), will = zmWhere(b);
  if (zmStill.matches || !a.page || was === will && a.page === b.page) { go(want); return; }
  const same = was === will;                                                  // one machine: its Overview is the map
  const stage = same && VPAGES.includes(a.page) && VPAGES.includes(b.page);  // only its canvas changes, under the same bar
  const made = [];
  let gone = false;
  try {
    const freeze = page => { const f = zmFreeze(stage ? 'stage' : zmPageFor(page)); made.push(f.wrap); return f; };
    const extra = [];
    if (!same && !$('subtabs').hidden) {          // the old tabs (a machine's name, say) fade over the new
      const bar = zmFreezeBar();
      made.push(bar);
      extra.push([bar, [{ opacity: 1 }, { opacity: 0, offset: 0.4 }, { opacity: 0 }]]);
    }
    const from = freeze(a.page);
    let kind = 'in', R = null, map = null, RA = null, RB = null, list = null;
    if (same && a.page === 'overview') R = zmPanel(b.page);
    else if (same && b.page === 'overview') kind = 'out';
    else if (same) {
      kind = 'across';
      zmAs('overview', () => {
        vstage.scrollTop = 0;
        vControls();
        vDraw();
        map = freeze('overview');
        RA = zmPanel(a.page);
        RB = zmPanel(b.page);
      });
    } else if (was === 'list') {
      if (b.machine !== 'local') R = zmCardRect(b.machine);
    } else if (will === 'list') kind = 'out';
    else if (b.machine === 'local') {             // a remote machine to this PC: by way of the list
      kind = 'across';
      zmAs('remotes', () => { RA = zmCardRect(a.machine, true); map = freeze('remotes'); list = map.el; });
    }

    go(want);
    gone = true;
    if (VPAGES.includes(nav.page)) vDraw();      // the new page drawn now, not a frame late
    const live = stage ? vstage : zmPageFor(nav.page), to = { el: live, rect: zmRect(live) };

    let outer, inners, path, ms = ZM.ms;
    if (kind === 'across') {
      const vA = zmView(from.rect, RA), vB = zmView(to.rect, RB || (list && zmMiddle(list, to.rect)));
      if (vA && vB) {
        outer = map;
        inners = [{ ...from, v: vA, when: [0, 0.5] }, { ...to, v: vB, when: [0.5, 1] }];
        path = zmAcross(vA, vB);
        ms = ZM.across;
      } else {                                    // a panel out of view: straight in from the middle
        map.wrap.remove();
        kind = 'in';
      }
    }
    if (kind === 'in') {
      const v = zmView(to.rect, R || zmMiddle(from.el, to.rect));
      outer = from;
      inners = [{ ...to, v }];
      path = v && zmIn(v);
    } else if (kind === 'out') {
      const card = !same && was !== 'local' ? zmCardRect(a.machine, true) : null;
      const v = zmView(from.rect, same ? zmPanel(a.page) || zmMiddle(live, from.rect) : card || zmMiddle(live, from.rect));
      outer = to;
      inners = [{ ...from, v }];
      path = v && zmOut(v);
    }
    if (!path) { for (const w of made) w.remove(); return; }
    if (a.page === 'remotes' && !$('subtabs').hidden) {   // a machine's tabs come in as it does
      extra.push([$('subtabs'), [{ opacity: 0 }, { opacity: 0, offset: 0.35 }, { opacity: 1 }]]);
    }
    zmRun(outer, inners, path, ms, extra, made);
  } catch (err) {                                 // the zoom is only a flourish: never in the way
    for (const w of made) w.remove();
    for (const el of document.querySelectorAll('.zm-outer, .zm-inner')) el.classList.remove('zm-outer', 'zm-inner');
    document.documentElement.classList.remove('zooming');
    if (!gone) go(want);
    console.error(err);
  }
}
