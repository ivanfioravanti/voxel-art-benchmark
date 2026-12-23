/* Voxel Animation Benchmark | WebGL 2
   Math, palette, 5x7 type and camera conventions from Voxel Forge. */
(() => {
'use strict';
const RAD = Math.PI / 180;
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
function qNorm(q) {
  const l = Math.hypot(q[0], q[1], q[2], q[3]) || 1;
  return [q[0] / l, q[1] / l, q[2] / l, q[3] / l];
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

/* Time functions accept seconds unless the parameter is a unit fraction u. */
const wrap = (t, d) => t % d < 0 ? t % d + d : t % d;
V.loop = (t, d = V.duration) => wrap(t, d);
V.ease = {
  linear: u => u,
  smooth: u => u*u*(3-2*u),
  smoother: u => u*u*u*(10+u*(6*u-15)),
  inQuad: u => u*u,
  outQuad: u => u*(2-u),
  inCubic: u => u*u*u,
  outCubic: u => 1-(1-u)**3,
  inOutCubic: u => u<.5 ? 4*u*u*u : 1-4*(1-u)**3,
  outBack: u => 1+(u-1)**2*(2.70158*u-1),
  outBounce(u) {
    const x = 2.75*u;
    if (x<1) return x*x;
    if (x<2) return (x-1.5)**2+.75;
    if (x<2.5) return (x-2.25)**2+.9375;
    return (x-2.625)**2+.984375;
  },
  hold: u => 0
};
V.phase = (t, start, end, ease = V.ease.linear) => ease(clamp((t-start)/(end-start), 0, 1));
const components = (value, fn) => Array.isArray(value) ? value.map(fn) : fn(value, 0);
const channel = (v, i) => Array.isArray(v) ? v[i] : v;

V.track = (keys, ease = V.ease.linear) => {
  if (!keys.length || keys.some(([t],i) => !Number.isFinite(t) || (i && t <= keys[i-1][0])))
    throw new Error('Track times must be strictly increasing');
  return t => {
    let i = 0;
    while (i+1 < keys.length && keys[i+1][0] <= t) i++;
    const [start, a, curve = ease] = keys[i];
    if (i === keys.length-1 || t <= start) return components(a, v => v);
    const [end, b] = keys[i+1];
    const u = V.phase(t, start, end, curve);
    return components(a, (v,j) => lerp(v, channel(b,j), u));
  };
};
V.spline = (points, u, closed = false) => {
  const n = points.length;
  if (n < 2) throw new Error('A spline needs two or more points');
  const p = closed ? wrap(u,1)*n : clamp(u,0,1)*(n-1);
  const i = Math.floor(p), f = p-i;
  const at = k => points[closed ? wrap(k,n) : clamp(k,0,n-1)];
  const a = at(i-1), b = at(i), c = at(i+1), d = at(i+2);
  return components(b, (v,j) => {
    const delta = channel(c,j)-v;
    const m = (channel(c,j)-channel(a,j))*.5, l = (channel(d,j)-v)*.5;
    return v + f*(m + f*(3*delta-2*m-l + f*(m+l-2*delta)));
  });
};

/* A parent always exists before its children. The build order is therefore
   also the evaluation order. Only animated branches need fresh transforms. */
const groups = [], fixed = [], moving = [], handles = [], effects = [], lights = [];
const MAX_LIGHTS = 8;
const UNIT = [1,1,1];
const scale3 = s => typeof s === 'number' ? [s,s,s] : s ?? UNIT;
let building = false;
function requireBuilding(name) {
  if (!building) throw new Error('Call V.' + name + ' during build(V)');
}
function pose(x,y,z,opts) {
  return {x,y,z, q: opts.rot ? qFromEuler(opts.rot) : QI,
          scale:scale3(opts.scale), visible: opts.visible !== false};
}
function animate(node) {
  handles.push(node);
  node.set = patch => {
    const p = node.local;
    for (const key of ['x','y','z','visible','w','h','d','glow','intensity','radius']) {
      if (patch[key] !== undefined) p[key] = patch[key];
    }
    if (patch.rot) p.q = qFromEuler(patch.rot);
    if (patch.scale !== undefined) p.scale = scale3(patch.scale);
    if (patch.group !== undefined && 'group' in p) p.group = patch.group;
    if (patch.color !== undefined) p.color = parseColor(patch.color);
    return node;
  };
  return node;
}
V.group = (opts = {}) => {
  requireBuilding('group');
  const parent = opts.parent || opts.group;
  const dynamic = opts.dynamic !== false || !!parent?.dynamic;
  const group = {parent, dynamic, local: pose(opts.x ?? 0, opts.y ?? 0, opts.z ?? 0, opts),
                 world:{basis:new Float64Array(9)}};
  groups.push(group);
  return dynamic ? animate(group) : group;
};
V.light = (opts = {}) => {
  requireBuilding('light');
  if (lights.length >= MAX_LIGHTS) throw new RangeError('At most eight point lights per world');
  const local = {...pose(opts.x ?? 0,opts.y ?? 0,opts.z ?? 0,opts), group:opts.group,
    color:parseColor(opts.color ?? '#fff'), intensity:opts.intensity ?? 1, radius:opts.radius ?? 5};
  const light = animate({local, get parent() { return local.group; }});
  lights.push(light);
  return light;
};

// Keep the full linear transform: rotating a child under a stretched parent
// can shear its axes. A quaternion plus component-wise scale would lose that.
const ROOT = {x:0,y:0,z:0, basis:[1,0,0,0,1,0,0,0,1], sign:1, visible:true};
// Only joints retain world transforms. Leaf boxes and lights stream directly to buffers.
const leaf = {basis:new Float64Array(9)};
function compose(node) {
  const p = node.local, parent = node.parent?.world ?? ROOT;
  const out = node.world ?? leaf;
  const a = parent.basis, b = out.basis;
  const [sx,sy,sz] = p.scale;
  out.sign = parent.sign * Math.sign(sx*sy*sz);
  out.visible = p.visible && parent.visible && out.sign !== 0;
  if (!out.visible) return out;
  out.x = parent.x + a[0]*p.x + a[3]*p.y + a[6]*p.z;
  out.y = parent.y + a[1]*p.x + a[4]*p.y + a[7]*p.z;
  out.z = parent.z + a[2]*p.x + a[5]*p.y + a[8]*p.z;
  if (p.q === QI) {
    for (let i=0;i<3;i++) {
      b[i]=a[i]*sx; b[i+3]=a[i+3]*sy; b[i+6]=a[i+6]*sz;
    }
  } else {
    const [x,y,z,w] = p.q;
    for (let i=0;i<3;i++) {
      const u=a[i], v=a[i+3], r=a[i+6];
      b[i]   = sx*(u*(1-2*(y*y+z*z)) + v*2*(x*y+z*w) + r*2*(x*z-y*w));
      b[i+3] = sy*(u*2*(x*y-z*w) + v*(1-2*(x*x+z*z)) + r*2*(y*z+x*w));
      b[i+6] = sz*(u*2*(x*z+y*w) + v*2*(y*z-x*w) + r*(1-2*(x*x+y*y)));
    }
  }
  return out;
}
function cuboid(dynamic,x,y,z,w,h,d,color,opts = {}) {
  requireBuilding('box');
  const local = {...pose(x,y,z,opts), w,h,d, color:parseColor(color), glow:opts.glow ?? 0};
  const node = {local, parent:opts.group, layer:opts.layer ?? 0};
  (dynamic || node.parent?.dynamic ? moving : fixed).push(node);
  return dynamic ? animate(node) : node;
}
V.box = (...args) => cuboid(false,...args);
V.dyn = (...args) => cuboid(true,...args);

function segment(p, a, b) {
  const dx=b[0]-a[0], dy=b[1]-a[1], dz=b[2]-a[2];
  const length = Math.hypot(dx,dy,dz);
  p.x=a[0]+dx/2; p.y=a[1]+dy/2; p.z=a[2]+dz/2; p.h=length;
  p.q = length ? qFromUnitVectors([0,1,0],[dx/length,dy/length,dz/length]) : QI;
}
V.line = (x,y,z,x2,y2,z2,width,color,opts) => {
  const box = V.box(0,0,0,width,1,width,color,opts);
  segment(box.local,[x,y,z],[x2,y2,z2]);
  return box;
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

/* Net points are shared by all adjoining strands. No topology changes at impact. */
V.grid = (cols, rows, point, {width=.035, color='#fff', ...opts} = {}) => {
  requireBuilding('grid');
  const points = [], links = [];
  for (let j=0; j<=rows; j++) for (let i=0; i<=cols; i++) {
    const k = points.push([i/cols,j/rows])-1;
    const link = (a,size) => links.push({a,b:k,box:V.dyn(0,0,0,size,1,size,color,opts)});
    if (i) link(k-1,width);
    if (j) link(k-cols-1,width*1.04);
  }
  effects.push(t => {
    const positions = points.map(([u,v]) => point(u,v,t));
    for (const {a,b,box} of links) segment(box.local, positions[a], positions[b]);
  });
};
V.particles = (count, sample, {size=.08, color='#fff', ...opts} = {}) => {
  requireBuilding('particles');
  const pool = Array.from({length:count}, () => ({
    box:V.dyn(0,0,0,size,size,size,color,opts), seed:rand()
  }));
  effects.push(t => pool.forEach(({box,seed},i) => box.set(sample(t,i,seed) || {visible:false})));
};
V.trail = (path, {count=16, span=.35, size=.12, glow=1, loop=false, ...opts} = {}) => {
  V.particles(count, (t,i) => {
    const u = (i+1)/count, time = t-span*u;
    if (!loop && time<0) return null;
    const p = path(loop ? V.loop(time) : time);
    if (!p) return null;
    const w = size*(1-.88*u);
    return {x:p[0],y:p[1],z:p[2],w,h:w,d:w,glow:glow*(1-u)};
  }, opts);
};

// Two VAOs share a cube mesh. Only the moving stream is uploaded each pose.
// Invisible slots are compacted out of both passes without changing the pool.
const STRIDE = 17;
function pack(nodes, data) {
  let k=0;
  for (const node of nodes) {
    const {w,h,d,color,glow} = node.local;
    const p = compose(node);
    if (!p.visible || w<=0 || h<=0 || d<=0) continue;
    data[k++]=p.x; data[k++]=p.y; data[k++]=p.z;
    // A mirrored cube has the same surface after flipping one axis. Keep CCW winding.
    const b=p.basis;
    for (let i=0;i<3;i++) data[k++]=b[i]*w*p.sign;
    for (let i=3;i<6;i++) data[k++]=b[i]*h;
    for (let i=6;i<9;i++) data[k++]=b[i]*d;
    data[k++]=color[0]; data[k++]=color[1]; data[k++]=color[2]; data[k++]=glow;
    data[k++]=node.layer;
  }
  return k/STRIDE;
}

const DEFAULTS = {
  fov:42, exposure:1, ao:.45, bevel:.15, vignette:.13, samples:4, pixelRatio:2,
  sun:{azimuth:-46, elevation:48, color:'#fff1d9', intensity:1.75},
  ambient:{sky:'#bedcff', ground:'#b99e91', intensity:.72},
  sky:{zenith:'#3274c1', horizon:'#ffe1bb', ground:'#b8ccd8', sunColor:'#ffe4b2', sunSize:.024},
  fog:{start:32, density:.008, max:.86, color:null},
  shadow:{enabled:true, center:null, span:0, resolution:2048, strength:.88, bias:.00009, softness:1},
  bloom:{threshold:1.45, strength:.24, radius:1.4},
  camera:{minDist:.25, maxDist:600, minPitch:-85, maxPitch:89, near:0, far:1600}
};
function normCam(cam, fovDefault) {
  if (!cam) return null;
  if (Array.isArray(cam)) {
    return [cam[0] ?? 0, cam[1] ?? 0, cam[2] ?? 0, cam[3] ?? 60, cam[4] ?? 0, cam[5] ?? 20, cam[6] ?? fovDefault];
  }
  return [cam.target ? cam.target[0] : cam.x || 0, cam.target ? cam.target[1] : cam.y || 0, cam.target ? cam.target[2] : cam.z || 0,
          cam.dist ?? cam.distance ?? 60, cam.yaw ?? 0, cam.pitch ?? 20, cam.fov ?? fovDefault];
}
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

/* The shadow and color passes use exactly the same transformed vertices.
   The light projection is fixed in world space, independently of camera cuts. */
const cubeVS = `#version 300 es
layout(location=0) in vec3 corner;
layout(location=1) in vec3 face;
layout(location=2) in vec3 center;
layout(location=3) in mat3 basis;
layout(location=6) in vec4 paint;
layout(location=7) in float layer;
uniform mat4 vp;
uniform bool shadowPass;
out vec3 pos, edge;
flat out vec3 normal;
flat out vec4 material;
void main() {
  pos = center + basis*corner;
  // Cross the two transformed tangents for the correct normal under shear.
  normal = normalize(cross(basis*face.zxy,basis*abs(face.yzx)));
  material = paint;
  edge = corner*2.*(1.-abs(face));
  gl_Position = vp*vec4(pos,1.);
  // Optional surface ordering for flush decals, in multiples of 24-bit depth units.
  if (!shadowPass) gl_Position.z -= layer*0.000002*gl_Position.w;
}`;

const cubeFS = `#version 300 es
precision highp float;
in vec3 pos, edge;
flat in vec3 normal;
flat in vec4 material;
uniform vec3 eye, sun, key, upper, lower, haze, fog;
uniform mat4 lightVP;
uniform highp sampler2DShadow depthMap;
uniform vec4 shadow;
uniform float bevel;
uniform int pointCount;
uniform vec4 pointPos[${MAX_LIGHTS}]; // xyz and inverse radius
uniform vec3 pointColor[${MAX_LIGHTS}];
out vec4 frag;
float visibility(float cosine) {
  if (shadow.x==0. || cosine<=0.) return 1.;
  vec3 p = .5+.5*(lightVP*vec4(pos+normal*shadow.w*(1.-cosine),1.)).xyz;
  float border = max(max(abs(p.x-.5),abs(p.y-.5)),abs(p.z-.5));
  if (border>=.5) return 1.;
  p.z -= shadow.y;
  vec2 o = vec2(.65,-.65)*shadow.z;
  float lit = .25*(texture(depthMap,p+vec3(o.xx,0))+texture(depthMap,p+vec3(o.xy,0))
                 + texture(depthMap,p+vec3(o.yx,0))+texture(depthMap,p+vec3(o.yy,0)));
  return 1.-shadow.x*(1.-lit)*(1.-smoothstep(.46,.5,border));
}
void main() {
  vec3 view = eye-pos;
  float distanceToEye = length(view);
  float nl = max(dot(normal,sun),0.);
  vec3 ambient = mix(lower, upper, .5+.5*normal.y);
  vec3 light = ambient + key*nl*visibility(nl);
  for (int i=0; i<pointCount; ++i) {
    vec3 delta = pointPos[i].xyz-pos;
    float d = max(length(delta),.0001);
    float falloff = max(1.-d*pointPos[i].w,0.);
    light += pointColor[i]*max(dot(normal,delta)/d,0.)*falloff*falloff;
  }
  // A thin highlight rolls off on subpixel faces and grazing silhouettes.
  vec3 pixel = max(fwidth(edge),vec3(.0001));
  vec3 inset = (1.-abs(edge))/pixel;
  float rim = 1.-smoothstep(.0,1.25,min(inset.x,min(inset.y,inset.z)));
  rim *= 1.-smoothstep(.12,.65,max(pixel.x,max(pixel.y,pixel.z)));
  float fresnel = 1.-max(0.,dot(normal,view/distanceToEye));
  vec3 rgb = material.rgb * light;
  rgb += bevel*rim*(.12+material.rgb)*(.6+nl+fresnel);
  rgb += material.rgb*material.a*2.5;
  float mist = min(fog.z,1.-exp(-fog.y*max(distanceToEye-fog.x,0.)));
  // Encode linear radiance up to 6.0 in a filterable RGBA8 target.
  // Reserve offscreen alpha for bloom eligibility, independent of incident light.
  frag = vec4(sqrt(mix(rgb,haze,mist)/6.),clamp(material.a*2.,0.,1.));
}`;

const screenVS = `#version 300 es
out vec2 uv;
void main(){
  uv = vec2((gl_VertexID<<1)&2,gl_VertexID&2);
  gl_Position = vec4(uv*2.-1.,1.,1.);
}`;
const screenFS = `#version 300 es
precision highp float;
in vec2 uv;
out vec4 frag;
uniform sampler2D image;
vec3 readLight(vec2 p) { vec3 v=texture(image,p).rgb; return v*v*6.; }
`;
const skyFS = screenFS + `
uniform mat3 rays;
uniform vec3 zenith, horizon, ground, sun, disk;
uniform float radius;
void main(){
  vec3 ray = normalize(rays*vec3(uv*2.-1.,1.));
  vec3 sky = mix(horizon,ray.y>0.?zenith:ground,sqrt(abs(ray.y)));
  float dist = length(ray-sun);
  float core = 1.-smoothstep(radius*.95,radius*1.05,dist);
  sky += disk*(4.*core+.7*exp(-dist*6.));
  frag=vec4(sqrt(sky/6.),core);
}`;

// Quarter-resolution threshold and separable blur. Four bilinear taps
// cover a 4x4 footprint so small luminous voxels fade instead of blinking.
const brightFS = screenFS + `
uniform float threshold;
vec3 bright(vec2 p) {
  vec4 sampleColor=texture(image,p);
  vec3 c=sampleColor.rgb*sampleColor.rgb*6.;
  return sampleColor.a*c*smoothstep(threshold*.65,threshold*1.35,max(c.r,max(c.g,c.b)))/6.;
}
void main(){
  vec2 o=vec2(1.,-1.)/vec2(textureSize(image,0));
  frag=vec4(.25*(bright(uv+o.xy)+bright(uv+o.yx)+bright(uv+o.xx)+bright(uv+o.yy)),1.);
}`;
const blurFS = screenFS + `
uniform vec2 stepUV;
void main(){
  vec2 a=stepUV*1.384615, b=stepUV*3.230769;
  frag=.227027*texture(image,uv)
      +.316216*(texture(image,uv-a)+texture(image,uv+a))
      +.070270*(texture(image,uv-b)+texture(image,uv+b));
}`;
const finishFS = screenFS + `
uniform highp sampler2D depth;
uniform sampler2D bloom;
uniform vec4 grade;
uniform vec2 planes;
uniform vec3 aoStep; // UV offsets and world footprint at unit view depth
float zAt(vec2 p){
  return 1./(planes.x+planes.y*(1.-texture(depth,p).r));
}
// Opposite taps cancel the slope of a flat receiver. Reject distant occluders.
float horizon(vec2 offset,float z,float radius) {
  float h=(z-zAt(uv+offset))/radius;
  return h*inversesqrt(1.+h*h)*(1.-smoothstep(3.,10.,abs(h)));
}
float pairAO(vec2 offset,float z,float radius){
  return max(0.,horizon(offset,z,radius)+horizon(-offset,z,radius)-.05);
}
void main(){
  vec3 c=readLight(uv);
  vec2 px=aoStep.xy;
  float z=zAt(uv), r=z*aoStep.z;
  float ao=pairAO(vec2(3,0)*px,z,r*3.)+pairAO(vec2(0,3)*px,z,r*3.)
          +pairAO(vec2(6,6)*px,z,r*8.48528)+pairAO(vec2(-6,6)*px,z,r*8.48528);
  c *= 1.-grade.x*min(.85,.25*ao);
  c += texture(bloom,uv).rgb*6.*grade.y;
  vec2 v=uv*2.-1.;
  c *= grade.z*(1.-grade.w*dot(v,v)*.5);
  // Filmic shoulder and sRGB output.
  c = clamp(c*(2.51*c+.03)/(c*(2.43*c+.59)+.14),0.,1.);
  frag = vec4(max(1.055*pow(c,vec3(1./2.4))-.055,vec3(0.)),1.);
}`;

function direction(yaw,pitch) {
  const y=yaw*RAD, p=pitch*RAD;
  return [Math.sin(y)*Math.cos(p), Math.sin(p), Math.cos(y)*Math.cos(p)];
}
function renderer(gl,s,hero) {
  const canvas = gl.canvas, tex = gl.TEXTURE_2D, fb = gl.FRAMEBUFFER;
  const depthPass = createProgram(gl,cubeVS,'#version 300 es\nvoid main(){}','shadows');
  const scene = createProgram(gl,cubeVS,cubeFS,'cuboids');
  const sky = createProgram(gl,screenVS,skyFS,'sky');
  const bright = createProgram(gl,screenVS,brightFS,'bloom');
  const blur = createProgram(gl,screenVS,blurFS,'blur');
  const finish = createProgram(gl,screenVS,finishFS,'composite');

  function buffer(target, data, usage=gl.STATIC_DRAW) {
    const id=gl.createBuffer();
    gl.bindBuffer(target,id);
    gl.bufferData(target,data,usage);
    return id;
  }
  const mesh=buffer(gl.ARRAY_BUFFER,new Float32Array(CUBE_CORNERS));
  const indices=[];
  for(let i=0;i<24;i+=4) indices.push(i,i+1,i+2,i,i+2,i+3);
  const elements=buffer(gl.ELEMENT_ARRAY_BUFFER,new Uint16Array(indices));
  function batch(nodes, dynamic) {
    const vao=gl.createVertexArray();
    gl.bindVertexArray(vao);
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER,elements);
    gl.bindBuffer(gl.ARRAY_BUFFER,mesh);
    function attrib(loc,n,stride,offset) {
      gl.enableVertexAttribArray(loc);
      gl.vertexAttribPointer(loc,n,gl.FLOAT,false,stride*4,offset*4);
      if (loc>=2) gl.vertexAttribDivisor(loc,1);
    }
    attrib(0,3,6,0); attrib(1,3,6,3);
    const data=new Float32Array(nodes.length*STRIDE);
    let count=dynamic ? 0 : pack(nodes,data);
    const id=dynamic ? buffer(gl.ARRAY_BUFFER,data.byteLength,gl.DYNAMIC_DRAW) : buffer(gl.ARRAY_BUFFER,data);
    attrib(2,3,STRIDE,0);
    for (let i=0;i<3;i++) attrib(3+i,3,STRIDE,3+i*3);
    attrib(6,4,STRIDE,12); attrib(7,1,STRIDE,16);
    gl.bindVertexArray(null);
    return {
      data,
      get count() { return count; },
      upload() {
        count=pack(nodes,data);
        if (!count) return;
        gl.bindBuffer(gl.ARRAY_BUFFER,id);
        gl.bufferSubData(gl.ARRAY_BUFFER,0,data,0,count*STRIDE);
      },
      draw() {
        if (!count) return;
        gl.bindVertexArray(vao);
        gl.drawElementsInstanced(gl.TRIANGLES,36,gl.UNSIGNED_SHORT,0,count);
      }
    };
  }
  const stadium=batch(fixed,false), actors=batch(moving,true);
  function drawBoxes() {
    gl.enable(gl.CULL_FACE);
    stadium.draw(); actors.draw();
    gl.bindVertexArray(null);
    gl.disable(gl.CULL_FACE);
  }

  function target(w,h,kind,samples=0) {
    const fbo=gl.createFramebuffer();
    gl.bindFramebuffer(fb,fbo);
    const attachments=[];
    function attach(point,format,filter) {
      if (samples) {
        const rb=gl.createRenderbuffer();
        gl.bindRenderbuffer(gl.RENDERBUFFER,rb);
        gl.renderbufferStorageMultisample(gl.RENDERBUFFER,samples,format,w,h);
        gl.framebufferRenderbuffer(fb,point,gl.RENDERBUFFER,rb);
        attachments.push(rb);
        return;
      }
      const id=gl.createTexture();
      gl.bindTexture(tex,id);
      gl.texStorage2D(tex,1,format,w,h);
      gl.texParameteri(tex,gl.TEXTURE_MIN_FILTER,filter);
      gl.texParameteri(tex,gl.TEXTURE_MAG_FILTER,filter);
      gl.texParameteri(tex,gl.TEXTURE_WRAP_S,gl.CLAMP_TO_EDGE);
      gl.texParameteri(tex,gl.TEXTURE_WRAP_T,gl.CLAMP_TO_EDGE);
      if (kind==='shadow') gl.texParameteri(tex,gl.TEXTURE_COMPARE_MODE,gl.COMPARE_REF_TO_TEXTURE);
      gl.framebufferTexture2D(fb,point,tex,id,0);
      attachments.push(id);
      return id;
    }
    let color,depth;
    if (kind==='shadow') { gl.drawBuffers([gl.NONE]); gl.readBuffer(gl.NONE); }
    else color=attach(gl.COLOR_ATTACHMENT0,gl.RGBA8,gl.LINEAR);
    if (kind!=='blur') depth=attach(gl.DEPTH_ATTACHMENT,gl.DEPTH_COMPONENT24,kind==='shadow'?gl.LINEAR:gl.NEAREST);
    if (gl.checkFramebufferStatus(fb)!==gl.FRAMEBUFFER_COMPLETE) throw new Error('Incomplete '+kind+' framebuffer');
    return {fbo,color,depth,w,h,dispose() {
      for (const id of attachments) samples ? gl.deleteRenderbuffer(id) : gl.deleteTexture(id);
      gl.deleteFramebuffer(fbo);
    }};
  }

  const sh=s.shadow;
  const res=sh.enabled ? clamp(sh.resolution,1,gl.getParameter(gl.MAX_TEXTURE_SIZE)) : 1;
  const shadow=target(res,res,'shadow');
  const sun=direction(s.sun.azimuth,s.sun.elevation);
  const center=sh.center || hero.slice(0,3), span=sh.span || hero[3]*1.35;
  const lightEye=center.map((v,i)=>v+sun[i]*span*3);
  const lightVP=m4Mul(m4Ortho(-span,span,-span,span,.01,span*6),
    m4LookAt(lightEye,center,Math.abs(sun[1])>.98?[0,0,-1]:[0,1,0]));
  const supported = format => Array.from(gl.getInternalformatParameter(gl.RENDERBUFFER,format,gl.SAMPLES));
  const depths=supported(gl.DEPTH_COMPONENT24);
  const samples=Math.max(0,...supported(gl.RGBA8).filter(n=>n<=s.samples && depths.includes(n)));
  let main, msaa, low, temp;
  const capture=new URLSearchParams(location.search).has('capture');
  function resize() {
    const dpr=capture ? 1 : Math.min(devicePixelRatio,s.pixelRatio);
    const w=Math.max(1,Math.round(canvas.clientWidth*dpr)), h=Math.max(1,Math.round(canvas.clientHeight*dpr));
    if (main && main.w===w && main.h===h) return;
    for (const obj of [main,msaa,low,temp]) obj?.dispose();
    canvas.width=w; canvas.height=h;
    main=target(w,h,'scene');
    if (samples) msaa=target(w,h,'scene',samples);
    low=target(Math.ceil(w/4),Math.ceil(h/4),'blur');
    temp=target(low.w,low.h,'blur');
  }

  function pass(program,dest=main) {
    gl.bindFramebuffer(fb,dest.fbo);
    gl.viewport(0,0,dest.w,dest.h);
    gl.useProgram(program.p);
    return program.u;
  }
  function bind(location,texture,unit=0) {
    gl.activeTexture(gl.TEXTURE0+unit);
    gl.bindTexture(tex,texture);
    gl.uniform1i(location,unit);
  }
  const full=()=>gl.drawArrays(gl.TRIANGLES,0,3);
  const tint=(c,v=1)=>hexToLinear(c).map(k=>k*v);
  const fog=s.fog, air=s.ambient;
  const key=tint(s.sun.color,s.sun.intensity);
  const upper=tint(air.sky,air.intensity), lower=tint(air.ground,air.intensity);
  const haze=tint(fog.color || s.sky.horizon);
  const positions=new Float32Array(4*MAX_LIGHTS), colors=new Float32Array(3*MAX_LIGHTS);
  function bindLights(u) {
    let n=0;
    for (const light of lights) {
      const {color,intensity,radius}=light.local;
      const p=compose(light);
      if (!p.visible || intensity<=0 || radius<=0) continue;
      positions[n*4]=p.x; positions[n*4+1]=p.y; positions[n*4+2]=p.z;
      positions[n*4+3]=1/radius;
      for (let j=0;j<3;j++) colors[n*3+j]=color[j]*intensity;
      n++;
    }
    gl.uniform1i(u.pointCount,n);
    if (n) {
      gl.uniform4fv(u['pointPos[0]'],positions,0,n*4);
      gl.uniform3fv(u['pointColor[0]'],colors,0,n*3);
    }
  }
  let shadowDirty=true;
  function upload() {
    actors.upload();
    if (moving.length) shadowDirty=true;
  }
  function draw(cam, fp) {
    resize();
    const {w,h}=main;
    let eye, back, view, fov, near, far;
    if (fp && fp.eye) {
      const cp=Math.cos(fp.pitch), sp=Math.sin(fp.pitch);
      const cy=Math.cos(fp.yaw), sy=Math.sin(fp.yaw);
      const fwd=[-sy*cp, sp, -cy*cp];
      eye=fp.eye;
      back=[-fwd[0], -fwd[1], -fwd[2]];
      view=m4LookAt(eye, [eye[0]+fwd[0], eye[1]+fwd[1], eye[2]+fwd[2]], [0,1,0]);
      fov=(fp.fov || 72)*RAD;
      near=0.08;
      far=Math.max(s.camera.far, 800);
    } else {
      const dist=cam[3];
      fov=cam[6]*RAD;
      back=direction(cam[4],clamp(cam[5],-89.99,89.99));
      eye=back.map((v,i)=>cam[i]+v*dist);
      view=m4LookAt(eye,cam,[0,1,0]);
      near=s.camera.near || clamp(dist*.008,.02,2);
      far=Math.max(s.camera.far,dist*3);
    }
    const vp=m4Mul(m4Perspective(fov,w/h,near,far),view);
    let u;
    gl.enable(gl.DEPTH_TEST);
    if (shadowDirty && sh.enabled) {
      u=pass(depthPass,shadow);
      gl.clear(gl.DEPTH_BUFFER_BIT);
      gl.uniformMatrix4fv(u.vp,false,lightVP);
      gl.uniform1i(u.shadowPass,1);
      gl.enable(gl.POLYGON_OFFSET_FILL);
      gl.polygonOffset(1.25,2);
      drawBoxes();
      gl.disable(gl.POLYGON_OFFSET_FILL);
      shadowDirty=false;
    }

    u=pass(scene,msaa || main);
    gl.clear(gl.DEPTH_BUFFER_BIT);
    gl.uniformMatrix4fv(u.vp,false,vp);
    gl.uniformMatrix4fv(u.lightVP,false,lightVP);
    gl.uniform3fv(u.eye,eye); gl.uniform3fv(u.sun,sun);
    bindLights(u);
    gl.uniform3fv(u.key,key); gl.uniform3fv(u.upper,upper); gl.uniform3fv(u.lower,lower);
    gl.uniform3fv(u.haze,haze); gl.uniform3f(u.fog,fog.start,fog.density,fog.max);
    gl.uniform1f(u.bevel,s.bevel);
    gl.uniform4f(u.shadow,sh.enabled?sh.strength:0,sh.bias,sh.softness/res,span*2/res);
    bind(u.depthMap,shadow.depth);
    drawBoxes();

    // Draw the sky only into untouched samples.
    gl.depthFunc(gl.LEQUAL);
    u=pass(sky,msaa || main);
    const y=Math.tan(fov*.5), x=y*w/h;
    gl.uniformMatrix3fv(u.rays,false,[x*view[0],x*view[4],x*view[8],
      y*view[1],y*view[5],y*view[9],-back[0],-back[1],-back[2]]);
    gl.uniform3fv(u.zenith,tint(s.sky.zenith)); gl.uniform3fv(u.horizon,tint(s.sky.horizon));
    gl.uniform3fv(u.ground,tint(s.sky.ground)); gl.uniform3fv(u.disk,tint(s.sky.sunColor));
    gl.uniform3fv(u.sun,sun); gl.uniform1f(u.radius,s.sky.sunSize);
    full();
    gl.depthFunc(gl.LESS);
    gl.disable(gl.DEPTH_TEST);
    if (msaa) {
      gl.bindFramebuffer(gl.DRAW_FRAMEBUFFER,main.fbo);
      gl.blitFramebuffer(0,0,w,h,0,0,w,h,gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT,gl.NEAREST);
    }

    // Measure both kernels in pixels of a 900-line image. A quarter-size
    // bloom texel spans four full-resolution pixels at that reference size.
    const stepY=1/900, stepX=stepY*h/w;
    if (s.bloom.strength>0) {
      u=pass(bright,low);
      bind(u.image,main.color); gl.uniform1f(u.threshold,s.bloom.threshold); full();
      const radius=4*s.bloom.radius;
      u=pass(blur,temp);
      bind(u.image,low.color); gl.uniform2f(u.stepUV,radius*stepX,0); full();
      pass(blur,low);
      bind(u.image,temp.color); gl.uniform2f(u.stepUV,0,radius*stepY); full();
    }
    u=pass(finish,{fbo:null,w,h});
    bind(u.image,main.color); bind(u.depth,main.depth,1); bind(u.bloom,low.color,2);
    gl.uniform2f(u.planes,1/far,1/near-1/far);
    gl.uniform3f(u.aoStep,stepX,stepY,2*y*stepY);
    gl.uniform4f(u.grade,s.ao,s.bloom.strength,s.exposure,s.vignette);
    full();
  }
  return {draw,upload,fixedData:stadium.data,get fixedCount(){ return stadium.count; }};
}

V.setWorld = cfg => {
  if (V.duration) throw new Error('Call V.setWorld once');
  const duration=cfg.duration ?? 14;
  if (!(duration>0 && Number.isFinite(duration))) throw new Error('Expected positive duration in seconds');
  const settings=deepMerge(DEFAULTS,cfg.settings || {});
  const camera = c => normCam(c,settings.fov);
  const hero=camera(cfg.hero || [0,2,0,14,24,14]);
  const shots=(cfg.shots || []).map(camera);
  const views=[hero,...shots];
  const meta={title:cfg.title || document.title,subtitle:cfg.subtitle || '',accent:cfg.accent || '#ffca65',
    features:cfg.features || [],shotLabels:cfg.shotLabels || [],hero,shots};
  Object.assign(cfg,{hero,shots,settings,meta,duration});
  V.duration=duration;
  seedRng(cfg.seed ?? 1);
  building=true;
  try { cfg.build(V); } finally { building=false; }
  for (const g of groups) compose(g);
  const joints=groups.filter(g=>g.dynamic);
  const poseSeed=_seed;
  for (const h of handles) h.rest={...h.local};

  const canvas=document.getElementById('stage');
  const capture=new URLSearchParams(location.search).has('capture');
  document.body.classList.toggle('capture',capture);
  const gl=canvas.getContext('webgl2',{alpha:false, antialias:false, depth:false,
    preserveDrawingBuffer:capture, powerPreference:'high-performance'});
  if (!gl) throw new Error('WebGL 2 is required. Enable hardware acceleration and reload.');
  let gpu=renderer(gl,settings,hero);
  let live=!capture, autoOrbit=false, error=0, t=0, last=null, fpPose=null;
  let goal=hero.slice(), cam=hero.slice(), selected=0, transition=false;
  let blendStart=null, blendTime=0, orbitStart=0, cameraSeed=poseSeed;
  const limits=settings.camera;
  let pending=0;
  function schedule() {
    if (!pending && !gl.isContextLost()) pending=requestAnimationFrame(frame);
  }
  function evaluate() {
    // Restore only mutable fields. A conditional patch has no memory of a prior seek.
    _seed=poseSeed;
    for (const h of handles) Object.assign(h.local,h.rest);
    cfg.update?.(V,t,0);
    for (const effect of effects) effect(t);
    cameraSeed=_seed;
    for (const g of joints) compose(g);
    gpu.upload();
  }
  function render(dt=0, exact=false, pose=true) {
    try {
      if (pose) evaluate();
      let target=goal;
      if (selected>=0 && typeof cfg.camera==='function') {
        _seed=cameraSeed;
        target=camera(cfg.camera(t,goal.slice(),selected)) || goal;
      }
      if (autoOrbit) {
        target=target.slice();
        target[4]+=360*(t-orbitStart)/duration;
      }
      if (transition && !exact) {
        // A preset may itself be moving. Finish the cut on its exact rail
        // after a finite blend. Pointer gestures get exponential damping.
        blendTime+=dt;
        const k=blendStart ? V.phase(blendTime,0,.4,V.ease.smooth) : 1-Math.exp(-dt*14);
        let change=0;
        cam=(blendStart || cam).map((v,i)=>{
          const d=i===4 ? wrap(target[i]-v+180,360)-180 : target[i]-v;
          change=Math.max(change,Math.abs(d));
          return v+d*k;
        });
        transition=blendStart ? k<1 : change>.0001;
      } else transition=false;
      if (!transition) { cam=target.slice(); blendStart=null; }
      gpu.draw(cam, fpPose);
    } catch (e) {
      error=1;
      live=false;
      throw e;
    }
  }
  function frame(now) {
    pending=0;
    const dt=last===null ? 0 : clamp((now-last)/1000,0,.1);
    last=now;
    if (live) t=wrap(t+dt,duration);
    render(dt,false,live);
    if (live || transition) schedule();
    else last=null;
  }
  function select(c) {
    goal=camera(c);
    selected=views.findIndex(v=>v.every((x,i)=>x===goal[i]));
    autoOrbit=false;
  }
  function renderAt(time=t,c) {
    if (c) select(c);
    t=wrap(time,duration);
    last=null;
    render(0,true);
  }
  function goTo(c,immediate=false) {
    select(c);
    if (immediate || capture) renderAt();
    else {
      blendStart=cam.slice();
      blendTime=0;
      transition=true;
      schedule();
    }
  }
  function manual() {
    if (selected>=0 || autoOrbit) goal=cam.slice();
    selected=-1;
    autoOrbit=false;
    blendStart=null;
    transition=true;
    schedule();
  }
  function setHudVisible(v) {
    document.body.classList.toggle('hide-hud',!v);
    document.getElementById('hud').inert=!v;
  }
  const api={
    ready:false, count:fixed.length+moving.length, duration, hero, shots, meta, settings, canvas,
    state:()=>({live,t,goal:goal.slice(),cam:cam.slice(),capture,autoOrbit,error,
      view:selected,hud:!document.body.classList.contains('hide-hud')}),
    setTime:time=>renderAt(time),
    setPlaying(v=!live) {
      live=!!v;
      last=null;
      if (live) schedule();
      return live;
    },
    setCamera:c=>goTo(c,true), goTo,
    setShot(i) { if (shots[i]) goTo(shots[i],true); },
    reset:()=>goTo(hero,true),
    setAutoOrbit(v=!autoOrbit) {
      if (v && !autoOrbit) orbitStart=t;
      if (!v && autoOrbit) { goal=cam.slice(); selected=-1; transition=false; }
      autoOrbit=!!v;
      render(0,false,false);
      return autoOrbit;
    },
    orbit(dx,dy) {
      manual();
      goal[4]-=dx*.26;
      goal[5]=clamp(goal[5]+dy*.22,limits.minPitch,limits.maxPitch);
    },
    zoom(f) {
      manual();
      goal[3]=clamp(goal[3]*f,limits.minDist,limits.maxDist);
    },
    pan(dx,dy) {
      manual();
      const scale=goal[3]*2*Math.tan(goal[6]*RAD/2)/Math.max(1,canvas.clientHeight);
      const right=direction(goal[4]+90,0), up=direction(goal[4],goal[5]+90);
      for (let i=0;i<3;i++) goal[i]+=scale*(dy*up[i]-dx*right[i]);
    },
    setHudVisible, renderAt, present:renderAt,
    capture(time,c,mime='image/png',quality) {
      renderAt(time,c);
      return canvas.toDataURL(mime,quality);
    },
    webglError:()=>gl.getError(),
    _walk: {
      engine: 'voxel-anim',
      canvas,
      hero,
      shots,
      meta,
      stride: STRIDE,
      get fixedData() { return gpu.fixedData; },
      get fixedCount() { return gpu.fixedCount; },
      setFirstPerson(pose) {
        fpPose = pose ? { eye: pose.eye.slice(), yaw: pose.yaw, pitch: pose.pitch, fov: pose.fov || 72 } : null;
        if (live) schedule();
        else render(0, false, false);
      },
    }
  };
  window.world=window.__VOXEL_ANIM__=window.__VOXEL_BENCH__=api;
  setHudVisible(!capture);
  renderAt(0);
  api.ready=true;
  if (live) schedule();
  window.addEventListener('resize',()=>render(0,false,false));
  canvas.addEventListener('webglcontextlost',event=>{
    event.preventDefault();
    api.ready=false;
    error=gl.CONTEXT_LOST_WEBGL;
    cancelAnimationFrame(pending);
    pending=0;
  });
  canvas.addEventListener('webglcontextrestored',()=>{
    gpu=renderer(gl,settings,hero);
    renderAt();
    error=0;
    api.ready=true;
    if (live) schedule();
  });
  return api;
};
})();
