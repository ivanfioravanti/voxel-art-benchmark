/* ============================================================================
   Pixel Forge HD-2D — WebGL 2 Procedural Bitmap & 2.5D Pixel-Art World Engine
   Nearest-neighbor pixel bitmaps · RGBA sprites & multi-frame animations ·
   textured 3D blocks, pitched roofs, heightmap terrain, billboards & crossed
   foliage · 2048px PCF alpha-cutout shadows · 24 point lights · animated water
   · procedural sky · HDR bloom + HD-2D tilt-shift · orbit & first-person walk
   ========================================================================== */
(() => {
'use strict';

const PI = Math.PI, TAU = PI * 2, RAD = PI / 180;
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const lerp = (a, b, t) => a + (b - a) * t;

/* ------------------------------------------------------------------ RNG */
let _seed = 0x51f15e;
function seedRng(n) { _seed = (n >>> 0) || 1; }
function rand() {
  _seed = (_seed + 0x6D2B79F5) >>> 0;
  let t = _seed;
  t = Math.imul(t ^ (t >>> 15), t | 1);
  t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
  return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
}
const rrange = (a, b) => {
  if (a === undefined) { a = 0; b = 1; }
  else if (b === undefined) { b = a; a = 0; }
  return a + (b - a) * rand();
};
const pick = (arr) => arr[Math.floor(rand() * arr.length)];
const chance = (p) => rand() < p;

/* --------------------------------------------------------------- COLOURS */
function srgbToLinear(c) { return c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4); }
const _hexBytesCache = new Map();
function hexToBytes(hex) {
  if (Array.isArray(hex)) {
    if (typeof hex[0] === 'number') {
      const mul = hex[0] <= 1 && hex[1] <= 1 && hex[2] <= 1 ? 255 : 1;
      return [
        clamp(Math.round(hex[0] * mul), 0, 255),
        clamp(Math.round(hex[1] * mul), 0, 255),
        clamp(Math.round(hex[2] * mul), 0, 255),
        hex.length > 3 ? clamp(Math.round(hex[3] * (hex[3] <= 1 ? 255 : 1)), 0, 255) : 255,
      ];
    }
    return hexToBytes(hex[Math.floor(rand() * hex.length)]);
  }
  let s = String(hex || '#ffffff').trim();
  if (/\s/.test(s)) {
    const parts = s.split(/\s+/);
    s = parts[Math.floor(rand() * parts.length)];
  }
  let hit = _hexBytesCache.get(s);
  if (hit) return hit;
  let h = s[0] === '#' ? s.slice(1) : s;
  if (h.length === 3 || h.length === 4) {
    h = h.split('').map(c => c + c).join('');
  }
  if (!/^[0-9a-fA-F]{6}([0-9a-fA-F]{2})?$/.test(h)) {
    return [255, 255, 255, 255];
  }
  const r = parseInt(h.slice(0, 2), 16);
  const g = parseInt(h.slice(2, 4), 16);
  const b = parseInt(h.slice(4, 6), 16);
  const a = h.length === 8 ? parseInt(h.slice(6, 8), 16) : 255;
  hit = [r, g, b, a];
  _hexBytesCache.set(s, hit);
  return hit;
}
function hexToLinear(hex) {
  const b = hexToBytes(hex);
  return [srgbToLinear(b[0] / 255), srgbToLinear(b[1] / 255), srgbToLinear(b[2] / 255)];
}
function shadeBytes(rgba, factor) {
  return [
    clamp(Math.round(rgba[0] * factor), 0, 255),
    clamp(Math.round(rgba[1] * factor), 0, 255),
    clamp(Math.round(rgba[2] * factor), 0, 255),
    rgba[3],
  ];
}

/* ----------------------------------------------------------------- MAT4 */
function m4Mul(a, b) {
  const o = new Float32Array(16);
  for (let c = 0; c < 4; c++) {
    for (let r = 0; r < 4; r++) {
      o[c * 4 + r] = a[r] * b[c * 4] + a[4 + r] * b[c * 4 + 1] + a[8 + r] * b[c * 4 + 2] + a[12 + r] * b[c * 4 + 3];
    }
  }
  return o;
}
function m4Perspective(fovy, aspect, near, far) {
  const f = 1 / Math.tan(fovy * 0.5), o = new Float32Array(16);
  o[0] = f / aspect; o[5] = f; o[10] = (far + near) / (near - far); o[11] = -1; o[14] = (2 * far * near) / (near - far);
  return o;
}
function m4LookAt(eye, target, up) {
  let zx = eye[0] - target[0], zy = eye[1] - target[1], zz = eye[2] - target[2];
  let l = Math.hypot(zx, zy, zz) || 1; zx /= l; zy /= l; zz /= l;
  let xx = up[1] * zz - up[2] * zy, xy = up[2] * zx - up[0] * zz, xz = up[0] * zy - up[1] * zx;
  l = Math.hypot(xx, xy, xz) || 1; xx /= l; xy /= l; xz /= l;
  const yx = zy * xz - zz * xy, yy = zz * xx - zx * xz, yz = zx * xy - zy * xx;
  return new Float32Array([
    xx, yx, zx, 0,
    xy, yy, zy, 0,
    xz, yz, zz, 0,
    -(xx * eye[0] + xy * eye[1] + xz * eye[2]),
    -(yx * eye[0] + yy * eye[1] + yz * eye[2]),
    -(zx * eye[0] + zy * eye[1] + zz * eye[2]),
    1,
  ]);
}
function m4Ortho(l, r, b, t, n, f) {
  const o = new Float32Array(16);
  o[0] = 2 / (r - l); o[5] = 2 / (t - b); o[10] = -2 / (f - n);
  o[12] = -(r + l) / (r - l); o[13] = -(t + b) / (t - b); o[14] = -(f + n) / (f - n); o[15] = 1;
  return o;
}
function m4TRS(x, y, z, rx, ry, rz, sx, sy, sz) {
  const cx = Math.cos(rx), sxr = Math.sin(rx);
  const cy = Math.cos(ry), syr = Math.sin(ry);
  const cz = Math.cos(rz), szr = Math.sin(rz);
  // R = Ry * Rx * Rz (standard yaw-pitch-roll)
  const m00 = (cy * cz + syr * sxr * szr) * sx;
  const m10 = (cx * szr) * sx;
  const m20 = (-syr * cz + cy * sxr * szr) * sx;
  const m01 = (-cy * szr + syr * sxr * cz) * sy;
  const m11 = (cx * cz) * sy;
  const m21 = (syr * szr + cy * sxr * cz) * sy;
  const m02 = (syr * cx) * sz;
  const m12 = (-sxr) * sz;
  const m22 = (cy * cx) * sz;
  return new Float32Array([
    m00, m10, m20, 0,
    m01, m11, m21, 0,
    m02, m12, m22, 0,
    x,   y,   z,   1,
  ]);
}

function deepMerge(target, src) {
  if (!src || typeof src !== 'object') return target;
  for (const k of Object.keys(src)) {
    const v = src[k];
    if (v && typeof v === 'object' && !Array.isArray(v) && target[k] && typeof target[k] === 'object' && !Array.isArray(target[k])) {
      deepMerge(target[k], v);
    } else if (v !== undefined) {
      target[k] = Array.isArray(v) ? v.slice() : v;
    }
  }
  return target;
}

/* ----------------------------------------------------- PIXEL BITMAP PAINTER */
class PixelCanvas {
  constructor(w, h) {
    this.w = Math.max(1, w | 0);
    this.h = Math.max(1, h | 0);
    this.data = new Uint8Array(this.w * this.h * 4);
    this.glow = new Uint8Array(this.w * this.h); // 0..255 emissive mask per pixel
  }
  set(x, y, hex, alphaOverride, glowVal) {
    const ix = Math.floor(x), iy = Math.floor(y);
    if (ix < 0 || iy < 0 || ix >= this.w || iy >= this.h) return;
    const c = hexToBytes(hex);
    const a = alphaOverride !== undefined ? clamp(Math.round(alphaOverride * (alphaOverride <= 1 ? 255 : 1)), 0, 255) : c[3];
    const o = (iy * this.w + ix) * 4;
    if (a === 0) {
      this.data[o + 3] = 0;
      this.glow[iy * this.w + ix] = 0;
      return;
    }
    if (a < 255 && this.data[o + 3] > 0) {
      const f = a / 255, inv = 1 - f;
      this.data[o]     = Math.round(c[0] * f + this.data[o] * inv);
      this.data[o + 1] = Math.round(c[1] * f + this.data[o + 1] * inv);
      this.data[o + 2] = Math.round(c[2] * f + this.data[o + 2] * inv);
      this.data[o + 3] = Math.min(255, Math.round(a + this.data[o + 3] * inv));
    } else {
      this.data[o] = c[0]; this.data[o + 1] = c[1]; this.data[o + 2] = c[2]; this.data[o + 3] = a;
    }
    if (glowVal !== undefined) {
      this.glow[iy * this.w + ix] = clamp(Math.round(glowVal * (glowVal <= 1 ? 255 : 1)), 0, 255);
    }
  }
  clear(x = 0, y = 0, w = this.w, h = this.h) {
    const x0 = Math.max(0, Math.floor(x)), y0 = Math.max(0, Math.floor(y));
    const x1 = Math.min(this.w, Math.floor(x + w)), y1 = Math.min(this.h, Math.floor(y + h));
    for (let yy = y0; yy < y1; yy++) {
      for (let xx = x0; xx < x1; xx++) {
        const o = (yy * this.w + xx) * 4;
        this.data[o] = this.data[o + 1] = this.data[o + 2] = this.data[o + 3] = 0;
        this.glow[yy * this.w + xx] = 0;
      }
    }
  }
  fill(hex, glowVal) {
    this.rect(0, 0, this.w, this.h, hex, glowVal);
  }
  rect(x, y, w, h, hex, glowVal) {
    const x0 = Math.max(0, Math.floor(x)), y0 = Math.max(0, Math.floor(y));
    const x1 = Math.min(this.w, Math.floor(x + w)), y1 = Math.min(this.h, Math.floor(y + h));
    for (let yy = y0; yy < y1; yy++) {
      for (let xx = x0; xx < x1; xx++) {
        this.set(xx, yy, hex, undefined, glowVal);
      }
    }
  }
  outline(x, y, w, h, hex, glowVal) {
    this.rect(x, y, w, 1, hex, glowVal);
    this.rect(x, y + h - 1, w, 1, hex, glowVal);
    this.rect(x, y, 1, h, hex, glowVal);
    this.rect(x + w - 1, y, 1, h, hex, glowVal);
  }
  emissive(x, y, w, h, strength = 1.0) {
    const x0 = Math.max(0, Math.floor(x)), y0 = Math.max(0, Math.floor(y));
    const x1 = Math.min(this.w, Math.floor(x + w)), y1 = Math.min(this.h, Math.floor(y + h));
    const v = clamp(Math.round(strength * (strength <= 1 ? 255 : 1)), 0, 255);
    for (let yy = y0; yy < y1; yy++) {
      for (let xx = x0; xx < x1; xx++) {
        this.glow[yy * this.w + xx] = v;
      }
    }
  }
  line(x0, y0, x1, y1, hex, glowVal) {
    let ix0 = Math.round(x0), iy0 = Math.round(y0);
    const ix1 = Math.round(x1), iy1 = Math.round(y1);
    const dx = Math.abs(ix1 - ix0), dy = Math.abs(iy1 - iy0);
    const sx = ix0 < ix1 ? 1 : -1, sy = iy0 < iy1 ? 1 : -1;
    let err = dx - dy;
    for (;;) {
      this.set(ix0, iy0, hex, undefined, glowVal);
      if (ix0 === ix1 && iy0 === iy1) break;
      const e2 = err * 2;
      if (e2 > -dy) { err -= dy; ix0 += sx; }
      if (e2 < dx) { err += dx; iy0 += sy; }
    }
  }
  circle(cx, cy, r, hex, glowVal) {
    const r2 = r * r;
    const x0 = Math.max(0, Math.floor(cx - r)), x1 = Math.min(this.w - 1, Math.ceil(cx + r));
    const y0 = Math.max(0, Math.floor(cy - r)), y1 = Math.min(this.h - 1, Math.ceil(cy + r));
    for (let yy = y0; yy <= y1; yy++) {
      for (let xx = x0; xx <= x1; xx++) {
        const dx = xx - cx, dy = yy - cy;
        if (dx * dx + dy * dy <= r2) this.set(xx, yy, hex, undefined, glowVal);
      }
    }
  }
  ellipse(cx, cy, rx, ry, hex, glowVal) {
    const x0 = Math.max(0, Math.floor(cx - rx)), x1 = Math.min(this.w - 1, Math.ceil(cx + rx));
    const y0 = Math.max(0, Math.floor(cy - ry)), y1 = Math.min(this.h - 1, Math.ceil(cy + ry));
    for (let yy = y0; yy <= y1; yy++) {
      for (let xx = x0; xx <= x1; xx++) {
        const dx = (xx - cx) / Math.max(0.5, rx), dy = (yy - cy) / Math.max(0.5, ry);
        if (dx * dx + dy * dy <= 1) this.set(xx, yy, hex, undefined, glowVal);
      }
    }
  }
  dither(x, y, w, h, hexA, hexB, density = 0.5) {
    const bayer = [0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5];
    const x0 = Math.max(0, Math.floor(x)), y0 = Math.max(0, Math.floor(y));
    const x1 = Math.min(this.w, Math.floor(x + w)), y1 = Math.min(this.h, Math.floor(y + h));
    for (let yy = y0; yy < y1; yy++) {
      for (let xx = x0; xx < x1; xx++) {
        const th = (bayer[((yy & 3) << 2) | (xx & 3)] + 0.5) / 16;
        this.set(xx, yy, th < density ? hexB : hexA);
      }
    }
  }
  gradient(x, y, w, h, hexTop, hexBot, bands = 4) {
    const cA = hexToBytes(hexTop), cB = hexToBytes(hexBot);
    const x0 = Math.max(0, Math.floor(x)), y0 = Math.max(0, Math.floor(y));
    const x1 = Math.min(this.w, Math.floor(x + w)), y1 = Math.min(this.h, Math.floor(y + h));
    const span = Math.max(1, y1 - y0 - 1);
    for (let yy = y0; yy < y1; yy++) {
      let t = (yy - y0) / span;
      if (bands > 1) t = Math.round(t * (bands - 1)) / (bands - 1);
      const col = [
        Math.round(lerp(cA[0], cB[0], t)),
        Math.round(lerp(cA[1], cB[1], t)),
        Math.round(lerp(cA[2], cB[2], t)),
        255,
      ];
      for (let xx = x0; xx < x1; xx++) this.set(xx, yy, col);
    }
  }
  noise(x, y, w, h, palette, density = 0.25) {
    const x0 = Math.max(0, Math.floor(x)), y0 = Math.max(0, Math.floor(y));
    const x1 = Math.min(this.w, Math.floor(x + w)), y1 = Math.min(this.h, Math.floor(y + h));
    const list = Array.isArray(palette) ? palette : String(palette).trim().split(/\s+/);
    for (let yy = y0; yy < y1; yy++) {
      for (let xx = x0; xx < x1; xx++) {
        if (rand() < density) this.set(xx, yy, list[Math.floor(rand() * list.length)]);
      }
    }
  }
  bricks(x, y, w, h, palette, mortar = '#30343d', bw = 8, bh = 4) {
    this.rect(x, y, w, h, mortar);
    const list = Array.isArray(palette) ? palette : String(palette).trim().split(/\s+/);
    const rows = Math.ceil(h / bh), cols = Math.ceil(w / bw) + 1;
    for (let r = 0; r < rows; r++) {
      const off = (r & 1) ? Math.floor(bw / 2) : 0;
      const py = y + r * bh;
      for (let c = -1; c < cols; c++) {
        const px = x + c * bw + off;
        const base = hexToBytes(list[Math.floor(rand() * list.length)]);
        const hi = shadeBytes(base, 1.12);
        const lo = shadeBytes(base, 0.84);
        const rx0 = Math.max(x, px), rx1 = Math.min(x + w, px + bw - 1);
        const ry0 = Math.max(y, py), ry1 = Math.min(y + h, py + bh - 1);
        if (rx1 <= rx0 || ry1 <= ry0) continue;
        this.rect(rx0, ry0, rx1 - rx0, ry1 - ry0, base);
        this.rect(rx0, ry0, rx1 - rx0, 1, hi);
        if (ry1 - ry0 > 2) this.rect(rx0, ry1 - 1, rx1 - rx0, 1, lo);
      }
    }
  }
  planks(x, y, w, h, palette, seam = '#2b1e14', plankW = 4, horizontal = true) {
    const list = Array.isArray(palette) ? palette : String(palette).trim().split(/\s+/);
    if (horizontal) {
      for (let py = y; py < y + h; py += plankW) {
        const base = hexToBytes(list[Math.floor(rand() * list.length)]);
        const ph = Math.min(plankW, y + h - py);
        this.rect(x, py, w, ph, base);
        this.rect(x, py, w, 1, shadeBytes(base, 1.1));
        this.rect(x, py + ph - 1, w, 1, seam);
        const joint = x + Math.floor(rand() * w);
        this.rect(joint, py, 1, ph, seam);
      }
    } else {
      for (let px = x; px < x + w; px += plankW) {
        const base = hexToBytes(list[Math.floor(rand() * list.length)]);
        const pw = Math.min(plankW, x + w - px);
        this.rect(px, y, pw, h, base);
        this.rect(px, y, 1, h, shadeBytes(base, 1.1));
        this.rect(px + pw - 1, y, 1, h, seam);
        const joint = y + Math.floor(rand() * h);
        this.rect(px, joint, pw, 1, seam);
      }
    }
  }
  shingles(x, y, w, h, palette, shadow = '#221b20', sw = 6, sh = 4) {
    const list = Array.isArray(palette) ? palette : String(palette).trim().split(/\s+/);
    this.rect(x, y, w, h, shadow);
    for (let r = 0; r * sh < h; r++) {
      const py = y + r * sh;
      const off = (r & 1) ? Math.floor(sw / 2) : 0;
      for (let px = x - sw; px < x + w + sw; px += sw) {
        const base = hexToBytes(list[Math.floor(rand() * list.length)]);
        const x0 = Math.max(x, px + off), x1 = Math.min(x + w, px + off + sw - 1);
        const y0 = Math.max(y, py), y1 = Math.min(y + h, py + sh - 1);
        if (x1 <= x0 || y1 <= y0) continue;
        this.rect(x0, y0, x1 - x0, y1 - y0, base);
        this.rect(x0, y0, x1 - x0, 1, shadeBytes(base, 1.15));
      }
    }
  }
  stamp(rows, palette, ox = 0, oy = 0, glowChars = '') {
    const gset = new Set(String(glowChars || '').split(''));
    for (let r = 0; r < rows.length; r++) {
      const row = rows[r];
      for (let c = 0; c < row.length; c++) {
        const ch = row[c];
        if (ch === '.' || ch === ' ') continue;
        const col = palette[ch];
        if (!col) continue;
        this.set(ox + c, oy + r, col, undefined, gset.has(ch) ? 1.0 : 0);
      }
    }
  }
  windowGrid(x, y, w, h, cols, rows, frameHex = '#2a221c', glassHex = '#22364d', litHex = '#ffdf92', litChance = 0.55) {
    const cw = Math.max(2, Math.floor(w / Math.max(1, cols)));
    const ch = Math.max(2, Math.floor(h / Math.max(1, rows)));
    for (let r = 0; r < rows; r++) {
      for (let c = 0; c < cols; c++) {
        const wx = x + c * cw + 1;
        const wy = y + r * ch + 1;
        const ww = Math.max(1, cw - 2);
        const wh = Math.max(1, ch - 2);
        this.rect(wx - 1, wy - 1, ww + 2, wh + 2, frameHex);
        const isLit = rand() < litChance;
        this.rect(wx, wy, ww, wh, isLit ? litHex : glassHex, isLit ? 0.92 : 0);
        if (wh >= 3) this.rect(wx, wy, ww, 1, isLit ? '#fff6cf' : shadeBytes(hexToBytes(glassHex), 1.35), isLit ? 1.0 : 0);
      }
    }
  }
  archWindow(x, y, w, h, frameHex = '#28242e', glassHex = '#ffdc8a', glowVal = 0.9) {
    const r = Math.max(1, Math.floor(w * 0.5));
    const cx = x + r, cy = y + r;
    this.rect(x, y + r, w, Math.max(1, h - r), frameHex);
    this.circle(cx, cy, r, frameHex);
    if (w >= 4 && h >= 5) {
      this.rect(x + 1, y + r, w - 2, Math.max(1, h - r - 1), glassHex, glowVal);
      this.circle(cx, cy, Math.max(1, r - 1), glassHex, glowVal);
    }
  }
  addOutline(hex = '#14111a') {
    const c = hexToBytes(hex);
    const copy = new Uint8Array(this.data);
    const W = this.w, H = this.h;
    const isSolid = (x, y) => x >= 0 && y >= 0 && x < W && y < H && copy[(y * W + x) * 4 + 3] > 128;
    for (let y = 0; y < H; y++) {
      for (let x = 0; x < W; x++) {
        if (isSolid(x, y)) continue;
        if (isSolid(x - 1, y) || isSolid(x + 1, y) || isSolid(x, y - 1) || isSolid(x, y + 1)) {
          const o = (y * W + x) * 4;
          this.data[o] = c[0]; this.data[o + 1] = c[1]; this.data[o + 2] = c[2]; this.data[o + 3] = 255;
        }
      }
    }
  }
}

/* ----------------------------------------------------- STAGE & SETTINGS */
const DEFAULTS = {
  fov: 42,
  texelsPerUnit: 8,
  exposure: 1.08,
  timeSpeed: 1.0,
  sky: {
    zenith: '#1d3c74',
    horizon: '#d89b6d',
    ground: '#2b2421',
    sunColor: '#ffe7b8',
    sunDir: [0.55, 0.52, 0.65],
    sunSize: 0.045,
    sunGlow: 0.55,
    stars: 0.0,
    clouds: 0.35,
    cloudColor: '#fff0d8',
    cloudSpeed: 0.015,
  },
  light: {
    sun: '#ffe3b3',
    sunIntensity: 2.3,
    ambientSky: '#6a8ec4',
    ambientGround: '#3d3028',
    ambientIntensity: 0.72,
    rim: '#ffd9a0',
    rimIntensity: 0.28,
  },
  fog: { color: '#cf9b77', density: 0.0022, start: 42, max: 0.55 },
  bloom: { strength: 0.28, threshold: 0.92, radius: 1.15 },
  grade: { contrast: 1.05, saturation: 1.12, vignette: 0.24, tiltShift: 0.28 },
  shadow: { enabled: true, size: 2048, bias: 0.0009, strength: 0.72, softness: 1.3 },
  water: null,
  camera: { minDist: 8, maxDist: 280, minPitch: 4, maxPitch: 85, autoOrbit: 1.25 },
};

/* ----------------------------------------------------- AUTHORING STATE */
let building = false;
const bitmaps = new Map();     // name -> { w, h, frames: [PixelCanvas], wrap, fps, texIds: [], glowIds: [] }
const meshes = [];             // { tex, frames, fps, phase, glow, tint, billboard, doubleSided, castShadow, group, pos, rot, scale, verts, count, bounds }
const colliderBoxes = [];      // [minX, maxX, minY, maxY, minZ, maxZ]
const groups = [];
const lights = [];
const particleSystems = [];

function requireBuilding(fn) {
  if (!building) throw new Error(`B.${fn}() must be called inside build(B)`);
}

function ensureDefaultBitmap() {
  if (bitmaps.has('__white')) return;
  const pc = new PixelCanvas(4, 4);
  pc.fill('#ffffff');
  bitmaps.set('__white', { name: '__white', w: 4, h: 4, frames: [pc], wrap: 'repeat', fps: 0 });
}

function getBitmap(name) {
  ensureDefaultBitmap();
  if (!name) return bitmaps.get('__white');
  if (bitmaps.has(name)) return bitmaps.get(name);
  // Allow passing a raw hex color as a quick solid bitmap!
  const key = '__solid_' + String(name);
  if (!bitmaps.has(key)) {
    const pc = new PixelCanvas(4, 4);
    pc.fill(name);
    bitmaps.set(key, { name: key, w: 4, h: 4, frames: [pc], wrap: 'repeat', fps: 0 });
  }
  return bitmaps.get(key);
}

/* ----------------------------------------------------- GEOMETRY BUILDERS */
// Vertex format: [px, py, pz, nx, ny, nz, u, v, r, g, b] (11 floats)
function pushQuad(out, p0, p1, p2, p3, n, u0, v0, u1, v1, col) {
  const r = col[0], g = col[1], b = col[2];
  const nx = n[0], ny = n[1], nz = n[2];
  // 2 triangles: (p0, p1, p2), (p0, p2, p3)
  out.push(
    p0[0], p0[1], p0[2], nx, ny, nz, u0, v1, r, g, b,
    p1[0], p1[1], p1[2], nx, ny, nz, u1, v1, r, g, b,
    p2[0], p2[1], p2[2], nx, ny, nz, u1, v0, r, g, b,
    p0[0], p0[1], p0[2], nx, ny, nz, u0, v1, r, g, b,
    p2[0], p2[1], p2[2], nx, ny, nz, u1, v0, r, g, b,
    p3[0], p3[1], p3[2], nx, ny, nz, u0, v0, r, g, b
  );
}

function pushTri(out, p0, p1, p2, n, uv0, uv1, uv2, col) {
  const r = col[0], g = col[1], b = col[2];
  const nx = n[0], ny = n[1], nz = n[2];
  out.push(
    p0[0], p0[1], p0[2], nx, ny, nz, uv0[0], uv0[1], r, g, b,
    p1[0], p1[1], p1[2], nx, ny, nz, uv1[0], uv1[1], r, g, b,
    p2[0], p2[1], p2[2], nx, ny, nz, uv2[0], uv2[1], r, g, b
  );
}

function addMeshEntry(entry) {
  meshes.push(entry);
  if (entry.group) entry.group.members.push(entry);
  return entry;
}

function addCollider(minX, maxX, minY, maxY, minZ, maxZ) {
  if (maxX - minX > 0.01 && maxY - minY > 0.01 && maxZ - minZ > 0.01) {
    colliderBoxes.push([minX, maxX, minY, maxY, minZ, maxZ]);
  }
}

/* ----------------------------------------------------- PUBLIC B.* API */
const B = {
  seed: seedRng,
  rand,
  rrange,
  pick,
  chance,
  clamp,
  lerp,

  bitmap(name, w, h, drawFn, opts = {}) {
    requireBuilding('bitmap');
    const pc = new PixelCanvas(w, h);
    if (typeof drawFn === 'function') drawFn(pc, w, h);
    const entry = {
      name: String(name),
      w: pc.w,
      h: pc.h,
      frames: [pc],
      wrap: opts.wrap || 'repeat',
      fps: opts.fps || 0,
    };
    bitmaps.set(entry.name, entry);
    return entry.name;
  },

  tile(name, w, h, drawFn, opts = {}) {
    return B.bitmap(name, w, h, drawFn, { ...opts, wrap: 'repeat' });
  },

  sprite(name, rowsOrFrames, palette, opts = {}) {
    requireBuilding('sprite');
    const isMulti = Array.isArray(rowsOrFrames) && Array.isArray(rowsOrFrames[0]);
    const frameRows = isMulti ? rowsOrFrames : [rowsOrFrames];
    const pad = opts.outline ? 1 : 0;
    const frames = frameRows.map(rows => {
      const h = rows.length + pad * 2;
      const w = Math.max(1, ...rows.map(r => r.length)) + pad * 2;
      const pc = new PixelCanvas(w, h);
      pc.stamp(rows, palette || {}, pad, pad, opts.glowChars || '');
      if (opts.outline) pc.addOutline(typeof opts.outline === 'string' ? opts.outline : '#14111a');
      return pc;
    });
    const entry = {
      name: String(name),
      w: frames[0].w,
      h: frames[0].h,
      frames,
      wrap: 'clamp',
      fps: opts.fps || (frames.length > 1 ? 4 : 0),
    };
    bitmaps.set(entry.name, entry);
    return entry.name;
  },

  group(x = 0, y = 0, z = 0, opts = {}) {
    requireBuilding('group');
    const g = {
      x, y, z,
      rot: (opts.rot || [0, 0, 0]).slice(),
      scale: Array.isArray(opts.scale) ? opts.scale.slice() : [opts.scale ?? 1, opts.scale ?? 1, opts.scale ?? 1],
      visible: opts.visible !== false,
      members: [],
      set(patch) {
        if (patch.x !== undefined) this.x = patch.x;
        if (patch.y !== undefined) this.y = patch.y;
        if (patch.z !== undefined) this.z = patch.z;
        if (patch.rot !== undefined) this.rot = patch.rot.slice();
        if (patch.scale !== undefined) {
          this.scale = Array.isArray(patch.scale) ? patch.scale.slice() : [patch.scale, patch.scale, patch.scale];
        }
        if (patch.visible !== undefined) this.visible = !!patch.visible;
        return this;
      },
    };
    groups.push(g);
    return g;
  },

  block(x, y, z, w, h, d, texOrFaces, opts = {}) {
    requireBuilding('block');
    const hw = Math.abs(w) * 0.5, hh = Math.abs(h) * 0.5, hd = Math.abs(d) * 0.5;
    const tpu = (opts.texelsPerUnit || stage.settings.texelsPerUnit || 8) * (opts.uvScale || 1);
    const col = hexToLinear(opts.tint || '#ffffff');
    const f = typeof texOrFaces === 'string' || !texOrFaces
      ? { top: texOrFaces, bottom: texOrFaces, front: texOrFaces, back: texOrFaces, left: texOrFaces, right: texOrFaces }
      : {
          top: texOrFaces.top || texOrFaces.side || texOrFaces.all,
          bottom: texOrFaces.bottom || texOrFaces.top || texOrFaces.side || texOrFaces.all,
          front: texOrFaces.front || texOrFaces.side || texOrFaces.all,
          back: texOrFaces.back || texOrFaces.front || texOrFaces.side || texOrFaces.all,
          left: texOrFaces.left || texOrFaces.side || texOrFaces.all,
          right: texOrFaces.right || texOrFaces.side || texOrFaces.all,
        };

    const byTex = new Map();
    const addFace = (texName, p0, p1, p2, p3, n, spanU, spanV) => {
      if (texName === null || texName === false) return;
      const bm = getBitmap(texName);
      let arr = byTex.get(bm.name);
      if (!arr) { arr = []; byTex.set(bm.name, arr); }
      const uMax = opts.stretch ? 1 : Math.max(1 / bm.w, (spanU * tpu) / bm.w);
      const vMax = opts.stretch ? 1 : Math.max(1 / bm.h, (spanV * tpu) / bm.h);
      pushQuad(arr, p0, p1, p2, p3, n, 0, 0, uMax, vMax, col);
    };

    // +Z front, -Z back, +X right, -X left, +Y top, -Y bottom
    addFace(f.front,  [-hw, -hh,  hd], [ hw, -hh,  hd], [ hw,  hh,  hd], [-hw,  hh,  hd], [ 0,  0,  1], w, h);
    addFace(f.back,   [ hw, -hh, -hd], [-hw, -hh, -hd], [-hw,  hh, -hd], [ hw,  hh, -hd], [ 0,  0, -1], w, h);
    addFace(f.right,  [ hw, -hh,  hd], [ hw, -hh, -hd], [ hw,  hh, -hd], [ hw,  hh,  hd], [ 1,  0,  0], d, h);
    addFace(f.left,   [-hw, -hh, -hd], [-hw, -hh,  hd], [-hw,  hh,  hd], [-hw,  hh, -hd], [-1,  0,  0], d, h);
    addFace(f.top,    [-hw,  hh,  hd], [ hw,  hh,  hd], [ hw,  hh, -hd], [-hw,  hh, -hd], [ 0,  1,  0], w, d);
    addFace(f.bottom, [-hw, -hh, -hd], [ hw, -hh, -hd], [ hw, -hh,  hd], [-hw, -hh,  hd], [ 0, -1,  0], w, d);

    const rot = opts.rot || [0, 0, 0];
    const created = [];
    for (const [texName, verts] of byTex.entries()) {
      created.push(addMeshEntry({
        tex: texName,
        glow: opts.glow || 0,
        billboard: false,
        doubleSided: !!opts.doubleSided,
        castShadow: opts.castShadow !== false,
        group: opts.group || null,
        pos: [x, y, z],
        rot: [rot[0] * RAD, rot[1] * RAD, rot[2] * RAD],
        scale: [1, 1, 1],
        verts: new Float32Array(verts),
        phase: opts.phase || 0,
      }));
    }
    if (!opts.group && opts.solid !== false) {
      const m = Math.max(hw, hh, hd);
      const isRot = rot[0] || rot[1] || rot[2];
      addCollider(x - (isRot ? m : hw), x + (isRot ? m : hw), y - (isRot ? m : hh), y + (isRot ? m : hh), z - (isRot ? m : hd), z + (isRot ? m : hd));
    }
    return created;
  },

  plane(x, y, z, w, d, tex, opts = {}) {
    requireBuilding('plane');
    const hw = Math.abs(w) * 0.5, hd = Math.abs(d) * 0.5;
    const bm = getBitmap(tex);
    const tpu = (opts.texelsPerUnit || stage.settings.texelsPerUnit || 8) * (opts.uvScale || 1);
    const uMax = opts.stretch ? 1 : Math.max(1 / bm.w, (w * tpu) / bm.w);
    const vMax = opts.stretch ? 1 : Math.max(1 / bm.h, (d * tpu) / bm.h);
    const col = hexToLinear(opts.tint || '#ffffff');
    const verts = [];
    pushQuad(verts, [-hw, 0, hd], [hw, 0, hd], [hw, 0, -hd], [-hw, 0, -hd], [0, 1, 0], 0, 0, uMax, vMax, col);
    const rot = opts.rot || [0, 0, 0];
    if (!opts.group && opts.solid !== false) {
      addCollider(x - hw, x + hw, y - 0.15, y, z - hd, z + hd);
    }
    return addMeshEntry({
      tex: bm.name,
      glow: opts.glow || 0,
      billboard: false,
      doubleSided: opts.doubleSided !== false,
      castShadow: opts.castShadow === true,
      group: opts.group || null,
      pos: [x, y, z],
      rot: [rot[0] * RAD, rot[1] * RAD, rot[2] * RAD],
      scale: [1, 1, 1],
      verts: new Float32Array(verts),
      phase: opts.phase || 0,
    });
  },

  card(x, y, z, w, h, spriteName, opts = {}) {
    requireBuilding('card');
    const bm = getBitmap(spriteName);
    const hw = Math.abs(w) * 0.5;
    const hh = Math.abs(h);
    const y0 = opts.center ? -hh * 0.5 : 0;
    const y1 = opts.center ? hh * 0.5 : hh;
    const col = hexToLinear(opts.tint || '#ffffff');
    const u0 = opts.flipX ? 1 : 0, u1 = opts.flipX ? 0 : 1;
    const verts = [];
    pushQuad(verts, [-hw, y0, 0], [hw, y0, 0], [hw, y1, 0], [-hw, y1, 0], [0, 0, 1], u0, 0, u1, 1, col);
    const rotY = (opts.rotY || (opts.rot ? opts.rot[1] : 0) || 0) * RAD;
    const rotX = (opts.rot ? opts.rot[0] : 0) * RAD;
    const rotZ = (opts.rot ? opts.rot[2] : 0) * RAD;
    return addMeshEntry({
      tex: bm.name,
      glow: opts.glow || 0,
      billboard: opts.billboard === true || opts.billboard === 'y' ? 'y' : (opts.billboard === 'full' ? 'full' : false),
      doubleSided: true,
      castShadow: opts.castShadow !== false,
      group: opts.group || null,
      pos: [x, y, z],
      rot: [rotX, rotY, rotZ],
      scale: [1, 1, 1],
      verts: new Float32Array(verts),
      phase: opts.phase !== undefined ? opts.phase : rand() * 10,
      fpsOverride: opts.fps || 0,
      sway: opts.sway || 0,
    });
  },

  billboard(x, y, z, w, h, spriteName, opts = {}) {
    return B.card(x, y, z, w, h, spriteName, { ...opts, billboard: opts.billboard || 'y' });
  },

  cross(x, y, z, w, h, spriteName, opts = {}) {
    requireBuilding('cross');
    const bm = getBitmap(spriteName);
    const hw = Math.abs(w) * 0.5;
    const hh = Math.abs(h);
    const col = hexToLinear(opts.tint || '#ffffff');
    const verts = [];
    const baseAngle = (opts.rotY || 0) * RAD;
    const planes = opts.planes === 3 ? [0, PI / 3, (2 * PI) / 3] : [PI * 0.25, -PI * 0.25];
    for (const a of planes) {
      const ca = Math.cos(a + baseAngle), sa = Math.sin(a + baseAngle);
      const dx = hw * ca, dz = hw * sa;
      const n = [-sa, 0.25, ca];
      const nl = Math.hypot(n[0], n[1], n[2]) || 1;
      pushQuad(verts, [-dx, 0, -dz], [dx, 0, dz], [dx, hh, dz], [-dx, hh, -dz], [n[0] / nl, n[1] / nl, n[2] / nl], 0, 0, 1, 1, col);
    }
    return addMeshEntry({
      tex: bm.name,
      glow: opts.glow || 0,
      billboard: false,
      doubleSided: true,
      castShadow: opts.castShadow !== false,
      group: opts.group || null,
      pos: [x, y, z],
      rot: [0, 0, 0],
      scale: [1, 1, 1],
      verts: new Float32Array(verts),
      phase: opts.phase !== undefined ? opts.phase : rand() * 10,
      fpsOverride: opts.fps || 0,
      sway: opts.sway || 0,
    });
  },

  roof(x, y, z, w, h, d, roofTex, opts = {}) {
    requireBuilding('roof');
    const hw = Math.abs(w) * 0.5, hd = Math.abs(d) * 0.5, hh = Math.abs(h);
    const ov = opts.overhang ?? 0.35;
    const rw = hw + ov, rd = hd + ov;
    const bm = getBitmap(roofTex);
    const tpu = (opts.texelsPerUnit || stage.settings.texelsPerUnit || 8) * (opts.uvScale || 1);
    const col = hexToLinear(opts.tint || '#ffffff');
    const ridgeZ = opts.axis !== 'x';
    const verts = [];
    const slopeLen = Math.hypot(ridgeZ ? rw : rd, hh);
    const uSpan = ((ridgeZ ? d + ov * 2 : w + ov * 2) * tpu) / bm.w;
    const vSpan = (slopeLen * tpu) / bm.h;

    if (ridgeZ) {
      const ny = rw / slopeLen, nx = hh / slopeLen;
      pushQuad(verts, [-rw, 0, rd], [-rw, 0, -rd], [0, hh, -rd], [0, hh, rd], [-nx, ny, 0], 0, 0, uSpan, vSpan, col);
      pushQuad(verts, [rw, 0, -rd], [rw, 0, rd], [0, hh, rd], [0, hh, -rd], [nx, ny, 0], 0, 0, uSpan, vSpan, col);
    } else {
      const ny = rd / slopeLen, nz = hh / slopeLen;
      pushQuad(verts, [-rw, 0, rd], [rw, 0, rd], [rw, hh, 0], [-rw, hh, 0], [0, ny, nz], 0, 0, uSpan, vSpan, col);
      pushQuad(verts, [rw, 0, -rd], [-rw, 0, -rd], [-rw, hh, 0], [rw, hh, 0], [0, ny, -nz], 0, 0, uSpan, vSpan, col);
    }

    const rot = opts.rot || [0, 0, 0];
    const out = [addMeshEntry({
      tex: bm.name,
      glow: opts.glow || 0,
      billboard: false,
      doubleSided: true,
      castShadow: opts.castShadow !== false,
      group: opts.group || null,
      pos: [x, y, z],
      rot: [rot[0] * RAD, rot[1] * RAD, rot[2] * RAD],
      scale: [1, 1, 1],
      verts: new Float32Array(verts),
      phase: 0,
    })];

    if (opts.gableTex !== null && opts.gableTex !== false) {
      const gbm = getBitmap(opts.gableTex || roofTex);
      const gv = [];
      const gu = ((ridgeZ ? w : d) * tpu) / gbm.w, gvv = (hh * tpu) / gbm.h;
      if (ridgeZ) {
        pushTri(gv, [-hw, 0, hd], [hw, 0, hd], [0, hh, hd], [0, 0, 1], [0, gvv], [gu, gvv], [gu * 0.5, 0], col);
        pushTri(gv, [hw, 0, -hd], [-hw, 0, -hd], [0, hh, -hd], [0, 0, -1], [0, gvv], [gu, gvv], [gu * 0.5, 0], col);
      } else {
        pushTri(gv, [hw, 0, hd], [hw, 0, -hd], [hw, hh, 0], [1, 0, 0], [0, gvv], [gu, gvv], [gu * 0.5, 0], col);
        pushTri(gv, [-hw, 0, -hd], [-hw, 0, hd], [-hw, hh, 0], [-1, 0, 0], [0, gvv], [gu, gvv], [gu * 0.5, 0], col);
      }
      out.push(addMeshEntry({
        tex: gbm.name,
        glow: 0,
        billboard: false,
        doubleSided: true,
        castShadow: opts.castShadow !== false,
        group: opts.group || null,
        pos: [x, y, z],
        rot: [rot[0] * RAD, rot[1] * RAD, rot[2] * RAD],
        scale: [1, 1, 1],
        verts: new Float32Array(gv),
        phase: 0,
      }));
    }
    if (!opts.group && opts.solid !== false) {
      addCollider(x - rw, x + rw, y, y + hh, z - rd, z + rd);
    }
    return out;
  },

  cylinder(x, y, z, rTop, rBot, h, texName, opts = {}) {
    requireBuilding('cylinder');
    const sides = clamp((opts.sides ?? 12) | 0, 5, 32);
    const bm = getBitmap(texName);
    const topBm = opts.topTex ? getBitmap(opts.topTex) : bm;
    const botBm = opts.bottomTex ? getBitmap(opts.bottomTex) : bm;
    const tpu = (opts.texelsPerUnit || stage.settings.texelsPerUnit || 8) * (opts.uvScale || 1);
    const col = hexToLinear(opts.tint || '#ffffff');
    const rot = opts.rot || [0, 0, 0];
    const hh = Math.max(0.05, h);
    const rt = Math.max(0.02, rTop), rb = Math.max(0.02, rBot);
    const circ = PI * (rt + rb);
    const uTotal = (circ * tpu) / bm.w;
    const vSide = (hh * tpu) / bm.h;
    const sideVerts = [], topVerts = [], botVerts = [];
    const slope = (rb - rt) / hh;

    for (let i = 0; i < sides; i++) {
      const a0 = (i / sides) * TAU;
      const a1 = ((i + 1) / sides) * TAU;
      const c0 = Math.cos(a0), s0 = Math.sin(a0);
      const c1 = Math.cos(a1), s1 = Math.sin(a1);
      const am = (a0 + a1) * 0.5;
      const nmLen = Math.hypot(Math.cos(am), slope, Math.sin(am)) || 1;
      const n = [Math.cos(am) / nmLen, slope / nmLen, Math.sin(am) / nmLen];
      const u0 = (i / sides) * uTotal, u1 = ((i + 1) / sides) * uTotal;
      pushQuad(
        sideVerts,
        [c1 * rb, 0, s1 * rb],
        [c0 * rb, 0, s0 * rb],
        [c0 * rt, hh, s0 * rt],
        [c1 * rt, hh, s1 * rt],
        n,
        u0, 0, u1, vSide,
        col
      );
      if (opts.capTop !== false && rt > 0.03) {
        const tu = (rt * tpu) / topBm.w;
        pushTri(
          topVerts,
          [0, hh, 0], [c1 * rt, hh, s1 * rt], [c0 * rt, hh, s0 * rt],
          [0, 1, 0],
          [0.5, 0.5], [0.5 + c1 * tu, 0.5 + s1 * tu], [0.5 + c0 * tu, 0.5 + s0 * tu],
          col
        );
      }
      if (opts.capBottom !== false && rb > 0.03) {
        const bu = (rb * tpu) / botBm.w;
        pushTri(
          botVerts,
          [0, 0, 0], [c0 * rb, 0, s0 * rb], [c1 * rb, 0, s1 * rb],
          [0, -1, 0],
          [0.5, 0.5], [0.5 + c0 * bu, 0.5 + s0 * bu], [0.5 + c1 * bu, 0.5 + s1 * bu],
          col
        );
      }
    }
    const baseCfg = {
      glow: opts.glow || 0,
      billboard: false,
      doubleSided: false,
      castShadow: opts.castShadow !== false,
      group: opts.group || null,
      pos: [x, y, z],
      rot: [rot[0] * RAD, rot[1] * RAD, rot[2] * RAD],
      scale: [1, 1, 1],
      phase: 0,
    };
    const out = [addMeshEntry({ ...baseCfg, tex: bm.name, verts: new Float32Array(sideVerts) })];
    if (topVerts.length) out.push(addMeshEntry({ ...baseCfg, tex: topBm.name, verts: new Float32Array(topVerts) }));
    if (botVerts.length) out.push(addMeshEntry({ ...baseCfg, tex: botBm.name, verts: new Float32Array(botVerts) }));
    const maxR = Math.max(rt, rb);
    if (!opts.group && opts.solid !== false) {
      addCollider(x - maxR, x + maxR, y, y + hh, z - maxR, z + maxR);
    }
    return out;
  },

  cone(x, y, z, r, h, texName, opts = {}) {
    return B.cylinder(x, y, z, 0.02, r, h, texName, { ...opts, capTop: false });
  },

  terrain(cx, cz, w, d, segX, segZ, heightFn, texName, opts = {}) {
    requireBuilding('terrain');
    const sx = Math.max(2, Math.min(128, segX | 0));
    const sz = Math.max(2, Math.min(128, segZ | 0));
    const bm = getBitmap(texName);
    const cliffBm = opts.cliffTex ? getBitmap(opts.cliffTex) : null;
    const tpu = (opts.texelsPerUnit || stage.settings.texelsPerUnit || 8) * (opts.uvScale || 1);
    const x0 = cx - w * 0.5, z0 = cz - d * 0.5;
    const dx = w / sx, dz = d / sz;

    const H = new Float32Array((sx + 1) * (sz + 1));
    const tintFn = typeof opts.tintFn === 'function' ? opts.tintFn : null;
    for (let j = 0; j <= sz; j++) {
      for (let i = 0; i <= sx; i++) {
        H[j * (sx + 1) + i] = Number(heightFn(x0 + i * dx, z0 + j * dz)) || 0;
      }
    }
    const gH = (i, j) => H[clamp(j, 0, sz) * (sx + 1) + clamp(i, 0, sx)];
    const normAt = (i, j) => {
      const hl = gH(i - 1, j), hr = gH(i + 1, j), hd = gH(i, j - 1), hu = gH(i, j + 1);
      const nx = (hl - hr) / (2 * dx), nz = (hd - hu) / (2 * dz), ny = 1;
      const l = Math.hypot(nx, ny, nz) || 1;
      return [nx / l, ny / l, nz / l];
    };

    const mainVerts = [];
    const cliffVerts = [];
    const cliffSlope = opts.cliffSlope ?? 0.68;
    const defaultCol = hexToLinear(opts.tint || '#ffffff');

    for (let j = 0; j < sz; j++) {
      for (let i = 0; i < sx; i++) {
        const px0 = x0 + i * dx, px1 = px0 + dx;
        const pz0 = z0 + j * dz, pz1 = pz0 + dz;
        const y00 = gH(i, j), y10 = gH(i + 1, j), y11 = gH(i + 1, j + 1), y01 = gH(i, j + 1);
        const n00 = normAt(i, j), n10 = normAt(i + 1, j), n11 = normAt(i + 1, j + 1), n01 = normAt(i, j + 1);
        const avgNy = (n00[1] + n10[1] + n11[1] + n01[1]) * 0.25;
        const isCliff = cliffBm && avgNy < cliffSlope;
        const targetBm = isCliff ? cliffBm : bm;
        const targetArr = isCliff ? cliffVerts : mainVerts;
        const col = tintFn ? hexToLinear(tintFn((px0 + px1) * 0.5, (y00 + y10 + y11 + y01) * 0.25, (pz0 + pz1) * 0.5)) : defaultCol;

        const u0 = (px0 * tpu) / targetBm.w, u1 = (px1 * tpu) / targetBm.w;
        const v0 = (pz0 * tpu) / targetBm.h, v1 = (pz1 * tpu) / targetBm.h;
        const pushV = (px, py, pz, n, u, v) => {
          targetArr.push(px, py, pz, n[0], n[1], n[2], u, v, col[0], col[1], col[2]);
        };
        // Two CCW triangles facing +Y
        pushV(px0, y01, pz1, n01, u0, v1);
        pushV(px1, y11, pz1, n11, u1, v1);
        pushV(px1, y10, pz0, n10, u1, v0);
        pushV(px0, y01, pz1, n01, u0, v1);
        pushV(px1, y10, pz0, n10, u1, v0);
        pushV(px0, y00, pz0, n00, u0, v0);

        // Add lightweight ground collider per cell (downsample slightly for huge grids)
        if (opts.solid !== false) {
          const minY = Math.min(y00, y10, y11, y01);
          const maxY = Math.max(y00, y10, y11, y01);
          addCollider(px0, px1, minY - 0.8, (minY + maxY) * 0.5, pz0, pz1);
        }
      }
    }

    const out = [];
    if (mainVerts.length) {
      out.push(addMeshEntry({
        tex: bm.name, glow: 0, billboard: false, doubleSided: false, castShadow: opts.castShadow !== false,
        group: null, pos: [0, 0, 0], rot: [0, 0, 0], scale: [1, 1, 1],
        verts: new Float32Array(mainVerts), phase: 0,
      }));
    }
    if (cliffVerts.length && cliffBm) {
      out.push(addMeshEntry({
        tex: cliffBm.name, glow: 0, billboard: false, doubleSided: false, castShadow: opts.castShadow !== false,
        group: null, pos: [0, 0, 0], rot: [0, 0, 0], scale: [1, 1, 1],
        verts: new Float32Array(cliffVerts), phase: 0,
      }));
    }
    return out;
  },

  light(x, y, z, color = '#ffbe73', radius = 14, intensity = 1.6, opts = {}) {
    requireBuilding('light');
    const l = {
      x, y, z,
      color: hexToLinear(color),
      radius,
      intensity,
      flicker: Number(opts.flicker) || 0,
      speed: Number(opts.speed) || 6.5,
      phase: rand() * TAU,
    };
    lights.push(l);
    return l;
  },

  particles(count, spec = {}) {
    requireBuilding('particles');
    const n = Math.max(1, Math.min(1200, count | 0));
    const bmin = spec.min || [-24, 1, -24];
    const bmax = spec.max || [24, 22, 24];
    const vel = spec.vel || [0, -1.2, 0];
    const size = spec.size || 0.24;
    const glow = spec.glow ?? 0.6;
    const colList = Array.isArray(spec.color) ? spec.color : String(spec.color || '#ffe8a8').trim().split(/\s+/);
    const items = [];
    for (let i = 0; i < n; i++) {
      const x0 = rrange(bmin[0], bmax[0]);
      const y0 = rrange(bmin[1], bmax[1]);
      const z0 = rrange(bmin[2], bmax[2]);
      items.push({
        x0, y0, z0,
        x: x0,
        y: y0,
        z: z0,
        vx: vel[0] + rrange(-0.35, 0.35),
        vy: vel[1] + rrange(-0.25, 0.25),
        vz: vel[2] + rrange(-0.35, 0.35),
        phase: rand() * TAU,
        size: size * rrange(0.75, 1.35),
        c: hexToLinear(colList[Math.floor(rand() * colList.length)]),
      });
    }
    const sys = {
      items, bmin, bmax, glow,
      sway: spec.sway || 0.4,
      tex: spec.sprite ? getBitmap(spec.sprite).name : '__white',
    };
    particleSystems.push(sys);
    return sys;
  },

  setWorld(cfg) {
    if (stage.ready) throw new Error('B.setWorld() already called');
    stage.cfg = cfg;
    stage.meta = {
      title: cfg.title || document.title,
      subtitle: cfg.subtitle || '',
      shotLabels: cfg.shotLabels || [],
      features: cfg.features || [],
    };
    stage.settings = deepMerge(structuredClone(DEFAULTS), cfg.settings || {});
    const normCam = (c) => {
      if (!c) return [0, 6, 0, 52, 32, 24, stage.settings.fov];
      return [c[0] || 0, c[1] || 0, c[2] || 0, c[3] || 52, c[4] || 0, c[5] ?? 24, c[6] || stage.settings.fov];
    };
    stage.hero = normCam(cfg.hero);
    stage.shots = (cfg.shots || []).map(normCam);
    stage.update = typeof cfg.update === 'function' ? cfg.update : null;

    seedRng(cfg.seed ?? 1);
    building = true;
    try {
      if (typeof cfg.build === 'function') cfg.build(B);
    } finally {
      building = false;
    }
    ensureDefaultBitmap();
    initRenderer();
  },
};
window.B = B;

/* ----------------------------------------------------- WEBGL 2 RENDERER */
const stage = {
  ready: false,
  cfg: null,
  meta: {},
  settings: structuredClone(DEFAULTS),
  hero: [0, 6, 0, 52, 32, 24, 42],
  shots: [],
  update: null,
  bounds: { min: [-24, 0, -24], max: [24, 24, 24], center: [0, 8, 0], radius: 36 },
};

const rig = {
  cam: [0, 6, 0, 52, 32, 24, 42],
  goal: [0, 6, 0, 52, 32, 24, 42],
  playing: true,
  autoOrbit: true,
  time: 0,
  capture: false,
  fpPose: null,
};

let gl = null, canvas = null, W = 1, H = 1, DPR = 1;
let rendererReady = false;
let progScene, progShadow, progSky, progWater, progBloomBright, progBloomBlur, progComposite;
let quadVao, shadowFbo, sceneFbo, bloomA, bloomB, dofA, dofB, waterVao;
const glTextures = new Map(); // texName -> { colorTexs: [WebGLTexture], glowTexs: [WebGLTexture], w, h, fps }
let glMeshes = [];
let particleVao = null, particleVbo = null, particleCap = 0;

function compile(type, src) {
  const sh = gl.createShader(type);
  gl.shaderSource(sh, src);
  gl.compileShader(sh);
  if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
    throw new Error('Shader compile error: ' + gl.getShaderInfoLog(sh));
  }
  return sh;
}
function link(vsSrc, fsSrc) {
  const p = gl.createProgram();
  gl.attachShader(p, compile(gl.VERTEX_SHADER, vsSrc));
  gl.attachShader(p, compile(gl.FRAGMENT_SHADER, fsSrc));
  gl.linkProgram(p);
  if (!gl.getProgramParameter(p, gl.LINK_STATUS)) {
    throw new Error('Program link error: ' + gl.getProgramInfoLog(p));
  }
  const u = {};
  const count = gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS);
  for (let i = 0; i < count; i++) {
    const info = gl.getActiveUniform(p, i);
    const name = info.name.replace(/\[0\]$/, '');
    u[name] = gl.getUniformLocation(p, info.name);
  }
  return { p, u };
}

const SCENE_VS = `#version 300 es
layout(location=0) in vec3 aPos;
layout(location=1) in vec3 aNorm;
layout(location=2) in vec2 aUv;
layout(location=3) in vec3 aCol;
uniform mat4 uModel;
uniform mat4 uVP;
uniform mat4 uLightVP;
uniform int uBillboard;
uniform vec3 uCamRight;
uniform vec3 uCamUp;
uniform vec3 uCenter;
uniform float uSway;
uniform float uTime;
uniform float uPhase;
out vec3 vWorldPos;
out vec3 vNorm;
out vec2 vUv;
out vec3 vCol;
out vec4 vShadowPos;
void main() {
  vec3 lp = aPos;
  if (uSway > 0.0 && lp.y > 0.05) {
    lp.x += sin(uTime * 2.2 + uPhase + lp.y * 0.6) * uSway * clamp(lp.y * 0.25, 0.0, 1.5);
  }
  vec3 wp;
  vec3 wn;
  if (uBillboard == 1) {
    vec3 r = normalize(vec3(uCamRight.x, 0.0, uCamRight.z));
    wp = uCenter + r * lp.x + vec3(0.0, lp.y, 0.0);
    wn = normalize(vec3(-r.z, 0.35, r.x));
  } else if (uBillboard == 2) {
    wp = uCenter + uCamRight * lp.x + uCamUp * lp.y;
    wn = vec3(0.0, 1.0, 0.0);
  } else {
    wp = (uModel * vec4(lp, 1.0)).xyz;
    wn = normalize(mat3(uModel) * aNorm);
  }
  vWorldPos = wp;
  vNorm = wn;
  vUv = aUv;
  vCol = aCol;
  vShadowPos = uLightVP * vec4(wp, 1.0);
  gl_Position = uVP * vec4(wp, 1.0);
}`;

const SCENE_FS = `#version 300 es
precision highp float;
precision highp int;
in vec3 vWorldPos;
in vec3 vNorm;
in vec2 vUv;
in vec3 vCol;
in vec4 vShadowPos;
uniform sampler2D uTex;
uniform sampler2D uGlowTex;
uniform highp sampler2DShadow uShadowMap;
uniform vec3 uCamPos;
uniform vec3 uSunDir;
uniform vec3 uSunColor;
uniform vec3 uAmbSky;
uniform vec3 uAmbGround;
uniform float uAmbInt;
uniform vec3 uRimColor;
uniform float uRimInt;
uniform float uGlow;
uniform vec3 uFogColor;
uniform float uFogStart;
uniform float uFogDensity;
uniform float uFogMax;
uniform float uShadowStrength;
uniform float uShadowBias;
uniform float uShadowTexel;
uniform int uBillboard;
uniform float uWaterLevel;
uniform int uLightCount;
uniform vec4 uLightPos[32];
uniform vec4 uLightCol[32];
out vec4 fragColor;

float calcShadow(vec4 sp, float nl) {
  if (uShadowStrength <= 0.0) return 1.0;
  vec3 proj = sp.xyz / sp.w * 0.5 + 0.5;
  if (proj.x <= 0.01 || proj.x >= 0.99 || proj.y <= 0.01 || proj.y >= 0.99 || proj.z > 1.0) return 1.0;
  float bias = max(uShadowBias * (1.0 - nl), uShadowBias * 0.32);
  float s = 0.0;
  vec2 o = vec2(uShadowTexel * 1.05);
  s += texture(uShadowMap, vec3(proj.xy + vec2(-o.x, -o.y), proj.z - bias));
  s += texture(uShadowMap, vec3(proj.xy + vec2( 0.0, -o.y), proj.z - bias));
  s += texture(uShadowMap, vec3(proj.xy + vec2( o.x, -o.y), proj.z - bias));
  s += texture(uShadowMap, vec3(proj.xy + vec2(-o.x,  0.0), proj.z - bias));
  s += texture(uShadowMap, vec3(proj.xy,                    proj.z - bias));
  s += texture(uShadowMap, vec3(proj.xy + vec2( o.x,  0.0), proj.z - bias));
  s += texture(uShadowMap, vec3(proj.xy + vec2(-o.x,  o.y), proj.z - bias));
  s += texture(uShadowMap, vec3(proj.xy + vec2( 0.0,  o.y), proj.z - bias));
  s += texture(uShadowMap, vec3(proj.xy + vec2( o.x,  o.y), proj.z - bias));
  return mix(1.0, s / 9.0, uShadowStrength);
}

void main() {
  vec4 texel = texture(uTex, vUv);
  if (texel.a < 0.45) discard;
  vec3 albedo = pow(texel.rgb, vec3(2.2)) * vCol;
  float pxGlow = texture(uGlowTex, vUv).r;
  float em = max(uGlow, pxGlow * 2.2);

  // Micro-relief pixel emboss from adjacent texels (keeps nearest-neighbor crispness while adding tactile HD-2D depth)
  vec2 texStep = 1.0 / max(vec2(textureSize(uTex, 0)), vec2(1.0));
  float lC = dot(texel.rgb, vec3(0.299, 0.587, 0.114));
  float lR = dot(texture(uTex, vUv + vec2(texStep.x, 0.0)).rgb, vec3(0.299, 0.587, 0.114));
  float lU = dot(texture(uTex, vUv + vec2(0.0, -texStep.y)).rgb, vec3(0.299, 0.587, 0.114));
  float relief = 1.0 + clamp((lC - lR) * 0.45 + (lC - lU) * 0.55, -0.16, 0.18);

  vec3 N = normalize(vNorm);
  if (!gl_FrontFacing) N = -N;
  vec3 V = normalize(uCamPos - vWorldPos);
  vec3 L = normalize(uSunDir);
  float nl = max(dot(N, L), 0.0);
  float sh = calcShadow(vShadowPos, nl);

  // Ground contact darkening + hemisphere ambient
  float groundAo = mix(0.84, 1.0, smoothstep(-0.2, 2.2, vWorldPos.y - uWaterLevel));
  vec3 amb = mix(uAmbGround, uAmbSky, N.y * 0.5 + 0.5) * uAmbInt * groundAo;
  vec3 lit = albedo * (amb + uSunColor * nl * sh * relief);

  // Warm HD-2D rim highlight + backlit foliage/billboard translucency
  float fres = pow(1.0 - max(dot(N, V), 0.0), 2.8);
  float backSun = max(dot(L, -V), 0.0);
  float rim = fres * (0.35 + 0.65 * backSun);
  lit += albedo * uRimColor * rim * uRimInt;
  if (uBillboard >= 1) {
    lit += albedo * uSunColor * pow(backSun, 2.0) * 0.24 * (0.35 + 0.65 * sh);
  }

  // Point lights (up to 32, with soft wrap lighting)
  for (int i = 0; i < 32; i++) {
    if (i >= uLightCount) break;
    vec3 d = uLightPos[i].xyz - vWorldPos;
    float dist = length(d);
    float rad = uLightPos[i].w;
    if (dist < rad) {
      float att = pow(1.0 - dist / rad, 1.85);
      float ndl = max(dot(N, d / max(dist, 0.001)), 0.30);
      lit += albedo * uLightCol[i].rgb * (uLightCol[i].a * att * ndl * relief);
    }
  }

  lit += albedo * em * 2.05;

  // Height-aware valley mist + atmospheric depth fog
  float distCam = length(uCamPos - vWorldPos);
  float heightAtten = exp(-max(0.0, vWorldPos.y - uWaterLevel) * 0.022);
  float fogF = min(uFogMax, (1.0 - exp(-uFogDensity * max(0.0, distCam - uFogStart))) * (0.58 + 0.42 * heightAtten));
  lit = mix(lit, uFogColor, fogF);

  fragColor = vec4(lit, 1.0);
}`;

const SHADOW_VS = `#version 300 es
layout(location=0) in vec3 aPos;
layout(location=2) in vec2 aUv;
uniform mat4 uModel;
uniform mat4 uLightVP;
uniform int uBillboard;
uniform vec3 uCamRight;
uniform vec3 uCenter;
out vec2 vUv;
void main() {
  vec3 wp;
  if (uBillboard >= 1) {
    vec3 r = normalize(vec3(uCamRight.x, 0.0, uCamRight.z));
    wp = uCenter + r * aPos.x + vec3(0.0, aPos.y, 0.0);
  } else {
    wp = (uModel * vec4(aPos, 1.0)).xyz;
  }
  vUv = aUv;
  gl_Position = uLightVP * vec4(wp, 1.0);
}`;

const SHADOW_FS = `#version 300 es
precision highp float;
in vec2 vUv;
uniform sampler2D uTex;
void main() {
  if (texture(uTex, vUv).a < 0.45) discard;
}`;

const QUAD_VS = `#version 300 es
out vec2 vUv;
void main() {
  vec2 p = vec2((gl_VertexID == 1) ? 3.0 : -1.0, (gl_VertexID == 2) ? 3.0 : -1.0);
  vUv = p * 0.5 + 0.5;
  gl_Position = vec4(p, 0.0, 1.0);
}`;

const SKY_FS = `#version 300 es
precision highp float;
in vec2 vUv;
uniform vec3 uCamRight, uCamUp, uCamFwd;
uniform float uTanHalf, uAspect, uTime;
uniform vec3 uZenith, uHorizon, uGround, uSunDir, uSunColor, uCloudColor;
uniform float uSunSize, uSunGlow, uStars, uClouds, uCloudSpeed;
out vec4 fragColor;
float hash2(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
float vnoise(vec2 p) {
  vec2 i = floor(p), f = fract(p);
  f = f * f * (3.0 - 2.0 * f);
  return mix(mix(hash2(i), hash2(i + vec2(1, 0)), f.x),
             mix(hash2(i + vec2(0, 1)), hash2(i + vec2(1, 1)), f.x), f.y);
}
void main() {
  vec2 ndc = vUv * 2.0 - 1.0;
  vec3 dir = normalize(uCamFwd + uCamRight * (ndc.x * uAspect * uTanHalf) + uCamUp * (ndc.y * uTanHalf));
  float h = clamp(dir.y, -1.0, 1.0);
  vec3 col = h >= 0.0
    ? mix(uHorizon, uZenith, pow(h, 0.55))
    : mix(uHorizon, uGround, pow(-h, 0.45));

  vec3 sdir = normalize(uSunDir);
  float sd = max(dot(dir, sdir), 0.0);
  col += uSunColor * pow(sd, 10.0) * uSunGlow * 0.7;
  col += uSunColor * smoothstep(1.0 - uSunSize * 0.08, 1.0 - uSunSize * 0.02, sd) * 2.6;

  if (uClouds > 0.01 && dir.y > 0.04) {
    vec2 cuv = dir.xz / (dir.y + 0.14) * 1.4 + vec2(uTime * uCloudSpeed, uTime * uCloudSpeed * 0.4);
    // Crisp quantized pixel-art cloud puffs!
    cuv = floor(cuv * 18.0) / 18.0;
    float c = vnoise(cuv) * 0.65 + vnoise(cuv * 2.1 + 3.7) * 0.35;
    float mask = smoothstep(0.56 - uClouds * 0.25, 0.72 - uClouds * 0.15, c) * smoothstep(0.04, 0.28, dir.y);
    col = mix(col, uCloudColor, mask * 0.78);
  }
  if (uStars > 0.01 && dir.y > 0.08) {
    vec2 suv = floor(dir.xz / (dir.y + 0.25) * 140.0);
    float st = step(0.9965, hash2(suv)) * uStars * smoothstep(0.08, 0.35, dir.y);
    col += vec3(1.0, 0.96, 0.9) * st * (0.7 + 0.3 * sin(uTime * 3.0 + suv.x));
  }
  fragColor = vec4(col, 1.0);
}`;

const WATER_VS = `#version 300 es
layout(location=0) in vec2 aPos;
uniform mat4 uVP;
uniform float uLevel;
uniform float uExtent;
uniform vec2 uCenter;
out vec3 vWorldPos;
void main() {
  vec3 wp = vec3(uCenter.x + aPos.x * uExtent, uLevel, uCenter.y + aPos.y * uExtent);
  vWorldPos = wp;
  gl_Position = uVP * vec4(wp, 1.0);
}`;

const WATER_FS = `#version 300 es
precision highp float;
in vec3 vWorldPos;
uniform vec3 uCamPos, uSunDir, uSunColor, uWaterColor, uDeepColor, uFogColor, uSkyZenith, uSkyHorizon;
uniform float uTime, uAlpha, uFogStart, uFogDensity, uFogMax;
out vec4 fragColor;
void main() {
  // Crisp pixel-art water ripples & caustics (quantized to texel grid)
  vec2 p = floor(vWorldPos.xz * 7.0) / 7.0;
  float w1 = sin(p.x * 1.45 + uTime * 2.1 + sin(p.y * 0.95) * 1.25);
  float w2 = cos(p.y * 1.85 - uTime * 1.65 + p.x * 0.55);
  float w3 = sin((p.x + p.y) * 2.4 - uTime * 2.6);
  float wave = (w1 + w2) * 0.5;
  vec3 N = normalize(vec3((w1 + w3 * 0.4) * 0.08, 1.0, (w2 - w3 * 0.4) * 0.08));
  vec3 V = normalize(uCamPos - vWorldPos);
  vec3 L = normalize(uSunDir);
  vec3 R = reflect(-V, N);
  vec3 skyRefl = mix(uSkyHorizon, uSkyZenith, pow(clamp(R.y, 0.0, 1.0), 0.55));
  float fres = clamp(0.08 + 0.88 * pow(1.0 - max(dot(N, V), 0.0), 3.4), 0.0, 1.0);
  vec3 baseCol = mix(uDeepColor, uWaterColor, 0.42 + wave * 0.14);
  // Subtle pixel caustics shimmer in shallow highlights
  float caustic = smoothstep(0.62, 0.92, abs(w1 * w2)) * 0.16;
  vec3 col = mix(baseCol + uWaterColor * caustic, skyRefl, fres * 0.55);
  vec3 H = normalize(L + V);
  float nh = max(dot(N, H), 0.0);
  float spec = step(0.962, nh) * 0.95 + pow(nh, 72.0) * 0.75;
  col += uSunColor * spec;
  // Crisp pixel foam crests
  col += vec3(0.24, 0.28, 0.30) * step(0.84, wave);
  float distCam = length(uCamPos - vWorldPos);
  float fogF = min(uFogMax, 1.0 - exp(-uFogDensity * max(0.0, distCam - uFogStart)));
  col = mix(col, uFogColor, fogF);
  fragColor = vec4(col, uAlpha);
}`;

const BRIGHT_FS = `#version 300 es
precision highp float;
in vec2 vUv;
uniform sampler2D uScene;
uniform float uThreshold;
out vec4 fragColor;
void main() {
  vec3 c = texture(uScene, vUv).rgb;
  float l = dot(c, vec3(0.2126, 0.7152, 0.0722));
  fragColor = vec4(c * max(0.0, l - uThreshold) / max(l, 0.001), 1.0);
}`;

const BLUR_FS = `#version 300 es
precision highp float;
in vec2 vUv;
uniform sampler2D uTex;
uniform vec2 uStep;
out vec4 fragColor;
void main() {
  vec3 c = texture(uTex, vUv).rgb * 0.227;
  c += texture(uTex, vUv + uStep * 1.38).rgb * 0.316;
  c += texture(uTex, vUv - uStep * 1.38).rgb * 0.316;
  c += texture(uTex, vUv + uStep * 3.23).rgb * 0.070;
  c += texture(uTex, vUv - uStep * 3.23).rgb * 0.070;
  fragColor = vec4(c, 1.0);
}`;

const COMPOSITE_FS = `#version 300 es
precision highp float;
in vec2 vUv;
uniform sampler2D uScene;
uniform sampler2D uBloom;
uniform sampler2D uDof;
uniform float uBloomStrength, uExposure, uContrast, uSaturation, uVignette, uTiltShift;
out vec4 fragColor;
void main() {
  vec3 c = texture(uScene, vUv).rgb;
  vec3 b = texture(uBloom, vUv).rgb;
  // Authentic Octopath-style HD-2D tilt-shift bokeh DOF using dedicated blurred color buffer (disabled in first-person walk)
  if (uTiltShift > 0.01) {
    vec3 dof = texture(uDof, vUv).rgb;
    float distFromBand = abs(vUv.y - 0.52);
    float band = smoothstep(0.18, 0.48, distFromBand);
    c = mix(c, dof, clamp(band * uTiltShift * 1.15, 0.0, 0.88));
  }
  c += b * uBloomStrength;
  c *= uExposure;
  // ACES filmic tonemap
  c = (c * (2.51 * c + 0.03)) / (c * (2.43 * c + 0.59) + 0.14);
  c = clamp(c, 0.0, 1.0);
  c = pow(c, vec3(1.0 / 2.2));
  // Contrast & saturation
  float lum = dot(c, vec3(0.2126, 0.7152, 0.0722));
  c = mix(vec3(lum), c, uSaturation);
  c = clamp((c - 0.5) * uContrast + 0.5, 0.0, 1.0);
  vec2 vig = vUv * 2.0 - 1.0;
  c *= 1.0 - dot(vig, vig) * uVignette * 0.45;
  fragColor = vec4(c, 1.0);
}`;

function makeTarget(w, h, withDepth, hdr) {
  const fbo = gl.createFramebuffer();
  gl.bindFramebuffer(gl.FRAMEBUFFER, fbo);
  const tex = gl.createTexture();
  gl.bindTexture(gl.TEXTURE_2D, tex);
  const intFmt = hdr ? gl.RGBA16F : gl.RGBA8;
  const typ = hdr ? gl.HALF_FLOAT : gl.UNSIGNED_BYTE;
  gl.texImage2D(gl.TEXTURE_2D, 0, intFmt, w, h, 0, gl.RGBA, typ, null);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, tex, 0);
  let depth = null;
  if (withDepth) {
    depth = gl.createRenderbuffer();
    gl.bindRenderbuffer(gl.RENDERBUFFER, depth);
    gl.renderbufferStorage(gl.RENDERBUFFER, gl.DEPTH_COMPONENT24, w, h);
    gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.RENDERBUFFER, depth);
  }
  const ok = gl.checkFramebufferStatus(gl.FRAMEBUFFER) === gl.FRAMEBUFFER_COMPLETE;
  gl.bindFramebuffer(gl.FRAMEBUFFER, null);
  if (!ok) {
    gl.deleteFramebuffer(fbo); gl.deleteTexture(tex);
    if (depth) gl.deleteRenderbuffer(depth);
    throw new Error('Framebuffer incomplete');
  }
  return { fbo, tex, depth, w, h };
}

function makeShadowTarget(size) {
  const fbo = gl.createFramebuffer();
  gl.bindFramebuffer(gl.FRAMEBUFFER, fbo);
  const tex = gl.createTexture();
  gl.bindTexture(gl.TEXTURE_2D, tex);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.DEPTH_COMPONENT24, size, size, 0, gl.DEPTH_COMPONENT, gl.UNSIGNED_INT, null);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_COMPARE_MODE, gl.COMPARE_REF_TO_TEXTURE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_COMPARE_FUNC, gl.LEQUAL);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.TEXTURE_2D, tex, 0);
  gl.drawBuffers([gl.NONE]);
  gl.readBuffer(gl.NONE);
  gl.bindFramebuffer(gl.FRAMEBUFFER, null);
  return { fbo, tex, size };
}

function uploadTexture(data, w, h, wrap, isSingleChannel = false) {
  const tex = gl.createTexture();
  gl.bindTexture(gl.TEXTURE_2D, tex);
  gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
  if (isSingleChannel) {
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.R8, w, h, 0, gl.RED, gl.UNSIGNED_BYTE, data);
  } else {
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, w, h, 0, gl.RGBA, gl.UNSIGNED_BYTE, data);
  }
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
  const wMode = wrap === 'repeat' ? gl.REPEAT : gl.CLAMP_TO_EDGE;
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, wMode);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, wMode);
  return tex;
}

function computeBounds() {
  const bmin = [1e9, 1e9, 1e9], bmax = [-1e9, -1e9, -1e9];
  let any = false;
  for (const m of meshes) {
    const v = m.verts;
    const ox = m.pos[0] + (m.group ? m.group.x : 0);
    const oy = m.pos[1] + (m.group ? m.group.y : 0);
    const oz = m.pos[2] + (m.group ? m.group.z : 0);
    for (let i = 0; i < v.length; i += 11) {
      const x = v[i] + ox, y = v[i + 1] + oy, z = v[i + 2] + oz;
      if (x < bmin[0]) bmin[0] = x; if (x > bmax[0]) bmax[0] = x;
      if (y < bmin[1]) bmin[1] = y; if (y > bmax[1]) bmax[1] = y;
      if (z < bmin[2]) bmin[2] = z; if (z > bmax[2]) bmax[2] = z;
      any = true;
    }
  }
  if (!any) {
    stage.bounds = { min: [-24, 0, -24], max: [24, 20, 24], center: [0, 8, 0], radius: 34 };
  } else {
    stage.bounds = {
      min: bmin, max: bmax,
      center: [(bmin[0] + bmax[0]) * 0.5, (bmin[1] + bmax[1]) * 0.5, (bmin[2] + bmax[2]) * 0.5],
      radius: Math.hypot(bmax[0] - bmin[0], bmax[1] - bmin[1], bmax[2] - bmin[2]) * 0.5 + 4,
    };
  }
}

let hdrSupported = false;
function resize() {
  if (!gl || !canvas) return;
  DPR = rig.capture ? 1 : Math.min(window.devicePixelRatio || 1, 2);
  const nw = Math.max(1, Math.round(canvas.clientWidth * DPR));
  const nh = Math.max(1, Math.round(canvas.clientHeight * DPR));
  if (nw === W && nh === H && sceneFbo) return;
  W = nw; H = nh;
  canvas.width = W; canvas.height = H;
  if (sceneFbo) { gl.deleteFramebuffer(sceneFbo.fbo); gl.deleteTexture(sceneFbo.tex); if (sceneFbo.depth) gl.deleteRenderbuffer(sceneFbo.depth); }
  if (bloomA) { gl.deleteFramebuffer(bloomA.fbo); gl.deleteTexture(bloomA.tex); }
  if (bloomB) { gl.deleteFramebuffer(bloomB.fbo); gl.deleteTexture(bloomB.tex); }
  if (dofA) { gl.deleteFramebuffer(dofA.fbo); gl.deleteTexture(dofA.tex); }
  if (dofB) { gl.deleteFramebuffer(dofB.fbo); gl.deleteTexture(dofB.tex); }
  try { sceneFbo = makeTarget(W, H, true, hdrSupported); } catch (_) { hdrSupported = false; sceneFbo = makeTarget(W, H, true, false); }
  const bw = Math.max(1, W >> 2), bh = Math.max(1, H >> 2);
  bloomA = makeTarget(bw, bh, false, hdrSupported);
  bloomB = makeTarget(bw, bh, false, hdrSupported);
  const dw = Math.max(1, W >> 1), dh = Math.max(1, H >> 1);
  dofA = makeTarget(dw, dh, false, hdrSupported);
  dofB = makeTarget(dw, dh, false, hdrSupported);
}

function meshWorldMatrix(m) {
  let mat = m4TRS(m.pos[0], m.pos[1], m.pos[2], m.rot[0], m.rot[1], m.rot[2], m.scale[0], m.scale[1], m.scale[2]);
  if (m.group) {
    const g = m.group;
    const gm = m4TRS(g.x, g.y, g.z, (g.rot[0] || 0) * RAD, (g.rot[1] || 0) * RAD, (g.rot[2] || 0) * RAD, g.scale[0], g.scale[1], g.scale[2]);
    mat = m4Mul(gm, mat);
  }
  return mat;
}

function getCameraVectors() {
  if (rig.fpPose) {
    const fp = rig.fpPose;
    const cp = Math.cos(fp.pitch), sp = Math.sin(fp.pitch);
    const cy = Math.cos(fp.yaw), sy = Math.sin(fp.yaw);
    const right = [cy, 0, -sy];
    const fwd = [-sy * cp, sp, -cy * cp];
    const up = [
      right[1] * fwd[2] - right[2] * fwd[1],
      right[2] * fwd[0] - right[0] * fwd[2],
      right[0] * fwd[1] - right[1] * fwd[0],
    ];
    const eye = fp.eye;
    const target = [eye[0] + fwd[0], eye[1] + fwd[1], eye[2] + fwd[2]];
    const fov = (fp.fov || 72) * RAD;
    const aspect = W / Math.max(1, H);
    const view = m4LookAt(eye, target, [0, 1, 0]);
    const proj = m4Perspective(fov, aspect, 0.08, Math.max(900, stage.bounds.radius * 14));
    return { eye, target, right, up, fwd, fov, aspect, tanHalf: Math.tan(fov * 0.5), vp: m4Mul(proj, view), firstPerson: true };
  }
  const c = rig.cam;
  const yaw = c[4] * RAD, pitch = clamp(c[5], -89, 89) * RAD, d = c[3];
  const cp = Math.cos(pitch), sp = Math.sin(pitch);
  const eye = [c[0] + d * cp * Math.sin(yaw), c[1] + d * sp, c[2] + d * cp * Math.cos(yaw)];
  const target = [c[0], c[1], c[2]];
  const view = m4LookAt(eye, target, [0, 1, 0]);
  const fov = (c[6] || stage.settings.fov) * RAD;
  const aspect = W / Math.max(1, H);
  const near = clamp(d * 0.008, 0.15, 4);
  const far = Math.max(900, d * 8 + stage.bounds.radius * 6);
  const proj = m4Perspective(fov, aspect, near, far);
  const right = [view[0], view[4], view[8]];
  const up = [view[1], view[5], view[9]];
  const fwd = [-view[2], -view[6], -view[10]];
  return { eye, target, right, up, fwd, fov, aspect, tanHalf: Math.tan(fov * 0.5), vp: m4Mul(proj, view), firstPerson: false };
}

function getFrameIndex(bm, m) {
  const n = bm.colorTexs.length;
  if (n <= 1) return 0;
  const fps = m.fpsOverride || bm.fps || 4;
  return Math.floor(Math.max(0, rig.time * fps + (m.phase || 0))) % n;
}

function renderNow() {
  if (!rendererReady || !gl) return;
  resize();
  const s = stage.settings;
  const cam = getCameraVectors();

  // Sun light matrix
  const sd = s.sky.sunDir || [0.55, 0.52, 0.65];
  const sl = Math.hypot(sd[0], sd[1], sd[2]) || 1;
  const sunDir = [sd[0] / sl, sd[1] / sl, sd[2] / sl];
  const span = clamp(stage.bounds.radius * 1.08, 16, 200);
  const sc = stage.bounds.center;
  const sunEye = [sc[0] + sunDir[0] * span * 2.1, sc[1] + sunDir[1] * span * 2.1, sc[2] + sunDir[2] * span * 2.1];
  const lightVP = m4Mul(m4Ortho(-span, span, -span, span, 1, span * 5.0), m4LookAt(sunEye, sc, [0, 1, 0]));

  // 1. Shadow pass
  if (s.shadow.enabled && shadowFbo) {
    gl.bindFramebuffer(gl.FRAMEBUFFER, shadowFbo.fbo);
    gl.viewport(0, 0, shadowFbo.size, shadowFbo.size);
    gl.enable(gl.DEPTH_TEST);
    gl.depthMask(true);
    gl.clear(gl.DEPTH_BUFFER_BIT);
    gl.enable(gl.POLYGON_OFFSET_FILL);
    gl.polygonOffset(1.5, 2.5);
    gl.disable(gl.CULL_FACE);
    gl.useProgram(progShadow.p);
    gl.uniformMatrix4fv(progShadow.u.uLightVP, false, lightVP);
    gl.uniform3fv(progShadow.u.uCamRight, cam.right);
    gl.uniform1i(progShadow.u.uTex, 0);
    gl.activeTexture(gl.TEXTURE0);
    for (const m of glMeshes) {
      if (!m.castShadow || (m.group && !m.group.visible)) continue;
      const bm = glTextures.get(m.tex);
      const fi = getFrameIndex(bm, m);
      gl.bindTexture(gl.TEXTURE_2D, bm.colorTexs[fi]);
      gl.uniform1i(progShadow.u.uBillboard, m.billboard === 'y' ? 1 : (m.billboard === 'full' ? 2 : 0));
      if (m.billboard) {
        const cx = m.pos[0] + (m.group ? m.group.x : 0);
        const cy = m.pos[1] + (m.group ? m.group.y : 0);
        const cz = m.pos[2] + (m.group ? m.group.z : 0);
        gl.uniform3f(progShadow.u.uCenter, cx, cy, cz);
      } else {
        gl.uniformMatrix4fv(progShadow.u.uModel, false, meshWorldMatrix(m));
      }
      gl.bindVertexArray(m.vao);
      gl.drawArrays(gl.TRIANGLES, 0, m.vertCount);
    }
    gl.bindVertexArray(null);
    gl.disable(gl.POLYGON_OFFSET_FILL);
  }

  // 2. Main HDR scene pass
  gl.bindFramebuffer(gl.FRAMEBUFFER, sceneFbo.fbo);
  gl.viewport(0, 0, W, H);
  gl.clearDepth(1);
  gl.clear(gl.DEPTH_BUFFER_BIT);
  gl.disable(gl.BLEND);

  // Sky
  gl.disable(gl.DEPTH_TEST);
  gl.depthMask(false);
  gl.useProgram(progSky.p);
  const su = progSky.u;
  gl.uniform3fv(su.uCamRight, cam.right);
  gl.uniform3fv(su.uCamUp, cam.up);
  gl.uniform3fv(su.uCamFwd, cam.fwd);
  gl.uniform1f(su.uTanHalf, cam.tanHalf);
  gl.uniform1f(su.uAspect, cam.aspect);
  gl.uniform1f(su.uTime, rig.time);
  gl.uniform3fv(su.uZenith, hexToLinear(s.sky.zenith));
  gl.uniform3fv(su.uHorizon, hexToLinear(s.sky.horizon));
  gl.uniform3fv(su.uGround, hexToLinear(s.sky.ground));
  gl.uniform3fv(su.uSunDir, sunDir);
  gl.uniform3fv(su.uSunColor, hexToLinear(s.sky.sunColor));
  gl.uniform3fv(su.uCloudColor, hexToLinear(s.sky.cloudColor));
  gl.uniform1f(su.uSunSize, s.sky.sunSize);
  gl.uniform1f(su.uSunGlow, s.sky.sunGlow);
  gl.uniform1f(su.uStars, s.sky.stars);
  gl.uniform1f(su.uClouds, s.sky.clouds);
  gl.uniform1f(su.uCloudSpeed, s.sky.cloudSpeed);
  gl.bindVertexArray(quadVao);
  gl.drawArrays(gl.TRIANGLES, 0, 3);
  gl.bindVertexArray(null);

  // Geometry
  gl.enable(gl.DEPTH_TEST);
  gl.depthFunc(gl.LEQUAL);
  gl.depthMask(true);
  gl.useProgram(progScene.p);
  const u = progScene.u;
  gl.uniformMatrix4fv(u.uVP, false, cam.vp);
  gl.uniformMatrix4fv(u.uLightVP, false, lightVP);
  gl.uniform3fv(u.uCamPos, cam.eye);
  gl.uniform3fv(u.uCamRight, cam.right);
  gl.uniform3fv(u.uCamUp, cam.up);
  gl.uniform3fv(u.uSunDir, sunDir);
  const sunCol = hexToLinear(s.light.sun);
  gl.uniform3f(u.uSunColor, sunCol[0] * s.light.sunIntensity, sunCol[1] * s.light.sunIntensity, sunCol[2] * s.light.sunIntensity);
  gl.uniform3fv(u.uAmbSky, hexToLinear(s.light.ambientSky));
  gl.uniform3fv(u.uAmbGround, hexToLinear(s.light.ambientGround));
  gl.uniform1f(u.uAmbInt, s.light.ambientIntensity);
  gl.uniform3fv(u.uRimColor, hexToLinear(s.light.rim));
  gl.uniform1f(u.uRimInt, s.light.rimIntensity);
  gl.uniform3fv(u.uFogColor, hexToLinear(s.fog.color));
  gl.uniform1f(u.uFogStart, s.fog.start);
  gl.uniform1f(u.uFogDensity, s.fog.density);
  gl.uniform1f(u.uFogMax, s.fog.max);
  gl.uniform1f(u.uShadowStrength, s.shadow.enabled ? s.shadow.strength : 0);
  gl.uniform1f(u.uShadowBias, s.shadow.bias);
  gl.uniform1f(u.uShadowTexel, s.shadow.softness / (shadowFbo ? shadowFbo.size : 2048));
  gl.uniform1f(u.uWaterLevel, s.water ? (s.water.level ?? 0) : (stage.bounds.min ? stage.bounds.min[1] : 0));
  gl.uniform1f(u.uTime, rig.time);

  const lcount = Math.min(32, lights.length);
  gl.uniform1i(u.uLightCount, lcount);
  if (lcount > 0) {
    const lp = new Float32Array(lcount * 4), lc = new Float32Array(lcount * 4);
    for (let i = 0; i < lcount; i++) {
      const l = lights[i];
      const fl = l.flicker ? (1 + Math.sin(rig.time * l.speed + l.phase) * l.flicker + Math.sin(rig.time * l.speed * 2.13 + l.phase) * l.flicker * 0.45) : 1;
      lp[i * 4] = l.x; lp[i * 4 + 1] = l.y; lp[i * 4 + 2] = l.z; lp[i * 4 + 3] = l.radius;
      lc[i * 4] = l.color[0]; lc[i * 4 + 1] = l.color[1]; lc[i * 4 + 2] = l.color[2]; lc[i * 4 + 3] = l.intensity * fl;
    }
    gl.uniform4fv(u.uLightPos, lp);
    gl.uniform4fv(u.uLightCol, lc);
  }

  gl.activeTexture(gl.TEXTURE2);
  gl.bindTexture(gl.TEXTURE_2D, shadowFbo ? shadowFbo.tex : null);
  gl.uniform1i(u.uShadowMap, 2);
  gl.uniform1i(u.uTex, 0);
  gl.uniform1i(u.uGlowTex, 1);

  for (const m of glMeshes) {
    if (m.group && !m.group.visible) continue;
    if (m.doubleSided) gl.disable(gl.CULL_FACE); else gl.enable(gl.CULL_FACE);
    const bm = glTextures.get(m.tex);
    const fi = getFrameIndex(bm, m);
    gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, bm.colorTexs[fi]);
    gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D, bm.glowTexs[fi]);
    gl.uniform1f(u.uGlow, m.glow);
    gl.uniform1f(u.uSway, m.sway || 0);
    gl.uniform1f(u.uPhase, m.phase || 0);
    gl.uniform1i(u.uBillboard, m.billboard === 'y' ? 1 : (m.billboard === 'full' ? 2 : 0));
    if (m.billboard) {
      const cx = m.pos[0] + (m.group ? m.group.x : 0);
      const cy = m.pos[1] + (m.group ? m.group.y : 0);
      const cz = m.pos[2] + (m.group ? m.group.z : 0);
      gl.uniform3f(u.uCenter, cx, cy, cz);
    } else {
      gl.uniformMatrix4fv(u.uModel, false, meshWorldMatrix(m));
    }
    gl.bindVertexArray(m.vao);
    gl.drawArrays(gl.TRIANGLES, 0, m.vertCount);
  }

  // Particles (pixel quads)
  if (particleSystems.length && particleVao) {
    gl.disable(gl.CULL_FACE);
    gl.uniform1i(u.uBillboard, 0);
    gl.uniform1f(u.uSway, 0);
    gl.uniformMatrix4fv(u.uModel, false, new Float32Array([1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1]));
    const rx = cam.right[0], ry = cam.right[1], rz = cam.right[2];
    const ux = cam.up[0], uy = cam.up[1], uz = cam.up[2];
    for (const sys of particleSystems) {
      const bm = glTextures.get(sys.tex) || glTextures.get('__white');
      gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, bm.colorTexs[0]);
      gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D, bm.glowTexs[0]);
      gl.uniform1f(u.uGlow, sys.glow);
      const n = sys.items.length;
      const buf = new Float32Array(n * 6 * 11);
      let ptr = 0;
      for (let i = 0; i < n; i++) {
        const p = sys.items[i];
        const hs = p.size * 0.5;
        const px = p.x + Math.sin(rig.time * 1.4 + p.phase) * sys.sway;
        const py = p.y;
        const pz = p.z + Math.cos(rig.time * 1.2 + p.phase) * sys.sway;
        const c = p.c;
        const a0x = px - rx * hs - ux * hs, a0y = py - ry * hs - uy * hs, a0z = pz - rz * hs - uz * hs;
        const a1x = px + rx * hs - ux * hs, a1y = py + ry * hs - uy * hs, a1z = pz + rz * hs - uz * hs;
        const a2x = px + rx * hs + ux * hs, a2y = py + ry * hs + uy * hs, a2z = pz + rz * hs + uz * hs;
        const a3x = px - rx * hs + ux * hs, a3y = py - ry * hs + uy * hs, a3z = pz - rz * hs + uz * hs;
        buf.set([
          a0x, a0y, a0z, 0, 1, 0, 0, 1, c[0], c[1], c[2],
          a1x, a1y, a1z, 0, 1, 0, 1, 1, c[0], c[1], c[2],
          a2x, a2y, a2z, 0, 1, 0, 1, 0, c[0], c[1], c[2],
          a0x, a0y, a0z, 0, 1, 0, 0, 1, c[0], c[1], c[2],
          a2x, a2y, a2z, 0, 1, 0, 1, 0, c[0], c[1], c[2],
          a3x, a3y, a3z, 0, 1, 0, 0, 0, c[0], c[1], c[2],
        ], ptr);
        ptr += 66;
      }
      gl.bindVertexArray(particleVao);
      gl.bindBuffer(gl.ARRAY_BUFFER, particleVbo);
      gl.bufferSubData(gl.ARRAY_BUFFER, 0, buf);
      gl.drawArrays(gl.TRIANGLES, 0, n * 6);
    }
  }
  gl.bindVertexArray(null);

  // Water plane
  if (s.water && waterVao) {
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
    gl.depthMask(false);
    gl.disable(gl.CULL_FACE);
    gl.useProgram(progWater.p);
    const wu = progWater.u;
    gl.uniformMatrix4fv(wu.uVP, false, cam.vp);
    gl.uniform1f(wu.uLevel, s.water.level ?? 0);
    gl.uniform1f(wu.uExtent, s.water.extent ?? Math.max(120, stage.bounds.radius * 3));
    gl.uniform2f(wu.uCenter, stage.bounds.center[0], stage.bounds.center[2]);
    gl.uniform3fv(wu.uCamPos, cam.eye);
    gl.uniform3fv(wu.uSunDir, sunDir);
    gl.uniform3fv(wu.uSunColor, hexToLinear(s.sky.sunColor));
    gl.uniform3fv(wu.uWaterColor, hexToLinear(s.water.color || '#2b7a94'));
    gl.uniform3fv(wu.uDeepColor, hexToLinear(s.water.deepColor || '#133b54'));
    gl.uniform3fv(wu.uFogColor, hexToLinear(s.fog.color));
    gl.uniform3fv(wu.uSkyZenith, hexToLinear(s.sky.zenith));
    gl.uniform3fv(wu.uSkyHorizon, hexToLinear(s.sky.horizon));
    gl.uniform1f(wu.uTime, rig.time);
    gl.uniform1f(wu.uAlpha, s.water.alpha ?? 0.82);
    gl.uniform1f(wu.uFogStart, s.fog.start);
    gl.uniform1f(wu.uFogDensity, s.fog.density);
    gl.uniform1f(wu.uFogMax, s.fog.max);
    gl.bindVertexArray(waterVao);
    gl.drawArrays(gl.TRIANGLES, 0, 6);
    gl.bindVertexArray(null);
    gl.depthMask(true);
    gl.disable(gl.BLEND);
  }

  // 3. Half-res Tilt-Shift Color DOF + Quarter-res Bloom + Composite
  gl.disable(gl.DEPTH_TEST);
  gl.depthMask(false);
  gl.bindVertexArray(quadVao);

  const tiltVal = cam.firstPerson ? 0.0 : (s.grade.tiltShift ?? 0.28);
  if (tiltVal > 0.01 && dofA && dofB) {
    gl.useProgram(progBloomBlur.p);
    gl.activeTexture(gl.TEXTURE0);
    gl.uniform1i(progBloomBlur.u.uTex, 0);
    gl.bindFramebuffer(gl.FRAMEBUFFER, dofA.fbo);
    gl.viewport(0, 0, dofA.w, dofA.h);
    gl.bindTexture(gl.TEXTURE_2D, sceneFbo.tex);
    gl.uniform2f(progBloomBlur.u.uStep, 1.8 / dofA.w, 0);
    gl.drawArrays(gl.TRIANGLES, 0, 3);

    gl.bindFramebuffer(gl.FRAMEBUFFER, dofB.fbo);
    gl.bindTexture(gl.TEXTURE_2D, dofA.tex);
    gl.uniform2f(progBloomBlur.u.uStep, 0, 1.8 / dofB.h);
    gl.drawArrays(gl.TRIANGLES, 0, 3);

    gl.bindFramebuffer(gl.FRAMEBUFFER, dofA.fbo);
    gl.bindTexture(gl.TEXTURE_2D, dofB.tex);
    gl.uniform2f(progBloomBlur.u.uStep, 2.4 / dofA.w, 0);
    gl.drawArrays(gl.TRIANGLES, 0, 3);

    gl.bindFramebuffer(gl.FRAMEBUFFER, dofB.fbo);
    gl.bindTexture(gl.TEXTURE_2D, dofA.tex);
    gl.uniform2f(progBloomBlur.u.uStep, 0, 2.4 / dofB.h);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }

  gl.bindFramebuffer(gl.FRAMEBUFFER, bloomA.fbo);
  gl.viewport(0, 0, bloomA.w, bloomA.h);
  gl.useProgram(progBloomBright.p);
  gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, sceneFbo.tex);
  gl.uniform1i(progBloomBright.u.uScene, 0);
  gl.uniform1f(progBloomBright.u.uThreshold, s.bloom.threshold);
  gl.drawArrays(gl.TRIANGLES, 0, 3);

  gl.useProgram(progBloomBlur.p);
  gl.uniform1i(progBloomBlur.u.uTex, 0);
  gl.bindFramebuffer(gl.FRAMEBUFFER, bloomB.fbo);
  gl.bindTexture(gl.TEXTURE_2D, bloomA.tex);
  gl.uniform2f(progBloomBlur.u.uStep, s.bloom.radius / bloomA.w, 0);
  gl.drawArrays(gl.TRIANGLES, 0, 3);

  gl.bindFramebuffer(gl.FRAMEBUFFER, bloomA.fbo);
  gl.bindTexture(gl.TEXTURE_2D, bloomB.tex);
  gl.uniform2f(progBloomBlur.u.uStep, 0, s.bloom.radius / bloomA.h);
  gl.drawArrays(gl.TRIANGLES, 0, 3);

  gl.bindFramebuffer(gl.FRAMEBUFFER, null);
  gl.viewport(0, 0, W, H);
  gl.useProgram(progComposite.p);
  const cu = progComposite.u;
  gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, sceneFbo.tex); gl.uniform1i(cu.uScene, 0);
  gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D, bloomA.tex); gl.uniform1i(cu.uBloom, 1);
  gl.activeTexture(gl.TEXTURE2); gl.bindTexture(gl.TEXTURE_2D, dofB ? dofB.tex : sceneFbo.tex); gl.uniform1i(cu.uDof, 2);
  gl.uniform1f(cu.uBloomStrength, s.bloom.strength);
  gl.uniform1f(cu.uExposure, s.exposure);
  gl.uniform1f(cu.uContrast, s.grade.contrast);
  gl.uniform1f(cu.uSaturation, s.grade.saturation);
  gl.uniform1f(cu.uVignette, s.grade.vignette ?? 0.24);
  gl.uniform1f(cu.uTiltShift, tiltVal);
  gl.drawArrays(gl.TRIANGLES, 0, 3);
  gl.bindVertexArray(null);
}

function wrapCoord(val, lo, hi) {
  const span = hi - lo;
  if (span <= 1e-5) return lo;
  return lo + ((((val - lo) % span) + span) % span);
}

function setParticlesAt(t) {
  for (const sys of particleSystems) {
    const bmin = sys.bmin, bmax = sys.bmax;
    for (let i = 0; i < sys.items.length; i++) {
      const p = sys.items[i];
      p.x = wrapCoord(p.x0 + p.vx * t, bmin[0], bmax[0]);
      p.y = wrapCoord(p.y0 + p.vy * t, bmin[1], bmax[1]);
      p.z = wrapCoord(p.z0 + p.vz * t, bmin[2], bmax[2]);
    }
  }
}

let rafHandle = 0, lastFrame = 0;
function frameLoop(now) {
  rafHandle = 0;
  const dt = lastFrame ? clamp((now - lastFrame) / 1000, 0, 0.1) : 1 / 60;
  lastFrame = now;
  if (rig.playing) {
    const d = dt * (stage.settings.timeSpeed || 1);
    rig.time += d;
    setParticlesAt(rig.time);
    if (stage.update) {
      try { stage.update(B, rig.time, d); } catch (_) {}
    }
  }
  if (!rig.fpPose) {
    if (rig.autoOrbit && !rig.capture) {
      rig.goal[4] += (stage.settings.camera.autoOrbit || 1.25) * dt;
    }
    const k = 1 - Math.exp(-dt * 12);
    for (let i = 0; i < 7; i++) {
      const diff = i === 4 ? ((((rig.goal[i] - rig.cam[i]) + 180) % 360 + 360) % 360 - 180) : (rig.goal[i] - rig.cam[i]);
      rig.cam[i] += diff * k;
    }
  }
  renderNow();
  if (!rig.capture && rendererReady) rafHandle = requestAnimationFrame(frameLoop);
}

function initRenderer() {
  canvas = document.getElementById('stage');
  rig.capture = new URLSearchParams(location.search).has('capture');
  if (rig.capture) {
    document.body.classList.add('capture', 'hide-hud');
    rig.autoOrbit = false;
    rig.time = parseFloat(new URLSearchParams(location.search).get('t') || '0') || 0;
  }
  rig.cam = stage.hero.slice();
  rig.goal = stage.hero.slice();

  gl = canvas.getContext('webgl2', {
    alpha: false, antialias: false, depth: false,
    preserveDrawingBuffer: rig.capture, powerPreference: 'high-performance',
  });
  if (!gl) {
    document.body.classList.add('no-webgl');
    throw new Error('WebGL 2 is required');
  }
  hdrSupported = !!gl.getExtension('EXT_color_buffer_float');
  computeBounds();

  progScene = link(SCENE_VS, SCENE_FS);
  progShadow = link(SHADOW_VS, SHADOW_FS);
  progSky = link(QUAD_VS, SKY_FS);
  progWater = link(WATER_VS, WATER_FS);
  progBloomBright = link(QUAD_VS, BRIGHT_FS);
  progBloomBlur = link(QUAD_VS, BLUR_FS);
  progComposite = link(QUAD_VS, COMPOSITE_FS);
  quadVao = gl.createVertexArray();
  shadowFbo = stage.settings.shadow.enabled ? makeShadowTarget(stage.settings.shadow.size || 2048) : null;

  // Water quad
  waterVao = gl.createVertexArray();
  gl.bindVertexArray(waterVao);
  const wvbo = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, wvbo);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1,-1, 1,-1, 1,1, -1,-1, 1,1, -1,1]), gl.STATIC_DRAW);
  gl.enableVertexAttribArray(0);
  gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
  gl.bindVertexArray(null);

  // Upload all bitmaps
  let totalTexels = 0;
  for (const [name, bm] of bitmaps.entries()) {
    const colorTexs = bm.frames.map(f => uploadTexture(f.data, f.w, f.h, bm.wrap, false));
    const glowTexs = bm.frames.map(f => uploadTexture(f.glow, f.w, f.h, bm.wrap, true));
    glTextures.set(name, { colorTexs, glowTexs, w: bm.w, h: bm.h, fps: bm.fps });
    if (!name.startsWith('__')) totalTexels += bm.w * bm.h * bm.frames.length;
  }

  // Upload all meshes
  glMeshes = meshes.map(m => {
    const vao = gl.createVertexArray();
    gl.bindVertexArray(vao);
    const vbo = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
    gl.bufferData(gl.ARRAY_BUFFER, m.verts, gl.STATIC_DRAW);
    const stride = 11 * 4;
    gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 3, gl.FLOAT, false, stride, 0);
    gl.enableVertexAttribArray(1); gl.vertexAttribPointer(1, 3, gl.FLOAT, false, stride, 12);
    gl.enableVertexAttribArray(2); gl.vertexAttribPointer(2, 2, gl.FLOAT, false, stride, 24);
    gl.enableVertexAttribArray(3); gl.vertexAttribPointer(3, 3, gl.FLOAT, false, stride, 32);
    gl.bindVertexArray(null);
    return { ...m, vao, vbo, vertCount: m.verts.length / 11 };
  });

  // Particle scratch buffer
  if (particleSystems.length) {
    particleCap = Math.max(...particleSystems.map(s => s.items.length));
    particleVao = gl.createVertexArray();
    gl.bindVertexArray(particleVao);
    particleVbo = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, particleVbo);
    gl.bufferData(gl.ARRAY_BUFFER, particleCap * 6 * 11 * 4, gl.DYNAMIC_DRAW);
    const stride = 11 * 4;
    gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 3, gl.FLOAT, false, stride, 0);
    gl.enableVertexAttribArray(1); gl.vertexAttribPointer(1, 3, gl.FLOAT, false, stride, 12);
    gl.enableVertexAttribArray(2); gl.vertexAttribPointer(2, 2, gl.FLOAT, false, stride, 24);
    gl.enableVertexAttribArray(3); gl.vertexAttribPointer(3, 3, gl.FLOAT, false, stride, 32);
    gl.bindVertexArray(null);
  }

  resize();
  rendererReady = true;
  stage.ready = true;

  const chipVox = document.getElementById('chipVox');
  const uniqueBms = [...bitmaps.keys()].filter(k => !k.startsWith('__')).length;
  if (chipVox) chipVox.textContent = `${uniqueBms} bitmaps · ${totalTexels.toLocaleString()} px`;
  const loading = document.getElementById('loading');
  if (loading) loading.classList.add('done');

  const allShots = [stage.hero, ...stage.shots];
  const api = {
    ready: true,
    engine: 'pixel-forge-hd2d',
    count: Math.max(glMeshes.length, totalTexels),
    bitmapCount: uniqueBms,
    texelCount: totalTexels,
    primitiveCount: glMeshes.length,
    bounds: stage.bounds,
    hero: stage.hero,
    shots: stage.shots,
    meta: stage.meta,
    settings: stage.settings,
    canvas,
    state: () => ({
      live: rig.playing,
      time: rig.time,
      cam: rig.cam.slice(),
      goal: rig.goal.slice(),
      autoOrbit: rig.autoOrbit,
      capture: rig.capture,
      hud: !document.body.classList.contains('hide-hud'),
    }),
    setPlaying(v) { rig.playing = !!v; return rig.playing; },
    setAutoOrbit(v) { rig.autoOrbit = !!v; return rig.autoOrbit; },
    setHudVisible(v) { document.body.classList.toggle('hide-hud', !v); },
    goTo(c, immediate = false) {
      if (!c) return;
      rig.goal = [c[0] || 0, c[1] || 0, c[2] || 0, c[3] || 52, c[4] || 0, c[5] ?? 24, c[6] || stage.settings.fov];
      rig.autoOrbit = false;
      if (immediate || rig.capture) {
        rig.cam = rig.goal.slice();
        renderNow();
      }
    },
    setCamera(c) { api.goTo(c, true); },
    setShot(i) { if (allShots[i]) api.goTo(allShots[i], true); },
    reset() { api.goTo(stage.hero, false); },
    orbit(dx, dy) {
      rig.autoOrbit = false;
      const lim = stage.settings.camera;
      rig.goal[4] -= dx * 0.28;
      rig.goal[5] = clamp(rig.goal[5] + dy * 0.22, lim.minPitch, lim.maxPitch);
    },
    zoom(factor) {
      rig.autoOrbit = false;
      const lim = stage.settings.camera;
      rig.goal[3] = clamp(rig.goal[3] * factor, lim.minDist, lim.maxDist);
    },
    pan(dx, dy) {
      rig.autoOrbit = false;
      const scale = rig.goal[3] * 2 * Math.tan((rig.goal[6] || 42) * RAD * 0.5) / Math.max(1, canvas.clientHeight);
      const yaw = rig.goal[4] * RAD, pitch = rig.goal[5] * RAD;
      const rx = Math.cos(yaw), rz = -Math.sin(yaw);
      const ux = -Math.sin(yaw) * Math.sin(pitch), uy = Math.cos(pitch), uz = -Math.cos(yaw) * Math.sin(pitch);
      rig.goal[0] += scale * (-dx * rx + dy * ux);
      rig.goal[1] += scale * (dy * uy);
      rig.goal[2] += scale * (-dx * rz + dy * uz);
    },
    renderAt(t = rig.time, c = null) {
      if (c) {
        const nc = [c[0] || 0, c[1] || 0, c[2] || 0, c[3] || 52, c[4] || 0, c[5] ?? 24, c[6] || stage.settings.fov];
        rig.goal = nc.slice();
        rig.cam = nc.slice();
      }
      const prevT = rig.time;
      rig.time = Number(t) || 0;
      const dt = rig.time >= prevT ? clamp(rig.time - prevT, 0, 0.1) : 0;
      setParticlesAt(rig.time);
      if (stage.update) { try { stage.update(B, rig.time, dt); } catch (_) {} }
      renderNow();
    },
    present(t = rig.time, c = null) {
      api.renderAt(t, c);
    },
    capture(t = rig.time, c = null, mime = 'image/png', quality) {
      api.renderAt(t, c);
      return canvas.toDataURL(mime, quality);
    },
    webglError: () => gl.getError(),
    _walk: {
      engine: 'pixel-forge-hd2d',
      canvas,
      bounds: stage.bounds,
      hero: stage.hero,
      shots: stage.shots,
      meta: stage.meta,
      colliderBoxes,
      waterLevel: stage.settings.water ? (stage.settings.water.level ?? 0) : null,
      setFirstPerson(pose) {
        rig.fpPose = pose ? { eye: pose.eye.slice(), yaw: pose.yaw, pitch: pose.pitch, fov: pose.fov || 72 } : null;
        if (rig.capture) renderNow();
      },
    },
  };

  window.world = window.__VOXEL_BENCH__ = window.__BITMAP_WORLD__ = api;
  window.addEventListener('resize', () => { resize(); renderNow(); });

  if (rig.capture) {
    if (stage.update) { try { stage.update(B, rig.time, 0); } catch (_) {} }
    renderNow();
  } else {
    rafHandle = requestAnimationFrame(frameLoop);
  }
}
})();
