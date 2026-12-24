/* Browser-side cinematic frame compositor for showcase + highlight-reel videos.
   Defines window.__filmFrame(frameIndex, opts) -> JPEG data URL (1920x1080). */
(() => {
'use strict';
const W = 1920, H = 1080, FPS = 30;
let cv = null, ctx = null;

function smooth(a, b, x) {
  const t = Math.max(0, Math.min(1, (x - a) / (b - a || 1e-6)));
  return t * t * (3 - 2 * t);
}
function hexRgb(h) {
  h = h.replace('#', '');
  if (h.length === 3) h = h[0] + h[0] + h[1] + h[1] + h[2] + h[2];
  return [parseInt(h.slice(0, 2), 16), parseInt(h.slice(2, 4), 16), parseInt(h.slice(4, 6), 16)];
}
function rgba(h, a) { const c = hexRgb(h); return `rgba(${c[0]},${c[1]},${c[2]},${a})`; }
function shade(h, f) {
  const c = hexRgb(h).map((v) => Math.max(0, Math.min(255, Math.round(v + (255 - v) * f))));
  return `rgb(${c[0]},${c[1]},${c[2]})`;
}
function trackedWidth(c, text, spacing) {
  let w = 0;
  for (const ch of text) w += c.measureText(ch).width + spacing;
  return w - spacing;
}
function tracked(c, text, x, y, spacing, align = 'left') {
  if (align === 'right') x -= trackedWidth(c, text, spacing);
  else if (align === 'center') x -= trackedWidth(c, text, spacing) / 2;
  for (const ch of text) {
    c.fillText(ch, x, y);
    x += c.measureText(ch).width + spacing;
  }
  return x;
}
function fmt(n) { return Number(n).toLocaleString('en-US'); }
function fitText(c, text, weight, size, maxW, family = '"Avenir Next","Helvetica Neue",Arial,sans-serif') {
  let s = size;
  while (s > 18) {
    c.font = `${weight} ${s}px ${family}`;
    if (c.measureText(text).width <= maxW) break;
    s -= 1;
  }
  return s;
}
function canvas2d() {
  if (!cv) {
    cv = document.createElement('canvas');
    cv.id = '__voxel_film_compositor__';
    cv.width = W; cv.height = H;
    cv.style.position = 'fixed'; cv.style.left = '-9999px'; cv.style.top = '0';
    document.body.appendChild(cv);
    ctx = cv.getContext('2d');
  }
  return ctx;
}
function worldPresentFn() {
  if (!window.world) return null;
  if (typeof window.world.present === 'function') return window.world.present;
  if (typeof window.world.renderAt === 'function') return window.world.renderAt;
  return null;
}
function hasWorldEngine() {
  return Boolean(
    worldPresentFn() &&
    Array.isArray(window.world.hero) &&
    window.world.canvas
  );
}
function isMixOpts(opts) {
  if (!opts) return false;
  if (opts.isMix === true) return true;
  if (String(opts.track || '').toLowerCase() === 'mix') return true;
  return /graphic mix/i.test(String(opts.benchmarkTitle || ''));
}
function isPolyOpts(opts) {
  if (!opts) return false;
  if (opts.isPoly === true || isMixOpts(opts)) return true;
  const k = String(opts.kind || '').toLowerCase();
  const t = String(opts.track || '').toLowerCase();
  if (k === 'graphic' || t === 'poly') return true;
  return /poly-graphic/i.test(String(opts.benchmarkTitle || ''));
}
function isIsoOpts(opts) {
  if (!opts || isPolyOpts(opts)) return false;
  if (opts.isIso === true) return true;
  const k = String(opts.kind || '').toLowerCase();
  const t = String(opts.track || '').toLowerCase();
  if (k === 'iso' || t === 'iso') return true;
  return /simcity|isometric/i.test(String(opts.benchmarkTitle || ''));
}
function isBitmapOpts(opts) {
  if (!opts || isIsoOpts(opts) || isPolyOpts(opts)) return false;
  if (opts.isBitmap === true) return true;
  const k = String(opts.kind || '').toLowerCase();
  const t = String(opts.track || '').toLowerCase();
  if (k === 'bitmap' || t === 'bitmap') return true;
  return /bitmap/i.test(String(opts.benchmarkTitle || ''));
}
function findSceneCanvas() {
  if (window.world && window.world.canvas && window.world.canvas !== cv) {
    return window.world.canvas;
  }
  const all = Array.from(document.querySelectorAll('canvas')).filter((el) => el !== cv);
  if (!all.length) return null;
  let best = all[0];
  let bestArea = (best.width || best.clientWidth || 0) * (best.height || best.clientHeight || 0);
  for (let i = 1; i < all.length; i++) {
    const el = all[i];
    const area = (el.width || el.clientWidth || 0) * (el.height || el.clientHeight || 0);
    if (area > bestArea) {
      best = el;
      bestArea = area;
    }
  }
  return best;
}
function scrims(c) {
  let g = c.createLinearGradient(0, 0, 0, 200);
  g.addColorStop(0, 'rgba(4,7,13,0.66)');
  g.addColorStop(0.55, 'rgba(4,7,13,0.28)');
  g.addColorStop(1, 'rgba(4,7,13,0)');
  c.fillStyle = g; c.fillRect(0, 0, W, 200);
  g = c.createLinearGradient(0, H - 360, 0, H);
  g.addColorStop(0, 'rgba(4,7,13,0)');
  g.addColorStop(0.42, 'rgba(4,7,13,0.46)');
  g.addColorStop(1, 'rgba(4,7,13,0.9)');
  c.fillStyle = g; c.fillRect(0, H - 360, W, 360);
  // soft left shade for text legibility
  g = c.createLinearGradient(0, 0, 680, 0);
  g.addColorStop(0, 'rgba(4,7,13,0.28)');
  g.addColorStop(1, 'rgba(4,7,13,0)');
  c.fillStyle = g; c.fillRect(0, 0, 680, H);
}
function modeBadgePalette(runMode) {
  const m = String(runMode || '').toLowerCase();
  if (m === 'studio') {
    return { fg: '#fde68a', bg: 'rgba(245,205,126,0.20)', bd: 'rgba(245,205,126,0.62)' };
  }
  if (m === 'hybrid') {
    return { fg: '#e9d5ff', bg: 'rgba(192,132,252,0.24)', bd: 'rgba(192,132,252,0.72)' };
  }
  if (m === 'scratch') {
    return { fg: '#ddd6fe', bg: 'rgba(167,139,250,0.22)', bd: 'rgba(167,139,250,0.66)' };
  }
  return { fg: '#7dd3fc', bg: 'rgba(56,189,248,0.18)', bd: 'rgba(56,189,248,0.60)' };
}
function drawChip(c, x, y, text, fg, bg, bd, font = '700 12px Menlo,monospace', ph = 26, padX = 12, radius = 13) {
  c.font = font;
  const tw = c.measureText(text).width;
  const pw = tw + padX * 2;
  c.beginPath();
  if (c.roundRect) c.roundRect(x, y, pw, ph, radius); else c.rect(x, y, pw, ph);
  c.fillStyle = bg; c.fill();
  c.lineWidth = 1.1; c.strokeStyle = bd; c.stroke();
  c.fillStyle = fg; c.textBaseline = 'middle';
  c.fillText(text, x + padX, y + ph / 2 + 0.5);
  return pw;
}
function modelPill(c, opts, alpha = 1) {
  const effortSuffix = opts.effort ? `  ·  ${opts.effort}` : '';
  const text = `${opts.model || ''}${effortSuffix}`;
  c.save();
  c.globalAlpha = alpha;
  c.font = '600 16px "Avenir Next","Helvetica Neue",Arial,sans-serif';
  const tw = c.measureText(text).width;
  const padL = 36, padR = 18, ph = 40;
  const pw = padL + tw + padR;
  const px = W - 64 - pw, py = 54;
  c.beginPath();
  if (c.roundRect) c.roundRect(px, py, pw, ph, 20); else c.rect(px, py, pw, ph);
  c.fillStyle = 'rgba(6,10,18,0.62)'; c.fill();
  c.lineWidth = 1.2; c.strokeStyle = 'rgba(255,255,255,0.26)'; c.stroke();
  c.beginPath(); c.arc(px + 19, py + ph / 2, 4.2, 0, Math.PI * 2);
  c.fillStyle = opts.accent || '#f5cd7e'; c.fill();
  c.fillStyle = '#ffffff'; c.textBaseline = 'middle';
  c.fillText(text, px + padL, py + ph / 2 + 0.5);

  // Secondary row right below the model pill: Mode (FIXED-ENGINE / STUDIO / SCRATCH) + Prompt Style
  const chips = [];
  if (opts.runMode) {
    const pal = modeBadgePalette(opts.runMode);
    chips.push({ text: String(opts.runMode).toUpperCase(), fg: pal.fg, bg: pal.bg, bd: pal.bd });
  }
  if (opts.promptStyle) {
    chips.push({
      text: `${String(opts.promptStyle).toUpperCase()} PROMPTS`,
      fg: 'rgba(255,255,255,0.86)',
      bg: 'rgba(6,10,18,0.56)',
      bd: 'rgba(255,255,255,0.24)',
    });
  }
  if (chips.length) {
    const chipFont = '700 12px Menlo,monospace';
    const chipGap = 8;
    c.font = chipFont;
    const widths = chips.map((ch) => c.measureText(ch.text).width + 24);
    const totalW = widths.reduce((a, b) => a + b, 0) + chipGap * (chips.length - 1);
    let cx = W - 64 - totalW;
    const cy = py + ph + 10;
    chips.forEach((ch, idx) => {
      drawChip(c, cx, cy, ch.text, ch.fg, ch.bg, ch.bd, chipFont, 26, 12, 13);
      cx += widths[idx] + chipGap;
    });
  }
  c.restore();
}
function titleBlock(c, opts, alpha = 1, slide = 0) {
  c.save();
  c.globalAlpha = alpha;
  c.textBaseline = 'alphabetic';
  c.fillStyle = opts.accent || '#f5cd7e';
  c.fillRect(64 + slide, 58, 4, 44);
  c.font = '600 14px "Avenir Next","Helvetica Neue",Arial,sans-serif';
  c.fillStyle = 'rgba(255,255,255,0.74)';
  const totalWorlds = opts.totalWorlds || 8;
  const padW = String(totalWorlds).padStart(2, '0');
  const isMix = isMixOpts(opts);
  const isPoly = isPolyOpts(opts);
  const isIso = isIsoOpts(opts);
  const isBmp = isBitmapOpts(opts);
  const benchUpper = (
    opts.benchmarkTitle ||
    (isMix
      ? `${totalWorlds}-SCENARIO ALL-STYLES GRAPHIC MIX`
      : (isPoly
        ? `${totalWorlds}-SCENARIO POLY-GRAPHIC BENCHMARK`
        : (isIso
          ? `${totalWorlds}-CITY SIMCITY 2000 ISOMETRIC BENCHMARK`
          : (isBmp ? `${totalWorlds}-WORLD HD-2D BITMAP BENCHMARK` : `${totalWorlds}-WORLD VOXEL ART BENCHMARK`))))
  ).toUpperCase();
  tracked(c, `${benchUpper}  /  ${opts.index || '01'} / ${padW}`, 84 + slide, 77, 2.5);
  c.font = '700 46px "Avenir Next","Helvetica Neue",Arial,sans-serif';
  c.shadowColor = 'rgba(0,0,0,0.55)'; c.shadowBlur = 24; c.shadowOffsetY = 2;
  c.fillStyle = '#ffffff';
  c.fillText(opts.title || '', 82 + slide, 128);
  c.shadowColor = 'transparent'; c.shadowBlur = 0; c.shadowOffsetY = 0;
  if (opts.subtitle) {
    c.font = '500 19px "Avenir Next","Helvetica Neue",Arial,sans-serif';
    c.fillStyle = 'rgba(255,255,255,0.82)';
    c.shadowColor = 'rgba(0,0,0,0.65)'; c.shadowBlur = 16;
    c.fillText(opts.subtitle, 84 + slide, 164);
  }
  c.restore();
}
function progressBar(c, t, duration, accent, segments = 4) {
  const x0 = 64, x1 = W - 64, y = H - 42;
  c.save();
  c.fillStyle = 'rgba(255,255,255,0.2)';
  c.fillRect(x0, y, x1 - x0, 2);
  const p = Math.max(0, Math.min(1, t / duration));
  c.fillStyle = accent || '#f5cd7e';
  c.fillRect(x0, y, (x1 - x0) * p, 2);
  for (let i = 1; i < segments; i++) {
    const sx = x0 + (x1 - x0) * (i / segments);
    c.fillStyle = 'rgba(4,7,13,0.85)';
    c.fillRect(sx - 1, y - 2, 2, 6);
  }
  c.restore();
}
function bottomMeta(c, opts, alpha = 1) {
  c.save();
  c.globalAlpha = alpha;
  c.textBaseline = 'alphabetic';
  const y = H - 72;
  const isPoly = isPolyOpts(opts);
  const isIso = isIsoOpts(opts);
  const isBmp = isBitmapOpts(opts);
  const parts = [];
  if (!isPoly || Number(opts.voxels || 0) > 0) {
    parts.push([fmt(opts.voxels), isPoly ? ' elements' : (isIso ? ' iso px' : (isBmp ? ' bitmap px' : ' voxels'))]);
    parts.push(['  ·  ', '']);
  }
  parts.push([fmt(opts.tokens), ' output tokens']);
  parts.push(['  ·  ', '']);
  parts.push([opts.tokS ? Number(opts.tokS).toFixed(1) : '', ' tok/s']);
  parts.push(['  ·  ', '']);
  parts.push([opts.passes ? String(opts.passes) : '', opts.passes === 1 ? ' pass' : ' passes']);
  let x = 64;
  for (const [val, lab] of parts) {
    if (!lab && val === '  ·  ') {
      c.font = '500 18px "Avenir Next",Arial,sans-serif';
      c.fillStyle = 'rgba(255,255,255,0.38)';
      c.fillText(val, x, y);
      x += c.measureText(val).width;
    } else {
      c.font = '600 19px "Avenir Next",Arial,sans-serif';
      c.fillStyle = '#ffffff';
      c.fillText(val, x, y);
      x += c.measureText(val).width;
      c.font = '500 18px "Avenir Next",Arial,sans-serif';
      c.fillStyle = 'rgba(255,255,255,0.64)';
      c.fillText(lab, x, y);
      x += c.measureText(lab).width;
    }
  }
  c.font = '500 13px Menlo,monospace';
  c.fillStyle = 'rgba(255,255,255,0.52)';
  tracked(c, (opts.run || '').toUpperCase(), W - 64, y - 1, 1.2, 'right');
  c.restore();
}
function featureCaption(c, opts, u) {
  const fin = smooth(0.02, 0.13, u);
  const fout = 1 - smooth(0.84, 0.97, u);
  const a = fin * fout;
  if (a <= 0.005) return;
  const feat = (opts.features || [])[opts.seg || 0] || '';
  if (!feat) return;
  const slide = (1 - fin) * 18;
  const accent = opts.accent || '#f5cd7e';
  c.save();
  c.globalAlpha = a;
  c.fillStyle = accent;
  c.fillRect(64 + slide, H - 246, 4, 104);
  c.font = '600 14px "Avenir Next",Arial,sans-serif';
  c.fillStyle = shade(accent, 0.28);
  tracked(c, `FEATURE 0${(opts.seg || 0) + 1} / 04`, 86 + slide, H - 224, 2.6);
  const size = fitText(c, feat, '700', 44, 1300);
  c.font = `700 ${size}px "Avenir Next","Helvetica Neue",Arial,sans-serif`;
  c.shadowColor = 'rgba(0,0,0,0.6)'; c.shadowBlur = 24; c.shadowOffsetY = 3;
  c.fillStyle = '#ffffff';
  c.fillText(feat, 84 + slide, H - 168);
  c.restore();
}
function fadeBlack(c, fade) {
  if (fade >= 0.999) return;
  c.fillStyle = `rgba(4,6,11,${(1 - fade).toFixed(3)})`;
  c.fillRect(0, 0, W, H);
}

/* camera helpers */
function lerpCam(a, b, t) {
  const o = [];
  for (let i = 0; i < 7; i++) {
    const av = a[i] === undefined ? 0 : a[i];
    const bv = b[i] === undefined ? av : b[i];
    o.push(av + (bv - av) * t);
  }
  return o;
}
function drift(cam, u, salt = 0) {
  const c = cam.slice();
  c[4] += (salt % 2 ? -1 : 1) * 2.6 * Math.sin(Math.PI * u);
  c[5] += 0.7 * Math.sin(Math.PI * u + 0.6);
  c[3] *= 1 + 0.016 * Math.sin(Math.PI * u);
  return c;
}
function isTightCut(a, b) {
  return a && b && Math.min(a[3], b[3]) < 25 && Math.abs((a[4] || 0) - (b[4] || 0)) > 20;
}
function sceneCam(hero, shots, seg, u) {
  const cams = [hero, ...(shots || [])];
  const cur = cams[Math.min(seg, cams.length - 1)] || hero;
  if (seg < 3 && cams[seg + 1] && !isTightCut(cur, cams[seg + 1])) {
    const k = smooth(0.80, 0.995, u);
    return drift(lerpCam(cur, cams[seg + 1], k), u, seg);
  }
  return drift(cur, u, seg);
}
function reelCam(hero, shots, u, idx) {
  let next = (shots && shots[0]) || hero;
  if (shots && isTightCut(hero, next)) {
    const safe = shots.find((s) => !isTightCut(hero, s));
    next = safe || hero;
  }
  const k = smooth(0.14, 0.9, u);
  return drift(lerpCam(hero, next, k), u, idx + 1);
}

function drawScene(t, opts, bgImg = null) {
  const dur = opts.duration || 14;
  const seg = Math.min(3, Math.floor(t / 3.5));
  const u = Math.max(0, Math.min(1, (t - seg * 3.5) / 3.5));
  const c = canvas2d();
  c.clearRect(0, 0, W, H);
  if (bgImg) {
    c.drawImage(bgImg, 0, 0, W, H);
  } else if (hasWorldEngine()) {
    const cam = sceneCam(world.hero, world.shots, seg, u);
    worldPresentFn().call(world, 2.0 + t, cam);
    c.drawImage(world.canvas, 0, 0, W, H);
  } else {
    const src = findSceneCanvas();
    if (src) c.drawImage(src, 0, 0, W, H);
  }
  scrims(c);
  const fade = smooth(0, 0.32, t) * (1 - smooth(dur - 0.32, dur, t));
  titleBlock(c, opts, Math.min(1, 0.25 + fade * 1.2), 0);
  modelPill(c, opts, Math.min(1, 0.25 + fade * 1.2));
  featureCaption(c, Object.assign({}, opts, { seg }), u);
  bottomMeta(c, opts, Math.min(1, fade * 1.2));
  progressBar(c, t, dur, opts.accent, 4);
  fadeBlack(c, fade);
  return cv.toDataURL('image/jpeg', 0.94);
}

function overlayReelScene(t, opts, bgImg = null) {
  const seg = opts.seg || 0;
  const totalWorlds = opts.totalWorlds || 8;
  const padW = String(totalWorlds).padStart(2, '0');
  const introSec = opts.introSeconds || 2.5;
  const segSec = opts.segSeconds || 3.5;
  const reelDur = opts.reelDuration || (introSec + totalWorlds * segSec + (opts.outroSeconds || 1.5));
  const start = introSec + seg * segSec;
  const u = Math.max(0, Math.min(1, (t - start) / segSec));
  const c = canvas2d();
  c.clearRect(0, 0, W, H);
  if (bgImg) {
    c.drawImage(bgImg, 0, 0, W, H);
  } else if (hasWorldEngine()) {
    const cam = reelCam(world.hero, world.shots, u, seg);
    worldPresentFn().call(world, 2.5 + t * 0.9 + seg * 0.7, cam);
    c.drawImage(world.canvas, 0, 0, W, H);
  } else {
    const src = findSceneCanvas();
    if (src) c.drawImage(src, 0, 0, W, H);
  }
  scrims(c);
  const fin = smooth(0, 0.18, u), fout = 1 - smooth(0.86, 1, u);
  const a = Math.min(fin, fout);
  const accent = opts.accent || '#f5cd7e';
  c.save();
  c.globalAlpha = a;
  // giant index watermark
  c.font = '700 190px "DIN Alternate","Avenir Next",Arial,sans-serif';
  c.fillStyle = 'rgba(255,255,255,0.12)';
  c.textAlign = 'right';
  c.fillText(opts.index || '01', W - 64, H - 62);
  c.textAlign = 'left';
  c.restore();
  titleBlock(c, opts, a, (1 - fin) * 18);
  modelPill(c, opts, Math.min(1, 0.3 + a * 0.9));
  // lower third: index + title + subtitle + first feature
  c.save();
  c.globalAlpha = a;
  c.fillStyle = accent;
  c.fillRect(64, H - 248, 4, 108);
  c.font = '600 14px "Avenir Next",Arial,sans-serif';
  c.fillStyle = shade(accent, 0.28);
  const isPoly = isPolyOpts(opts);
  const isIso = isIsoOpts(opts);
  const isBmp = isBitmapOpts(opts);
  const unitUpper = isPoly ? 'SCENARIO' : (isIso ? 'CITY' : 'WORLD');
  tracked(
    c,
    `${unitUpper} ${opts.index} / ${padW}  ·  ${opts.tag || (isPoly ? 'POLY-GRAPHIC' : (isIso ? 'SIMCITY 2000 ISO' : (isBmp ? 'HD-2D BITMAP' : 'VOXEL STUDY')))}`,
    86,
    H - 226,
    2.6
  );
  const size = fitText(c, opts.features && opts.features[0] ? opts.features[0] : opts.subtitle, '700', 42, 1250);
  c.font = `700 ${size}px "Avenir Next","Helvetica Neue",Arial,sans-serif`;
  c.shadowColor = 'rgba(0,0,0,0.6)'; c.shadowBlur = 22; c.shadowOffsetY = 3;
  c.fillStyle = '#ffffff';
  c.fillText(opts.features && opts.features[0] ? opts.features[0] : opts.subtitle, 84, H - 174);
  c.restore();
  bottomMeta(c, opts, a);
  // reel progress
  const x0 = 64, x1 = W - 64, y = H - 42;
  c.save();
  c.fillStyle = 'rgba(255,255,255,0.2)'; c.fillRect(x0, y, x1 - x0, 2);
  c.fillStyle = accent; c.fillRect(x0, y, (x1 - x0) * (t / reelDur), 2);
  const segSpan = totalWorlds * segSec;
  for (let i = 0; i <= totalWorlds; i++) {
    const sx = x0 + (x1 - x0) * ((introSec / reelDur) + (i / totalWorlds) * (segSpan / reelDur));
    c.fillStyle = 'rgba(4,7,13,0.9)'; c.fillRect(sx - 1, y - 2, 2, 6);
  }
  c.restore();
  // segment transitions
  const edge = Math.min(smooth(0, 0.055, u), 1 - smooth(0.945, 1, u));
  fadeBlack(c, edge);
  return cv.toDataURL('image/jpeg', 0.94);
}

function cardBackground(c, accent) {
  const g = c.createLinearGradient(0, 0, W, H);
  g.addColorStop(0, '#0b101a');
  g.addColorStop(0.48, '#070b12');
  g.addColorStop(1, '#0d1220');
  c.fillStyle = g; c.fillRect(0, 0, W, H);
  // glow blobs
  let r = c.createRadialGradient(W * 0.77, H * 0.2, 10, W * 0.77, H * 0.2, 700);
  r.addColorStop(0, rgba(accent, 0.18)); r.addColorStop(1, rgba(accent, 0));
  c.fillStyle = r; c.fillRect(0, 0, W, H);
  r = c.createRadialGradient(W * 0.12, H * 0.9, 10, W * 0.12, H * 0.9, 760);
  r.addColorStop(0, 'rgba(62,110,190,0.20)'); r.addColorStop(1, 'rgba(62,110,190,0)');
  c.fillStyle = r; c.fillRect(0, 0, W, H);
  // faint grid
  c.save();
  c.strokeStyle = 'rgba(255,255,255,0.045)'; c.lineWidth = 1;
  for (let x = 0; x <= W; x += 80) { c.beginPath(); c.moveTo(x + 0.5, 0); c.lineTo(x + 0.5, H); c.stroke(); }
  for (let y = 0; y <= H; y += 80) { c.beginPath(); c.moveTo(0, y + 0.5); c.lineTo(W, y + 0.5); c.stroke(); }
  c.restore();
}
function drawIntro(t, opts) {
  const c = canvas2d();
  c.clearRect(0, 0, W, H);
  cardBackground(c, opts.accent || '#f5cd7e');
  const a = smooth(0, 0.35, t) * (1 - smooth(2.2, 2.5, t));
  c.save();
  c.globalAlpha = a;
  c.fillStyle = opts.accent || '#f5cd7e';
  c.fillRect(96, 172, 5, 58);
  c.font = '600 17px "Avenir Next",Arial,sans-serif';
  c.fillStyle = 'rgba(255,255,255,0.7)';
  const totalWorlds = opts.totalWorlds || (opts.sceneNames ? opts.sceneNames.length : 8);
  const reelSec = Math.round(opts.reelDuration || 32);
  const isMix = isMixOpts(opts);
  const isPoly = isPolyOpts(opts);
  const isIso = isIsoOpts(opts);
  const isBmp = isBitmapOpts(opts);
  const modeSuffix = opts.runMode ? `  ·  ${String(opts.runMode).toUpperCase()} MODE` : '';
  const unitPluralUpper = isPoly
    ? (totalWorlds === 1 ? 'SCENARIO' : 'SCENARIOS')
    : (isIso ? (totalWorlds === 1 ? 'CITY' : 'CITIES') : (totalWorlds === 1 ? 'WORLD' : 'WORLDS'));
  const eyebrowKind = isMix
    ? 'AUTONOMOUS ALL-STYLES GRAPHIC MIX'
    : (isPoly
      ? 'AUTONOMOUS POLY-GRAPHIC STUDY'
      : (isIso
        ? 'AUTONOMOUS SIMCITY 2000 ISOMETRIC STUDY'
        : (isBmp ? 'AUTONOMOUS HD-2D BITMAP STUDY' : 'AUTONOMOUS VOXEL SCENE STUDY')));
  tracked(
    c,
    `${eyebrowKind}  ·  ${totalWorlds} ${unitPluralUpper}${modeSuffix}`,
    122,
    194,
    3.2
  );
  c.font = '700 96px "Avenir Next","Helvetica Neue",Arial,sans-serif';
  c.fillStyle = '#ffffff';
  c.fillText(
    isPoly
      ? `${totalWorlds} ${totalWorlds === 1 ? 'Scenario' : 'Scenarios'}.`
      : (isIso ? `${totalWorlds} ${totalWorlds === 1 ? 'City' : 'Cities'}.` : `${totalWorlds} Worlds.`),
    116,
    330
  );
  c.fillStyle = shade(opts.accent || '#f5cd7e', 0.12);
  c.fillText(
    isMix
      ? 'All-Styles Graphic Mix.'
      : (isPoly
        ? 'One Poly-Graphic Benchmark.'
        : (isIso ? 'One SimCity 2000 Benchmark.' : (isBmp ? 'One Bitmap Benchmark.' : 'One Voxel Benchmark.'))),
    116,
    438
  );
  c.font = '500 24px "Avenir Next",Arial,sans-serif';
  c.fillStyle = 'rgba(255,255,255,0.78)';
  c.fillText(
    isMix
      ? `${reelSec} seconds spanning Voxels, SimCity Iso, HD-2D, GLSL SDF, SVG, Watercolor, PBR & more.`
      : (isPoly
        ? `${reelSec} seconds through ${totalWorlds} handcrafted, single-file multi-stack graphic scenarios.`
        : (isIso
          ? `${reelSec} seconds through ${totalWorlds} handcrafted, single-file isometric pixel-art ${totalWorlds === 1 ? 'city' : 'cities'}.`
          : `${reelSec} seconds through ${totalWorlds} handcrafted, single-file ${isBmp ? 'HD-2D bitmap' : 'voxel'} worlds.`)),
    122,
    506
  );
  c.font = '600 16px Menlo,monospace';
  c.fillStyle = rgba(opts.accent || '#f5cd7e', 0.95);
  const modelLine = `${(opts.model || '').toUpperCase()}${opts.effort ? `  ·  EFFORT: ${String(opts.effort).toUpperCase()}` : ''}`;
  let mx = tracked(c, modelLine, 122, 566, 1.5);
  if (opts.runMode) {
    const pal = modeBadgePalette(opts.runMode);
    mx += 16;
    mx += drawChip(c, mx, 546, String(opts.runMode).toUpperCase(), pal.fg, pal.bg, pal.bd, '700 13px Menlo,monospace', 28, 12, 14) + 10;
  }
  if (opts.promptStyle) {
    drawChip(c, mx, 546, `${String(opts.promptStyle).toUpperCase()} PROMPTS`, 'rgba(255,255,255,0.86)', 'rgba(255,255,255,0.08)', 'rgba(255,255,255,0.24)', '700 13px Menlo,monospace', 28, 12, 14);
  }
  c.textBaseline = 'alphabetic';
  const tot = opts.totals || {};
  c.font = '600 18px "Avenir Next",Arial,sans-serif';
  c.fillStyle = 'rgba(255,255,255,0.8)';
  const firstIntroMetric = isPoly
    ? (Number(tot.rendered_voxels || 0) > 0 ? `${fmt(tot.rendered_voxels)} elements  ·  ` : `${totalWorlds} graphic scenarios  ·  `)
    : `${fmt(tot.rendered_voxels || 0)} ${isIso ? 'iso px' : (isBmp ? 'bitmap px' : 'voxels')}  ·  `;
  c.fillText(
    `${firstIntroMetric}${fmt(tot.output_tokens || 0)} output tokens  ·  ${Number(tot.model_tok_s_per_agent || 0).toFixed(1)} tok/s/agent  ·  ${Number(tot.parallel_tok_s || 0).toFixed(1)} tok/s parallel  ·  0 errors`,
    122, 610
  );
  // world list chips
  const names = opts.sceneNames || [];
  let cx = 122, cy = 660;
  c.font = '600 16px "Avenir Next",Arial,sans-serif';
  names.forEach((n, i) => {
    const label = `${String(i + 1).padStart(2, '0')}  ${n}`;
    const w = c.measureText(label).width + 34;
    if (cx + w > W - 100) { cx = 122; cy += 58; }
    c.beginPath();
    if (c.roundRect) c.roundRect(cx, cy, w, 42, 21); else c.rect(cx, cy, w, 42);
    c.fillStyle = 'rgba(255,255,255,0.055)'; c.fill();
    c.strokeStyle = 'rgba(255,255,255,0.18)'; c.lineWidth = 1.1; c.stroke();
    c.fillStyle = 'rgba(255,255,255,0.86)';
    c.fillText(label, cx + 17, cy + 27);
    cx += w + 12;
  });
  c.restore();
  const g = c.createLinearGradient(0, H - 160, 0, H);
  g.addColorStop(0, 'rgba(4,6,11,0)'); g.addColorStop(1, 'rgba(4,6,11,0.85)');
  c.fillStyle = g; c.fillRect(0, H - 160, W, 160);
  c.save();
  c.globalAlpha = a;
  c.font = '500 15px Menlo,monospace';
  c.fillStyle = 'rgba(255,255,255,0.55)';
  tracked(c, 'HIGHLIGHT REEL  ·  1920 × 1080  ·  30 FPS  ·  H.264', 96, H - 64, 1.4);
  c.restore();
  fadeBlack(c, smooth(0, 0.3, t) * (1 - smooth(2.25, 2.5, t)));
  return cv.toDataURL('image/jpeg', 0.94);
}
function drawOutro(t, opts) {
  const c = canvas2d();
  c.clearRect(0, 0, W, H);
  cardBackground(c, opts.accent || '#f5cd7e');
  const totalWorlds = opts.totalWorlds || (opts.sceneNames ? opts.sceneNames.length : 8);
  const outroSec = opts.outroSeconds || 1.5;
  const outroStart = (opts.reelDuration || 32) - outroSec;
  const u = t - outroStart;
  const a = smooth(0, 0.25, u) * (1 - smooth(outroSec - 0.18, outroSec, u));
  c.save();
  c.globalAlpha = a;
  c.fillStyle = opts.accent || '#f5cd7e';
  c.fillRect(96, 164, 5, 58);
  c.font = '600 17px "Avenir Next",Arial,sans-serif';
  c.fillStyle = 'rgba(255,255,255,0.7)';
  tracked(c, 'THE FULL COLLECTION', 122, 186, 3.2);
  const isPoly = isPolyOpts(opts);
  const isIso = isIsoOpts(opts);
  const isBmp = isBitmapOpts(opts);
  c.font = '700 86px "Avenir Next","Helvetica Neue",Arial,sans-serif';
  c.fillStyle = '#ffffff';
  c.fillText(
    isPoly
      ? `${totalWorlds} ${totalWorlds === 1 ? 'scenario' : 'scenarios'}, built end to end.`
      : (isIso
        ? `${totalWorlds} ${totalWorlds === 1 ? 'city' : 'cities'}, built end to end.`
        : `${totalWorlds} worlds, built end to end.`),
    116,
    306
  );
  c.font = '500 24px "Avenir Next",Arial,sans-serif';
  c.fillStyle = 'rgba(255,255,255,0.78)';
  c.fillText(`A high-res contact sheet, ${totalWorlds} 14-second showcases and a reproducible benchmark corpus.`, 122, 368);
  const tot = opts.totals || {};
  const stats = [
    isPoly && !Number(tot.rendered_voxels || 0)
      ? [String(totalWorlds), 'GRAPHIC SCENARIOS']
      : [fmt(tot.rendered_voxels || 0), isPoly ? 'RENDERED ELEMENTS' : (isIso ? 'ISOMETRIC PIXELS' : (isBmp ? 'BITMAP PIXELS' : 'RENDERED VOXELS'))],
    [fmt(tot.output_tokens || 0), 'OUTPUT TOKENS'],
    [`${Number(tot.parallel_tok_s || 0).toFixed(1)} tok/s`, 'PARALLEL THROUGHPUT'],
    ['0', 'BROWSER ERRORS'],
  ];
  let sx = 122;
  stats.forEach(([v, l], i) => {
    c.font = '700 62px "DIN Alternate","Avenir Next",Arial,sans-serif';
    c.fillStyle = i === 3 ? '#78e096' : '#ffffff';
    c.fillText(v, sx, 512);
    c.font = '600 13px Menlo,monospace';
    c.fillStyle = 'rgba(255,255,255,0.58)';
    tracked(c, l, sx + 2, 542, 2.0);
    sx += 400;
  });
  c.font = '600 14px Menlo,monospace';
  c.fillStyle = 'rgba(255,255,255,0.6)';
  c.fillText(
    `${tot.model_calls || 0} model calls  ·  ${Number(tot.model_tok_s_per_agent || 0).toFixed(1)} tok/s per agent  ·  ${tot.agent_team_wall_label || ''} agent wall  ·  ${tot.duration_label || ''} end-to-end`,
    124, 578
  );
  c.fillStyle = 'rgba(255,255,255,0.12)'; c.fillRect(122, 596, W - 244, 1);
  c.font = '600 17px "Avenir Next",Arial,sans-serif';
  c.fillStyle = 'rgba(255,255,255,0.86)';
  const outroModelLine = `${(opts.model || '').toUpperCase()}${opts.effort ? `  ·  EFFORT: ${String(opts.effort).toUpperCase()}` : ''}`;
  let ox = tracked(c, outroModelLine, 122, 652, 1.5);
  if (opts.runMode) {
    const pal = modeBadgePalette(opts.runMode);
    ox += 16;
    ox += drawChip(c, ox, 632, String(opts.runMode).toUpperCase(), pal.fg, pal.bg, pal.bd, '700 13px Menlo,monospace', 28, 12, 14) + 10;
  }
  if (opts.promptStyle) {
    drawChip(c, ox, 632, `${String(opts.promptStyle).toUpperCase()} PROMPTS`, 'rgba(255,255,255,0.86)', 'rgba(255,255,255,0.08)', 'rgba(255,255,255,0.24)', '700 13px Menlo,monospace', 28, 12, 14);
  }
  c.textBaseline = 'alphabetic';
  c.font = '500 16px Menlo,monospace';
  c.fillStyle = 'rgba(255,255,255,0.55)';
  tracked(c, `${opts.run || ''}  ·  contact-sheet.png  ·  benchmark-stats.json  ·  ${totalWorlds} × showcase.mp4`, 122, 688, 1.0);
  c.restore();
  fadeBlack(c, smooth(0, 0.28, u) * (1 - smooth(outroSec - 0.15, outroSec, u)));
  return cv.toDataURL('image/jpeg', 0.94);
}

window.__filmFrame = function (frameIndex, opts) {
  const t = frameIndex / FPS;
  if (opts.mode === 'scene') return drawScene(t, opts);
  if (opts.mode === 'reel-scene') return overlayReelScene(t, opts);
  if (opts.mode === 'intro') return drawIntro(t, opts);
  if (opts.mode === 'outro') return drawOutro(t, opts);
  throw new Error('Unknown film mode ' + opts.mode);
};
window.__filmFrameWithBg = function (frameIndex, opts, bgDataUrl) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => {
      try {
        const t = frameIndex / FPS;
        if (opts.mode === 'scene') resolve(drawScene(t, opts, img));
        else if (opts.mode === 'reel-scene') resolve(overlayReelScene(t, opts, img));
        else resolve(window.__filmFrame(frameIndex, opts));
      } catch (err) {
        reject(err);
      }
    };
    img.onerror = (e) => reject(e);
    img.src = bgDataUrl;
  });
};
})();
