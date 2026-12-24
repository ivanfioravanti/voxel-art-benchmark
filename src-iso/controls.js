/* ============================================================================
   IsoForge 2000 — Interactive Controls & HUD Wiring
   Drag pan · scroll/pinch zoom · Q/E 90° map rotation · L Day/Golden/Night
   lighting toggle · 1–9 camera presets · Space play/pause · O auto-pan · H HUD
   ========================================================================== */
(() => {
'use strict';

function initControls() {
  const W = window.world;
  if (!W || !W.canvas) return;
  const cv = W.canvas;

  const subEl = document.getElementById('hudSub');
  if (subEl && W.meta && W.meta.subtitle) subEl.textContent = W.meta.subtitle;

  const actions = document.getElementById('actions');
  const btnRotL = document.getElementById('btnRotL');
  const btnRotR = document.getElementById('btnRotR');
  const btnMood = document.getElementById('btnMood');
  const btnAuto = document.getElementById('btnAuto');
  const btnHide = document.getElementById('btnHide');
  const allShots = [W.hero, ...(W.shots || [])];
  const labels = (W.meta && W.meta.shotLabels) || [];
  const shotBtns = [];

  if (actions && allShots.length > 1) {
    const frag = document.createDocumentFragment();
    allShots.forEach((_, idx) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'pill' + (idx === 0 ? ' on' : '');
      const lbl = labels[idx] || (idx === 0 ? 'Hero' : `View ${idx + 1}`);
      b.innerHTML = `<span class="k">${idx + 1}</span>${lbl}`;
      b.addEventListener('click', () => {
        W.setShot(idx);
        shotBtns.forEach((sb, j) => sb.classList.toggle('on', j === idx));
        syncButtons();
      });
      shotBtns.push(b);
      frag.appendChild(b);
    });
    actions.insertBefore(frag, btnRotL || btnAuto || actions.firstChild);
  }

  function syncButtons() {
    const st = W.state();
    if (btnAuto) btnAuto.classList.toggle('on', !!st.autoOrbit);
    if (btnMood) {
      const lbl = st.mood === 'night' ? 'Night' : (st.mood === 'golden' ? 'Golden' : 'Day');
      btnMood.innerHTML = `<span class="k">L</span>${lbl}`;
    }
  }
  syncButtons();

  if (btnRotL) btnRotL.addEventListener('click', () => { W.rotateMap(-1); syncButtons(); });
  if (btnRotR) btnRotR.addEventListener('click', () => { W.rotateMap(1); syncButtons(); });
  if (btnMood) btnMood.addEventListener('click', () => { W.cycleMood(); syncButtons(); });
  if (btnAuto) btnAuto.addEventListener('click', () => { W.setAutoOrbit(!W.state().autoOrbit); syncButtons(); });
  if (btnHide) btnHide.addEventListener('click', () => { W.setHudVisible(!W.state().hud); });

  const pointers = new Map();
  let lastPinchDist = 0;

  cv.addEventListener('pointerdown', (e) => {
    if (e.button === 2) e.preventDefault();
    cv.setPointerCapture(e.pointerId);
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pointers.size === 2) {
      const pts = [...pointers.values()];
      lastPinchDist = Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y);
    }
    syncButtons();
  });

  cv.addEventListener('pointermove', (e) => {
    const p = pointers.get(e.pointerId);
    if (!p) return;
    const dx = e.clientX - p.x;
    const dy = e.clientY - p.y;
    p.x = e.clientX; p.y = e.clientY;
    if (pointers.size === 1) {
      W.pan(dx, dy);
    } else if (pointers.size === 2) {
      const pts = [...pointers.values()];
      const dist = Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y);
      if (lastPinchDist > 4 && dist > 4) {
        W.zoom(lastPinchDist / dist);
      }
      lastPinchDist = dist;
    }
  });

  const endPtr = (e) => { pointers.delete(e.pointerId); if (pointers.size < 2) lastPinchDist = 0; };
  cv.addEventListener('pointerup', endPtr);
  cv.addEventListener('pointercancel', endPtr);
  cv.addEventListener('contextmenu', (e) => e.preventDefault());
  cv.addEventListener('dblclick', () => { W.reset(); syncButtons(); });
  cv.addEventListener('wheel', (e) => {
    e.preventDefault();
    W.zoom(Math.exp(e.deltaY * 0.0014));
    syncButtons();
  }, { passive: false });

  window.addEventListener('keydown', (e) => {
    if (e.target && /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName)) return;
    if (e.code === 'Space') { e.preventDefault(); W.setPlaying(!W.state().live); }
    else if (e.key === 'h' || e.key === 'H') { W.setHudVisible(!W.state().hud); }
    else if (e.key === 'o' || e.key === 'O') { W.setAutoOrbit(!W.state().autoOrbit); syncButtons(); }
    else if (e.key === 'q' || e.key === 'Q') { W.rotateMap(-1); syncButtons(); }
    else if (e.key === 'e' || e.key === 'E') { W.rotateMap(1); syncButtons(); }
    else if (e.key === 'l' || e.key === 'L') { W.cycleMood(); syncButtons(); }
    else if (e.key === 'r' || e.key === 'R') { W.reset(); syncButtons(); }
    else if (e.key >= '1' && e.key <= '9') {
      const idx = Number(e.key) - 1;
      if (idx < allShots.length) {
        W.setShot(idx);
        shotBtns.forEach((sb, j) => sb.classList.toggle('on', j === idx));
        syncButtons();
      }
    }
  });
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', initControls);
} else {
  initControls();
}
})();
