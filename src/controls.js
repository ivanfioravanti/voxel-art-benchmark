/* Orbit / pan / zoom controls, viewpoint buttons and HUD for the voxel worlds. */
(() => {
'use strict';
const world = window.world;
if (!world) return;
const canvas = document.getElementById('stage');
const body = document.body;
const capture = world.state().capture || location.search.includes('capture');

/* Subtitle + per-scene viewpoint buttons */
const sub = document.getElementById('hudSub');
if (sub) sub.textContent = world.meta.subtitle || '';
const actions = document.getElementById('actions');
const autoBtn = document.getElementById('btnAuto');
const hideBtn = document.getElementById('btnHide');
const viewButtons = [];
if (actions && autoBtn) {
  const cams = [world.hero, ...world.shots];
  const labels = ['Hero', ...(world.meta.shotLabels || []).slice(1)];
  if (labels.length < cams.length) labels.push(...['Vista', 'Detail', 'Aerial'].slice(0, cams.length - labels.length));
  cams.forEach((cam, i) => {
    if (i > 0 && !world.shots[i - 1]) return;
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'pill';
    b.innerHTML = `<span class="k">${i + 1}</span>${labels[i] || 'View ' + (i + 1)}`;
    b.title = `Jump to camera ${i + 1} (${labels[i] || ''})`;
    b.addEventListener('click', () => {
      world.goTo(cam);
      setActiveView(i);
      b.blur();
    });
    actions.insertBefore(b, autoBtn);
    viewButtons.push(b);
  });
}
function setActiveView(i) {
  viewButtons.forEach((b, j) => b.classList.toggle('on', j === i));
}
function refreshButtons() {
  const st = world.state();
  if (autoBtn) autoBtn.classList.toggle('on', !!st.autoOrbit);
}
refreshButtons();
setActiveView(0);

const desktopHint = document.querySelector('.hint .desktop');
const mobileHint = document.querySelector('.hint .mobile');
if (desktopHint && mobileHint && (matchMedia('(pointer: coarse)').matches || innerWidth < 760)) {
  desktopHint.style.display = 'none';
  mobileHint.style.display = 'inline';
}

if (autoBtn) {
  autoBtn.addEventListener('click', () => {
    world.setAutoOrbit(!world.state().autoOrbit);
    refreshButtons();
    autoBtn.blur();
  });
}
function toggleHud() {
  body.classList.toggle('hide-hud');
}
if (hideBtn) {
  hideBtn.addEventListener('click', () => { toggleHud(); hideBtn.blur(); });
}

/* ---------------- pointer controls ---------------- */
const pointers = new Map();
let drag = null;
let pinch = null;
let viewTouched = false;

function localPoint(e) {
  const r = canvas.getBoundingClientRect();
  return { x: e.clientX - r.left, y: e.clientY - r.top };
}
function touchGesture() {
  const pts = [...pointers.values()];
  if (pts.length < 2) return null;
  const a = pts[0], b = pts[1];
  return {
    dist: Math.hypot(a.x - b.x, a.y - b.y),
    mx: (a.x + b.x) / 2,
    my: (a.y + b.y) / 2,
  };
}
function stopAuto() {
  if (world.state().autoOrbit) {
    world.setAutoOrbit(false);
    refreshButtons();
  }
}

canvas.addEventListener('contextmenu', (e) => e.preventDefault());
canvas.addEventListener('pointerdown', (e) => {
  const p = localPoint(e);
  pointers.set(e.pointerId, p);
  try { canvas.setPointerCapture(e.pointerId); } catch (_) {}
  canvas.focus({ preventScroll: true });
  stopAuto();
  if (!viewTouched) { setActiveView(-1); viewTouched = true; }
  if (pointers.size === 1) {
    const panMode = e.button === 2 || e.button === 1 || e.shiftKey;
    drag = { mode: panMode ? 'pan' : 'orbit', x: p.x, y: p.y };
    pinch = null;
  } else if (pointers.size === 2) {
    drag = null;
    pinch = touchGesture();
  }
});
canvas.addEventListener('pointermove', (e) => {
  if (!pointers.has(e.pointerId)) return;
  const p = localPoint(e);
  const prev = pointers.get(e.pointerId);
  pointers.set(e.pointerId, p);
  if (pointers.size === 1 && drag) {
    const dx = p.x - drag.x, dy = p.y - drag.y;
    drag.x = p.x; drag.y = p.y;
    if (drag.mode === 'pan') world.pan(dx, dy);
    else world.orbit(dx, dy);
  } else if (pointers.size === 2) {
    const g = touchGesture();
    if (g && pinch) {
      if (g.dist > 1 && pinch.dist > 1) world.zoom(pinch.dist / g.dist);
      world.pan(g.mx - pinch.mx, g.my - pinch.my);
    }
    pinch = g;
  }
});
function endPointer(e) {
  pointers.delete(e.pointerId);
  try { canvas.releasePointerCapture(e.pointerId); } catch (_) {}
  if (pointers.size === 1) {
    const only = [...pointers.values()][0];
    drag = { mode: 'orbit', x: only.x, y: only.y };
    pinch = null;
  } else if (pointers.size === 0) {
    drag = null; pinch = null;
  }
}
canvas.addEventListener('pointerup', endPointer);
canvas.addEventListener('pointercancel', endPointer);
canvas.addEventListener('wheel', (e) => {
  e.preventDefault();
  stopAuto();
  if (!viewTouched) { setActiveView(-1); viewTouched = true; }
  world.zoom(Math.exp(e.deltaY * 0.0013));
}, { passive: false });
canvas.addEventListener('dblclick', () => {
  world.reset();
  setActiveView(0);
  viewTouched = false;
});

/* ---------------- keyboard ---------------- */
window.addEventListener('keydown', (e) => {
  if (e.metaKey || e.ctrlKey || e.altKey) return;
  const k = e.code;
  if (k === 'Space') {
    e.preventDefault();
    world.setPlaying(!world.state().live);
  } else if (k === 'KeyH') {
    e.preventDefault();
    toggleHud();
  } else if (k === 'KeyO') {
    e.preventDefault();
    world.setAutoOrbit(!world.state().autoOrbit);
    refreshButtons();
  } else if (k === 'KeyR' || k === 'Home') {
    e.preventDefault();
    world.reset();
    setActiveView(0);
    viewTouched = false;
  } else if (k === 'ArrowLeft' || k === 'ArrowRight') {
    e.preventDefault();
    stopAuto();
    setActiveView(-1); viewTouched = true;
    world.orbit(k === 'ArrowLeft' ? -44 : 44, 0);
  } else if (k === 'ArrowUp' || k === 'ArrowDown') {
    e.preventDefault();
    stopAuto();
    setActiveView(-1); viewTouched = true;
    world.zoom(k === 'ArrowUp' ? 0.88 : 1.14);
  } else if (k === 'Digit1' || k === 'Digit2' || k === 'Digit3' || k === 'Digit4') {
    const i = Number(k.slice(-1)) - 1;
    const cams = [world.hero, ...world.shots];
    if (cams[i]) {
      world.goTo(cams[i]);
      setActiveView(i);
      viewTouched = false;
    }
  }
});

/* keep HUD button states in sync if the engine changes anything */
setInterval(refreshButtons, 500);
})();
