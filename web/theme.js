'use strict';

// ---------------------------------------------------------------------------
// Light or dark. Auto follows Windows; Light and Dark are picked with the buttons
// at the top right and kept for next time. Loaded first, in the page's head, so the
// page never shows in the other one first.
//
// darkQuery stands in for matchMedia('(prefers-color-scheme: dark)'): .matches says
// whether the page is dark, and 'change' listeners are called when that changes,
// once the page's colors have changed, so they can read them again.
// ---------------------------------------------------------------------------
const THEMES = ['auto', 'light', 'dark'];
const themeWindows = matchMedia('(prefers-color-scheme: dark)');
const themeListeners = [];
const darkQuery = { matches: false, addEventListener(kind, f) { if (kind === 'change') themeListeners.push(f); } };
let themeChoice = 'auto';
try {   // the same place app.js keeps its settings (portTraffic.*)
  const c = JSON.parse(localStorage.getItem('portTraffic.theme'));
  if (THEMES.includes(c)) themeChoice = c;
} catch { /* Auto */ }

function themeApply() {
  const dark = themeChoice === 'dark' || themeChoice === 'auto' && themeWindows.matches;
  document.documentElement.dataset.theme = dark ? 'dark' : 'light';
  themeButtons();
  const changed = dark !== darkQuery.matches;
  darkQuery.matches = dark;
  themeTellWindow();
  if (changed) for (const f of themeListeners) f();
}

function setTheme(c) {
  if (!THEMES.includes(c)) return;
  themeChoice = c;
  try { localStorage.setItem('portTraffic.theme', JSON.stringify(c)); } catch { /* not kept */ }
  themeApply();
}

function themeButtons() {
  for (const b of document.querySelectorAll('#theme button')) {
    const on = b.dataset.pick === themeChoice;
    b.classList.toggle('on', on);
    b.setAttribute('aria-pressed', String(on));
  }
}

// The desktop app's title bar follows, and its next start opens in the same colors.
function themeTellWindow() {
  try { window.pywebview.api.set_theme(themeChoice, darkQuery.matches); } catch { /* not in the desktop app */ }
}

themeApply();
// The desktop app has already played the intro on a page of its own (desktop.py): this one starts at its end (intro.css).
if (new URLSearchParams(location.search).get('intro') === 'rest') document.documentElement.classList.add('intro-rest');
themeWindows.addEventListener('change', themeApply);
window.addEventListener('pywebviewready', themeTellWindow);
document.addEventListener('DOMContentLoaded', () => {
  document.getElementById('theme').addEventListener('click', ev => {
    const b = ev.target.closest('button');
    if (b) setTheme(b.dataset.pick);
  });
  themeButtons();
});
