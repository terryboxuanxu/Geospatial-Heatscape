/* HeatScape story: a full-screen slide deck over one MapLibre map.
 *
 * Every number on the slides comes from story/numbers.json, which
 * analysis/scripts/story_assets.py writes from the same city data the map uses.
 * The route lines come from the map's own routing engine (analysis/story_routes.cjs),
 * the sunlit-ground frames from the Python copy of the shade model, and the bus stops
 * from analysis/scripts/bus_stops_sun.py (story/stops.json).
 *
 * Motion: GSAP 3 core and SplitText (standard "no charge" licence, vendored).
 * The deck works without the map; the map works without the numbers file.
 */
(() => {
'use strict';

const $ = id => document.getElementById(id);
const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };
const svgEl = (tag, attrs = {}) => { const n = document.createElementNS('http://www.w3.org/2000/svg', tag); for (const k in attrs) n.setAttribute(k, attrs[k]); return n; };
const REDUCE = matchMedia('(prefers-reduced-motion: reduce)').matches;
const isPhone = () => matchMedia('(max-width: 760px)').matches;
const C = {shade: '#8fcbff', key: '#ffc98a', sun: '#ff9a66', ink: '#f7f1e8', ink2: '#e2d5c4', ink3: '#a6978a', tree: '#93c49a', bg: '#0e0906',
  // Data marks: the accent hues stepped into the dark-surface lightness band (checked for colour-blind separation).
  markShade: '#4aa3f0', markSun: '#ec7436', markMid: '#a39a92'};
// Shade <-> sun along a route: two poles and a neutral midpoint.
const SUN_RAMP = ['interpolate', ['linear'], ['get', 'sun'], 0, C.markShade, .5, C.markMid, 1, C.markSun];
const HAS_GSAP = typeof window.gsap !== 'undefined';
if (HAS_GSAP && window.SplitText) gsap.registerPlugin(SplitText);

const slides = [...document.querySelectorAll('.slide')];
const N = slides.length;
let current = -1;
let numbers = null;

// ---------- formatting ----------
const pick = (obj, path) => path.split('.').reduce((o, k) => (o == null ? o : o[k]), obj);
function fmt(v, how) {
  if (v == null || !Number.isFinite(+v)) return null;
  v = +v;
  switch (how) {
    case '1': return v.toFixed(1);
    case 'signed1': return (v > 0 ? '+' : v < 0 ? '−' : '') + Math.abs(v).toFixed(1);
    case 'pct': return Math.round(v * 100) + '%';
    case 'pct1': return (v * 100).toFixed(1) + '%';
    case 'billions': return (v / 1e9).toFixed(1) + 'B';
    case 'millions': return (v / 1e6).toFixed(2) + 'M';
    default: return Math.round(v).toLocaleString('en-US');
  }
}
const clockLabel = minutes => {
  const h = Math.floor(minutes / 60), m = minutes % 60;
  return `${h % 12 || 12}:${String(m).padStart(2, '0')} ${h >= 12 ? 'PM' : 'AM'}`;
};

async function getJSON(url) {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`${url}: ${res.status}`);
  return res.json();
}

// ======================================================================
// Text motion
// ======================================================================
const splits = new Map();
function splitTitles() {
  if (!HAS_GSAP || !window.SplitText || REDUCE) return;
  for (const s of slides) {
    const h = s.querySelector('h1, h2');
    if (h) splits.set(s, SplitText.create(h, {type: 'words', mask: 'words', wordsClass: 'w'}));
  }
}

function animateIn(slide, dir, delay) {
  slide.classList.add('is-active');
  slide.removeAttribute('aria-hidden');
  if (!HAS_GSAP || REDUCE) return;
  const kids = [...slide.children];
  gsap.killTweensOf(kids);
  gsap.set(kids, {autoAlpha: 1, y: 0});
  const label = kids.filter(k => k.classList.contains('label'));
  const title = kids.filter(k => /^H[12]$/.test(k.tagName));
  const rest = kids.filter(k => !label.includes(k) && !title.includes(k));
  const words = splits.get(slide)?.words || [];
  const tl = gsap.timeline({delay});
  if (label.length) tl.from(label, {autoAlpha: 0, x: -14, duration: .6, ease: 'power3.out'}, 0);
  if (words.length) tl.fromTo(words, {yPercent: dir >= 0 ? 112 : -112}, {yPercent: 0, duration: 1, ease: 'expo.out', stagger: .045}, .05);
  else if (title.length) tl.from(title, {autoAlpha: 0, y: 24 * dir, duration: .8, ease: 'power3.out'}, .05);
  if (rest.length) tl.from(rest, {autoAlpha: 0, y: 20 * (dir >= 0 ? 1 : -1), duration: .75, ease: 'power3.out', stagger: .07}, .28);
  for (const list of slide.querySelectorAll('.checks, .limits, .stats')) {
    tl.from(list.children, {autoAlpha: 0, x: -12, duration: .55, ease: 'power2.out', stagger: .08}, .45);
  }
}

function animateOut(slide, dir) {
  slide.setAttribute('aria-hidden', 'true');
  if (!HAS_GSAP || REDUCE) { slide.classList.remove('is-active'); return; }
  const kids = [...slide.children];
  gsap.killTweensOf(kids);
  gsap.to(kids, {autoAlpha: 0, y: -18 * dir, duration: .34, ease: 'power2.in', stagger: .02,
    onComplete: () => { if (slides[current] !== slide) slide.classList.remove('is-active'); }});
}

function countUp(slide) {
  for (const node of slide.querySelectorAll('[data-count]')) {
    const target = numbers ? pick(numbers, node.dataset.count) : null;
    if (target == null) continue;
    const how = node.dataset.fmt;
    if (!HAS_GSAP || REDUCE) { node.textContent = fmt(target, how); continue; }
    const o = {v: 0};
    gsap.killTweensOf(node);
    gsap.to(o, {v: target, duration: 1.8, delay: .35, ease: 'power3.out', overwrite: true,
      onUpdate: () => { node.textContent = fmt(o.v, how); }, onComplete: () => { node.textContent = fmt(target, how); }});
  }
}

function bindNumbers() {
  for (const node of document.querySelectorAll('[data-bind], [data-count]')) {
    const value = pick(numbers, node.dataset.bind || node.dataset.count);
    const text = fmt(value, node.dataset.fmt);
    if (text != null) node.textContent = text;
  }
}

// ======================================================================
// Deck: wheel, keys, swipe, dots, pager, #slide-n
// ======================================================================
const dots = slides.map((s, i) => {
  const b = el('button');
  b.type = 'button';
  b.setAttribute('aria-label', `Slide ${i + 1}: ${s.dataset.title}`);
  b.addEventListener('click', () => go(i));
  $('dots').append(b);
  return b;
});
$('prev').addEventListener('click', () => go(current - 1));
$('next').addEventListener('click', () => go(current + 1));

function go(i) {
  i = Math.max(0, Math.min(N - 1, i));
  if (i === current) return;
  const dir = i > current ? 1 : -1;
  const first = current < 0;
  if (!first) animateOut(slides[current], dir);
  current = i;
  const slide = slides[i];
  for (const [k, s] of slides.entries()) if (k !== i && !s.classList.contains('is-active')) s.setAttribute('aria-hidden', 'true');
  animateIn(slide, first ? 1 : dir, first ? .2 : .3);
  countUp(slide);
  dots.forEach((d, k) => (k === i ? d.setAttribute('aria-current', 'step') : d.removeAttribute('aria-current')));
  $('count').replaceChildren(el('b', null, String(i + 1)), document.createTextNode(` / ${N}`));
  $('prev').disabled = i === 0;
  $('next').disabled = i === N - 1;
  $('progress').style.width = `${(i / (N - 1)) * 100}%`;
  document.body.classList.toggle('wide-text', slide.classList.contains('wide'));
  if (location.hash !== `#slide-${i + 1}`) history.replaceState(null, '', `#slide-${i + 1}`);
  scene(slide.dataset.scene, dir, first);
}

const fromHash = () => { const m = /^#slide-(\d+)$/.exec(location.hash); return m ? Math.max(0, Math.min(N - 1, +m[1] - 1)) : 0; };
addEventListener('hashchange', () => go(fromHash()));

// One gesture, one slide. Trackpads keep sending wheel events after a flick, so every event
// during the lock pushes it a little further; the next slide needs a pause first.
let wheelLock = 0, wheelSum = 0, wheelLast = 0;
addEventListener('wheel', e => {
  if (e.ctrlKey) return;  // pinch zoom
  e.preventDefault();
  const now = performance.now();
  if (now < wheelLock) { wheelLock = Math.max(wheelLock, now + 180); return; }
  if (now - wheelLast > 250) wheelSum = 0;
  wheelLast = now;
  const d = Math.abs(e.deltaY) >= Math.abs(e.deltaX) ? e.deltaY : e.deltaX;
  wheelSum += e.deltaMode === 1 ? d * 30 : d;
  if (Math.abs(wheelSum) < 28) return;
  const step = wheelSum > 0 ? 1 : -1;
  wheelSum = 0;
  wheelLock = now + 850;
  go(current + step);
}, {passive: false});

addEventListener('keydown', e => {
  if (e.altKey || e.ctrlKey || e.metaKey) return;
  const onControl = e.target.closest && e.target.closest('a, button, input, select, textarea');
  const k = e.key;
  if (k === 'ArrowDown' || k === 'ArrowRight' || k === 'PageDown' || (k === ' ' && !onControl && !e.shiftKey)) { e.preventDefault(); go(current + 1); }
  else if (k === 'ArrowUp' || k === 'ArrowLeft' || k === 'PageUp' || (k === ' ' && !onControl && e.shiftKey)) { e.preventDefault(); go(current - 1); }
  else if (k === 'Home') { e.preventDefault(); go(0); }
  else if (k === 'End') { e.preventDefault(); go(N - 1); }
  else if (k === 'f' || k === 'F') toggleFullscreen();
});

let touch = null;
addEventListener('touchstart', e => {
  if (e.touches.length !== 1 || e.target.closest('.panel')) { touch = null; return; }
  touch = {x: e.touches[0].clientX, y: e.touches[0].clientY, t: performance.now()};
}, {passive: true});
addEventListener('touchend', e => {
  if (!touch) return;
  const t = e.changedTouches[0], dx = t.clientX - touch.x, dy = t.clientY - touch.y;
  touch = null;
  if (Math.max(Math.abs(dx), Math.abs(dy)) < 45) return;
  if (Math.abs(dy) >= Math.abs(dx)) go(current + (dy < 0 ? 1 : -1));
  else go(current + (dx < 0 ? 1 : -1));
}, {passive: true});

function toggleFullscreen() {
  if (document.fullscreenElement) document.exitFullscreen?.();
  else document.documentElement.requestFullscreen?.().catch(() => {});
}
$('fullscreen').addEventListener('click', toggleFullscreen);

// ======================================================================
// Tooltip
// ======================================================================
const tip = $('tip');
function showTip(lines, x, y, owner = '') {
  tip.replaceChildren(...lines.map(([text, cls]) => el('div', cls, text)));
  tip.dataset.owner = owner;  // 'stop' when the map shows it, so leaving a stop does not hide a chart's tooltip
  tip.classList.add('on');
  const w = tip.offsetWidth, h = tip.offsetHeight;
  // Below and right of the pointer; flip to the other side rather than cover the pointer at an edge.
  const left = x + 14 + w > innerWidth - 10 ? x - 14 - w : x + 14;
  const top = y + 14 + h > innerHeight - 10 ? y - 14 - h : y + 14;
  tip.style.left = `${Math.max(10, Math.min(innerWidth - w - 10, left))}px`;
  tip.style.top = `${Math.max(10, Math.min(innerHeight - h - 10, top))}px`;
}
const hideTip = () => tip.classList.remove('on');
function hover(target, lines) {
  target.addEventListener('pointermove', e => showTip(lines(), e.clientX, e.clientY));
  target.addEventListener('pointerleave', hideTip);
  target.addEventListener('focus', () => { const r = target.getBoundingClientRect(); showTip(lines(), r.right, r.top); });
  target.addEventListener('blur', hideTip);
}

// ======================================================================
// Legend
// ======================================================================
const LEGENDS = {
  us: [['dot', C.key, 'One of 30 downtowns with shade data']],
  route: [['title', 'Route: share of each street in direct sun (sunny parts glow)'], ['ramp', 'All shade', 'All sun'], ['glow', 'Ground in direct sun at 3 PM']],
  route2: [['title', 'Route: share of each street in direct sun (sunny parts glow)'], ['ramp', 'All shade', 'All sun'],
           ['dash', 'Fastest route'], ['line', 'Route with 1.8 extra minutes']],
  data: [['title', 'Building height'], ['heights', '0 m', '200 m and up'], ['block', C.tree, 'Tree crowns from LiDAR, at their measured height']],
  model: [['glow', 'Ground in direct sun'], ['block', '#24180f', 'Shade from a building or a tree']],
  stops: [['title', 'Circle area: rider-minutes waiting in direct sun, hour by hour'],
          ['dot', C.markSun, 'Stop with no City shelter'], ['ring', C.markSun, 'Stop with a City shelter (roof not in the model)']],
};
function setLegend(name) {
  const box = $('legend');
  const spec = LEGENDS[name];
  if (!spec) { box.classList.remove('on'); return; }
  box.replaceChildren(...spec.map(([kind, a, b]) => {
    if (kind === 'title') return el('div', 'row', a);
    const row = el('div', 'row');
    if (kind === 'ramp' || kind === 'heights') {
      const wrap = el('div');
      const ramp = el('div', 'ramp');
      if (kind === 'heights') ramp.style.background = 'linear-gradient(90deg, #2f221a, #4a3527 5%, #7a5539 15%, #c58a5a 40%, #ffd5a0)';
      const ends = el('div', 'ends');
      ends.append(el('span', null, a), el('span', null, b));
      wrap.append(ramp, ends);
      row.append(wrap);
      return row;
    }
    const sw = el('span', 'sw');
    if (kind === 'dot') { sw.classList.add('dot'); sw.style.background = a; }
    if (kind === 'ring') { sw.classList.add('dot'); sw.style.background = 'transparent'; sw.style.border = `2px solid ${a}`; }
    if (kind === 'glow') sw.classList.add('glow');
    if (kind === 'block') { sw.style.height = '12px'; sw.style.background = a; }
    if (kind === 'line') sw.style.background = `linear-gradient(90deg, ${C.markShade}, ${C.markMid}, ${C.markSun})`;
    if (kind === 'dash') sw.style.background = `repeating-linear-gradient(90deg, ${C.ink3} 0 5px, transparent 5px 9px)`;
    row.append(sw, el('span', null, kind === 'dot' || kind === 'block' || kind === 'ring' ? b : a));
    return row;
  }));
  box.classList.add('on');
}

// ======================================================================
// Charts
// ======================================================================
function drawTradeoff() {
  const svg = $('tradeoff');
  const pts = numbers?.frontier;
  if (!pts || !pts.length) return;
  svg.replaceChildren();
  const W = 560, H = 230, L = 46, R = 540, T = 26, B = 192;
  const xMax = Math.max(10, Math.ceil(pts[pts.length - 1].extra));
  const yMax = Math.ceil(pts[0].sunMinutes / 5) * 5;
  const x = v => L + (v / xMax) * (R - L), y = v => B - (v / yMax) * (B - T);
  for (let v = 0; v <= yMax; v += 5) {
    svg.append(svgEl('line', {x1: L, x2: R, y1: y(v), y2: y(v), stroke: 'rgba(255,255,255,.08)'}));
    const t = svgEl('text', {x: L - 8, y: y(v) + 4, 'text-anchor': 'end'}); t.textContent = v; svg.append(t);
  }
  for (let v = 0; v <= xMax; v += 2) {
    const t = svgEl('text', {x: x(v), y: B + 18, 'text-anchor': 'middle'}); t.textContent = `+${v}`; svg.append(t);
  }
  const yt = svgEl('text', {x: L - 8, y: 12, 'text-anchor': 'start'}); yt.textContent = 'Minutes in direct sun'; svg.append(yt);
  const xt = svgEl('text', {x: R, y: B + 36, 'text-anchor': 'end'}); xt.textContent = 'Extra walking minutes, compared with the fastest route'; svg.append(xt);
  const d = pts.map((p, i) => `${i ? 'L' : 'M'}${x(p.extra).toFixed(1)},${y(p.sunMinutes).toFixed(1)}`).join('');
  const area = svgEl('path', {d: `${d}L${x(pts[pts.length - 1].extra)},${B}L${x(0)},${B}Z`, fill: 'url(#tradeGrad)', opacity: .9});
  const defs = svgEl('defs');
  const grad = svgEl('linearGradient', {id: 'tradeGrad', x1: 0, x2: 0, y1: 0, y2: 1});
  grad.append(svgEl('stop', {offset: '0%', 'stop-color': C.sun, 'stop-opacity': .28}), svgEl('stop', {offset: '100%', 'stop-color': C.sun, 'stop-opacity': 0}));
  defs.append(grad);
  const line = svgEl('path', {d, fill: 'none', stroke: C.key, 'stroke-width': 2.5, 'stroke-linejoin': 'round'});
  svg.append(defs, area, line);
  const fast = pts[0];
  const half = pts.findIndex((q, k) => k > 0 && q.sunMinutes <= fast.sunMinutes / 2);
  const groups = pts.map((p, i) => {
    const g = svgEl('g', {tabindex: 0, role: 'img', 'aria-label': `${p.minutes} minute walk with ${p.sunMinutes} minutes in direct sun`});
    const best = i === half;
    const cx = x(p.extra), cy = y(p.sunMinutes);
    if (best) g.append(svgEl('circle', {cx, cy, r: 11, fill: 'none', stroke: C.key, 'stroke-opacity': .5, 'stroke-width': 1.5, class: 'ring'}));
    g.append(svgEl('circle', {cx, cy, r: best ? 6 : 4.5, fill: i === 0 ? C.sun : best ? C.key : C.ink2, stroke: C.bg, 'stroke-width': 2}));
    const flat = i > 0 && i < pts.length - 1 ? pts[i + 1].sunMinutes > p.sunMinutes - 2 : i === pts.length - 1;
    const pos = i === 0 ? [cx + 10, cy + 4, 'start'] : best ? [cx + 12, cy + 22, 'start'] : flat ? [cx, cy - 12, 'middle'] : [cx + 8, cy - 8, 'start'];
    const label = svgEl('text', {x: pos[0], y: pos[1], 'text-anchor': pos[2]});
    label.style.fill = best || i === 0 ? C.ink : C.ink3;
    label.textContent = i === 0 ? `Fastest route: ${p.sunMinutes} min in sun` : best ? `+${p.extra} min: ${p.sunMinutes} min in sun` : `${p.sunMinutes}`;
    g.append(label, svgEl('circle', {cx, cy, r: 16, fill: 'transparent'}));
    hover(g, () => [[i === 0 ? 'Fastest route' : `${p.extra} extra minutes`, 'muted'],
      [`${p.minutes} min walk, ${p.sunMinutes} min in direct sun`],
      [`${Math.round((p.sunMinutes / p.minutes) * 100)}% of the walk in sun`, 'muted']]);
    svg.append(g);
    return g;
  });
  if (!HAS_GSAP || REDUCE) return;
  const len = line.getTotalLength();
  gsap.set(line, {strokeDasharray: len, strokeDashoffset: len});
  svg._play = () => {
    const tl = gsap.timeline();
    tl.fromTo(line, {strokeDashoffset: len}, {strokeDashoffset: 0, duration: 1.4, ease: 'power2.inOut'}, .5);
    tl.fromTo(area, {opacity: 0}, {opacity: .9, duration: 1}, .9);
    tl.fromTo(groups, {opacity: 0, scale: .4, transformOrigin: '50% 50%'}, {opacity: 1, scale: 1, duration: .5, ease: 'back.out(2.4)', stagger: .2}, .6);
  };
}

function drawDumbbell() {
  const svg = $('dumbbell');
  const cities = (numbers?.cities || []).filter(c => c.sun != null && c.sunBuildings != null).sort((a, b) => b.sun - a.sun);
  if (!cities.length) return;
  svg.replaceChildren();
  const W = 560, row = 15, T = 26, L = 118, R = 548, H = T + cities.length * row + 6;
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
  const x = v => L + v * (R - L);
  for (const v of [0, .25, .5, .75, 1]) {
    svg.append(svgEl('line', {x1: x(v), x2: x(v), y1: T - 6, y2: H - 4, stroke: 'rgba(255,255,255,.07)'}));
    const t = svgEl('text', {x: x(v), y: T - 12, 'text-anchor': 'middle'}); t.textContent = `${v * 100}%`; svg.append(t);
  }
  const med = numbers.median || {};
  for (const [v, color] of [[med.sunBuildings, C.markSun], [med.sun, C.markShade]]) {
    if (v == null) continue;
    svg.append(svgEl('line', {x1: x(v), x2: x(v), y1: T - 4, y2: H - 4, stroke: color, 'stroke-opacity': .55, 'stroke-dasharray': '3 3'}));
  }
  const rows = cities.map((c, i) => {
    const cy = T + i * row + row / 2;
    const g = svgEl('g', {tabindex: 0, role: 'img',
      'aria-label': `${c.name}: ${fmt(c.sunBuildings, 'pct')} in sun with buildings only, ${fmt(c.sun, 'pct')} with trees`});
    const bg = svgEl('rect', {x: 0, y: cy - row / 2, width: W, height: row, fill: 'transparent', rx: 4});
    const name = svgEl('text', {x: L - 10, y: cy + 4, 'text-anchor': 'end', class: 'cityname'});
    name.textContent = c.name;
    if (c.slug === 'philadelphia') name.setAttribute('font-weight', '700');
    const link = svgEl('line', {x1: x(c.sun), x2: x(c.sunBuildings), y1: cy, y2: cy, stroke: 'rgba(255,255,255,.28)', 'stroke-width': 2});
    const a = svgEl('circle', {cx: x(c.sunBuildings), cy, r: 4.5, fill: C.markSun, stroke: C.bg, 'stroke-width': 1.5});
    const b = svgEl('circle', {cx: x(c.sun), cy, r: 4.5, fill: C.markShade, stroke: C.bg, 'stroke-width': 1.5});
    g.append(bg, name, link, a, b);
    hover(g, () => [[`${c.name}`], [`Buildings only: ${fmt(c.sunBuildings, 'pct1')} in sun`], [`Buildings and trees: ${fmt(c.sun, 'pct1')}`],
      [`Trees take ${((c.sunBuildings - c.sun) * 100).toFixed(1)} points of sidewalk out of the sun`, 'muted']]);
    g.addEventListener('pointerenter', () => bg.setAttribute('fill', 'rgba(255,255,255,.05)'));
    g.addEventListener('pointerleave', () => bg.setAttribute('fill', 'transparent'));
    svg.append(g);
    return {c, link, b};
  });
  if (!HAS_GSAP || REDUCE) return;
  svg._play = () => {
    rows.forEach(({c, link, b}, i) => {
      gsap.fromTo(b, {attr: {cx: x(c.sunBuildings)}}, {attr: {cx: x(c.sun)}, duration: 1.1, delay: .35 + i * .025, ease: 'power3.inOut'});
      gsap.fromTo(link, {attr: {x1: x(c.sunBuildings)}}, {attr: {x1: x(c.sun)}, duration: 1.1, delay: .35 + i * .025, ease: 'power3.inOut'});
    });
  };
}

function drawSensitivity() {
  const svg = $('sensitivity');
  const rows = numbers?.sensitivity;
  if (!rows || !rows.length) return;
  svg.replaceChildren();
  const W = 560, row = 30, T = 30, L = 196, R = 488, H = T + rows.length * row + 8;
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
  const lo = Math.min(-5, ...rows.map(r => r.lo)), hi = Math.max(5, ...rows.map(r => r.hi));
  const x = v => L + ((v - lo) / (hi - lo)) * (R - L);
  const ticks = [];
  for (let v = Math.ceil(lo / 10) * 10; v <= hi; v += 10) ticks.push(v);
  for (const v of ticks) {
    svg.append(svgEl('line', {x1: x(v), x2: x(v), y1: T - 8, y2: H - 4, stroke: v === 0 ? 'rgba(255,255,255,.35)' : 'rgba(255,255,255,.07)'}));
    const t = svgEl('text', {x: x(v), y: T - 14, 'text-anchor': 'middle'}); t.textContent = v > 0 ? `+${v}` : `${v}`; svg.append(t);
  }
  const bars = rows.map((r, i) => {
    const cy = T + i * row + row / 2;
    const g = svgEl('g', {tabindex: 0, role: 'img', 'aria-label': `${r.label}: median change ${fmt(r.median, 'signed1')} points`});
    if (r.reference) svg.append(svgEl('line', {x1: 8, x2: W - 8, y1: cy - row / 2, y2: cy - row / 2, stroke: 'rgba(255,255,255,.1)'}));
    const name = svgEl('text', {x: L - 12, y: cy + 4, 'text-anchor': 'end', class: 'cityname'}); name.textContent = r.label;
    const color = r.median < 0 ? C.markShade : C.markSun;
    const x0 = x(Math.min(0, r.median)), w = Math.abs(x(r.median) - x(0));
    const whisker = svgEl('line', {x1: x(r.lo), x2: x(r.hi), y1: cy, y2: cy, stroke: 'rgba(255,255,255,.45)', 'stroke-width': 1.2});
    const bar = svgEl('rect', {x: x0, y: cy - 7, width: Math.max(1.5, w), height: 14, rx: 3, fill: color, 'fill-opacity': r.reference ? .55 : .9});
    const val = svgEl('text', {x: x(Math.max(0, r.hi, r.median)) + 8, y: cy + 4, 'text-anchor': 'start'});
    val.style.fill = C.ink2;
    val.textContent = `${fmt(r.median, 'signed1')} pts`;
    g.append(svgEl('rect', {x: 0, y: cy - row / 2, width: W, height: row, fill: 'transparent'}), name, bar, whisker, val);
    hover(g, () => [[r.label], [`Median change: ${fmt(r.median, 'signed1')} points of sidewalk in sun`],
      [`Range across the 30 downtowns: ${fmt(r.lo, 'signed1')} to ${fmt(r.hi, 'signed1')}`, 'muted']]);
    svg.append(g);
    return {bar, r, x0, w};
  });
  const note = svgEl('text', {x: L, y: H + 2}); note.textContent = `Bar: median of ${rows[0].cities} downtowns. Line: lowest to highest city.`;
  svg.setAttribute('viewBox', `0 0 ${W} ${H + 10}`);
  svg.append(note);
  if (!HAS_GSAP || REDUCE) return;
  svg._play = () => bars.forEach(({bar, r, w}, i) => {
    const zero = x(0);
    gsap.fromTo(bar, {attr: {x: zero, width: 0}}, {attr: {x: r.median < 0 ? zero - w : zero, width: Math.max(1.5, w)}, duration: .9, delay: .3 + i * .06, ease: 'power3.out'});
  });
}

// Waiting at all bus and trolley stops by hour: in direct sun (bottom) and in shade (top).
const hourLabel = h => `${h % 12 || 12} ${h < 12 ? 'AM' : 'PM'}`;
function drawStopHours() {
  const svg = $('stopHours');
  const rows = numbers?.stops?.hourly;
  if (!svg || !rows || !rows.length) return;
  svg.replaceChildren();
  const W = 560, L = 34, R = 556, T = 34, B = 170, H = 196;
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
  const max = Math.ceil(Math.max(...rows.map(r => r.waiting)) / 10000) * 10000;
  const y = v => B - (v / max) * (B - T);
  for (let v = 0; v <= max; v += 10000) {
    svg.append(svgEl('line', {x1: L, x2: R, y1: y(v), y2: y(v), stroke: v ? 'rgba(255,255,255,.07)' : 'rgba(255,255,255,.22)'}));
    const t = svgEl('text', {x: L - 7, y: y(v) + 5, 'text-anchor': 'end'}); t.textContent = v ? `${v / 1000}k` : '0'; svg.append(t);
  }
  const key = (x, color, label) => {
    svg.append(svgEl('rect', {x, y: 5, width: 11, height: 11, rx: 2, fill: color}));
    const t = svgEl('text', {x: x + 17, y: 15}); t.textContent = label; t.style.fill = C.ink2; svg.append(t);
  };
  key(L, C.markSun, 'Rider-minutes in direct sun');
  key(L + 232, C.markShade, 'In shade, or dark');
  const bw = (R - L) / rows.length;
  const bars = rows.map((r, i) => {
    const x = L + i * bw + 3, w = bw - 6;
    const g = svgEl('g', {tabindex: 0, role: 'img',
      'aria-label': `${hourLabel(r.hour)}: ${fmt(r.waiting)} rider-minutes of waiting, ${fmt(r.inSun)} in direct sun`});
    const ySun = y(r.inSun), yAll = y(r.waiting);
    const sun = svgEl('rect', {x, width: w, y: ySun, height: Math.max(0, B - ySun), rx: 2, fill: C.markSun});
    const shade = svgEl('rect', {x, width: w, y: yAll, height: Math.max(0, ySun - yAll - 2), rx: 2, fill: C.markShade});
    g.append(svgEl('rect', {x: x - 3, y: T - 6, width: bw, height: B - T + 6, fill: 'transparent'}), shade, sun);
    if (r.hour % 3 === 0) {
      const t = svgEl('text', {x: x + w / 2, y: B + 19, 'text-anchor': 'middle'});
      t.textContent = `${r.hour % 12 || 12}${r.hour < 12 ? 'a' : 'p'}`;
      svg.append(t);
    }
    g.addEventListener('pointerenter', () => svg.onHour?.(r.hour));
    g.addEventListener('focus', () => svg.onHour?.(r.hour));
    g.addEventListener('blur', () => svg.onHourEnd?.());
    hover(g, () => [[`${hourLabel(r.hour)} departures`], [`${fmt(r.waiting)} rider-minutes of waiting`],
      [`${fmt(r.inSun)} in direct sun (${fmt(r.inSun / r.waiting, 'pct')})`],
      [`Buildings only, no trees: ${fmt(r.inSunBuildings / r.waiting, 'pct')} in sun`, 'muted']]);
    svg.append(g);
    return {g, sun, shade, r, ySun, yAll};
  });
  svg._hour = h => bars.forEach(({g, r}) => { g.style.opacity = h == null || r.hour === h ? 1 : .5; });
  svg.addEventListener('pointerleave', () => svg.onHourEnd?.());
  if (!HAS_GSAP || REDUCE) return;
  svg._play = () => bars.forEach(({sun, shade, ySun, yAll}, i) => {
    const d = {duration: .8, delay: .3 + i * .035, ease: 'power3.out', overwrite: true};
    gsap.fromTo(sun, {attr: {y: B, height: 0}}, {...d, attr: {y: ySun, height: Math.max(0, B - ySun)}});
    gsap.fromTo(shade, {attr: {y: ySun - 2, height: 0}}, {...d, attr: {y: yAll, height: Math.max(0, ySun - yAll - 2)}});
  });
}

const playChart = id => { const svg = $(id); if (svg && svg._play) svg._play(); };

// ======================================================================
// Map
// ======================================================================
const US_BOUNDS = [[-124.8, 24.4], [-66.9, 49.4]];
const PHILLY = {hall: [-75.1636, 39.9524], rittenhouse: [-75.1719, 39.9495]};
const zfade = (z0, v0, z1, v1) => ['interpolate', ['linear'], ['zoom'], z0, v0, z1, v1];
let map = null, mapState = {us: false, city: false}, routes = {}, shade = null, markers = [], cityProxies = [], stopsData = null;
let orbitOn = false, sunTimer = 0, sunPlaying = false, routeTween = null, lastScene = null;

const SCENES = {
  'us': {camera: 'us', legend: 'us', glow: 'soft'},
  'us-heat': {camera: 'us', legend: 'us', glow: 'hot'},
  'route-fast': {camera: 'route', legend: 'route', sun: .42, route: 'fast', markers: true},
  'route-tradeoff': {camera: 'route2', legend: 'route2', sun: .34, route: 'both', markers: true, chart: 'tradeoff'},
  'cities': {camera: 'us', panel: 'panelCities', glow: 'soft', chart: 'dumbbell'},
  'stops': {camera: 'stops', legend: 'stops', clock: true, stops: true, chart: 'stopHours', dim: true, trees: .1},
  'data': {camera: 'data', legend: 'data', heights: true, trees3d: true, orbit: true},
  'model': {camera: 'model', legend: 'model', sun: .7, play: true, clock: true, trees: .16},
  'checks': {camera: 'checks', panel: 'panelChecks', sun: .15, orbit: true, chart: 'sensitivity', dim: true, trees: .14},
  'limits': {camera: 'limits', trees3d: true, sun: .45, orbit: true},
  'end': {camera: 'us', legend: 'us', glow: 'soft'},
};

function padding() {
  const slide = slides[current];
  if (!slide) return {top: 60, bottom: 60, left: 60, right: 60};
  const r = slide.getBoundingClientRect();
  if (isPhone()) return {top: 70, left: 16, right: 16, bottom: Math.max(60, innerHeight - r.top + 8)};
  const gap = slide.classList.contains('wide') ? 100 : 36;
  return {top: 80, bottom: 70, left: Math.min(innerWidth * .62, Math.max(r.right + gap, innerWidth * .48)), right: 90};
}

function routeBounds(keys) {
  let w = 180, s = 90, e = -180, n = -90;
  for (const k of keys) for (const p of routes[k]?.parts || []) for (const [x, y] of p.c) { w = Math.min(w, x); e = Math.max(e, x); s = Math.min(s, y); n = Math.max(n, y); }
  return [[w, s], [e, n]];
}

// Web Mercator at zoom 0, 512 px world (MapLibre's tile size).
const merc = ([lon, lat]) => {
  const sin = Math.sin(lat * Math.PI / 180);
  return [(lon + 180) / 360 * 512, (.5 - Math.log((1 + sin) / (1 - sin)) / (4 * Math.PI)) * 512];
};
const unmerc = ([x, y]) => [x / 512 * 360 - 180, Math.atan(Math.sinh(Math.PI * (1 - 2 * y / 512))) * 180 / Math.PI];

// Zoom and center that fit `bounds` inside the padded part of the map at a given bearing.
// (map.cameraForBounds also adds the map's current padding, which flyTo keeps, so it would count twice.)
function fitView(bounds, bearing, pad) {
  const [[w, s], [e, n]] = bounds;
  const pts = [[w, s], [e, s], [e, n], [w, n]].map(merc);
  const b = bearing * Math.PI / 180;
  const rx = pts.map(([x, y]) => x * Math.cos(b) + y * Math.sin(b)), ry = pts.map(([x, y]) => -x * Math.sin(b) + y * Math.cos(b));
  const bw = Math.max(...rx) - Math.min(...rx), bh = Math.max(...ry) - Math.min(...ry);
  const box = map.getContainer();
  const W = Math.max(80, box.clientWidth - pad.left - pad.right), H = Math.max(80, box.clientHeight - pad.top - pad.bottom);
  const [x0, y0] = merc([w, n]), [x1, y1] = merc([e, s]);
  return {center: unmerc([(x0 + x1) / 2, (y0 + y1) / 2]), zoom: Math.log2(Math.min(W / bw, H / bh)), bearing, padding: pad};
}

function camera(name) {
  const pad = padding();
  const fit = (bounds, bearing, extra = {}) => ({...fitView(bounds, bearing, pad), ...extra});
  switch (name) {
    case 'us': return fit(US_BOUNDS, 0, {pitch: 0});
    case 'route': { const c = fit(routeBounds(['fastest', 'extra2']), 24); return {...c, zoom: c.zoom - .35, pitch: 52}; }
    case 'route2': { const c = fit(routeBounds(['fastest', 'extra2']), 16); return {...c, zoom: c.zoom - .25, pitch: 44}; }
    case 'data': return {center: PHILLY.hall, zoom: isPhone() ? 14.6 : 15.05, pitch: 60, bearing: -28, padding: pad};
    case 'model': { const c = fit(routeBounds(['fastest']), 20); return {...c, zoom: c.zoom - .15, pitch: 38}; }
    case 'checks': return {center: PHILLY.hall, zoom: 14.6, pitch: 55, bearing: 40, padding: pad};
    case 'limits': return {center: PHILLY.rittenhouse, zoom: isPhone() ? 14.6 : 15.1, pitch: 50, bearing: 30, padding: pad};
    case 'stops': return fit(stopsData?.bounds || [[-75.2274, 39.9138], [-75.136, 39.9675]], 0, {pitch: 0});
  }
  return null;
}

function initMap() {
  if (typeof maplibregl === 'undefined') return;
  map = new maplibregl.Map({
    container: 'map',
    style: {version: 8, sources: {}, layers: [{id: 'bg', type: 'background', paint: {'background-color': C.bg}}], transition: {duration: 900, delay: 0}},
    bounds: US_BOUNDS, fitBoundsOptions: {padding: 40},
    interactive: false, attributionControl: false, renderWorldCopies: false, fadeDuration: 0, maxPitch: 70,
    canvasContextAttributes: {antialias: true},
  });
  const loaded = new Promise(res => map.on('load', res));
  const usP = getJSON('story/us.json');
  const routesP = getJSON('story/routes.json');
  const phillyP = getJSON('story/philly.json');
  const shadeP = getJSON('story/shade.json');
  const stopsP = getJSON('story/stops.json').catch(err => { console.warn('stops.json', err); return null; });
  Promise.all([loaded, usP]).then(([, us]) => { addUS(us); mapState.us = true; refreshScene(); })
    .catch(err => console.warn('US layers', err));
  Promise.all([loaded, routesP, phillyP, shadeP, stopsP]).then(([, r, p, s, st]) => {
    addCity(p, s, r);
    if (st) addStops(st);
    mapState.city = true;
    $('loading').hidden = true;
    refreshScene();
    preloadFrames();
  }).catch(err => { console.warn('City layers', err); $('loading').textContent = 'The map could not load; the slides still work.'; });
  addEventListener('resize', debounce(() => { if (lastScene) moveCamera(lastScene, true); }, 180));
}

function addUS(us) {
  map.addSource('states', {type: 'geojson', data: us.states});
  map.addLayer({id: 'states-fill', type: 'fill', source: 'states', paint: {'fill-color': '#1d140e', 'fill-opacity': zfade(5, 1, 8.5, 0)}});
  map.addLayer({id: 'states-line', type: 'line', source: 'states', paint: {'line-color': '#f3c7a3', 'line-opacity': zfade(5, .2, 8.5, 0), 'line-width': .7}});
  map.addSource('cities', {type: 'geojson', data: us.cities, promoteId: 'slug'});
  const r = ['coalesce', ['feature-state', 'r'], 0];
  map.addLayer({id: 'cities-glow', type: 'circle', source: 'cities', paint: {
    'circle-radius': ['*', r, 16], 'circle-color': C.sun, 'circle-blur': 1, 'circle-opacity': zfade(6, .55, 9, 0),
    'circle-radius-transition': {duration: 0}}});
  map.addLayer({id: 'cities', type: 'circle', source: 'cities', paint: {
    'circle-radius': ['*', ['min', r, 1.2], 4.2], 'circle-color': C.key, 'circle-stroke-color': C.bg, 'circle-stroke-width': 1.4,
    'circle-opacity': zfade(6, 1, 9, 0), 'circle-stroke-opacity': zfade(6, 1, 9, 0), 'circle-radius-transition': {duration: 0}}});
  cityProxies = us.cities.features.map(f => ({id: f.properties.slug, r: 0}));
}

function setCityRadius() {
  for (const p of cityProxies) map.setFeatureState({source: 'cities', id: p.id}, {r: p.r});
}

function citiesGlow(kind) {
  if (!mapState.us || !cityProxies.length) return;
  if (!HAS_GSAP || REDUCE) { cityProxies.forEach(p => { p.r = 1; }); setCityRadius(); return; }
  gsap.killTweensOf(cityProxies);
  const grown = cityProxies.every(p => p.r > .9);
  if (kind === 'hot') {
    gsap.to(cityProxies, {r: 1.6, duration: 1.1, ease: 'sine.inOut', stagger: {each: .03, from: 'random'}, yoyo: true, repeat: -1, onUpdate: setCityRadius});
  } else if (!grown) {
    gsap.fromTo(cityProxies, {r: 0}, {r: 1, duration: .8, ease: 'back.out(3)', stagger: {each: .05, from: 'random'}, delay: .4, onUpdate: setCityRadius});
  } else {
    gsap.to(cityProxies, {r: 1, duration: .6, ease: 'power2.out', onUpdate: setCityRadius});
  }
}

function unpackRings(list, origin, q) {
  const [ox, oy] = origin;
  const features = [];
  for (const r of list) {
    const n = r[1];
    let x = 0, y = 0;
    const ring = new Array(n);
    for (let i = 0; i < n; i++) { x += r[2 + 2 * i]; y += r[3 + 2 * i]; ring[i] = [ox + x / q, oy + y / q]; }
    if (ring[0][0] !== ring[n - 1][0] || ring[0][1] !== ring[n - 1][1]) ring.push(ring[0]);
    features.push({type: 'Feature', properties: {h: r[0] / 10}, geometry: {type: 'Polygon', coordinates: [ring]}});
  }
  return {type: 'FeatureCollection', features};
}

function addCity(philly, shadeInfo, routeData) {
  shade = shadeInfo;
  const {origin, q} = philly;
  const lines = [];
  const s = philly.streets;
  for (let i = 0; i < s.length; i += 4) lines.push([[origin[0] + s[i] / q, origin[1] + s[i + 1] / q], [origin[0] + s[i + 2] / q, origin[1] + s[i + 3] / q]]);
  map.addSource('streets', {type: 'geojson', data: {type: 'Feature', properties: {}, geometry: {type: 'MultiLineString', coordinates: lines}}});
  map.addSource('buildings', {type: 'geojson', data: unpackRings(philly.buildings, origin, q)});
  map.addSource('trees', {type: 'geojson', data: unpackRings(philly.trees, origin, q)});
  sunCanvas = document.createElement('canvas');
  [sunCanvas.width, sunCanvas.height] = shade.size;
  feather = featherMask(shade.size[0], shade.size[1], 160);
  map.addSource('sun', {type: 'canvas', canvas: sunCanvas, coordinates: shade.corners, animate: false});

  const cityIn = v => zfade(11, 0, 12.8, v);
  map.addLayer({id: 'streets', type: 'line', source: 'streets', paint: {'line-color': C.ink, 'line-opacity': cityIn(.11),
    'line-width': ['interpolate', ['linear'], ['zoom'], 13, .4, 16, 1.4]}});
  map.addLayer({id: 'sun', type: 'raster', source: 'sun', paint: {'raster-opacity': 0, 'raster-fade-duration': 0, 'raster-opacity-transition': {duration: 900}}});
  map.addLayer({id: 'trees', type: 'fill', source: 'trees', paint: {'fill-color': C.tree, 'fill-opacity': cityIn(.42)}});
  map.addLayer({id: 'trees-3d', type: 'fill-extrusion', source: 'trees', paint: {'fill-extrusion-color': C.tree,
    'fill-extrusion-base': ['*', ['get', 'h'], .38], 'fill-extrusion-height': ['get', 'h'], 'fill-extrusion-opacity': 0}});
  map.addLayer({id: 'buildings', type: 'fill-extrusion', source: 'buildings', paint: {
    'fill-extrusion-color': ['interpolate', ['linear'], ['get', 'h'], 0, '#2a1e16', 40, '#3b2b20', 150, '#56402f'],
    'fill-extrusion-height': ['get', 'h'], 'fill-extrusion-opacity': cityIn(1), 'fill-extrusion-vertical-gradient': true}});
  map.addLayer({id: 'buildings-height', type: 'fill-extrusion', source: 'buildings', paint: {
    'fill-extrusion-color': ['interpolate', ['linear'], ['get', 'h'], 0, '#2f221a', 10, '#4a3527', 30, '#7a5539', 80, '#c58a5a', 200, '#ffd5a0'],
    'fill-extrusion-height': ['get', 'h'], 'fill-extrusion-opacity': 0, 'fill-extrusion-vertical-gradient': true}});

  routes = {fastest: prepRoute(routeData.routes.fastest), extra2: prepRoute(routeData.routes.extra2)};
  const empty = {type: 'FeatureCollection', features: []};
  for (const key of ['fastest', 'extra2']) {
    map.addSource(`route-${key}`, {type: 'geojson', data: empty});
    // Sunny stretches glow and run wider, so where the sun is reads at a glance (color is in the legend too).
    map.addLayer({id: `route-${key}-glow`, type: 'line', source: `route-${key}`, layout: {'line-cap': 'round', 'line-join': 'round'},
      paint: {'line-color': SUN_RAMP, 'line-width': ['interpolate', ['linear'], ['get', 'sun'], 0, 8, 1, 22], 'line-blur': 10,
        'line-opacity': ['interpolate', ['linear'], ['get', 'sun'], 0, .18, 1, .7]}});
    map.addLayer({id: `route-${key}`, type: 'line', source: `route-${key}`, layout: {'line-cap': 'round', 'line-join': 'round'},
      paint: {'line-color': SUN_RAMP, 'line-width': ['interpolate', ['linear'], ['get', 'sun'], 0, 3, 1, 6.5], 'line-opacity': 1}});
  }
  map.addSource('route-head', {type: 'geojson', data: empty});
  map.addLayer({id: 'route-head-glow', type: 'circle', source: 'route-head', paint: {'circle-radius': 16, 'circle-color': C.ink, 'circle-blur': 1, 'circle-opacity': .5}});
  map.addLayer({id: 'route-head', type: 'circle', source: 'route-head', paint: {'circle-radius': 5, 'circle-color': C.ink, 'circle-stroke-color': C.bg, 'circle-stroke-width': 2}});

  const w = routeData.walk;
  markers = [[w.a, 'Museum of Art'], [w.b, 'Liberty Bell']].map(([ll, name]) => {
    const node = el('div', 'marker');
    node.append(el('div', 'marker-label', name));
    return new maplibregl.Marker({element: node, anchor: 'bottom'}).setLngLat(ll).addTo(map);
  });
}

// ---------- routes ----------
function prepRoute(r) {
  const kx = 111320 * Math.cos(39.95 * Math.PI / 180), ky = 111320;
  let total = 0;
  const parts = r.parts.map(p => {
    const segs = [];
    for (let i = 1; i < p.c.length; i++) segs.push(Math.hypot((p.c[i][0] - p.c[i - 1][0]) * kx, (p.c[i][1] - p.c[i - 1][1]) * ky));
    const len = segs.reduce((a, b) => a + b, 0);
    const out = {sun: p.sun, c: p.c, segs, start: total, len};
    total += len;
    return out;
  });
  return {parts, total, minutes: r.minutes, sunMinutes: r.sunMinutes};
}

function partialRoute(R, frac) {
  const upto = frac * R.total;
  const features = [];
  let head = null;
  for (const p of R.parts) {
    if (p.start >= upto) break;
    let coords = p.c;
    if (p.start + p.len > upto) {
      let need = upto - p.start;
      coords = [p.c[0]];
      for (let i = 0; i < p.segs.length; i++) {
        const s = p.segs[i];
        if (need >= s) { coords.push(p.c[i + 1]); need -= s; continue; }
        const t = s ? need / s : 0, a = p.c[i], b = p.c[i + 1];
        coords.push([a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t]);
        break;
      }
    }
    if (coords.length > 1) features.push({type: 'Feature', properties: {sun: p.sun}, geometry: {type: 'LineString', coordinates: coords}});
    head = coords[coords.length - 1];
  }
  return {lines: {type: 'FeatureCollection', features}, head};
}

function showRoute(key, frac) {
  const {lines, head} = partialRoute(routes[key], frac);
  map.getSource(`route-${key}`).setData(lines);
  const pt = head && frac < 1 ? [{type: 'Feature', properties: {}, geometry: {type: 'Point', coordinates: head}}] : [];
  map.getSource('route-head').setData({type: 'FeatureCollection', features: pt});
}

function drawRoute(key, delay) {
  if (routeTween) routeTween.kill();
  if (!HAS_GSAP || REDUCE) { showRoute(key, 1); return; }
  const o = {p: 0};
  showRoute(key, 0);
  routeTween = gsap.to(o, {p: 1, duration: 2.6, delay, ease: 'power1.inOut', onUpdate: () => showRoute(key, o.p), onComplete: () => showRoute(key, 1)});
}

function styleFastest(dim) {
  map.setPaintProperty('route-fastest', 'line-opacity', dim ? .7 : 1);
  map.setPaintProperty('route-fastest', 'line-dasharray', dim ? [1.4, 1.8] : undefined);
  map.setPaintProperty('route-fastest-glow', 'line-opacity', dim ? 0 : ['interpolate', ['linear'], ['get', 'sun'], 0, .18, 1, .7]);
}

// ---------- sun frames ----------
// Each frame is a 1-bit PNG (sunlit ground = amber, shade = transparent) drawn into a canvas
// source, with the edges of the close-up feathered so the window has no hard border.
let sunCanvas = null, feather = null, frameShown = null, frameBusy = false, frameWanted = null;
const frameBlobs = new Map();
async function frameBlob(name) {
  if (!frameBlobs.has(name)) frameBlobs.set(name, fetch(`story/shade/${name}.png`).then(r => (r.ok ? r.blob() : Promise.reject(r.status))));
  return frameBlobs.get(name);
}
async function preloadFrames() {
  for (const name of [...shade.frames].sort((a, b) => Math.abs(+a - 1500) - Math.abs(+b - 1500))) {
    try { await frameBlob(name); } catch (err) { frameBlobs.delete(name); return; }
  }
}
function featherMask(w, h, f) {
  const c = document.createElement('canvas');
  c.width = w; c.height = h;
  const g = c.getContext('2d');
  const ramp = (x0, y0, x1, y1, len) => {
    const lg = g.createLinearGradient(x0, y0, x1, y1);
    lg.addColorStop(0, 'rgba(0,0,0,0)'); lg.addColorStop(f / len, '#000'); lg.addColorStop(1 - f / len, '#000'); lg.addColorStop(1, 'rgba(0,0,0,0)');
    return lg;
  };
  g.fillStyle = ramp(0, 0, w, 0, w); g.fillRect(0, 0, w, h);
  g.globalCompositeOperation = 'destination-in';
  g.fillStyle = ramp(0, 0, 0, h, h); g.fillRect(0, 0, w, h);
  return c;
}
const frameMinutes = name => +name.slice(0, 2) * 60 + +name.slice(2);
// Show one frame; if a frame is still decoding, keep only the newest request.
async function setFrame(name) {
  const m = frameMinutes(name), first = frameMinutes(shade.frames[0]), last = frameMinutes(shade.frames[shade.frames.length - 1]);
  $('clockTime').textContent = clockLabel(m);
  $('clockBar').style.width = `${((m - first) / (last - first)) * 100}%`;
  if (name === frameShown) return;
  if (frameBusy) { frameWanted = name; return; }
  frameBusy = true;
  try {
    const bmp = await createImageBitmap(await frameBlob(name));
    const g = sunCanvas.getContext('2d');
    g.globalCompositeOperation = 'copy';
    g.drawImage(bmp, 0, 0);
    g.globalCompositeOperation = 'source-in';
    g.fillStyle = '#ffb066';
    g.fillRect(0, 0, sunCanvas.width, sunCanvas.height);
    g.globalCompositeOperation = 'destination-in';
    g.drawImage(feather, 0, 0);
    g.globalCompositeOperation = 'source-over';
    bmp.close?.();
    const src = map.getSource('sun');
    src.play();
    src.pause();  // pause() uploads the canvas once, then stops redrawing it every frame
    frameShown = name;
  } catch (err) {
    frameBlobs.delete(name);
  } finally {
    frameBusy = false;
    if (frameWanted && frameWanted !== name) { const next = frameWanted; frameWanted = null; setFrame(next); }
    else frameWanted = null;
  }
}
function playSun() {
  stopSun();
  sunPlaying = true;
  let i = Math.max(0, shade.frames.indexOf('0800'));
  let next = performance.now() + 400;
  const tick = now => {
    if (!sunPlaying) return;
    if (now >= next) {
      setFrame(shade.frames[i]);
      const end = i === shade.frames.length - 1;
      next = now + (end ? 1800 : 160);
      i = end ? 0 : i + 1;
    }
    sunTimer = requestAnimationFrame(tick);
  };
  sunTimer = requestAnimationFrame(tick);
}
function stopSun() { sunPlaying = false; cancelAnimationFrame(sunTimer); }

// ---------- orbit ----------
function startOrbit() {
  if (REDUCE) return;
  orbitOn = true;
  let last = performance.now();
  const step = now => {
    if (!orbitOn) return;
    if (!map.isMoving()) map.setBearing(map.getBearing() + Math.min(50, now - last) * .0022);
    last = now;
    requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}
const stopOrbit = () => { orbitOn = false; };

// ---------- bus stops ----------
// Circle area follows the rider-minutes waiting in direct sun at each stop in that hour; the clock
// sweeps the day in 15-minute steps, interpolating between hourly values.
const STOP_FIRST = 6 * 60, STOP_LAST = 20 * 60 + 45;
let stopsTimer = 0, stopsPlaying = false, stopHover = null, stopsMinute = 9 * 60, stopsResume = 0;
function addStops(data) {
  stopsData = data;
  const F = Object.fromEntries(data.fields.map((f, i) => [f, i]));
  const features = data.stops.map(s => {
    const props = {i: s[F.id], n: s[F.name], d: s[F.direction], r: s[F.routes], b: s[F.boardings], m: s[F.minutesInSun],
      s: s[F.shareInSun], sh: s[F.shelter]};
    s[F.byHour].forEach((v, k) => { props[`h${k}`] = v; });
    return {type: 'Feature', properties: props, geometry: {type: 'Point', coordinates: [s[F.lon], s[F.lat]]}};
  });
  map.addSource('stops-area', {type: 'geojson', data: {type: 'Feature', properties: {}, geometry: {type: 'Polygon', coordinates: data.area}}});
  map.addLayer({id: 'stops-area', type: 'line', source: 'stops-area',
    paint: {'line-color': C.ink3, 'line-width': 1, 'line-dasharray': [2, 3], 'line-opacity': 0, 'line-opacity-transition': {duration: 700}}});
  map.addSource('stops', {type: 'geojson', data: {type: 'FeatureCollection', features}, promoteId: 'i'});
  const sheltered = ['==', ['get', 'sh'], 1], lit = ['boolean', ['feature-state', 'hl'], false];
  map.addLayer({id: 'stops', type: 'circle', source: 'stops', paint: {
    'circle-radius': stopRadius(7),
    'circle-color': ['case', sheltered, 'rgba(14, 9, 6, .55)', C.markSun],
    'circle-stroke-color': ['case', lit, C.ink, sheltered, C.markSun, 'rgba(14, 9, 6, .75)'],
    'circle-stroke-width': ['case', lit, 2.5, sheltered, 1.6, .6],
    'circle-opacity': 0, 'circle-stroke-opacity': 0,
    'circle-opacity-transition': {duration: 700}, 'circle-stroke-opacity-transition': {duration: 700},
  }});
}
// Radius in pixels at the stop's value for a fractional hour index (0 = 6 AM), scaled with zoom.
function stopRadius(x) {
  const n = stopsData ? stopsData.hours.length : 15;
  let v = 0;  // x = null: an hour with no sun (before 6 AM or after 8 PM)
  if (x != null) {
    x = Math.max(0, Math.min(n - 1, x));
    const k = Math.floor(x), t = x - k, k2 = Math.min(n - 1, k + 1);
    v = t < .01 ? ['get', `h${k}`] : ['+', ['*', ['get', `h${k}`], 1 - t], ['*', ['get', `h${k2}`], t]];
  }
  const r = ['+', 1.5, ['*', .55, ['sqrt', v]]];
  return ['interpolate', ['linear'], ['zoom'], 10.5, ['*', .55, r], 12.2, r, 14, ['*', 1.8, r]];
}
function setStopsTime(m) {
  if (!map.getLayer('stops')) return;
  const x = m / 60 - 6.5, n = stopsData ? stopsData.hours.length : 15;  // hour h's value sits at h:30
  map.setPaintProperty('stops', 'circle-radius', stopRadius(x < -.5 || x > n - .5 ? null : x));
  stopsMinute = m;
  $('clockTime').textContent = clockLabel(m);
  $('clockBar').style.width = `${Math.max(0, Math.min(1, (m - STOP_FIRST) / (STOP_LAST - STOP_FIRST))) * 100}%`;
  $('stopHours')?._hour?.(Math.floor(m / 60));
}
function playStops(from = 9 * 60) {
  stopStops();
  stopsPlaying = true;
  let m = from, next = performance.now() + 300;
  const tick = now => {
    if (!stopsPlaying) return;
    if (now >= next) {
      setStopsTime(m);
      const end = m >= STOP_LAST;
      next = now + (end ? 1800 : 140);
      m = end ? STOP_FIRST : m + 15;
    }
    stopsTimer = requestAnimationFrame(tick);
  };
  stopsTimer = requestAnimationFrame(tick);
}
function stopStops() {
  stopsPlaying = false;
  cancelAnimationFrame(stopsTimer);
  clearTimeout(stopsResume);
  $('stopHours')?._hour?.(null);
}
// Hovering a bar of the hourly chart shows that hour on the map; leaving the chart resumes the day.
function linkStopHours() {
  const svg = $('stopHours');
  if (!svg) return;
  svg.onHour = h => {
    if (!lastScene?.stops || !map?.getLayer('stops')) return;
    stopStops();
    setStopsTime(h * 60 + 30);
  };
  svg.onHourEnd = () => {
    clearTimeout(stopsResume);
    if (!lastScene?.stops || REDUCE) return;
    stopsResume = setTimeout(() => {
      if (lastScene?.stops) playStops(Math.max(STOP_FIRST, Math.min(STOP_LAST, Math.round((stopsMinute - 30) / 15) * 15)));
    }, 700);
  };
}
function clearStopHover() {
  if (stopHover != null && map?.getSource('stops')) map.setFeatureState({source: 'stops', id: stopHover}, {hl: false});
  if (stopHover != null && tip.dataset.owner === 'stop') hideTip();
  stopHover = null;
}
addEventListener('pointermove', e => {
  if (!map || !lastScene?.stops || !map.getLayer('stops')) return;
  if (e.target.closest?.('.slide, .topbar, .pager, .dots, .panel')) { clearStopHover(); return; }
  const box = map.getCanvas().getBoundingClientRect();
  const x = e.clientX - box.left, y = e.clientY - box.top;
  const hits = map.queryRenderedFeatures([[x - 6, y - 6], [x + 6, y + 6]], {layers: ['stops']});
  if (!hits.length) { clearStopHover(); return; }
  let best = hits[0], bd = Infinity;
  for (const f of hits) {
    const p = map.project(f.geometry.coordinates), d = (p.x - x) ** 2 + (p.y - y) ** 2;
    if (d < bd) { bd = d; best = f; }
  }
  const id = best.properties.i;
  if (id !== stopHover) {
    clearStopHover();
    stopHover = id;
    map.setFeatureState({source: 'stops', id}, {hl: true});
  }
  const p = best.properties;
  showTip([[p.d ? `${p.n} (${p.d})` : p.n], [`Routes ${p.r} · ${fmt(p.b)} weekday boardings`],
    [`${fmt(p.m)} rider-minutes waiting in direct sun, ${fmt(p.s, 'pct')} of all waiting`],
    [p.sh ? 'City shelter: its roof is not in the shade model' : 'No City shelter', 'muted']], e.clientX, e.clientY, 'stop');
});

// ---------- scenes ----------
function moveCamera(sc, instant) {
  const cam = camera(sc.camera);
  if (!cam) return;
  if (instant || REDUCE) { map.jumpTo(cam); return; }
  const far = map.getZoom() < 9 !== cam.zoom < 9;
  map.flyTo({...cam, duration: far ? 3600 : 1800, curve: far ? 1.5 : 1.2, essential: true});
}

let sceneDir = 1, sceneFirst = true, appliedName = null;
function scene(name, dir, first) {
  const sc = SCENES[name] || {};
  for (const id of ['panelCities', 'panelChecks']) $(id).classList.toggle('on', sc.panel === id);
  document.body.classList.toggle('scene-us', (sc.camera || '').startsWith('us'));
  setLegend(sc.legend);
  $('clock').classList.toggle('on', !!sc.clock);
  document.body.classList.toggle('with-clock', !!sc.clock);  // phones: the legend makes room for the clock card
  if (sc.chart) setTimeout(() => playChart(sc.chart), first ? 200 : 150);
  hideTip();
  lastScene = sc;
  sceneDir = dir;
  sceneFirst = first;
  refreshScene();
}

function refreshScene() {
  if (!map || !lastScene) return;
  const sc = lastScene;
  const needsCity = !sc.camera.startsWith('us');
  if (!mapState.us || (needsCity && !mapState.city)) return;
  const key = slides[current].dataset.scene;
  if (appliedName === key) return;
  const prev = appliedName;
  appliedName = key;
  stopOrbit();
  stopSun();
  stopStops();
  clearStopHover();
  if (routeTween) { routeTween.kill(); routeTween = null; }
  if (sc.glow) citiesGlow(sc.glow);
  if (mapState.city) {
    const cityIn = v => zfade(11, 0, 12.8, v);
    map.setPaintProperty('buildings', 'fill-extrusion-opacity', cityIn(sc.heights ? 0 : sc.dim ? .45 : 1));
    map.setPaintProperty('buildings-height', 'fill-extrusion-opacity', sc.heights ? 1 : 0);
    map.setPaintProperty('trees', 'fill-opacity', cityIn(sc.trees3d ? 0 : sc.trees ?? .42));
    map.setPaintProperty('trees-3d', 'fill-extrusion-opacity', sc.trees3d ? .8 : 0);
    map.setPaintProperty('sun', 'raster-opacity', sc.sun || 0);
    if (!sc.play) setFrame('1500');
    markers.forEach(m => m.getElement().classList.toggle('on', !!sc.markers));
    if (map.getLayer('stops')) {
      map.setPaintProperty('stops', 'circle-opacity', sc.stops ? .92 : 0);
      map.setPaintProperty('stops', 'circle-stroke-opacity', sc.stops ? 1 : 0);
      map.setPaintProperty('stops-area', 'line-opacity', sc.stops ? .45 : 0);
      if (sc.stops) setStopsTime(REDUCE ? 13 * 60 : 9 * 60);
    }
    const flying = !REDUCE;
    if (sc.route === 'fast') {
      showRoute('extra2', 0);
      styleFastest(false);
      if (prev === 'route-tradeoff') showRoute('fastest', 1);
      else drawRoute('fastest', flying ? 1.9 : 0);
    } else if (sc.route === 'both') {
      showRoute('fastest', 1);
      styleFastest(true);
      drawRoute('extra2', flying ? .9 : 0);
    } else {
      showRoute('fastest', 0);
      showRoute('extra2', 0);
    }
  }
  if (sceneFirst && !prev) intro(sc);
  else moveCamera(sc);
  const after = fn => (map.isMoving() ? map.once('moveend', fn) : fn());
  if (sc.orbit) after(() => { if (lastScene === sc) startOrbit(); });
  if (sc.play && !REDUCE) after(() => { if (lastScene === sc) playSun(); });
  if (sc.stops && !REDUCE) after(() => { if (lastScene === sc) playStops(); });
}

// First view: start a little wide and settle in.
function intro(sc) {
  const cam = camera(sc.camera);
  if (!cam) return;
  if (REDUCE) { map.jumpTo(cam); return; }
  map.jumpTo({...cam, zoom: cam.zoom - .5, bearing: cam.bearing - 8});
  map.easeTo({...cam, duration: 2600, easing: t => 1 - Math.pow(1 - t, 3), essential: true});
}

function debounce(fn, ms) { let t = 0; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }

// ======================================================================
// Start
// ======================================================================
function start() {
  slides.forEach(s => s.setAttribute('aria-hidden', 'true'));
  if (HAS_GSAP && !REDUCE) gsap.set(slides.flatMap(s => [...s.children]), {autoAlpha: 0});
  initMap();
  const ready = document.fonts ? document.fonts.ready : Promise.resolve();
  const numbersP = getJSON('story/numbers.json').then(n => { numbers = n; }).catch(err => console.warn('numbers.json', err));
  Promise.all([ready, numbersP]).then(() => {
    if (numbers) { bindNumbers(); drawTradeoff(); drawDumbbell(); drawSensitivity(); drawStopHours(); linkStopHours(); }
    splitTitles();
    go(fromHash());
  });
  const walk = new URLSearchParams({city: 'philadelphia', from: '-75.18100,39.96560', fromName: 'Philadelphia Museum of Art',
    to: '-75.15028,39.94947', toName: 'Liberty Bell', season: 'summer', date: '2026-07-15', time: '15', extra: '2'});
  $('tryWalk').href = `shade.html?${walk}`;
  // ?debug exposes the map for automated screenshots (tests/recording); nothing else changes.
  if (new URLSearchParams(location.search).has('debug')) window.storyDebug = {map: () => map, go, current: () => current};
}
start();
})();
