/* ============================================================================
   Voxel Forge — compact WebGL2 voxel scene engine
   Instanced cuboids · sun + PCF shadows · HDR bloom · planar water reflections
   · procedural sky · FXAA · voxel text · dynamic groups & particles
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
const _hexCache = new Map();
function hexToLinear(hex) {
  let h = hex.trim();
  if (h[0] === '#') h = h.slice(1);
  if (h.length === 3) h = h[0] + h[0] + h[1] + h[1] + h[2] + h[2];
  if (!/^[0-9a-fA-F]{6}$/.test(h)) throw new Error('Invalid colour: ' + JSON.stringify(hex));
  let v = _hexCache.get(h);
  if (!v) {
    v = [srgbToLinear(parseInt(h.slice(0, 2), 16) / 255),
         srgbToLinear(parseInt(h.slice(2, 4), 16) / 255),
         srgbToLinear(parseInt(h.slice(4, 6), 16) / 255)];
    _hexCache.set(h, v);
  }
  return v;
}
function parseColor(value) {
  if (Array.isArray(value)) {
    if (value.length === 3 && typeof value[0] === 'number') {
      return [value[0], value[1], value[2]];
    }
    return parseColor(value[Math.floor(rand() * value.length)]);
  }
  if (typeof value !== 'string') throw new Error('Colour must be a hex string or array');
  let s = value.trim();
  if (!s) throw new Error('Empty colour');
  if (/\s/.test(s)) {
    const parts = s.split(/\s+/);
    return hexToLinear(parts[Math.floor(rand() * parts.length)]);
  }
  return hexToLinear(s);
}

/* ------------------------------------------------------------ QUATERNIONS */
/* Euler degrees, order: rotate X (pitch), then Y (yaw), then Z (roll). */
function qFromEuler(deg) {
  const rx = (deg[0] || 0) * RAD * 0.5, ry = (deg[1] || 0) * RAD * 0.5, rz = (deg[2] || 0) * RAD * 0.5;
  const cx = Math.cos(rx), sx = Math.sin(rx), cy = Math.cos(ry), sy = Math.sin(ry), cz = Math.cos(rz), sz = Math.sin(rz);
  return [
    sx * cy * cz - cx * sy * sz,
    cx * sy * cz + sx * cy * sz,
    cx * cy * sz - sx * sy * cz,
    cx * cy * cz + sx * sy * sz,
  ];
}
function qMul(a, b) {
  return [
    a[3] * b[0] + a[0] * b[3] + a[1] * b[2] - a[2] * b[1],
    a[3] * b[1] - a[0] * b[2] + a[1] * b[3] + a[2] * b[0],
    a[3] * b[2] + a[0] * b[1] - a[1] * b[0] + a[2] * b[3],
    a[3] * b[3] - a[0] * b[0] - a[1] * b[1] - a[2] * b[2],
  ];
}
function qNorm(q) {
  const l = Math.hypot(q[0], q[1], q[2], q[3]) || 1;
  return [q[0] / l, q[1] / l, q[2] / l, q[3] / l];
}
function qRot(q, v) {
  const x = q[0], y = q[1], z = q[2], w = q[3];
  const ix = w * v[0] + y * v[2] - z * v[1];
  const iy = w * v[1] + z * v[0] - x * v[2];
  const iz = w * v[2] + x * v[1] - y * v[0];
  const iw = -x * v[0] - y * v[1] - z * v[2];
  return [
    ix * w + iw * -x + iy * -z - iz * -y,
    iy * w + iw * -y + iz * -x - ix * -z,
    iz * w + iw * -z + ix * -y - iy * -x,
  ];
}
const QI = [0, 0, 0, 1];
function qFromUnitVectors(a, b) {
  const d = a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
  if (d > 0.999999) return QI;
  if (d < -0.999999) {
    let axis = Math.abs(a[0]) < 0.9 ? [1, 0, 0] : [0, 1, 0];
    const cx = a[1] * axis[2] - a[2] * axis[1];
    const cy = a[2] * axis[0] - a[0] * axis[2];
    const cz = a[0] * axis[1] - a[1] * axis[0];
    const l = Math.hypot(cx, cy, cz) || 1;
    return [cx / l, cy / l, cz / l, 0];
  }
  const cx = a[1] * b[2] - a[2] * b[1];
  const cy = a[2] * b[0] - a[0] * b[2];
  const cz = a[0] * b[1] - a[1] * b[0];
  return qNorm([cx, cy, cz, 1 + d]);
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

/* --------------------------------------------------------------- 5x7 FONT */
const FONT = {
  A: ['01110', '10001', '10001', '11111', '10001', '10001', '10001'],
  B: ['11110', '10001', '10001', '11110', '10001', '10001', '11110'],
  C: ['01110', '10001', '10000', '10000', '10000', '10001', '01110'],
  D: ['11110', '10001', '10001', '10001', '10001', '10001', '11110'],
  E: ['11111', '10000', '10000', '11110', '10000', '10000', '11111'],
  F: ['11111', '10000', '10000', '11110', '10000', '10000', '10000'],
  G: ['01110', '10001', '10000', '10111', '10001', '10001', '01111'],
  H: ['10001', '10001', '10001', '11111', '10001', '10001', '10001'],
  I: ['11111', '00100', '00100', '00100', '00100', '00100', '11111'],
  J: ['00111', '00010', '00010', '00010', '00010', '10010', '01100'],
  K: ['10001', '10010', '10100', '11000', '10100', '10010', '10001'],
  L: ['10000', '10000', '10000', '10000', '10000', '10000', '11111'],
  M: ['10001', '11011', '10101', '10101', '10001', '10001', '10001'],
  N: ['10001', '11001', '10101', '10011', '10001', '10001', '10001'],
  O: ['01110', '10001', '10001', '10001', '10001', '10001', '01110'],
  P: ['11110', '10001', '10001', '11110', '10000', '10000', '10000'],
  Q: ['01110', '10001', '10001', '10001', '10101', '10010', '01101'],
  R: ['11110', '10001', '10001', '11110', '10100', '10010', '10001'],
  S: ['01111', '10000', '10000', '01110', '00001', '00001', '11110'],
  T: ['11111', '00100', '00100', '00100', '00100', '00100', '00100'],
  U: ['10001', '10001', '10001', '10001', '10001', '10001', '01110'],
  V: ['10001', '10001', '10001', '10001', '10001', '01010', '00100'],
  W: ['10001', '10001', '10001', '10101', '10101', '10101', '01010'],
  X: ['10001', '10001', '01010', '00100', '01010', '10001', '10001'],
  Y: ['10001', '10001', '01010', '00100', '00100', '00100', '00100'],
  Z: ['11111', '00001', '00010', '00100', '01000', '10000', '11111'],
  '0': ['01110', '10001', '10011', '10101', '11001', '10001', '01110'],
  '1': ['00100', '01100', '00100', '00100', '00100', '00100', '01110'],
  '2': ['01110', '10001', '00001', '00010', '00100', '01000', '11111'],
  '3': ['11110', '00001', '00001', '01110', '00001', '00001', '11110'],
  '4': ['00010', '00110', '01010', '10010', '11111', '00010', '00010'],
  '5': ['11111', '10000', '11110', '00001', '00001', '10001', '01110'],
  '6': ['00110', '01000', '10000', '11110', '10001', '10001', '01110'],
  '7': ['11111', '00001', '00010', '00100', '01000', '01000', '01000'],
  '8': ['01110', '10001', '10001', '01110', '10001', '10001', '01110'],
  '9': ['01110', '10001', '10001', '01111', '00001', '00010', '01100'],
  ' ': ['00000', '00000', '00000', '00000', '00000', '00000', '00000'],
  '.': ['00000', '00000', '00000', '00000', '00000', '01100', '01100'],
  ',': ['00000', '00000', '00000', '00000', '01100', '00100', '01000'],
  '-': ['00000', '00000', '00000', '11111', '00000', '00000', '00000'],
  '!': ['00100', '00100', '00100', '00100', '00100', '00000', '00100'],
  "'": ['00100', '00100', '00000', '00000', '00000', '00000', '00000'],
  ':': ['00000', '01100', '01100', '00000', '01100', '01100', '00000'],
  '/': ['00001', '00010', '00010', '00100', '01000', '01000', '10000'],
  '?': ['01110', '10001', '00001', '00010', '00100', '00000', '00100'],
  '&': ['01100', '10010', '10100', '01000', '10101', '10010', '01101'],
  '+': ['00000', '00100', '00100', '11111', '00100', '00100', '00000'],
  '=': ['00000', '00000', '11111', '00000', '11111', '00000', '00000'],
  '_': ['00000', '00000', '00000', '00000', '00000', '00000', '11111'],
  '*': ['00000', '10101', '01110', '11111', '01110', '10101', '00000'],
  '<': ['00001', '00010', '00100', '01000', '00100', '00010', '00001'],
  '>': ['10000', '01000', '00100', '00010', '00100', '01000', '10000'],
  '(': ['00010', '00100', '01000', '01000', '01000', '00100', '00010'],
  ')': ['01000', '00100', '00010', '00010', '00010', '00100', '01000'],
  '#': ['01010', '01010', '11111', '01010', '11111', '01010', '01010'],
};

/* ----------------------------------------------------------------- STATE */
const DEFAULTS = {
  fov: 38,
  exposure: 1.0,
  grade: { contrast: 1.035, saturation: 1.07 },
  vignette: 0.34,
  grain: 0.018,
  sun: { azimuth: -38, elevation: 36, color: '#fff0d2', intensity: 2.25 },
  sky: { zenith: '#3d74c4', horizon: '#ffd8b2', ground: '#d6a27e', sunColor: '#ffe4b8', sunSize: 0.03, sunGlow: 0.85, stars: 0, clouds: 0.0, cloudColor: '#ffffff', cloudSpeed: 0.004 },
  ambient: { sky: '#a7c2ee', ground: '#786a58', intensity: 0.62 },
  fog: { color: null, density: 0.0026, start: 95, max: 0.82 },
  bloom: { strength: 0.55, threshold: 1.0, knee: 0.45, radius: 1.25 },
  shadow: { enabled: true, center: null, span: 0, strength: 0.88, resolution: 2048, bias: 0.0005, normalBias: 0.12, softness: 1.6 },
  water: null,
  camera: { minDist: 10, maxDist: 320, minPitch: 3, maxPitch: 86, autoOrbit: 1.35 },
  timeSpeed: 1.0,
  fxaa: true,
};

function deepMerge(base, over) {
  if (over === undefined || over === null) return structuredClone(base);
  if (Array.isArray(base) || Array.isArray(over) || typeof base !== 'object' || typeof over !== 'object' || base === null || over === null) return structuredClone(over);
  const out = {};
  for (const k of new Set([...Object.keys(base), ...Object.keys(over)])) {
    if (k in over) out[k] = k in base ? deepMerge(base[k], over[k]) : structuredClone(over[k]);
    else out[k] = structuredClone(base[k]);
  }
  return out;
}

const V = {};
window.V = V;

let stage = null;               // active build context
const boxes = [];               // static / group-member records
const dynHandles = [];          // V.dyn handles
const groups = [];              // V.group objects
let finalized = false;
let worldAPI = null;

function requireBuilding(what) {
  if (finalized) throw new Error(what + '() cannot be called after the world is built');
}
function requireLive() {
  if (!finalized) throw new Error('World has not been built yet');
}

/* ----------------------------------------------------------- AUTHOR HELPERS */
V.seed = (n) => { seedRng(n); };
V.rand = rrange;
V.range = rrange;
V.pick = pick;
V.chance = chance;
V.clamp = clamp;
V.lerp = lerp;
V.mix = (a, b, t) => {
  const ca = parseColor(a), cb = parseColor(b);
  return [lerp(ca[0], cb[0], t), lerp(ca[1], cb[1], t), lerp(ca[2], cb[2], t)];
};
V.shade = (c, f) => {
  const ca = parseColor(c);
  return [Math.min(1, ca[0] * f), Math.min(1, ca[1] * f), Math.min(1, ca[2] * f)];
};
V.palette = (...args) => args.flat().join(' ');

V.group = (opts = {}) => {
  requireBuilding('group');
  const g = {
    x: opts.x || 0, y: opts.y || 0, z: opts.z || 0,
    quat: qFromEuler(opts.rot || [0, 0, 0]),
    dynamic: !!opts.dynamic,
    visible: opts.visible !== false,
    members: [],
    set(patch) {
      if (!this.dynamic) throw new Error('Only groups created with {dynamic:true} can be animated');
      if (patch.x !== undefined) this.x = patch.x;
      if (patch.y !== undefined) this.y = patch.y;
      if (patch.z !== undefined) this.z = patch.z;
      if (patch.rot !== undefined) this.quat = qFromEuler(patch.rot);
      if (patch.visible !== undefined) this.visible = patch.visible;
      return this;
    },
  };
  groups.push(g);
  return g;
};

function pushBox(x, y, z, w, h, d, color, opts = {}, quatOverride) {
  const rec = {
    x, y, z, w, h, d,
    c: parseColor(color),
    glow: opts.glow || 0,
    quat: quatOverride || qFromEuler(opts.rot || [0, 0, 0]),
    group: opts.group || null,
    visible: opts.visible !== false,
  };
  if (rec.group && !rec.group.dynamic) rec.group.members.push(rec);
  boxes.push(rec);
  return rec;
}
V.box = (x, y, z, w, h, d, color, opts = {}) => {
  requireBuilding('box');
  return pushBox(x, y, z, w, h, d, color, opts);
};

V.dyn = (x, y, z, w, h, d, color, opts = {}) => {
  requireBuilding('dyn');
  const handle = {
    x, y, z, w, h, d,
    c: parseColor(color),
    glow: opts.glow || 0,
    quat: qFromEuler(opts.rot || [0, 0, 0]),
    group: opts.group || null,
    visible: opts.visible !== false,
    _slot: -1,
    _kind: 'dyn',
    set(patch) {
      if (patch.x !== undefined) this.x = patch.x;
      if (patch.y !== undefined) this.y = patch.y;
      if (patch.z !== undefined) this.z = patch.z;
      if (patch.w !== undefined) this.w = patch.w;
      if (patch.h !== undefined) this.h = patch.h;
      if (patch.d !== undefined) this.d = patch.d;
      if (patch.color !== undefined) this.c = parseColor(patch.color);
      if (patch.glow !== undefined) this.glow = patch.glow;
      if (patch.rot !== undefined) this.quat = qFromEuler(patch.rot);
      if (patch.visible !== undefined) this.visible = patch.visible;
      return this;
    },
  };
  handle.set = handle.set.bind(handle);
  dynHandles.push(handle);
  return handle;
};

V.line = (x1, y1, z1, x2, y2, z2, thickness, color, opts = {}) => {
  requireBuilding('line');
  const dx = x2 - x1, dy = y2 - y1, dz = z2 - z1;
  const len = Math.hypot(dx, dy, dz);
  if (len < 1e-6) return null;
  const q = qFromUnitVectors([0, 1, 0], [dx / len, dy / len, dz / len]);
  return pushBox((x1 + x2) / 2, (y1 + y2) / 2, (z1 + z2) / 2, thickness, len, thickness, color, opts, q);
};

V.rope = (x1, y1, z1, x2, y2, z2, sag, thickness, color, opts = {}) => {
  requireBuilding('rope');
  const segs = opts.segments || 12;
  let px = x1, py = y1, pz = z1;
  for (let i = 1; i <= segs; i++) {
    const u = i / segs;
    const nx = lerp(x1, x2, u), nz = lerp(z1, z2, u);
    const ny = lerp(y1, y2, u) - sag * 4 * u * (1 - u);
    V.line(px, py, pz, nx, ny, nz, thickness, color, opts);
    px = nx; py = ny; pz = nz;
  }
};

V.text = (str, x, y, z, opts = {}) => {
  requireBuilding('text');
  const text = String(str).toUpperCase();
  const size = opts.size === undefined ? 1 : opts.size;
  const thickness = opts.thickness === undefined ? Math.max(0.3, size * 0.85) : opts.thickness;
  const plane = opts.plane || 'xy';
  const align = opts.align || 'left';
  const dir = opts.dir === -1 ? -1 : 1;
  const glow = opts.glow === undefined ? 0 : opts.glow;
  const group = opts.group || null;
  const gap = opts.gap === undefined ? 1 : opts.gap;
  const fill = opts.fill === undefined ? 0.94 : opts.fill;
  const col = parseColor(opts.color || '#ffffff');
  const n = text.length;
  if (!n) return;
  const width = (n * 5 + (n - 1) * gap) * size;
  let start;
  const origin = plane === 'zy' ? z : x;
  if (dir > 0) start = align === 'center' ? origin - width / 2 : align === 'right' ? origin - width : origin;
  else start = align === 'center' ? origin + width / 2 : origin;
  let cursor = 0;
  for (let ci = 0; ci < n; ci++) {
    const glyph = FONT[text[ci]] || FONT['?'];
    for (let row = 0; row < 7; row++) {
      for (let colI = 0; colI < 5; colI++) {
        if (glyph[row][colI] !== '1') continue;
        const along = (cursor + colI + 0.5) * size;
        const up = y + (6.5 - row) * size;
        if (plane === 'xy') {
          V.box(start + dir * along, up, z, size * fill, size * fill, thickness, col, { glow, group });
        } else if (plane === 'zy') {
          V.box(x, up, start + dir * along, thickness, size * fill, size * fill, col, { glow, group });
        } else {
          throw new Error('text plane must be "xy" or "zy"');
        }
      }
    }
    cursor += 5 + gap;
  }
};

/* ------------------------------------------------------------- WORLD SETUP */
function normCam(cam, fovDefault) {
  if (!cam) return null;
  if (Array.isArray(cam)) {
    return [cam[0] ?? 0, cam[1] ?? 0, cam[2] ?? 0, cam[3] ?? 60, cam[4] ?? 0, cam[5] ?? 20, cam[6] ?? fovDefault];
  }
  return [cam.target ? cam.target[0] : cam.x || 0, cam.target ? cam.target[1] : cam.y || 0, cam.target ? cam.target[2] : cam.z || 0,
          cam.dist ?? cam.distance ?? 60, cam.yaw ?? 0, cam.pitch ?? 20, cam.fov ?? fovDefault];
}

V.setWorld = (cfg) => {
  if (stage) throw new Error('setWorld called twice');
  const settings = deepMerge(DEFAULTS, cfg.settings || {});
  const fov = settings.fov;
  const hero = normCam(cfg.hero, fov);
  if (!hero) throw new Error('hero camera is required');
  const shots = (cfg.shots || []).map((c) => normCam(c, fov));
  const meta = {
    title: cfg.title || 'Voxel World',
    subtitle: cfg.subtitle || '',
    features: cfg.features || [],
    accent: cfg.accent || '#f2c777',
    shotLabels: cfg.shotLabels || ['Hero', 'Vista', 'Detail', 'Aerial'],
    hero, shots,
  };
  const cfgFull = Object.assign(cfg, { settings, meta, hero, shots });
  stage = { cfg: cfgFull, settings, meta, hero, shots };
  seedRng(cfg.seed || 0x51f15e);
  finalized = false;
  if (typeof cfg.build === 'function') cfg.build(V);
  finalized = true;
  initWorld(cfgFull);
};

/* ------------------------------------------------------------- RENDERER */
const _tm = {};
function mat4Tmp() { return _tm; }

function createProgram(gl, vsSrc, fsSrc, name) {
  const compile = (type, src) => {
    const sh = gl.createShader(type);
    gl.shaderSource(sh, src);
    gl.compileShader(sh);
    if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
      const log = gl.getShaderInfoLog(sh);
      gl.deleteShader(sh);
      throw new Error(`Shader compile failed (${name}):\n${log}`);
    }
    return sh;
  };
  const vs = compile(gl.VERTEX_SHADER, vsSrc);
  const fs = compile(gl.FRAGMENT_SHADER, fsSrc);
  const p = gl.createProgram();
  gl.attachShader(p, vs); gl.attachShader(p, fs);
  gl.linkProgram(p);
  gl.deleteShader(vs); gl.deleteShader(fs);
  if (!gl.getProgramParameter(p, gl.LINK_STATUS)) {
    const log = gl.getProgramInfoLog(p);
    gl.deleteProgram(p);
    throw new Error(`Program link failed (${name}):\n${log}`);
  }
  const uniforms = {};
  const n = gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS);
  for (let i = 0; i < n; i++) {
    const info = gl.getActiveUniform(p, i);
    uniforms[info.name] = gl.getUniformLocation(p, info.name);
  }
  return { p, u: uniforms, name };
}

const VS_SCENE = `#version 300 es
precision highp float;
layout(location=0) in vec3 aInstPos;
layout(location=1) in vec3 aInstSize;
layout(location=2) in vec3 aInstColor;
layout(location=3) in float aInstGlow;
layout(location=4) in vec4 aInstQuat;
layout(location=5) in vec3 aCorner;
layout(location=6) in vec3 aNormal;
uniform mat4 uVP;
out vec3 vWorld;
out vec3 vNormal;
out vec3 vColor;
out float vGlow;
out vec3 vNormalL;
vec3 qrot(vec4 q, vec3 v){
  return v + 2.0*cross(q.xyz, cross(q.xyz, v) + q.w*v);
}
void main(){
  vec3 local = aCorner * aInstSize;
  vec3 world = aInstPos + qrot(aInstQuat, local);
  vWorld = world;
  vNormal = qrot(aInstQuat, aNormal);
  vNormalL = normalize(vNormal);
  vColor = aInstColor;
  vGlow = aInstGlow;
  gl_Position = uVP * vec4(world, 1.0);
}`;

const FS_SCENE = `#version 300 es
precision highp float;
precision highp sampler2DShadow;
in vec3 vWorld;
in vec3 vNormal;
in vec3 vColor;
in float vGlow;
in vec3 vNormalL;
uniform vec3 uCamPos;
uniform vec3 uSunDir;
uniform vec3 uSunColor;
uniform vec3 uSkyAmb;
uniform vec3 uGroundAmb;
uniform vec3 uFogColor;
uniform float uFogDensity;
uniform float uFogStart;
uniform float uFogMax;
uniform float uClipY;
uniform float uShadowStrength;
uniform float uShadowBias;
uniform float uShadowNormalBias;
uniform float uShadowTexel;
uniform float uShadowSoft;
uniform mat4 uLightVP;
uniform highp sampler2DShadow uShadowMap;
out vec4 outColor;

float sampleShadow(vec3 p, vec3 N){
  vec4 lp = uLightVP * vec4(p + N * uShadowNormalBias, 1.0);
  vec3 pc = lp.xyz * 0.5 + 0.5;
  if (pc.x < 0.002 || pc.x > 0.998 || pc.y < 0.002 || pc.y > 0.998 || pc.z > 1.0) return 1.0;
  float bias = uShadowBias;
  float sum = 0.0;
  float o = uShadowTexel * uShadowSoft;
  for (int y = -1; y <= 1; y++) {
    for (int x = -1; x <= 1; x++) {
      sum += texture(uShadowMap, vec3(pc.xy + vec2(float(x), float(y)) * o, pc.z - bias));
    }
  }
  return sum / 9.0;
}

void main(){
  if (vWorld.y < uClipY) discard;
  vec3 N = normalize(vNormalL);
  float ndl = max(dot(N, uSunDir), 0.0);
  float sh = mix(1.0, sampleShadow(vWorld, N), uShadowStrength);
  vec3 hemi = mix(uGroundAmb, uSkyAmb, clamp(N.y * 0.5 + 0.5, 0.0, 1.0));
  vec3 direct = uSunColor * ndl * sh;
  float glow = max(vGlow, 0.0);
  vec3 base = vColor;
  vec3 lit = base * (hemi + direct) * (1.0 - 0.82 * min(glow, 1.0));
  vec3 emis = base * glow * 2.35;
  vec3 col = lit + emis;
  float dist = length(vWorld - uCamPos);
  float fog = clamp(1.0 - exp(-max(dist - uFogStart, 0.0) * uFogDensity), 0.0, uFogMax);
  col = mix(col, uFogColor, fog);
  outColor = vec4(col, 1.0);
}`;

const VS_SHADOW = `#version 300 es
precision highp float;
layout(location=0) in vec3 aInstPos;
layout(location=1) in vec3 aInstSize;
layout(location=2) in vec3 aInstColor;
layout(location=3) in float aInstGlow;
layout(location=4) in vec4 aInstQuat;
layout(location=5) in vec3 aCorner;
layout(location=6) in vec3 aNormal;
uniform mat4 uVP;
vec3 qrot(vec4 q, vec3 v){ return v + 2.0*cross(q.xyz, cross(q.xyz, v) + q.w*v); }
void main(){
  vec3 world = aInstPos + qrot(aInstQuat, aCorner * aInstSize);
  gl_Position = uVP * vec4(world, 1.0);
}`;
const FS_SHADOW = `#version 300 es
precision highp float;
void main(){}`;

const VS_FULL = `#version 300 es
precision highp float;
out vec2 vUv;
void main(){
  vec2 p = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2);
  vUv = p;
  gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}`;

const FS_SKY = `#version 300 es
precision highp float;
in vec2 vUv;
out vec4 outColor;
uniform vec3 uCamPos, uCamRight, uCamUp, uCamFwd, uSunDir;
uniform vec3 uZenith, uHorizon, uGround, uSunColor, uCloudColor;
uniform float uTanHalf, uAspect, uSunSize, uSunGlow, uStars, uClouds, uTime, uCloudSpeed;

float hash21(vec2 p){ p = fract(p * vec2(123.34, 456.21)); p += dot(p, p + 45.32); return fract(p.x * p.y); }
float hash31(vec3 p){ p = fract(p * 0.1031); p += dot(p, p.yzx + 33.33); return fract((p.x + p.y) * p.z); }
float noise2(vec2 p){
  vec2 i = floor(p), f = fract(p);
  f = f * f * (3.0 - 2.0 * f);
  float a = hash21(i), b = hash21(i + vec2(1,0)), c = hash21(i + vec2(0,1)), d = hash21(i + vec2(1,1));
  return mix(mix(a, b, f.x), mix(c, d, f.x), f.y);
}
float fbm(vec2 p){
  float v = 0.0, a = 0.5;
  mat2 m = mat2(1.6, 1.2, -1.2, 1.6);
  for (int i = 0; i < 4; i++) { v += a * noise2(p); p = m * p + 7.1; a *= 0.5; }
  return v;
}
void main(){
  vec2 ndc = vUv * 2.0 - 1.0;
  vec3 dir = normalize(uCamFwd + uCamRight * ndc.x * uTanHalf * uAspect + uCamUp * ndc.y * uTanHalf);
  float h = dir.y;
  float t = clamp(h, 0.0, 1.0);
  vec3 sky = mix(uHorizon, uZenith, smoothstep(0.0, 0.27, h));
  sky = mix(sky, uGround, smoothstep(0.0, -0.16, h));
  float sd = dot(dir, uSunDir);
  float disc = smoothstep(cos(uSunSize), cos(uSunSize * 0.72), sd);
  float halo = pow(max(sd, 0.0), 220.0) * 1.8 + pow(max(sd, 0.0), 26.0) * 0.5 + pow(max(sd, 0.0), 4.0) * 0.09;
  vec3 sun = uSunColor * (disc * 7.0 + halo * uSunGlow);
  sun *= smoothstep(-0.08, 0.06, h);
  sky += sun;
  if (uClouds > 0.001 && h > 0.0) {
    vec2 cp = dir.xz / (h + 0.2) * 0.82 + vec2(uTime * uCloudSpeed, uTime * uCloudSpeed * 0.35);
    float cl = fbm(cp * 1.55);
    float mask = smoothstep(0.47, 0.78, cl) * smoothstep(0.0, 0.12, h) * (1.0 - 0.72 * smoothstep(0.5, 0.95, h));
    vec3 ccol = mix(uHorizon * 0.75, uCloudColor, 0.6) + uSunColor * pow(max(sd, 0.0), 8.0) * 0.22;
    sky = mix(sky, ccol, uClouds * mask * 0.92);
  }
  if (uStars > 0.001) {
    vec3 sv = dir * 160.0;
    vec3 cell = floor(sv);
    vec3 f = fract(sv) - 0.5;
    float rnd = hash31(cell);
    float star = smoothstep(0.972, 1.0, rnd) * smoothstep(0.42, 0.0, length(f));
    star *= smoothstep(0.015, 0.24, h) * (0.62 + 0.38 * sin(uTime * 1.6 + rnd * 47.0));
    sky += vec3(0.82, 0.9, 1.0) * star * uStars * 2.4;
  }
  outColor = vec4(sky, 1.0);
}`;

const VS_WATER = `#version 300 es
precision highp float;
layout(location=0) in vec2 aXZ;
uniform mat4 uVP;
uniform float uLevel;
out vec2 vWorld;
void main(){
  vWorld = vec2(aXZ.x, aXZ.y);
  gl_Position = uVP * vec4(vWorld.x, uLevel, vWorld.y, 1.0);
}`;

const FS_WATER = `#version 300 es
precision highp float;
in vec2 vWorld;
out vec4 outColor;
uniform mat4 uReflVP;
uniform vec3 uCamPos, uSunDir, uSunColor, uDeep, uShallow, uHorizon, uFogColor;
uniform float uTime, uLevel, uRipple, uSpec, uAlpha, uReflect, uFogDensity, uFogStart, uFogMax, uHasRefl;
uniform sampler2D uReflTex;

void main(){
  vec3 world = vec3(vWorld.x, uLevel, vWorld.y);
  vec2 p = vWorld;
  vec3 V = normalize(uCamPos - world);
  float t = uTime;
  float ph1 = p.x * 0.31 + p.y * 0.17 + t * 0.9;
  float ph2 = p.x * 0.19 - p.y * 0.43 - t * 0.7;
  float ph3 = (p.x + p.y) * 0.53 + t * 1.5;
  float ph4 = (p.x - p.y) * 0.11 + t * 0.35;
  float dx = cos(ph1) * 0.31 * 0.55 + cos(ph2) * 0.19 * 0.45 + cos(ph3) * 0.53 * 0.28 + cos(ph4) * 0.11 * 0.6;
  float dz = cos(ph1) * 0.17 * 0.55 - cos(ph2) * 0.43 * 0.45 + cos(ph3) * 0.53 * 0.28 - cos(ph4) * 0.11 * 0.6;
  vec3 N = normalize(vec3(-dx * uRipple * 0.55, 1.0, -dz * uRipple * 0.55));
  float fres = 0.025 + 0.975 * pow(1.0 - max(dot(N, V), 0.0), 5.0);
  float wave = 0.5 + 0.5 * sin(ph1 * 0.7 + ph4 * 1.3);
  vec3 base = mix(uDeep, uShallow, 0.3 + 0.34 * wave);
  vec3 refl = uHorizon * 0.72;
  if (uHasRefl > 0.5) {
    vec4 rc = uReflVP * vec4(world, 1.0);
    if (rc.w > 0.001) {
      vec2 uv = rc.xy / rc.w * 0.5 + 0.5;
      uv += N.xz * vec2(0.012, 0.026) * (0.4 + uRipple);
      if (uv.x > 0.002 && uv.x < 0.998 && uv.y > 0.002 && uv.y < 0.998) {
        refl = texture(uReflTex, uv).rgb;
      }
    }
  }
  vec3 col = mix(base, refl * 0.94, clamp(fres * uReflect * 0.88 + 0.05, 0.0, 1.0));
  vec3 H = normalize(uSunDir + V);
  float spec = pow(max(dot(N, H), 0.0), 190.0) * uSpec * 2.6;
  spec += pow(max(dot(N, H), 0.0), 26.0) * uSpec * 0.1;
  col += uSunColor * spec;
  float dist = length(world - uCamPos);
  float fog = clamp(1.0 - exp(-max(dist - uFogStart, 0.0) * uFogDensity), 0.0, uFogMax);
  col = mix(col, uFogColor, fog);
  outColor = vec4(col, uAlpha);
}`;

const FS_BRIGHT = `#version 300 es
precision highp float;
in vec2 vUv;
out vec4 outColor;
uniform sampler2D uTex;
uniform float uThreshold, uKnee;
void main(){
  vec3 c = texture(uTex, vUv).rgb;
  float br = max(max(c.r, c.g), c.b);
  float soft = clamp(br - uThreshold + uKnee, 0.0, 2.0 * uKnee);
  soft = soft * soft / (4.0 * uKnee + 1e-5);
  float contrib = max(soft, br - uThreshold) / max(br, 1e-5);
  outColor = vec4(c * contrib, 1.0);
}`;

const FS_BLUR = `#version 300 es
precision highp float;
in vec2 vUv;
out vec4 outColor;
uniform sampler2D uTex;
uniform vec2 uDir;
void main(){
  const float w0 = 0.2270270270, w1 = 0.1945945946, w2 = 0.1216216216, w3 = 0.0540540541, w4 = 0.0162162162;
  vec3 c = texture(uTex, vUv).rgb * w0;
  c += texture(uTex, vUv + uDir * 1.0).rgb * w1;
  c += texture(uTex, vUv - uDir * 1.0).rgb * w1;
  c += texture(uTex, vUv + uDir * 2.0).rgb * w2;
  c += texture(uTex, vUv - uDir * 2.0).rgb * w2;
  c += texture(uTex, vUv + uDir * 3.0).rgb * w3;
  c += texture(uTex, vUv - uDir * 3.0).rgb * w3;
  c += texture(uTex, vUv + uDir * 4.0).rgb * w4;
  c += texture(uTex, vUv - uDir * 4.0).rgb * w4;
  outColor = vec4(c, 1.0);
}`;

const FS_COMPOSITE = `#version 300 es
precision highp float;
in vec2 vUv;
out vec4 outColor;
uniform sampler2D uScene, uBloom;
uniform float uBloomStrength, uExposure, uContrast, uSaturation;
vec3 aces(vec3 x){
  const float a = 2.51, b = 0.03, c = 2.43, d = 0.59, e = 0.14;
  return clamp((x * (a * x + b)) / (x * (c * x + d) + e), 0.0, 1.0);
}
void main(){
  vec3 c = texture(uScene, vUv).rgb;
  vec3 b = texture(uBloom, vUv).rgb * uBloomStrength;
  c = aces((c + b) * uExposure);
  c = pow(c, vec3(1.0 / 2.2));
  float l = dot(c, vec3(0.2126, 0.7152, 0.0722));
  c = mix(vec3(l), c, uSaturation);
  c = clamp((c - 0.5) * uContrast + 0.5, 0.0, 1.0);
  outColor = vec4(c, 1.0);
}`;

const FS_FINAL = `#version 300 es
precision highp float;
in vec2 vUv;
out vec4 outColor;
uniform sampler2D uTex;
uniform vec2 uTexel;
uniform float uVignette, uGrain, uTime, uFxaa, uAspect;
float luma(vec3 c){ return dot(c, vec3(0.299, 0.587, 0.114)); }
float hash(vec2 p){ p = fract(p * vec2(123.34, 456.21)); p += dot(p, p + 45.32); return fract(p.x * p.y); }
void main(){
  vec3 c;
  if (uFxaa > 0.5) {
    vec2 uv = vUv;
    vec3 nw = texture(uTex, uv + vec2(-1.0, -1.0) * uTexel).rgb;
    vec3 ne = texture(uTex, uv + vec2( 1.0, -1.0) * uTexel).rgb;
    vec3 sw = texture(uTex, uv + vec2(-1.0,  1.0) * uTexel).rgb;
    vec3 se = texture(uTex, uv + vec2( 1.0,  1.0) * uTexel).rgb;
    vec3 m  = texture(uTex, uv).rgb;
    float lnw = luma(nw), lne = luma(ne), lsw = luma(sw), lse = luma(se), lm = luma(m);
    float lmin = min(lm, min(min(lnw, lne), min(lsw, lse)));
    float lmax = max(lm, max(max(lnw, lne), max(lsw, lse)));
    vec2 dir = vec2(-((lnw + lne) - (lsw + lse)), ((lnw + lsw) - (lne + lse)));
    float reduce = max((lnw + lne + lsw + lse) * 0.03125, 0.0078125);
    float rcpMin = 1.0 / (min(abs(dir.x), abs(dir.y)) + reduce);
    dir = clamp(dir * rcpMin, vec2(-8.0), vec2(8.0)) * uTexel;
    vec3 a = 0.5 * (texture(uTex, uv + dir * (1.0 / 3.0 - 0.5)).rgb + texture(uTex, uv + dir * (2.0 / 3.0 - 0.5)).rgb);
    vec3 b = a * 0.5 + 0.25 * (texture(uTex, uv + dir * -0.5).rgb + texture(uTex, uv + dir * 0.5).rgb);
    float lb = luma(b);
    c = (lb < lmin || lb > lmax) ? a : b;
  } else {
    c = texture(uTex, vUv).rgb;
  }
  vec2 q = (vUv - 0.5) * vec2(uAspect, 1.0);
  float vig = smoothstep(0.34, 0.94, dot(q, q) * 1.35);
  c *= 1.0 - uVignette * vig;
  float g = hash(vUv * 900.0 + fract(uTime) * 17.0) - 0.5;
  c += g * uGrain;
  outColor = vec4(clamp(c, 0.0, 1.0), 1.0);
}`;

let gl, canvas, progScene, progShadow, progSky, progWater, progBright, progBlur, progComposite, progFinal;
let cubeVao, cubeVbo, cubeIbo, instVbo, quadVao, waterVao, waterVbo;
let staticCount = 0, dynCount = 0, totalCount = 0;
let staticBytes = null, dynBytes = null;
let dynSlots = [];
let shadowFbo, shadowTex, shadowSize = 2048;
let sceneFbo, sceneMsaaFbo = null, sceneTex, sceneDepth;
let reflFbo, reflTex, reflDepth;
let bloomA, bloomB, bloomW = 1, bloomH = 1;
let ldrFbo, ldrTex;
let W = 1, H = 1, reflW = 1, reflH = 1;
let hdr = false;
let rendererReady = false;
let bounds = { min: [0, 0, 0], max: [0, 0, 0], center: [0, 0, 0], radius: 30 };

/* rig / state */
const rig = {
  goal: [0, 0, 0, 60, 30, 20],
  current: [0, 0, 0, 60, 30, 20],
  spin: 0,
  autoOrbit: true,
  playing: true,
  time: 0,
  capture: false,
  xrActive: false,
  error: 0,
};

function initWorld(cfg) {
  canvas = document.getElementById('stage');
  const wantsXr = location.search.includes('xr=1') || (typeof navigator !== 'undefined' && !!navigator.xr);
  const glOpts = { antialias: false, alpha: wantsXr, depth: wantsXr, stencil: false, powerPreference: 'high-performance', preserveDrawingBuffer: false, desynchronized: false, xrCompatible: wantsXr };
  gl = canvas.getContext('webgl2', glOpts);
  if (!gl) {
    document.body.classList.add('no-webgl');
    throw new Error('WebGL 2 is unavailable');
  }
  gl.getExtension('EXT_color_buffer_float');
  gl.getExtension('OES_texture_float_linear');
  hdr = !!gl.getExtension('EXT_color_buffer_float');
  const s = cfg.settings;
  rig.goal = cfg.hero.slice();
  rig.current = cfg.hero.slice();
  rig.autoOrbit = !location.search.includes('capture');
  rig.capture = location.search.includes('capture');
  rig.playing = !rig.capture;
  if (rig.capture) {
    document.body.classList.add('capture');
    rig.time = parseFloat(new URLSearchParams(location.search).get('t') || '0') || 0;
  }

  /* ---- finalize instance layout ---- */
  const staticList = [];
  const dynLocal = [];
  for (const rec of boxes) {
    if (rec.group && rec.group.dynamic) {
      rec._slot = dynSlots.length;
      dynSlots.push({ kind: 'member', rec });
      dynLocal.push(rec);
    } else {
      staticList.push(rec);
    }
  }
  for (const h of dynHandles) {
    h._slot = dynSlots.length;
    dynSlots.push({ kind: 'dyn', h });
  }
  staticCount = staticList.length;
  dynCount = dynSlots.length;
  totalCount = staticCount + dynCount;
  staticBytes = new Float32Array(staticCount * 14);
  dynBytes = new Float32Array(dynCount * 14);
  let off = 0;
  const bbMin = [1e9, 1e9, 1e9], bbMax = [-1e9, -1e9, -1e9];
  const tmpP = [0, 0, 0];
  for (const rec of staticList) {
    let p = [rec.x, rec.y, rec.z], q = rec.quat;
    if (rec.group) {
      const g = rec.group;
      const rp = qRot(g.quat, p);
      p = [g.x + rp[0], g.y + rp[1], g.z + rp[2]];
      q = qMul(g.quat, rec.quat);
    }
    const vis = rec.visible && (!rec.group || rec.group.visible);
    const m = Math.max(rec.w, rec.h, rec.d) * 0.5;
    if (vis) {
      for (let k = 0; k < 3; k++) { bbMin[k] = Math.min(bbMin[k], p[k] - m); bbMax[k] = Math.max(bbMax[k], p[k] + m); }
    }
    writeInstance(staticBytes, off, rec, p, q, vis);
    off++;
  }
  if (staticCount === 0) bounds = { min: [-20, 0, -20], max: [20, 20, 20], center: [0, 8, 0], radius: 30 };
  else bounds = {
    min: bbMin, max: bbMax,
    center: [(bbMin[0] + bbMax[0]) / 2, (bbMin[1] + bbMax[1]) / 2, (bbMin[2] + bbMax[2]) / 2],
    radius: Math.hypot(bbMax[0] - bbMin[0], bbMax[1] - bbMin[1], bbMax[2] - bbMin[2]) * 0.5 + 4,
  };
  stage.bounds = bounds;

  /* ---- GL setup ---- */
  createGLResources();
  resize();
  rendererReady = true;
  if (rig.capture) {
    renderAt(rig.time, null, true);
  } else {
    applyUpdate(rig.time, 0);
    syncDynamic();
    renderNow();
  }
  window.world = buildPublicAPI();
  window.addEventListener('resize', () => {
    resize();
    if (rig.capture) renderNow();
  });
  const loadEl = document.getElementById('loading');
  if (loadEl) { loadEl.classList.add('done'); setTimeout(() => loadEl.remove(), 650); }
  const chip = document.getElementById('chipVox');
  if (chip) chip.textContent = totalCount.toLocaleString('en-US');
  if (!rig.capture) requestAnimationFrame(frameLoop);
}

function writeInstance(arr, idx, inst, worldPos, worldQuat, visible) {
  const o = idx * 14;
  arr[o] = worldPos[0]; arr[o + 1] = worldPos[1]; arr[o + 2] = worldPos[2];
  if (!visible) { arr[o + 3] = arr[o + 4] = arr[o + 5] = 0; }
  else { arr[o + 3] = Math.abs(inst.w); arr[o + 4] = Math.abs(inst.h); arr[o + 5] = Math.abs(inst.d); }
  const c = inst.c || inst.color;
  arr[o + 6] = c[0]; arr[o + 7] = c[1]; arr[o + 8] = c[2];
  arr[o + 9] = inst.glow || 0;
  arr[o + 10] = worldQuat[0]; arr[o + 11] = worldQuat[1]; arr[o + 12] = worldQuat[2]; arr[o + 13] = worldQuat[3];
}

function syncDynamic() {
  if (!dynCount || !rendererReady) return;
  const arr = dynBytes;
  let idx = 0;
  for (const slot of dynSlots) {
    let inst, p, q, vis;
    if (slot.kind === 'dyn') {
      const h = slot.h;
      inst = h;
      p = [h.x, h.y, h.z]; q = h.quat;
      vis = h.visible !== false;
      if (h.group) {
        const g = h.group;
        const rp = qRot(g.quat, p);
        p = [g.x + rp[0], g.y + rp[1], g.z + rp[2]];
        q = qMul(g.quat, q);
        vis = vis && g.visible !== false;
      }
    } else {
      const rec = slot.rec;
      const g = rec.group;
      inst = rec;
      p = [rec.x, rec.y, rec.z]; q = rec.quat;
      vis = rec.visible !== false && (!g || g.visible !== false);
      if (g) {
        const rp = qRot(g.quat, p);
        p = [g.x + rp[0], g.y + rp[1], g.z + rp[2]];
        q = qMul(g.quat, q);
      }
    }
    writeInstance(arr, idx, inst, p, q, vis);
    idx++;
  }
  gl.bindBuffer(gl.ARRAY_BUFFER, instVbo);
  gl.bufferSubData(gl.ARRAY_BUFFER, staticCount * 14 * 4, arr);
}

function applyUpdate(t, dt) {
  if (typeof stage.cfg.update === 'function') stage.cfg.update(V, t, dt);
}

/* --- GL resource creation --- */
const CUBE_CORNERS = [];
(function buildCube() {
  // 6 faces, each 4 corners, normals
  const faces = [
    { n: [1, 0, 0], c: [[0.5, -0.5, -0.5], [0.5, 0.5, -0.5], [0.5, 0.5, 0.5], [0.5, -0.5, 0.5]] },
    { n: [-1, 0, 0], c: [[-0.5, -0.5, 0.5], [-0.5, 0.5, 0.5], [-0.5, 0.5, -0.5], [-0.5, -0.5, -0.5]] },
    { n: [0, 1, 0], c: [[-0.5, 0.5, -0.5], [-0.5, 0.5, 0.5], [0.5, 0.5, 0.5], [0.5, 0.5, -0.5]] },
    { n: [0, -1, 0], c: [[-0.5, -0.5, 0.5], [-0.5, -0.5, -0.5], [0.5, -0.5, -0.5], [0.5, -0.5, 0.5]] },
    { n: [0, 0, 1], c: [[-0.5, -0.5, 0.5], [0.5, -0.5, 0.5], [0.5, 0.5, 0.5], [-0.5, 0.5, 0.5]] },
    { n: [0, 0, -1], c: [[0.5, -0.5, -0.5], [-0.5, -0.5, -0.5], [-0.5, 0.5, -0.5], [0.5, 0.5, -0.5]] },
  ];
  for (const f of faces) for (const v of f.c) CUBE_CORNERS.push(...v, ...f.n);
})();

function makeTarget(w, h, withDepth, floatTex) {
  const tex = gl.createTexture();
  gl.bindTexture(gl.TEXTURE_2D, tex);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  gl.texImage2D(gl.TEXTURE_2D, 0, floatTex ? gl.RGBA16F : gl.RGBA8, w, h, 0, gl.RGBA, floatTex ? gl.HALF_FLOAT : gl.UNSIGNED_BYTE, null);
  const fbo = gl.createFramebuffer();
  gl.bindFramebuffer(gl.FRAMEBUFFER, fbo);
  gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, tex, 0);
  let depth = null;
  if (withDepth) {
    depth = gl.createRenderbuffer();
    gl.bindRenderbuffer(gl.RENDERBUFFER, depth);
    gl.renderbufferStorage(gl.RENDERBUFFER, gl.DEPTH_COMPONENT24, w, h);
    gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.RENDERBUFFER, depth);
  }
  const status = gl.checkFramebufferStatus(gl.FRAMEBUFFER);
  gl.bindFramebuffer(gl.FRAMEBUFFER, null);
  if (status !== gl.FRAMEBUFFER_COMPLETE) throw new Error('Framebuffer incomplete: 0x' + status.toString(16));
  return { fbo, tex, depth, w, h };
}

function makeMsaaTarget(w, h, floatTex) {
  const fmt = floatTex ? gl.RGBA16F : gl.RGBA8;
  let samples = 0;
  try {
    const supported = gl.getInternalformatParameter(gl.RENDERBUFFER, fmt, gl.SAMPLES);
    if (supported && supported.length) {
      for (let i = 0; i < supported.length; i++) {
        if (supported[i] >= 2 && supported[i] <= 4 && supported[i] > samples) samples = supported[i];
      }
    }
  } catch (_) {
    return null;
  }
  if (samples < 2) return null;
  const color = gl.createRenderbuffer();
  const depth = gl.createRenderbuffer();
  const fbo = gl.createFramebuffer();
  gl.bindRenderbuffer(gl.RENDERBUFFER, color);
  gl.renderbufferStorageMultisample(gl.RENDERBUFFER, samples, fmt, w, h);
  gl.bindRenderbuffer(gl.RENDERBUFFER, depth);
  gl.renderbufferStorageMultisample(gl.RENDERBUFFER, samples, gl.DEPTH_COMPONENT24, w, h);
  gl.bindFramebuffer(gl.FRAMEBUFFER, fbo);
  gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.RENDERBUFFER, color);
  gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.RENDERBUFFER, depth);
  const status = gl.checkFramebufferStatus(gl.FRAMEBUFFER);
  const err = gl.getError();
  gl.bindFramebuffer(gl.FRAMEBUFFER, null);
  gl.bindRenderbuffer(gl.RENDERBUFFER, null);
  if (status !== gl.FRAMEBUFFER_COMPLETE || err !== gl.NO_ERROR) {
    gl.deleteFramebuffer(fbo);
    gl.deleteRenderbuffer(color);
    gl.deleteRenderbuffer(depth);
    return null;
  }
  return { fbo, color, depth, samples, w, h };
}

function createGLResources() {
  const s = stage.settings;
  progScene = createProgram(gl, VS_SCENE, FS_SCENE, 'scene');
  progShadow = createProgram(gl, VS_SHADOW, FS_SHADOW, 'shadow');
  progSky = createProgram(gl, VS_FULL, FS_SKY, 'sky');
  progWater = createProgram(gl, VS_WATER, FS_WATER, 'water');
  progBright = createProgram(gl, VS_FULL, FS_BRIGHT, 'bright');
  progBlur = createProgram(gl, VS_FULL, FS_BLUR, 'blur');
  progComposite = createProgram(gl, VS_FULL, FS_COMPOSITE, 'composite');
  progFinal = createProgram(gl, VS_FULL, FS_FINAL, 'final');

  /* cube geometry */
  cubeVao = gl.createVertexArray();
  gl.bindVertexArray(cubeVao);
  cubeVbo = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, cubeVbo);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(CUBE_CORNERS), gl.STATIC_DRAW);
  gl.enableVertexAttribArray(5);
  gl.vertexAttribPointer(5, 3, gl.FLOAT, false, 24, 0);
  gl.enableVertexAttribArray(6);
  gl.vertexAttribPointer(6, 3, gl.FLOAT, false, 24, 12);
  const idx = [];
  for (let f = 0; f < 6; f++) { const b = f * 4; idx.push(b, b + 1, b + 2, b, b + 2, b + 3); }
  cubeIbo = gl.createBuffer();
  gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, cubeIbo);
  gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, new Uint16Array(idx), gl.STATIC_DRAW);

  /* instance buffer: all instances contiguous */
  instVbo = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, instVbo);
  const all = new Float32Array(totalCount * 14);
  all.set(staticBytes, 0);
  gl.bufferData(gl.ARRAY_BUFFER, all, gl.DYNAMIC_DRAW);
  const stride = 14 * 4;
  const attrs = [[0, 3, 0], [1, 3, 12], [2, 3, 24], [3, 1, 36], [4, 4, 40]];
  for (const [loc, size, off] of attrs) {
    gl.enableVertexAttribArray(loc);
    gl.vertexAttribPointer(loc, size, gl.FLOAT, false, stride, off);
    gl.vertexAttribDivisor(loc, 1);
  }
  gl.bindVertexArray(null);

  /* fullscreen quad VAO (no buffers) */
  quadVao = gl.createVertexArray();

  /* water plane */
  waterVao = gl.createVertexArray();
  gl.bindVertexArray(waterVao);
  waterVbo = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, waterVbo);
  const R = 900;
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-R, -R, R, -R, R, R, -R, -R, R, R, -R, R]), gl.STATIC_DRAW);
  gl.enableVertexAttribArray(0);
  gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
  gl.bindVertexArray(null);

  /* shadow target */
  shadowSize = s.shadow.resolution || 2048;
  shadowTex = gl.createTexture();
  gl.bindTexture(gl.TEXTURE_2D, shadowTex);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.DEPTH_COMPONENT24, shadowSize, shadowSize, 0, gl.DEPTH_COMPONENT, gl.UNSIGNED_INT, null);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_COMPARE_MODE, gl.COMPARE_REF_TO_TEXTURE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_COMPARE_FUNC, gl.LEQUAL);
  shadowFbo = gl.createFramebuffer();
  gl.bindFramebuffer(gl.FRAMEBUFFER, shadowFbo);
  gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.TEXTURE_2D, shadowTex, 0);
  gl.drawBuffers([gl.NONE]);
  gl.readBuffer(gl.NONE);
  const st = gl.checkFramebufferStatus(gl.FRAMEBUFFER);
  gl.bindFramebuffer(gl.FRAMEBUFFER, null);
  if (st !== gl.FRAMEBUFFER_COMPLETE) throw new Error('Shadow framebuffer incomplete: 0x' + st.toString(16));
}

function resize() {
  if (!gl) return;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const cw = Math.max(1, canvas.clientWidth || window.innerWidth || 1280);
  const ch = Math.max(1, canvas.clientHeight || window.innerHeight || 720);
  const nw = Math.max(1, Math.round(cw * dpr));
  const nh = Math.max(1, Math.round(ch * dpr));
  if (nw === W && nh === H && rendererReady) return;
  W = canvas.width = nw;
  H = canvas.height = nh;
  reflW = Math.max(1, Math.round(W * 0.6));
  reflH = Math.max(1, Math.round(H * 0.6));
  bloomW = Math.max(1, Math.round(W * 0.5));
  bloomH = Math.max(1, Math.round(H * 0.5));
  // cleanup old targets
  for (const t of [sceneFbo, reflFbo, bloomA, bloomB, ldrFbo]) {
    if (t) { gl.deleteFramebuffer(t.fbo); gl.deleteTexture(t.tex); if (t.depth) gl.deleteRenderbuffer(t.depth); }
  }
  if (sceneMsaaFbo) {
    gl.deleteFramebuffer(sceneMsaaFbo.fbo);
    gl.deleteRenderbuffer(sceneMsaaFbo.color);
    gl.deleteRenderbuffer(sceneMsaaFbo.depth);
    sceneMsaaFbo = null;
  }
  sceneFbo = makeTarget(W, H, true, hdr);
  sceneMsaaFbo = makeMsaaTarget(W, H, hdr);
  sceneTex = sceneFbo.tex;
  const waterOn = !!stage.settings.water;
  reflFbo = waterOn && stage.settings.water.reflect !== false ? makeTarget(reflW, reflH, true, hdr) : null;
  reflTex = reflFbo ? reflFbo.tex : null;
  bloomA = makeTarget(bloomW, bloomH, false, hdr);
  bloomB = makeTarget(bloomW, bloomH, false, hdr);
  ldrFbo = makeTarget(W, H, false, false);
  ldrTex = ldrFbo.tex;
  if (rendererReady) renderNow();
}

/* --- camera helpers --- */
function camEye(cam) {
  const yaw = cam[4] * RAD, pitch = cam[5] * RAD;
  const cp = Math.cos(pitch), sp = Math.sin(pitch);
  return [cam[0] + cam[3] * cp * Math.sin(yaw), cam[1] + cam[3] * sp, cam[2] + cam[3] * cp * Math.cos(yaw)];
}
function camBasis(eye, target, up = [0, 1, 0]) {
  let fx = target[0] - eye[0], fy = target[1] - eye[1], fz = target[2] - eye[2];
  let l = Math.hypot(fx, fy, fz) || 1; fx /= l; fy /= l; fz /= l;
  let rx = fy * up[2] - fz * up[1], ry = fz * up[0] - fx * up[2], rz = fx * up[1] - fy * up[0];
  l = Math.hypot(rx, ry, rz) || 1; rx /= l; ry /= l; rz /= l;
  const ux = ry * fz - rz * fy, uy = rz * fx - rx * fz, uz = rx * fy - ry * fx;
  return { f: [fx, fy, fz], r: [rx, ry, rz], u: [ux, uy, uz] };
}
function buildMatrices(cam) {
  const eye = camEye(cam);
  const target = [cam[0], cam[1], cam[2]];
  const fov = (cam[6] || stage.settings.fov) * RAD;
  const near = clamp(cam[3] * 0.01, 0.5, 10);
  const far = Math.max(1400, cam[3] * 8 + 1200);
  const view = m4LookAt(eye, target, [0, 1, 0]);
  const proj = m4Perspective(fov, W / H, near, far);
  return { eye, target, view, proj, vp: m4Mul(proj, view), fov, near, far };
}

function lightSetup() {
  const s = stage.settings;
  const az = s.sun.azimuth * RAD, el = s.sun.elevation * RAD;
  const dir = [Math.sin(az) * Math.cos(el), Math.sin(el), Math.cos(az) * Math.cos(el)];
  const l = Math.hypot(dir[0], dir[1], dir[2]) || 1;
  const sunDir = [dir[0] / l, dir[1] / l, dir[2] / l];
  const center = s.shadow.center || bounds.center;
  const span = s.shadow.span || clamp(bounds.radius * 0.95, 14, 220);
  const up = Math.abs(sunDir[1]) > 0.98 ? [0, 0, -1] : [0, 1, 0];
  const eye = [center[0] + sunDir[0] * span * 3.2, center[1] + sunDir[1] * span * 3.2, center[2] + sunDir[2] * span * 3.2];
  const view = m4LookAt(eye, center, up);
  const proj = m4Ortho(-span, span, -span, span, 0.1, span * 7.5);
  return { sunDir, lightVP: m4Mul(proj, view), center, span };
}

function drawInstances() {
  gl.bindVertexArray(cubeVao);
  gl.drawElementsInstanced(gl.TRIANGLES, 36, gl.UNSIGNED_SHORT, 0, totalCount);
  gl.bindVertexArray(null);
}

function renderShadow(light) {
  const s = stage.settings;
  if (!s.shadow.enabled) return;
  gl.bindFramebuffer(gl.FRAMEBUFFER, shadowFbo);
  gl.viewport(0, 0, shadowSize, shadowSize);
  gl.disable(gl.BLEND);
  gl.enable(gl.DEPTH_TEST);
  gl.depthFunc(gl.LEQUAL);
  gl.depthMask(true);
  gl.colorMask(false, false, false, false);
  gl.clearDepth(1);
  gl.clear(gl.DEPTH_BUFFER_BIT);
  gl.useProgram(progShadow.p);
  gl.uniformMatrix4fv(progShadow.u.uVP, false, light.lightVP);
  gl.enable(gl.CULL_FACE);
  gl.cullFace(gl.BACK);
  gl.frontFace(gl.CCW);
  gl.enable(gl.POLYGON_OFFSET_FILL);
  gl.polygonOffset(1.5, 2.0);
  drawInstances();
  gl.disable(gl.POLYGON_OFFSET_FILL);
  gl.disable(gl.CULL_FACE);
  gl.colorMask(true, true, true, true);
}

function drawSky(mats, skyOpts) {
  const s = stage.settings.sky;
  gl.disable(gl.DEPTH_TEST);
  gl.depthMask(false);
  gl.disable(gl.BLEND);
  gl.useProgram(progSky.p);
  const u = progSky.u;
  const b = camBasis(mats.eye, mats.target);
  gl.uniform3fv(u.uCamPos, mats.eye);
  gl.uniform3fv(u.uCamRight, b.r);
  gl.uniform3fv(u.uCamUp, b.u);
  gl.uniform3fv(u.uCamFwd, b.f);
  gl.uniform3fv(u.uSunDir, skyOpts.sunDir);
  gl.uniform3fv(u.uZenith, skyOpts.zenith);
  gl.uniform3fv(u.uHorizon, skyOpts.horizon);
  gl.uniform3fv(u.uGround, skyOpts.ground);
  gl.uniform3fv(u.uSunColor, skyOpts.sunColor);
  gl.uniform3fv(u.uCloudColor, skyOpts.cloudColor);
  gl.uniform1f(u.uTanHalf, Math.tan(mats.fov * 0.5));
  gl.uniform1f(u.uAspect, W / H);
  gl.uniform1f(u.uSunSize, s.sunSize);
  gl.uniform1f(u.uSunGlow, s.sunGlow);
  gl.uniform1f(u.uStars, s.stars);
  gl.uniform1f(u.uClouds, s.clouds);
  gl.uniform1f(u.uTime, rig.time);
  gl.uniform1f(u.uCloudSpeed, s.cloudSpeed);
  gl.bindVertexArray(quadVao);
  gl.drawArrays(gl.TRIANGLES, 0, 3);
  gl.bindVertexArray(null);
  gl.enable(gl.DEPTH_TEST);
  gl.depthMask(true);
}

function uploadCommon() {
  const s = stage.settings;
  const light = lightSetup();
  const sky = s.sky;
  const sunColor = hexToLinear(s.sun.color).map((v) => v * s.sun.intensity);
  const skyAmb = hexToLinear(s.ambient.sky).map((v) => v * s.ambient.intensity);
  const groundAmb = hexToLinear(s.ambient.ground).map((v) => v * s.ambient.intensity);
  const fogColor = hexToLinear(s.fog.color || sky.horizon);
  const skyOpts = {
    sunDir: light.sunDir,
    zenith: hexToLinear(sky.zenith),
    horizon: hexToLinear(sky.horizon),
    ground: hexToLinear(sky.ground),
    sunColor: hexToLinear(sky.sunColor),
    cloudColor: hexToLinear(sky.cloudColor),
  };
  return { light, skyOpts, sunColor, skyAmb, groundAmb, fogColor };
}

function bindShadowTexture(unit) {
  gl.activeTexture(gl.TEXTURE0 + unit);
  gl.bindTexture(gl.TEXTURE_2D, shadowTex);
}

function drawScenePass(mats, common, clipY) {
  const s = stage.settings;
  const u = progScene.u;
  gl.useProgram(progScene.p);
  gl.uniformMatrix4fv(u.uVP, false, mats.vp);
  gl.uniformMatrix4fv(u.uLightVP, false, common.light.lightVP);
  gl.uniform3fv(u.uCamPos, mats.eye);
  gl.uniform3fv(u.uSunDir, common.light.sunDir);
  gl.uniform3fv(u.uSunColor, common.sunColor);
  gl.uniform3fv(u.uSkyAmb, common.skyAmb);
  gl.uniform3fv(u.uGroundAmb, common.groundAmb);
  gl.uniform3fv(u.uFogColor, common.fogColor);
  gl.uniform1f(u.uFogDensity, s.fog.density);
  gl.uniform1f(u.uFogStart, s.fog.start);
  gl.uniform1f(u.uFogMax, s.fog.max);
  gl.uniform1f(u.uClipY, clipY);
  gl.uniform1f(u.uShadowStrength, s.shadow.enabled ? s.shadow.strength : 0);
  gl.uniform1f(u.uShadowBias, s.shadow.bias);
  gl.uniform1f(u.uShadowNormalBias, s.shadow.normalBias);
  gl.uniform1f(u.uShadowTexel, 1 / shadowSize);
  gl.uniform1f(u.uShadowSoft, s.shadow.softness);
  bindShadowTexture(0);
  gl.uniform1i(u.uShadowMap, 0);
  gl.enable(gl.CULL_FACE);
  gl.cullFace(gl.BACK);
  gl.frontFace(gl.CCW);
  drawInstances();
  gl.disable(gl.CULL_FACE);
}

function drawWaterPass(mats, common, light) {
  const w = stage.settings.water;
  if (!w) return;
  const level = w.level || 0;
  const u = progWater.u;
  gl.useProgram(progWater.p);
  gl.uniformMatrix4fv(u.uVP, false, mats.vp);
  gl.uniform1f(u.uLevel, level);
  gl.uniform1f(u.uTime, rig.time);
  gl.uniform3fv(u.uCamPos, mats.eye);
  gl.uniform3fv(u.uSunDir, common.light.sunDir);
  gl.uniform3fv(u.uSunColor, common.sunColor);
  gl.uniform3fv(u.uDeep, hexToLinear(w.deep || '#12536e'));
  gl.uniform3fv(u.uShallow, hexToLinear(w.shallow || '#39b9c5'));
  gl.uniform3fv(u.uHorizon, common.skyOpts.horizon);
  gl.uniform3fv(u.uFogColor, common.fogColor);
  gl.uniform1f(u.uRipple, w.ripple === undefined ? 0.55 : w.ripple);
  gl.uniform1f(u.uSpec, w.spec === undefined ? 1.1 : w.spec);
  gl.uniform1f(u.uAlpha, w.alpha === undefined ? 0.86 : w.alpha);
  gl.uniform1f(u.uReflect, w.reflect === false ? 0.0 : (w.reflectMix === undefined ? 1.0 : w.reflectMix));
  gl.uniform1f(u.uFogDensity, stage.settings.fog.density);
  gl.uniform1f(u.uFogStart, stage.settings.fog.start);
  gl.uniform1f(u.uFogMax, stage.settings.fog.max);
  const hasRefl = !!(reflFbo && w.reflect !== false);
  gl.uniform1f(u.uHasRefl, hasRefl ? 1 : 0);
  if (hasRefl) {
    gl.uniformMatrix4fv(u.uReflVP, false, stage._reflVP);
    gl.activeTexture(gl.TEXTURE1);
    gl.bindTexture(gl.TEXTURE_2D, reflTex);
    gl.uniform1i(u.uReflTex, 1);
  }
  gl.enable(gl.BLEND);
  gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
  gl.depthMask(false);
  gl.bindVertexArray(waterVao);
  gl.drawArrays(gl.TRIANGLES, 0, 6);
  gl.bindVertexArray(null);
  gl.depthMask(true);
  gl.disable(gl.BLEND);
}

function renderNow() {
  if (!rendererReady || !gl) return;
  const s = stage.settings;
  const common = uploadCommon();
  renderShadow(common.light);

  /* reflection pass */
  const waterOn = !!s.water;
  let reflMats = null;
  if (waterOn && s.water.reflect !== false && reflFbo) {
    const level = s.water.level || 0;
    const cam = effectiveCam();
    const eye = camEye(cam);
    const target = [cam[0], cam[1], cam[2]];
    const reflCam = [cam[0], 2 * level - cam[1], cam[2], cam[3], cam[4], -cam[5], cam[6] || s.fov];
    // Build reflected view explicitly (mirror eye & target across plane, keep world up)
    const eyeR = [eye[0], 2 * level - eye[1], eye[2]];
    const targetR = [target[0], 2 * level - target[1], target[2]];
    const fov = (cam[6] || s.fov) * RAD;
    const near = clamp(cam[3] * 0.01, 0.5, 10);
    const far = Math.max(1400, cam[3] * 8 + 1200);
    const viewR = m4LookAt(eyeR, targetR, [0, 1, 0]);
    const projR = m4Perspective(fov, reflW / reflH, near, far);
    reflMats = { eye: eyeR, target: targetR, view: viewR, proj: projR, vp: m4Mul(projR, viewR), fov };
    stage._reflVP = reflMats.vp;
    gl.bindFramebuffer(gl.FRAMEBUFFER, reflFbo.fbo);
    gl.viewport(0, 0, reflW, reflH);
    gl.disable(gl.BLEND);
    gl.enable(gl.DEPTH_TEST);
    gl.depthMask(true);
    gl.clear(gl.DEPTH_BUFFER_BIT);
    drawSky(reflMats, common.skyOpts);
    drawScenePass(reflMats, common, level - 0.03);
  }

  /* main scene pass (MSAA when available, resolved to sceneFbo) */
  gl.bindFramebuffer(gl.FRAMEBUFFER, sceneMsaaFbo ? sceneMsaaFbo.fbo : sceneFbo.fbo);
  gl.viewport(0, 0, W, H);
  gl.disable(gl.BLEND);
  gl.enable(gl.DEPTH_TEST);
  gl.depthFunc(gl.LEQUAL);
  gl.depthMask(true);
  gl.clearDepth(1);
  gl.clear(gl.DEPTH_BUFFER_BIT);
  const mats = buildMatrices(effectiveCam());
  stage._mats = mats;
  drawSky(mats, common.skyOpts);
  drawScenePass(mats, common, -1e9);
  if (waterOn) drawWaterPass(mats, common, common.light);
  if (sceneMsaaFbo) {
    gl.bindFramebuffer(gl.READ_FRAMEBUFFER, sceneMsaaFbo.fbo);
    gl.bindFramebuffer(gl.DRAW_FRAMEBUFFER, sceneFbo.fbo);
    gl.blitFramebuffer(0, 0, W, H, 0, 0, W, H, gl.COLOR_BUFFER_BIT, gl.NEAREST);
    gl.bindFramebuffer(gl.READ_FRAMEBUFFER, null);
    gl.bindFramebuffer(gl.DRAW_FRAMEBUFFER, null);
  }

  /* bloom */
  const bloom = s.bloom;
  gl.disable(gl.DEPTH_TEST);
  gl.disable(gl.BLEND);
  gl.bindVertexArray(quadVao);
  if (bloom.strength > 0.001) {
    gl.bindFramebuffer(gl.FRAMEBUFFER, bloomA.fbo);
    gl.viewport(0, 0, bloomW, bloomH);
    gl.useProgram(progBright.p);
    gl.activeTexture(gl.TEXTURE2);
    gl.bindTexture(gl.TEXTURE_2D, sceneTex);
    gl.uniform1i(progBright.u.uTex, 2);
    gl.uniform1f(progBright.u.uThreshold, hdr ? bloom.threshold : bloom.threshold * 0.7);
    gl.uniform1f(progBright.u.uKnee, bloom.knee);
    gl.drawArrays(gl.TRIANGLES, 0, 3);

    gl.useProgram(progBlur.p);
    const radius = bloom.radius || 1.2;
    for (let pass = 0; pass < 2; pass++) {
      gl.bindFramebuffer(gl.FRAMEBUFFER, bloomB.fbo);
      gl.viewport(0, 0, bloomW, bloomH);
      gl.activeTexture(gl.TEXTURE2);
      gl.bindTexture(gl.TEXTURE_2D, bloomA.tex);
      gl.uniform1i(progBlur.u.uTex, 2);
      gl.uniform2f(progBlur.u.uDir, radius / bloomW, 0);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
      gl.bindFramebuffer(gl.FRAMEBUFFER, bloomA.fbo);
      gl.viewport(0, 0, bloomW, bloomH);
      gl.activeTexture(gl.TEXTURE2);
      gl.bindTexture(gl.TEXTURE_2D, bloomB.tex);
      gl.uniform1i(progBlur.u.uTex, 2);
      gl.uniform2f(progBlur.u.uDir, 0, radius / bloomH);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    }
  }

  /* composite to LDR */
  gl.bindFramebuffer(gl.FRAMEBUFFER, ldrFbo.fbo);
  gl.viewport(0, 0, W, H);
  gl.useProgram(progComposite.p);
  gl.activeTexture(gl.TEXTURE2);
  gl.bindTexture(gl.TEXTURE_2D, sceneTex);
  gl.uniform1i(progComposite.u.uScene, 2);
  gl.activeTexture(gl.TEXTURE3);
  gl.bindTexture(gl.TEXTURE_2D, bloomA.tex);
  gl.uniform1i(progComposite.u.uBloom, 3);
  gl.uniform1f(progComposite.u.uBloomStrength, bloom.strength);
  gl.uniform1f(progComposite.u.uExposure, s.exposure);
  gl.uniform1f(progComposite.u.uContrast, s.grade.contrast);
  gl.uniform1f(progComposite.u.uSaturation, s.grade.saturation);
  gl.drawArrays(gl.TRIANGLES, 0, 3);

  /* final FXAA + grade to canvas */
  gl.bindFramebuffer(gl.FRAMEBUFFER, null);
  gl.viewport(0, 0, W, H);
  gl.useProgram(progFinal.p);
  gl.activeTexture(gl.TEXTURE4);
  gl.bindTexture(gl.TEXTURE_2D, ldrTex);
  gl.uniform1i(progFinal.u.uTex, 4);
  gl.uniform2f(progFinal.u.uTexel, 1 / W, 1 / H);
  gl.uniform1f(progFinal.u.uVignette, s.vignette);
  gl.uniform1f(progFinal.u.uGrain, s.grain);
  gl.uniform1f(progFinal.u.uTime, rig.time);
  gl.uniform1f(progFinal.u.uFxaa, s.fxaa ? 1 : 0);
  gl.uniform1f(progFinal.u.uAspect, W / H);
  gl.drawArrays(gl.TRIANGLES, 0, 3);
  gl.bindVertexArray(null);
  rig.error = gl.getError();
}

function effectiveCam() {
  const c = rig.current;
  return [c[0], c[1], c[2], c[3], c[4] + rig.spin / RAD, c[5], c[6]];
}

function frameLoop(now) {
  if (!rendererReady || rig.capture || rig.xrActive) return;
  if (!frameLoop.last) frameLoop.last = now;
  let dt = Math.min(0.1, Math.max(0, (now - frameLoop.last) / 1000));
  frameLoop.last = now;
  if (rig.playing) {
    rig.time += dt * stage.settings.timeSpeed;
    applyUpdate(rig.time, dt * stage.settings.timeSpeed);
  }
  if (rig.autoOrbit) rig.spin += stage.settings.camera.autoOrbit * RAD * dt;
  const k = 1 - Math.exp(-dt * 11);
  for (let i = 0; i < 6; i++) rig.current[i] += (rig.goal[i] - rig.current[i]) * k;
  syncDynamic();
  renderNow();
  requestAnimationFrame(frameLoop);
}

function renderAt(t, cam, immediate) {
  if (!rendererReady) return;
  if (cam) {
    const c = normCam(cam, stage.settings.fov);
    rig.goal = c.slice();
    rig.current = c.slice();
    rig.spin = 0;
  }
  rig.time = t;
  stage._captureT = t;
  applyUpdate(t, 0);
  syncDynamic();
  renderNow();
}

/* -------------------------------------------------------------- PUBLIC API */
function buildPublicAPI() {
  const meta = stage.meta;
  const api = {
    ready: true,
    count: totalCount,
    hero: meta.hero,
    shots: meta.shots,
    meta,
    settings: stage.settings,
    bounds,
    state() {
      return {
        live: rig.playing,
        goal: rig.goal.slice(),
        cam: effectiveCam(),
        t: rig.time,
        capture: rig.capture,
        autoOrbit: rig.autoOrbit,
        error: rig.error,
      };
    },
    setTime(t) { rig.time = t; applyUpdate(t, 0); syncDynamic(); renderNow(); },
    setCamera(cam) {
      const c = normCam(cam, stage.settings.fov);
      rig.goal = c.slice(); rig.current = c.slice(); rig.spin = 0;
    },
    goTo(cam, immediate) {
      const c = normCam(cam, stage.settings.fov);
      rig.goal = c.slice();
      if (immediate) rig.current = c.slice();
      rig.spin = 0;
      if (rig.capture) renderAt(rig.time, null, true);
    },
    reset() {
      rig.goal = stage.hero.slice();
      rig.current = stage.hero.slice();
      rig.spin = 0;
      if (rig.capture) renderAt(rig.time, null, true);
    },
    setAutoOrbit(v) {
      if (v === undefined) v = !rig.autoOrbit;
      if (!v && rig.spin) {
        rig.goal[4] += rig.spin / RAD;
        rig.current[4] += rig.spin / RAD;
        rig.spin = 0;
      }
      rig.autoOrbit = !!v;
      return rig.autoOrbit;
    },
    setPlaying(v) {
      if (v === undefined) v = !rig.playing;
      rig.playing = !!v;
      frameLoop.last = 0;
      return rig.playing;
    },
    orbit(dx, dy) {
      if (rig.spin) { rig.goal[4] += rig.spin / RAD; rig.spin = 0; }
      const c = stage.settings.camera;
      rig.goal[4] -= dx * 0.26;
      rig.goal[5] = clamp(rig.goal[5] - dy * 0.22, c.minPitch, c.maxPitch);
    },
    zoom(factor) {
      const c = stage.settings.camera;
      rig.goal[3] = clamp(rig.goal[3] * factor, c.minDist, c.maxDist);
    },
    pan(dx, dy) {
      if (rig.spin) { rig.goal[4] += rig.spin / RAD; rig.spin = 0; }
      const yaw = (rig.goal[4] + rig.spin / RAD) * RAD;
      const right = [Math.cos(yaw), 0, -Math.sin(yaw)];
      const fwd = [-Math.sin(yaw), 0, -Math.cos(yaw)];
      const s = rig.goal[3] * 0.0017;
      rig.goal[0] += (-right[0] * dx + fwd[0] * dy) * s;
      rig.goal[2] += (-right[2] * dx + fwd[2] * dy) * s;
    },
    renderAt(t, cam) { renderAt(t === undefined ? rig.time : t, cam || null, true); },
    present(t, cam) {
      if (!rendererReady) return;
      renderAt(t === undefined ? rig.time : t, cam || null, true);
    },
    capture(t, cam, mime = 'image/png', quality) {
      if (!rendererReady) throw new Error('Renderer not ready');
      renderAt(t === undefined ? rig.time : t, cam || null, true);
      return canvas.toDataURL(mime, quality);
    },
    webglError() { return gl ? gl.getError() : -1; },
    canvas,
  };
  let xrEyeFbo = null;
  let xrCommon = null;
  function freeXrFbo() {
    if (!xrEyeFbo || !gl) return;
    gl.deleteFramebuffer(xrEyeFbo.fbo);
    gl.deleteTexture(xrEyeFbo.tex);
    if (xrEyeFbo.depth) gl.deleteRenderbuffer(xrEyeFbo.depth);
    xrEyeFbo = null;
  }
  api._xr = {
    engine: 'voxel-forge',
    gl,
    canvas,
    bounds,
    hero: stage.hero,
    shots: stage.shots,
    staticBytes,
    staticCount,
    waterLevel: stage.settings.water ? (stage.settings.water.level || 0) : null,
    setActive(on) {
      const next = !!on;
      if (rig.xrActive === next) return;
      rig.xrActive = next;
      if (!next) {
        freeXrFbo();
        frameLoop.last = 0;
        if (!rig.capture && rendererReady) requestAnimationFrame(frameLoop);
      }
    },
    step(dt) {
      if (!rendererReady) return;
      const d = Math.min(0.1, Math.max(0, dt || 0));
      if (rig.playing) {
        rig.time += d * stage.settings.timeSpeed;
        applyUpdate(rig.time, d * stage.settings.timeSpeed);
      }
      syncDynamic();
    },
    beginFrame() {
      if (!rendererReady || !gl) return null;
      xrCommon = uploadCommon();
      renderShadow(xrCommon.light);
      return xrCommon;
    },
    renderEye(opts) {
      if (!rendererReady || !gl) return;
      const common = xrCommon || uploadCommon();
      const s = stage.settings;
      const vp = opts.viewport;
      const ew = Math.max(1, vp.width | 0);
      const eh = Math.max(1, vp.height | 0);
      const maxDim = 1536;
      const scaleDown = Math.max(ew, eh) > maxDim ? maxDim / Math.max(ew, eh) : 1;
      const fw = Math.max(1, Math.round(ew * scaleDown));
      const fh = Math.max(1, Math.round(eh * scaleDown));
      if (!xrEyeFbo || xrEyeFbo.w !== fw || xrEyeFbo.h !== fh) {
        freeXrFbo();
        try {
          xrEyeFbo = makeTarget(fw, fh, true, hdr);
        } catch (_) {
          xrEyeFbo = makeTarget(fw, fh, true, false);
        }
      }
      gl.bindFramebuffer(gl.FRAMEBUFFER, xrEyeFbo.fbo);
      gl.disable(gl.SCISSOR_TEST);
      gl.viewport(0, 0, fw, fh);
      gl.colorMask(true, true, true, true);
      gl.disable(gl.BLEND);
      gl.enable(gl.DEPTH_TEST);
      gl.depthFunc(gl.LEQUAL);
      gl.depthMask(true);
      gl.clearColor(0, 0, 0, 1);
      gl.clearDepth(1);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);

      const sky = s.sky;
      gl.disable(gl.DEPTH_TEST);
      gl.depthMask(false);
      gl.useProgram(progSky.p);
      const su = progSky.u;
      gl.uniform3fv(su.uCamPos, opts.eye);
      gl.uniform3fv(su.uCamRight, opts.right);
      gl.uniform3fv(su.uCamUp, opts.up);
      gl.uniform3fv(su.uCamFwd, opts.skyFwd || opts.fwd);
      gl.uniform3fv(su.uSunDir, common.skyOpts.sunDir);
      gl.uniform3fv(su.uZenith, common.skyOpts.zenith);
      gl.uniform3fv(su.uHorizon, common.skyOpts.horizon);
      gl.uniform3fv(su.uGround, common.skyOpts.ground);
      gl.uniform3fv(su.uSunColor, common.skyOpts.sunColor);
      gl.uniform3fv(su.uCloudColor, common.skyOpts.cloudColor);
      gl.uniform1f(su.uTanHalf, opts.tanHalf);
      gl.uniform1f(su.uAspect, opts.aspect);
      gl.uniform1f(su.uSunSize, sky.sunSize);
      gl.uniform1f(su.uSunGlow, sky.sunGlow);
      gl.uniform1f(su.uStars, sky.stars);
      gl.uniform1f(su.uClouds, sky.clouds);
      gl.uniform1f(su.uTime, rig.time);
      gl.uniform1f(su.uCloudSpeed, sky.cloudSpeed);
      gl.bindVertexArray(quadVao);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
      gl.bindVertexArray(null);
      gl.enable(gl.DEPTH_TEST);
      gl.depthMask(true);

      const mats = { eye: opts.eye, vp: opts.vp };
      drawScenePass(mats, common, -1e9);
      if (s.water) {
        const prevRefl = s.water.reflect;
        s.water.reflect = false;
        drawWaterPass(mats, common, common.light);
        s.water.reflect = prevRefl;
      }

      gl.bindFramebuffer(gl.FRAMEBUFFER, opts.targetFbo || null);
      gl.viewport(vp.x | 0, vp.y | 0, ew, eh);
      gl.enable(gl.SCISSOR_TEST);
      gl.scissor(vp.x | 0, vp.y | 0, ew, eh);
      gl.colorMask(true, true, true, true);
      gl.disable(gl.CULL_FACE);
      gl.disable(gl.DEPTH_TEST);
      gl.depthMask(false);
      gl.disable(gl.BLEND);
      gl.bindVertexArray(quadVao);
      gl.useProgram(progComposite.p);
      gl.activeTexture(gl.TEXTURE2);
      gl.bindTexture(gl.TEXTURE_2D, xrEyeFbo.tex);
      gl.uniform1i(progComposite.u.uScene, 2);
      gl.activeTexture(gl.TEXTURE3);
      gl.bindTexture(gl.TEXTURE_2D, bloomA ? bloomA.tex : xrEyeFbo.tex);
      gl.uniform1i(progComposite.u.uBloom, 3);
      gl.uniform1f(progComposite.u.uBloomStrength, 0.0);
      gl.uniform1f(progComposite.u.uExposure, s.exposure);
      gl.uniform1f(progComposite.u.uContrast, s.grade.contrast);
      gl.uniform1f(progComposite.u.uSaturation, s.grade.saturation);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
      gl.bindVertexArray(null);
      gl.disable(gl.SCISSOR_TEST);
      gl.depthMask(true);
    },
    dispose: freeXrFbo,
  };
  return api;
}

})();
