/* ============================================================================
   IsoForge 2000 — SimCity 2000-Style Isometric 2D Bitmap Pixel-Art Engine
   Crisp 2:1 orthographic isometric pixel rendering · stepped terrain & seawalls
   · roads, avenues, crosswalks & suspension bridges · 3-tone Art Deco &
   brownstone skyscrapers with sheared isometric pixel windows · multi-frame
   pixel sprites · living traffic (taxis, ferries, trains, helicopters) ·
   90° map rotation · Day/Golden/Night lighting · smooth pan/zoom filming API
   ========================================================================== */
(() => {
'use strict';

const PI = Math.PI, TAU = PI * 2;
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const lerp = (a, b, t) => a + (b - a) * t;

/* ------------------------------------------------------------------ RNG */
let _seed = 0x5c2000;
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

/* --------------------------------------------------------------- COLORS */
function parseHex(hex) {
  if (Array.isArray(hex)) return [hex[0] | 0, hex[1] | 0, hex[2] | 0];
  let s = String(hex || '#9aa4b2').trim();
  if (/\s/.test(s)) s = pick(s.split(/\s+/));
  if (s[0] === '#') s = s.slice(1);
  if (s.length === 3) s = s[0] + s[0] + s[1] + s[1] + s[2] + s[2];
  if (!/^[0-9a-fA-F]{6}$/.test(s)) return [154, 164, 178];
  return [parseInt(s.slice(0, 2), 16), parseInt(s.slice(2, 4), 16), parseInt(s.slice(4, 6), 16)];
}
function rgbStr(r, g, b, a = 1) {
  r = clamp(Math.round(r), 0, 255);
  g = clamp(Math.round(g), 0, 255);
  b = clamp(Math.round(b), 0, 255);
  return a < 0.999 ? `rgba(${r},${g},${b},${a.toFixed(3)})` : `rgb(${r},${g},${b})`;
}
function shadeHex(hex, mul, tintRgb = null, tintAmt = 0) {
  let [r, g, b] = parseHex(hex);
  r *= mul; g *= mul; b *= mul;
  if (tintRgb && tintAmt > 0) {
    r = lerp(r, tintRgb[0], tintAmt);
    g = lerp(g, tintRgb[1], tintAmt);
    b = lerp(b, tintRgb[2], tintAmt);
  }
  return rgbStr(r, g, b);
}

/* ----------------------------------------------------- LIGHTING PRESETS */
const MOODS = {
  day: {
    name: 'Day',
    skyTop: '#4e88c7',
    skyBot: '#a9d0ec',
    topMul: 1.08,
    leftMul: 0.96,
    rightMul: 0.68,
    rightTint: [34, 58, 96],
    rightTintAmt: 0.22,
    ambientTint: null,
    ambientAmt: 0,
    nightFactor: 0.0,
    waterTop: '#2b76a8',
    waterDeep: '#1d5684',
    waterSpec: '#bfe8ff',
    outline: 'rgba(18, 24, 36, 0.72)',
    cloudAlpha: 0.75,
    shadowAlpha: 0.22,
  },
  golden: {
    name: 'Golden Hour',
    skyTop: '#2c3d6e',
    skyBot: '#e89b63',
    topMul: 1.05,
    leftMul: 1.02,
    rightMul: 0.56,
    rightTint: [44, 34, 78],
    rightTintAmt: 0.34,
    ambientTint: [255, 178, 108],
    ambientAmt: 0.16,
    nightFactor: 0.48,
    waterTop: '#315d82',
    waterDeep: '#1c3557',
    waterSpec: '#ffd796',
    outline: 'rgba(20, 16, 30, 0.78)',
    cloudAlpha: 0.65,
    shadowAlpha: 0.28,
  },
  night: {
    name: 'Night',
    skyTop: '#080e1d',
    skyBot: '#182744',
    topMul: 0.44,
    leftMul: 0.38,
    rightMul: 0.24,
    rightTint: [14, 24, 52],
    rightTintAmt: 0.45,
    ambientTint: [26, 46, 92],
    ambientAmt: 0.28,
    nightFactor: 1.0,
    waterTop: '#102744',
    waterDeep: '#09172a',
    waterSpec: '#6da8e6',
    outline: 'rgba(6, 10, 18, 0.85)',
    cloudAlpha: 0.26,
    shadowAlpha: 0.14,
  },
};
const MOOD_ORDER = ['day', 'golden', 'night'];

/* ----------------------------------------------------- PIXEL SPRITES */
function makeOffscreen(w, h) {
  const c = document.createElement('canvas');
  c.width = Math.max(1, w | 0);
  c.height = Math.max(1, h | 0);
  const g = c.getContext('2d');
  g.imageSmoothingEnabled = false;
  return { c, g };
}

class PixelDraw {
  constructor(w, h) {
    this.w = Math.max(1, w | 0);
    this.h = Math.max(1, h | 0);
    const o = makeOffscreen(this.w, this.h);
    this.canvas = o.c;
    this.ctx = o.g;
    const go = makeOffscreen(this.w, this.h);
    this.glowCanvas = go.c;
    this.glowCtx = go.g;
    this.hasGlow = false;
  }
  set(x, y, hex, glow = false) {
    x = Math.floor(x); y = Math.floor(y);
    if (x < 0 || y < 0 || x >= this.w || y >= this.h) return;
    this.ctx.fillStyle = hex;
    this.ctx.fillRect(x, y, 1, 1);
    if (glow) {
      this.hasGlow = true;
      this.glowCtx.fillStyle = hex;
      this.glowCtx.fillRect(x, y, 1, 1);
    }
  }
  rect(x, y, w, h, hex, glow = false) {
    this.ctx.fillStyle = hex;
    this.ctx.fillRect(Math.floor(x), Math.floor(y), Math.floor(w), Math.floor(h));
    if (glow) {
      this.hasGlow = true;
      this.glowCtx.fillStyle = hex;
      this.glowCtx.fillRect(Math.floor(x), Math.floor(y), Math.floor(w), Math.floor(h));
    }
  }
  fill(hex) { this.rect(0, 0, this.w, this.h, hex); }
  line(x0, y0, x1, y1, hex, glow = false) {
    x0 = Math.round(x0); y0 = Math.round(y0); x1 = Math.round(x1); y1 = Math.round(y1);
    const dx = Math.abs(x1 - x0), dy = Math.abs(y1 - y0);
    const sx = x0 < x1 ? 1 : -1, sy = y0 < y1 ? 1 : -1;
    let err = dx - dy;
    while (true) {
      this.set(x0, y0, hex, glow);
      if (x0 === x1 && y0 === y1) break;
      const e2 = 2 * err;
      if (e2 > -dy) { err -= dy; x0 += sx; }
      if (e2 < dx) { err += dx; y0 += sy; }
    }
  }
  circle(cx, cy, r, hex, glow = false) {
    for (let y = -r; y <= r; y++) {
      for (let x = -r; x <= r; x++) {
        if (x * x + y * y <= r * r + 0.25) this.set(cx + x, cy + y, hex, glow);
      }
    }
  }
  addOutline(hex = '#121620') {
    const src = this.ctx.getImageData(0, 0, this.w, this.h);
    const d = src.data;
    const isSolid = (x, y) => x >= 0 && y >= 0 && x < this.w && y < this.h && d[(y * this.w + x) * 4 + 3] > 128;
    const pts = [];
    for (let y = 0; y < this.h; y++) {
      for (let x = 0; x < this.w; x++) {
        if (isSolid(x, y)) continue;
        if (isSolid(x - 1, y) || isSolid(x + 1, y) || isSolid(x, y - 1) || isSolid(x, y + 1)) {
          pts.push([x, y]);
        }
      }
    }
    this.ctx.fillStyle = hex;
    for (const [x, y] of pts) this.ctx.fillRect(x, y, 1, 1);
  }
}

/* ----------------------------------------------------- STAGE STATE */
const DEFAULTS = {
  gridW: 72,
  gridD: 72,
  tileW: 32,
  tileH: 16,
  elevPx: 10,
  pixelScale: 1,
  mood: 'day',
  autoPanSpeed: 0.14,
};

const stage = {
  ready: false,
  cfg: null,
  meta: {},
  settings: structuredClone(DEFAULTS),
  hero: [36, 0, 36, 68, 0, 30, 42],
  shots: [],
  update: null,
  gridW: 72,
  gridD: 72,
  tiles: [],     // flat gridW * gridD array of { h, type, color, opts }
  tileOrders: [null, null, null, null], // cached per-rotation painter's-order arrays
  boxes: [],     // building blocks
  pyramids: [],  // tapered roofs / Art Deco crowns
  domes: [],     // architectural domes & rotundas
  spires: [],    // spires / antennas / beacons
  bridges: [],   // suspension bridges
  props: [],     // pixel sprites placed in world
  vehicles: [],  // moving traffic (taxis, ferries, trains, helicopters)
  clouds: [],    // drifting pixel clouds
  sprites: new Map(), // name -> { frames: [PixelDraw], w, h, fps }
  bounds: { min: [0, 0, 0], max: [72, 14, 72], center: [36, 2, 36], radius: 52 },
};

const rig = {
  cam: [18, 0, 18, 42, 0, 30, 42],
  goal: [18, 0, 18, 42, 0, 30, 42],
  rot: 0,        // 0, 1, 2, 3 (90-degree SimCity 2000 map rotations!)
  mood: 'day',   // 'day' | 'golden' | 'night'
  playing: true,
  autoOrbit: true,
  time: 0,
  capture: false,
};

let canvas = null, ctx = null, W = 1, H = 1;
let building = false;
let rendererReady = false;
let totalTexels = 0;

function requireBuilding(fn) {
  if (!building) throw new Error(`I.${fn}() must be called inside build(I)`);
}

function getTile(gx, gz) {
  gx = Math.floor(gx); gz = Math.floor(gz);
  if (gx < 0 || gz < 0 || gx >= stage.gridW || gz >= stage.gridD) return null;
  return stage.tiles[gz * stage.gridW + gx] || null;
}

function tileElevAt(gx, gz) {
  const t = getTile(gx, gz);
  return t ? (t.h || 0) : 0;
}

/* ----------------------------------------------------- PUBLIC I.* API */
const I = {
  seed: seedRng,
  rand,
  rrange,
  pick,
  chance,
  clamp,
  lerp,

  terrain(w, d, fn) {
    requireBuilding('terrain');
    stage.gridW = clamp(w | 0, 8, 160);
    stage.gridD = clamp(d | 0, 8, 160);
    stage.tileOrders = [null, null, null, null];
    stage.tiles = new Array(stage.gridW * stage.gridD);
    for (let z = 0; z < stage.gridD; z++) {
      for (let x = 0; x < stage.gridW; x++) {
        const res = typeof fn === 'function' ? (fn(x, z) || {}) : {};
        const type = res.type || ((res.h || 0) <= 0 ? 'water' : 'grass');
        stage.tiles[z * stage.gridW + x] = {
          gx: x,
          gz: z,
          h: Number(res.h) || 0,
          type,
          color: res.color || null,
          cliffColor: res.cliffColor || null,
          opts: res.opts || {},
        };
      }
    }
    stage.bounds = {
      min: [0, 0, 0],
      max: [stage.gridW, 14, stage.gridD],
      center: [stage.gridW * 0.5, 2, stage.gridD * 0.5],
      radius: Math.hypot(stage.gridW, stage.gridD) * 0.55,
    };
  },

  tile(gx, gz, type, opts = {}) {
    requireBuilding('tile');
    const t = getTile(gx, gz);
    if (!t) return;
    t.type = type || t.type;
    if (opts.h !== undefined) t.h = Number(opts.h) || 0;
    if (opts.color) t.color = opts.color;
    if (opts.cliffColor) t.cliffColor = opts.cliffColor;
    t.opts = Object.assign({}, t.opts, opts);
  },

  road(x0, z0, x1, z1, opts = {}) {
    requireBuilding('road');
    const isAve = Boolean(opts.avenue);
    const dx = Math.sign(x1 - x0), dz = Math.sign(z1 - z0);
    let x = Math.round(x0), z = Math.round(z0);
    const tx = Math.round(x1), tz = Math.round(z1);
    const steps = Math.max(Math.abs(tx - x), Math.abs(tz - z)) + 1;
    const axis = Math.abs(tx - x) >= Math.abs(tz - z) ? 'x' : 'z';
    for (let s = 0; s < steps; s++) {
      const t = getTile(x, z);
      if (t) {
        const prev = t.type;
        const wasX = prev === 'road_x' || prev === 'avenue_x';
        const wasZ = prev === 'road_z' || prev === 'avenue_z';
        const isWater = prev === 'water' || prev === 'deepwater';
        if (isWater && opts.bridge !== false) {
          t.type = axis === 'x' ? 'bridge_x' : 'bridge_z';
          t.opts = Object.assign({}, t.opts, { deckElev: opts.deckElev ?? 1.5 });
        } else if ((axis === 'x' && wasZ) || (axis === 'z' && wasX) || prev === 'road_cross' || prev === 'avenue_cross') {
          t.type = (isAve || prev.startsWith('avenue')) ? 'avenue_cross' : 'road_cross';
        } else {
          t.type = (isAve ? 'avenue_' : 'road_') + axis;
        }
      }
      if (x === tx && z === tz) break;
      x += dx; z += dz;
    }
  },

  avenue(x0, z0, x1, z1, opts = {}) {
    return I.road(x0, z0, x1, z1, { ...opts, avenue: true });
  },

  bridge(x0, z0, x1, z1, opts = {}) {
    requireBuilding('bridge');
    const br = {
      x0, z0, x1, z1,
      towerColor: opts.towerColor || '#b8a993',
      deckColor: opts.deckColor || '#58606c',
      cableColor: opts.cableColor || '#cfd6de',
      towerHeight: opts.towerHeight || 42,
      deckElev: opts.deckElev ?? 1.8,
      name: opts.name || '',
    };
    stage.bridges.push(br);
    return br;
  },

  sprite(name, rowsOrFrames, palette, opts = {}) {
    requireBuilding('sprite');
    const isAnim = Array.isArray(rowsOrFrames) && Array.isArray(rowsOrFrames[0]);
    const frameList = isAnim ? rowsOrFrames : [rowsOrFrames];
    const glowSet = new Set(String(opts.glowChars || '').split(''));
    const frames = [];
    for (const rows of frameList) {
      const h = rows.length;
      const w = Math.max(1, ...rows.map(r => r.length));
      const pad = opts.outline ? 1 : 0;
      const pd = new PixelDraw(w + pad * 2, h + pad * 2);
      for (let r = 0; r < h; r++) {
        const row = rows[r];
        for (let c = 0; c < row.length; c++) {
          const ch = row[c];
          if (ch === '.' || ch === ' ') continue;
          const col = palette[ch];
          if (!col) continue;
          pd.set(c + pad, r + pad, col, glowSet.has(ch));
        }
      }
      if (opts.outline) {
        pd.addOutline(typeof opts.outline === 'string' ? opts.outline : '#121620');
      }
      frames.push(pd);
      totalTexels += pd.w * pd.h;
    }
    const entry = { name: String(name), frames, w: frames[0].w, h: frames[0].h, fps: opts.fps || 4 };
    stage.sprites.set(entry.name, entry);
    return entry;
  },

  bitmap(name, w, h, drawFn, opts = {}) {
    requireBuilding('bitmap');
    const pd = new PixelDraw(w, h);
    if (typeof drawFn === 'function') drawFn(pd, w, h);
    if (opts.outline) pd.addOutline(typeof opts.outline === 'string' ? opts.outline : '#121620');
    const entry = { name: String(name), frames: [pd], w: pd.w, h: pd.h, fps: 0 };
    stage.sprites.set(entry.name, entry);
    totalTexels += pd.w * pd.h;
    return entry;
  },

  box(gx, gz, gw, gd, hPx, style = '#b6bec8', opts = {}) {
    requireBuilding('box');
    const st = typeof style === 'string' ? { base: style } : Object.assign({}, style);
    const baseHex = st.base || st.left || st.top || '#b6bec8';
    const b = {
      gx: Number(gx) || 0,
      gz: Number(gz) || 0,
      gw: Math.max(0.12, Number(gw) || 1),
      gd: Math.max(0.12, Number(gd) || 1),
      hPx: Math.max(2, Number(hPx) || 16),
      yBase: Number(opts.yBase) || 0,
      top: st.top || baseHex,
      left: st.left || baseHex,
      right: st.right || baseHex,
      trim: st.trim || null,
      windows: st.windows || opts.windows || null,
      roofDetail: st.roofDetail || opts.roofDetail || null,
      beacon: Boolean(st.beacon || opts.beacon),
      seed: Math.floor(rand() * 1e6),
      glass: Boolean(st.glass || opts.glass),
      zBias: Number(opts.zBias) || 0,
    };
    stage.boxes.push(b);
    return b;
  },

  pyramid(gx, gz, gw, gd, hPx, style = '#9faab6', opts = {}) {
    requireBuilding('pyramid');
    const st = typeof style === 'string' ? { base: style } : Object.assign({}, style);
    const baseHex = st.base || st.left || '#9faab6';
    const p = {
      gx: Number(gx) || 0,
      gz: Number(gz) || 0,
      gw: Math.max(0.12, Number(gw) || 1),
      gd: Math.max(0.12, Number(gd) || 1),
      hPx: Math.max(3, Number(hPx) || 12),
      yBase: Number(opts.yBase) || 0,
      left: st.left || baseHex,
      right: st.right || baseHex,
      ribs: Boolean(st.ribs || opts.ribs),
      glow: Boolean(st.glow || opts.glow),
    };
    stage.pyramids.push(p);
    return p;
  },

  dome(gx, gz, gw, gd, hPx, style = '#8ea89c', opts = {}) {
    requireBuilding('dome');
    const st = typeof style === 'string' ? { base: style } : Object.assign({}, style);
    const baseHex = st.base || st.top || '#8ea89c';
    const dm = {
      gx: Number(gx) || 0,
      gz: Number(gz) || 0,
      gw: Math.max(0.4, Number(gw) || 2),
      gd: Math.max(0.4, Number(gd) || 2),
      hPx: Math.max(4, Number(hPx) || 14),
      yBase: Number(opts.yBase) || 0,
      base: baseHex,
      ribs: Boolean(st.ribs ?? opts.ribs ?? true),
      lantern: Boolean(st.lantern ?? opts.lantern ?? true),
    };
    stage.domes.push(dm);
    return dm;
  },

  park(x0, z0, x1, z1, opts = {}) {
    requireBuilding('park');
    const xa = Math.min(x0, x1) | 0, xb = Math.max(x0, x1) | 0;
    const za = Math.min(z0, z1) | 0, zb = Math.max(z0, z1) | 0;
    const elev = opts.h ?? 1;
    const hasLake = opts.lake !== false && (xb - xa >= 4) && (zb - za >= 4);
    const lx0 = Math.floor(lerp(xa, xb, 0.35)), lx1 = Math.floor(lerp(xa, xb, 0.65));
    const lz0 = Math.floor(lerp(za, zb, 0.35)), lz1 = Math.floor(lerp(za, zb, 0.65));
    for (let z = za; z <= zb; z++) {
      for (let x = xa; x <= xb; x++) {
        const inLake = hasLake && x >= lx0 && x <= lx1 && z >= lz0 && z <= lz1;
        I.tile(x, z, inLake ? 'water' : 'park', { h: inLake ? 0 : elev });
      }
    }
    if (opts.fountain !== false && xb - xa >= 3 && zb - za >= 3) {
      I.tile(xa + 1, za + 1, 'fountain', { h: elev });
    }
    if (opts.baseball && xb - xa >= 4 && zb - za >= 4) {
      I.tile(xb - 1, zb - 1, 'baseball', { h: elev });
    }
    const treeSprite = opts.treeSprite || (stage.sprites.has('tree') ? 'tree' : null);
    if (treeSprite) {
      const count = opts.trees ?? Math.min(90, Math.max(8, Math.floor((xb - xa + 1) * (zb - za + 1) * 0.45)));
      for (let i = 0; i < count; i++) {
        const tx = rrange(xa + 0.25, xb + 0.75);
        const tz = rrange(za + 0.25, zb + 0.75);
        const t = getTile(tx, tz);
        if (!t || t.type !== 'park') continue;
        I.prop(tx, tz, treeSprite, { scale: rrange(1.1, 1.65), sway: 0.55 });
      }
    }
  },

  district(x0, z0, x1, z1, opts = {}) {
    requireBuilding('district');
    const xa = Math.min(x0, x1) | 0, xb = Math.max(x0, x1) | 0;
    const za = Math.min(z0, z1) | 0, zb = Math.max(z0, z1) | 0;
    const palettes = opts.palette || ['#b89f86', '#9ca8b8', '#c47d64', '#7c9ab5', '#b8b2a2', '#8a7262', '#6b889e'];
    const minH = opts.minH ?? 12;
    const maxH = opts.maxH ?? 48;
    const density = opts.density ?? 0.92;
    const skipFn = typeof opts.skipFn === 'function' ? opts.skipFn : null;
    const heightFn = typeof opts.heightFn === 'function' ? opts.heightFn : null;
    const glassRate = opts.glassRate ?? 0.35;
    const waterTowerRate = opts.waterTowerRate ?? 0.35;
    const allowedGround = new Set(opts.groundTypes || ['concrete', 'grass', 'plaza', 'sand']);
    for (let z = za; z <= zb; z++) {
      for (let x = xa; x <= xb; x++) {
        const t = getTile(x, z);
        if (!t || !allowedGround.has(t.type) || t.h <= 0) continue;
        if (skipFn && skipFn(x, z)) continue;
        if (rand() > density) continue;
        const hPx = Math.max(6, Math.round(heightFn ? heightFn(x, z) : rrange(minH, maxH)));
        const col = pick(palettes);
        const isGlass = hPx > 34 && rand() < glassRate;
        I.box(x + 0.08, z + 0.08, 0.84, 0.84, hPx, {
          base: col,
          trim: hPx > 26 ? '#7a828e' : null,
          roofDetail: hPx < 34 && rand() < waterTowerRate ? 'watertower' : (hPx > 34 && rand() < 0.32 ? 'hvac' : null),
          beacon: hPx > 56,
          windows: {
            cols: hPx > 40 ? 4 : 3,
            rows: Math.max(3, Math.min(24, Math.floor(hPx / 5))),
            style: isGlass ? 'strip' : 'grid',
            lit: opts.lit ?? 0.5,
          },
        });
      }
    }
  },

  spire(gx, gz, yBase, hPx, color = '#d6dde6', opts = {}) {
    requireBuilding('spire');
    const sp = {
      gx: Number(gx) || 0,
      gz: Number(gz) || 0,
      yBase: Number(yBase) || 0,
      hPx: Math.max(4, Number(hPx) || 18),
      color,
      beacon: opts.beacon !== false,
      beaconColor: opts.beaconColor || '#ff3b30',
      phase: rand() * TAU,
    };
    stage.spires.push(sp);
    return sp;
  },

  prop(gx, gz, spriteName, opts = {}) {
    requireBuilding('prop');
    const p = {
      gx: Number(gx) || 0,
      gz: Number(gz) || 0,
      sprite: String(spriteName),
      yBase: Number(opts.yBase) || 0,
      scale: Number(opts.scale) || 1,
      flipX: Boolean(opts.flipX),
      shadow: opts.shadow !== false,
      sway: Number(opts.sway) || 0,
      fps: Number(opts.fps) || 0,
      phase: opts.phase ?? rand() * TAU,
      anchorY: opts.anchorY ?? 1.0,
    };
    stage.props.push(p);
    return p;
  },

  vehicle(path, opts = {}) {
    requireBuilding('vehicle');
    if (!Array.isArray(path) || path.length < 2) return null;
    const pts = path.map(p => [Number(p[0]) || 0, Number(p[1]) || 0]);
    const segLens = [];
    let totalLen = 0;
    for (let i = 0; i < pts.length - 1; i++) {
      const len = Math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]);
      segLens.push(len);
      totalLen += len;
    }
    if (totalLen < 0.01) return null;
    const kind = opts.kind || 'taxi';
    const defaultColors = {
      taxi: '#f7c924',
      car: pick(['#d94b4b', '#3f7dd1', '#e8ecf2', '#4c9e6a', '#c96f32']),
      bus: '#3b82d6',
      ferry: '#e86a2c',
      tug: '#b83c34',
      train: '#b8c4d4',
      heli: '#e2e8f0',
    };
    const v = {
      pts,
      segLens,
      totalLen,
      kind,
      color: opts.color || defaultColors[kind] || '#f7c924',
      speed: Number(opts.speed) || (kind === 'ferry' || kind === 'tug' ? 0.9 : (kind === 'heli' ? 2.4 : 2.1)),
      phase: opts.phase ?? rand(),
      altPx: Number(opts.altPx) || (kind === 'heli' ? 56 : 0),
      loop: opts.loop !== false,
      pingpong: Boolean(opts.pingpong),
    };
    stage.vehicles.push(v);
    return v;
  },

  clouds(count = 6, opts = {}) {
    requireBuilding('clouds');
    const n = clamp(count | 0, 1, 24);
    for (let i = 0; i < n; i++) {
      stage.clouds.push({
        x0: rrange(-stage.gridW * 0.2, stage.gridW * 1.2),
        z0: rrange(-stage.gridD * 0.2, stage.gridD * 1.2),
        speedX: opts.speedX ?? rrange(0.18, 0.36),
        speedZ: opts.speedZ ?? rrange(-0.08, 0.08),
        rx: rrange(26, 54),
        ry: rrange(11, 20),
        altPx: opts.altPx ?? rrange(76, 118),
        puffs: Math.floor(rrange(3, 6)),
        seed: Math.floor(rand() * 1e5),
      });
    }
  },

  setWorld(cfg) {
    if (stage.ready) throw new Error('I.setWorld() already called');
    stage.cfg = cfg;
    stage.meta = {
      title: cfg.title || document.title,
      subtitle: cfg.subtitle || '',
      shotLabels: cfg.shotLabels || [],
      features: cfg.features || [],
    };
    stage.settings = Object.assign(structuredClone(DEFAULTS), cfg.settings || {});
    stage.gridW = stage.settings.gridW || 36;
    stage.gridD = stage.settings.gridD || 36;
    rig.mood = MOODS[stage.settings.mood] ? stage.settings.mood : 'day';
    stage.update = typeof cfg.update === 'function' ? cfg.update : null;

    seedRng(cfg.seed ?? 1);
    building = true;
    try {
      if (typeof cfg.build === 'function') cfg.build(I);
    } finally {
      building = false;
    }

    if (!stage.tiles.length) {
      building = true;
      I.terrain(stage.gridW, stage.gridD, () => ({ h: 1, type: 'grass' }));
      building = false;
    }

    const cx = stage.gridW * 0.5, cz = stage.gridD * 0.5;
    const defaultDist = clamp(Math.max(stage.gridW, stage.gridD) * 0.98, 34, 150);
    const normCam = (c) => {
      if (!c) return [cx, 0, cz, defaultDist, 0, 30, 42];
      return [
        c[0] ?? cx,
        c[1] ?? 0,
        c[2] ?? cz,
        c[3] ?? defaultDist,
        c[4] ?? 0,
        c[5] ?? 30,
        c[6] ?? 42,
      ];
    };
    stage.hero = normCam(cfg.hero);
    stage.shots = (cfg.shots || []).map(normCam);
    initRenderer();
  },
};
window.I = I;

/* ----------------------------------------------------- ISOMETRIC MATH */
function rotCoords(gx, gz) {
  const mw = stage.gridW - 1, md = stage.gridD - 1;
  const r = ((rig.rot % 4) + 4) % 4;
  if (r === 1) return [md - gz, gx];
  if (r === 2) return [mw - gx, md - gz];
  if (r === 3) return [gz, mw - gx];
  return [gx, gz];
}

function makeProjector() {
  const tw = stage.settings.tileW || 32;
  const th = stage.settings.tileH || 16;
  const hw = tw * 0.5, hh = th * 0.5;
  const elevPx = stage.settings.elevPx || 10;
  const c = rig.cam;
  const zoom = clamp(52 / Math.max(8, c[3] || 56), 0.20, 4.8);
  // Subtle cinematic pan drift from yaw (used smoothly by film_overlay.js drift!)
  const yawOffsetX = ((c[4] || 0) - (stage.hero[4] || 0)) * 2.2;
  const pitchOffsetY = ((c[5] || 30) - (stage.hero[5] || 30)) * 1.4;
  const [rcx, rcz] = rotCoords(c[0], c[2]);
  const focusIsoX = (rcx - rcz) * hw;
  const focusIsoY = (rcx + rcz) * hh - (c[1] || 0) * elevPx;
  const originX = W * 0.5 - (focusIsoX + yawOffsetX) * zoom;
  const originY = H * 0.54 - (focusIsoY + pitchOffsetY) * zoom;

  return {
    tw, th, hw, hh, elevPx, zoom, originX, originY,
    project(gx, gz, yPx = 0) {
      const [rx, rz] = rotCoords(gx, gz);
      const ix = (rx - rz) * hw;
      const iy = (rx + rz) * hh - yPx;
      return [originX + ix * zoom, originY + iy * zoom];
    },
    depth(gx, gz) {
      const [rx, rz] = rotCoords(gx, gz);
      return rx + rz;
    },
  };
}

/* ----------------------------------------------------- DRAWING HELPERS */
function poly(pts, fill, stroke = null, lineW = 1) {
  ctx.beginPath();
  ctx.moveTo(pts[0][0], pts[0][1]);
  for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0], pts[i][1]);
  ctx.closePath();
  if (fill) { ctx.fillStyle = fill; ctx.fill(); }
  if (stroke) { ctx.strokeStyle = stroke; ctx.lineWidth = lineW; ctx.stroke(); }
}

function drawTileBase(t, proj, mood, time) {
  const { gx, gz, h, type } = t;
  const isWater = type === 'water' || type === 'deepwater';
  const yTop = isWater ? 0 : Math.max(0, h) * proj.elevPx;
  const pN = proj.project(gx, gz, yTop);
  const padX = proj.tw * proj.zoom + 16;
  const padY = (proj.th + yTop + 16) * proj.zoom + 24;
  if (pN[0] < -padX || pN[0] > W + padX || pN[1] < -padY || pN[1] > H + padY) return;
  const pE = proj.project(gx + 1, gz, yTop);
  const pS = proj.project(gx + 1, gz + 1, yTop);
  const pW = proj.project(gx, gz + 1, yTop);

  // Tile surface color
  let topCol;
  if (t.color) {
    topCol = shadeHex(t.color, mood.topMul, mood.ambientTint, mood.ambientAmt);
  } else if (type === 'water' || type === 'deepwater') {
    const baseW = type === 'deepwater' ? mood.waterDeep : mood.waterTop;
    const wave = Math.sin(gx * 0.9 + gz * 0.6 + time * 2.2) * 0.05;
    topCol = shadeHex(baseW, 1 + wave);
  } else if (type === 'grass') {
    const checker = ((gx + gz) & 1) ? 0.97 : 1.03;
    topCol = shadeHex('#5ea44e', mood.topMul * checker, mood.ambientTint, mood.ambientAmt);
  } else if (type === 'park') {
    const checker = ((gx + gz) & 1) ? 0.96 : 1.04;
    topCol = shadeHex('#4d9a45', mood.topMul * checker, mood.ambientTint, mood.ambientAmt);
  } else if (type === 'sand') {
    topCol = shadeHex('#d9c58e', mood.topMul, mood.ambientTint, mood.ambientAmt);
  } else if (type === 'plaza') {
    topCol = shadeHex('#b8b4aa', mood.topMul, mood.ambientTint, mood.ambientAmt);
  } else if (type === 'concrete' || type === 'pier') {
    topCol = shadeHex(type === 'pier' ? '#8c7a65' : '#969da6', mood.topMul, mood.ambientTint, mood.ambientAmt);
  } else if (type.startsWith('road') || type.startsWith('avenue') || type.startsWith('bridge')) {
    topCol = shadeHex('#454c58', mood.topMul, mood.ambientTint, mood.ambientAmt);
  } else if (type.startsWith('rail')) {
    topCol = shadeHex('#676158', mood.topMul, mood.ambientTint, mood.ambientAmt);
  } else {
    topCol = shadeHex('#6f9f56', mood.topMul, mood.ambientTint, mood.ambientAmt);
  }

  // Draw left & right vertical cliff / seawall skirts for elevated tiles
  if (yTop > 0.5) {
    const skirtDrop = yTop + 6;
    const bW = proj.project(gx, gz + 1, yTop - skirtDrop);
    const bS = proj.project(gx + 1, gz + 1, yTop - skirtDrop);
    const bE = proj.project(gx + 1, gz, yTop - skirtDrop);
    const cliffBase = t.cliffColor || (type === 'concrete' || type === 'plaza' || type === 'pier' || type.startsWith('road') || type.startsWith('avenue') ? '#878e99' : '#856b50');
    const leftCliff = shadeHex(cliffBase, mood.leftMul, mood.ambientTint, mood.ambientAmt);
    const rightCliff = shadeHex(cliffBase, mood.rightMul, mood.rightTint, mood.rightTintAmt);
    poly([pW, pS, bS, bW], leftCliff, mood.outline, 0.75);
    poly([pS, pE, bE, bS], rightCliff, mood.outline, 0.75);
  }

  // Top diamond
  const gridLine = isWater ? 'rgba(255,255,255,0.06)' : 'rgba(12,18,28,0.16)';
  poly([pN, pE, pS, pW], topCol, gridLine, 0.65);

  // Water sparkles (organic SC2K pixel glints)
  if (isWater) {
    const hHash = Math.sin(gx * 12.9898 + gz * 78.233) * 43758.5453;
    const phase = (hHash - Math.floor(hHash)) * TAU;
    const glint = Math.sin(time * 2.4 + phase + gx * 0.45);
    if (glint > 0.86) {
      const ox = (((hHash * 7) % 1) - 0.5) * 10 * proj.zoom;
      const oy = (((hHash * 13) % 1) - 0.5) * 4 * proj.zoom;
      const cx = (pN[0] + pS[0]) * 0.5 + ox;
      const cy = (pN[1] + pS[1]) * 0.5 + oy;
      ctx.fillStyle = mood.waterSpec;
      const sw = Math.max(2, Math.round(4 * proj.zoom));
      const sh = Math.max(1, Math.round(1.5 * proj.zoom));
      ctx.fillRect(Math.round(cx - sw * 0.5), Math.round(cy), sw, sh);
    }
    return;
  }

  // Road, Avenue, Crosswalk & Rail markings
  const drawLane = (a, b, col, width, dash = false) => {
    ctx.save();
    ctx.strokeStyle = col;
    ctx.lineWidth = Math.max(1, width * proj.zoom);
    if (dash) ctx.setLineDash([Math.max(2, 3 * proj.zoom), Math.max(2, 3 * proj.zoom)]);
    ctx.beginPath();
    ctx.moveTo(a[0], a[1]);
    ctx.lineTo(b[0], b[1]);
    ctx.stroke();
    ctx.restore();
  };
  const mid = (a, b, f = 0.5) => [lerp(a[0], b[0], f), lerp(a[1], b[1], f)];
  const rRot = ((rig.rot % 4) + 4) % 4;
  const swapAxis = (rRot === 1 || rRot === 3);
  const effType = swapAxis
    ? type.replace('_x', '_TEMP').replace('_z', '_x').replace('_TEMP', '_z')
    : type;

  if (effType === 'road_x' || effType === 'avenue_x' || effType === 'bridge_x') {
    const isAve = effType === 'avenue_x';
    const c1 = mid(pN, pW), c2 = mid(pE, pS);
    drawLane(c1, c2, isAve ? '#f5c742' : '#d8dce3', isAve ? 1.5 : 1.0, !isAve);
    // Sidewalks
    drawLane(mid(pN, pW, 0.14), mid(pE, pS, 0.14), shadeHex('#a8adb5', mood.topMul), 2.2);
    drawLane(mid(pN, pW, 0.86), mid(pE, pS, 0.86), shadeHex('#a8adb5', mood.topMul), 2.2);
  } else if (effType === 'road_z' || effType === 'avenue_z' || effType === 'bridge_z') {
    const isAve = effType === 'avenue_z';
    const c1 = mid(pN, pE), c2 = mid(pW, pS);
    drawLane(c1, c2, isAve ? '#f5c742' : '#d8dce3', isAve ? 1.5 : 1.0, !isAve);
    drawLane(mid(pN, pE, 0.14), mid(pW, pS, 0.14), shadeHex('#a8adb5', mood.topMul), 2.2);
    drawLane(mid(pN, pE, 0.86), mid(pW, pS, 0.86), shadeHex('#a8adb5', mood.topMul), 2.2);
  } else if (effType === 'road_cross' || effType === 'avenue_cross') {
    // Crisp NYC zebra crosswalk stripes on edges
    for (const [ea, eb] of [[pN, pE], [pE, pS], [pS, pW], [pW, pN]]) {
      const m1 = mid(ea, eb, 0.25), m2 = mid(ea, eb, 0.75);
      drawLane(m1, m2, 'rgba(235,238,244,0.68)', 1.2, true);
    }
  } else if (effType === 'rail_x' || effType === 'rail_z') {
    const a1 = effType === 'rail_x' ? mid(pN, pW, 0.38) : mid(pN, pE, 0.38);
    const b1 = effType === 'rail_x' ? mid(pE, pS, 0.38) : mid(pW, pS, 0.38);
    const a2 = effType === 'rail_x' ? mid(pN, pW, 0.62) : mid(pN, pE, 0.62);
    const b2 = effType === 'rail_x' ? mid(pE, pS, 0.62) : mid(pW, pS, 0.62);
    drawLane(a1, b1, '#a9b3c0', 1.1);
    drawLane(a2, b2, '#a9b3c0', 1.1);
  } else if (type === 'baseball') {
    const cx = (pN[0] + pS[0]) * 0.5, cy = (pN[1] + pS[1]) * 0.5;
    poly([
      [cx, cy - 3 * proj.zoom],
      [cx + 6 * proj.zoom, cy],
      [cx, cy + 3 * proj.zoom],
      [cx - 6 * proj.zoom, cy],
    ], shadeHex('#c49b66', mood.topMul));
  } else if (type === 'fountain') {
    const cx = (pN[0] + pS[0]) * 0.5, cy = (pN[1] + pS[1]) * 0.5;
    ctx.fillStyle = shadeHex('#57b4dc', mood.topMul);
    ctx.beginPath();
    ctx.ellipse(cx, cy, 6 * proj.zoom, 3 * proj.zoom, 0, 0, TAU);
    ctx.fill();
    ctx.fillStyle = '#e8f7ff';
    ctx.fillRect(Math.round(cx - 1), Math.round(cy - (2 + Math.sin(time * 5) * 1.2) * proj.zoom), Math.max(1, Math.round(2 * proj.zoom)), Math.max(2, Math.round(3 * proj.zoom)));
  }
}

/* Draw sheared isometric pixel windows onto a face (pTL, pTR, pBR, pBL) */
function drawIsoWindows(pTL, pTR, pBR, pBL, win, seed, mood, isRightFace) {
  if (!win) return;
  const faceW = Math.hypot(pTR[0] - pTL[0], pTR[1] - pTL[1]);
  const faceH = Math.hypot(pBL[0] - pTL[0], pBL[1] - pTL[1]);
  if (faceW < 5 || faceH < 5) return;
  const maxCols = Math.max(1, Math.floor(faceW / 2.6));
  const maxRows = Math.max(1, Math.floor(faceH / 2.6));
  const cols = clamp(Math.min(win.cols || 3, maxCols), 1, 16);
  const rows = clamp(Math.min(win.rows || 4, maxRows), 1, 32);
  const style = win.style || 'grid';
  const litRate = win.lit ?? 0.45;
  const darkCol = win.color || (isRightFace ? '#1e2c40' : '#2a3e59');
  const litCol = win.litColor || '#ffe394';
  const nf = mood.nightFactor;

  const hHash = (i, j) => {
    let n = (seed + i * 73856093 + j * 19349663) >>> 0;
    n = Math.imul(n ^ (n >>> 13), 1274126177) >>> 0;
    return ((n ^ (n >>> 16)) >>> 0) / 4294967296;
  };

  const interp = (u, v) => {
    const tx = lerp(pTL[0], pTR[0], u), ty = lerp(pTL[1], pTR[1], u);
    const bx = lerp(pBL[0], pBR[0], u), by = lerp(pBL[1], pBR[1], u);
    return [lerp(tx, bx, v), lerp(ty, by, v)];
  };

  if (style === 'strip') {
    // Horizontal modernist / glass-curtain window ribbons
    for (let r = 0; r < rows; r++) {
      const v0 = (r + 0.22) / (rows + 0.35);
      const v1 = (r + 0.72) / (rows + 0.35);
      for (let c = 0; c < cols; c++) {
        const u0 = (c + 0.08) / cols;
        const u1 = (c + 0.92) / cols;
        const hval = hHash(c, r);
        const lit = hval < litRate * (0.28 + 0.95 * nf);
        const col = lit ? litCol : shadeHex(darkCol, isRightFace ? 0.85 : 1.08);
        poly([interp(u0, v0), interp(u1, v0), interp(u1, v1), interp(u0, v1)], col);
      }
    }
    return;
  }

  // Classic SimCity 2000 individual recessed pixel windows
  for (let r = 0; r < rows; r++) {
    const v0 = (r + 0.25) / (rows + 0.35);
    const v1 = (r + 0.76) / (rows + 0.35);
    for (let c = 0; c < cols; c++) {
      const u0 = (c + 0.22) / cols;
      const u1 = (c + 0.78) / cols;
      const hval = hHash(c, r);
      const lit = hval < litRate * (0.2 + 1.05 * nf);
      const col = lit ? litCol : shadeHex(darkCol, isRightFace ? 0.82 : 1.05);
      poly([interp(u0, v0), interp(u1, v0), interp(u1, v1), interp(u0, v1)], col);
    }
  }
}

function drawBox(b, proj, mood, time) {
  const groundH = tileElevAt(b.gx + b.gw * 0.5, b.gz + b.gd * 0.5) * proj.elevPx;
  const y0 = groundH + b.yBase;
  const y1 = y0 + b.hPx;

  // Compute the 4 footprint corners in world grid coords, then pick screen-space front/left/right after rotation!
  const corners = [
    [b.gx, b.gz],
    [b.gx + b.gw, b.gz],
    [b.gx + b.gw, b.gz + b.gd],
    [b.gx, b.gz + b.gd],
  ];
  const topPts = corners.map(([x, z]) => proj.project(x, z, y1));
  const botPts = corners.map(([x, z]) => proj.project(x, z, y0));

  // Find lowest-Y (frontmost) vertex index on screen (largest screen Y)
  let sIdx = 0;
  for (let i = 1; i < 4; i++) {
    if (botPts[i][1] > botPts[sIdx][1]) sIdx = i;
  }
  const wIdx = (sIdx + 1) % 4; // screen-left or right
  const eIdx = (sIdx + 3) % 4;
  // Determine which neighbor is screen-left vs screen-right
  const leftIdx = botPts[wIdx][0] < botPts[eIdx][0] ? wIdx : eIdx;
  const rightIdx = leftIdx === wIdx ? eIdx : wIdx;

  const topCol = shadeHex(b.top, mood.topMul, mood.ambientTint, mood.ambientAmt);
  const leftCol = shadeHex(b.left, mood.leftMul, mood.ambientTint, mood.ambientAmt);
  const rightCol = shadeHex(b.right, mood.rightMul, mood.rightTint, mood.rightTintAmt);

  // Subtle ground shadow cast to the right-back
  if (b.yBase <= 1 && mood.shadowAlpha > 0.05) {
    const shOff = Math.min(b.hPx * 0.35, 22) * proj.zoom;
    const shPts = botPts.map(p => [p[0] + shOff, p[1] - shOff * 0.25]);
    poly(shPts, `rgba(8,14,26,${mood.shadowAlpha})`);
  }

  // Left (sunlit) face
  poly([topPts[leftIdx], topPts[sIdx], botPts[sIdx], botPts[leftIdx]], leftCol, mood.outline, 0.9);
  drawIsoWindows(topPts[leftIdx], topPts[sIdx], botPts[sIdx], botPts[leftIdx], b.windows, b.seed, mood, false);

  // Right (shaded) face
  poly([topPts[sIdx], topPts[rightIdx], botPts[rightIdx], botPts[sIdx]], rightCol, mood.outline, 0.9);
  drawIsoWindows(topPts[sIdx], topPts[rightIdx], botPts[rightIdx], botPts[sIdx], b.windows, b.seed + 997, mood, true);

  // Top roof face
  poly(topPts, topCol, mood.outline, 0.9);

  // Optional crisp parapet / rooftop trim
  if (b.trim) {
    const cx = (topPts[0][0] + topPts[2][0]) * 0.5;
    const cy = (topPts[0][1] + topPts[2][1]) * 0.5;
    const inner = topPts.map(p => [lerp(p[0], cx, 0.16), lerp(p[1], cy, 0.16)]);
    poly(inner, shadeHex(b.trim, mood.topMul * 0.9), mood.outline, 0.65);
  }

  // Optional NYC rooftop details (HVAC unit, iconic wooden water tower, helipad!)
  if (b.roofDetail) {
    const cx = (topPts[0][0] + topPts[2][0]) * 0.5;
    const cy = (topPts[0][1] + topPts[2][1]) * 0.5;
    const z = proj.zoom;
    if (b.roofDetail === 'watertower') {
      // Classic NYC cedar water tower on stilts
      ctx.strokeStyle = '#332b24';
      ctx.lineWidth = Math.max(1, z);
      ctx.beginPath();
      ctx.moveTo(cx - 2 * z, cy); ctx.lineTo(cx - 2 * z, cy - 4 * z);
      ctx.moveTo(cx + 2 * z, cy); ctx.lineTo(cx + 2 * z, cy - 4 * z);
      ctx.stroke();
      ctx.fillStyle = shadeHex('#8c6244', mood.leftMul);
      ctx.fillRect(Math.round(cx - 3 * z), Math.round(cy - 9 * z), Math.max(3, Math.round(6 * z)), Math.max(3, Math.round(5 * z)));
      poly([[cx - 3.5 * z, cy - 9 * z], [cx + 3.5 * z, cy - 9 * z], [cx, cy - 12.5 * z]], shadeHex('#5c4636', mood.topMul));
    } else if (b.roofDetail === 'hvac') {
      ctx.fillStyle = shadeHex('#929ba6', mood.topMul);
      ctx.fillRect(Math.round(cx - 3 * z), Math.round(cy - 2.5 * z), Math.max(3, Math.round(6 * z)), Math.max(2, Math.round(3.5 * z)));
    } else if (b.roofDetail === 'helipad') {
      ctx.strokeStyle = '#f5d04c';
      ctx.lineWidth = Math.max(1, z);
      ctx.beginPath();
      ctx.ellipse(cx, cy, 5 * z, 2.5 * z, 0, 0, TAU);
      ctx.stroke();
    }
  }

  if (b.beacon) {
    const cx = (topPts[0][0] + topPts[2][0]) * 0.5;
    const cy = (topPts[0][1] + topPts[2][1]) * 0.5;
    const pulse = 0.5 + 0.5 * Math.sin(time * 4.5 + b.seed);
    ctx.fillStyle = `rgba(255, 62, 48, ${(0.35 + 0.65 * pulse).toFixed(2)})`;
    ctx.fillRect(Math.round(cx - proj.zoom), Math.round(cy - 2 * proj.zoom), Math.max(2, Math.round(2.2 * proj.zoom)), Math.max(2, Math.round(2.2 * proj.zoom)));
  }
}

function drawPyramid(p, proj, mood) {
  const groundH = tileElevAt(p.gx + p.gw * 0.5, p.gz + p.gd * 0.5) * proj.elevPx;
  const y0 = groundH + p.yBase;
  const corners = [
    [p.gx, p.gz],
    [p.gx + p.gw, p.gz],
    [p.gx + p.gw, p.gz + p.gd],
    [p.gx, p.gz + p.gd],
  ];
  const botPts = corners.map(([x, z]) => proj.project(x, z, y0));
  const apex = proj.project(p.gx + p.gw * 0.5, p.gz + p.gd * 0.5, y0 + p.hPx);
  let sIdx = 0;
  for (let i = 1; i < 4; i++) if (botPts[i][1] > botPts[sIdx][1]) sIdx = i;
  const wIdx = (sIdx + 1) % 4, eIdx = (sIdx + 3) % 4;
  const leftIdx = botPts[wIdx][0] < botPts[eIdx][0] ? wIdx : eIdx;
  const rightIdx = leftIdx === wIdx ? eIdx : wIdx;

  const lCol = shadeHex(p.left, mood.leftMul * (p.glow && mood.nightFactor > 0.3 ? 1.55 : 1.05), mood.ambientTint, mood.ambientAmt);
  const rCol = shadeHex(p.right, mood.rightMul * (p.glow && mood.nightFactor > 0.3 ? 1.45 : 1.0), mood.rightTint, mood.rightTintAmt);
  poly([botPts[leftIdx], botPts[sIdx], apex], lCol, mood.outline, 0.9);
  poly([botPts[sIdx], botPts[rightIdx], apex], rCol, mood.outline, 0.9);
  if (p.ribs) {
    // Art Deco stepped sunburst arches (Chrysler Building crown!)
    ctx.strokeStyle = mood.nightFactor > 0.3 ? '#fff0b3' : 'rgba(255,255,255,0.65)';
    ctx.lineWidth = Math.max(1, 0.9 * proj.zoom);
    for (let k = 1; k <= 3; k++) {
      const f = k / 4;
      const a = [lerp(botPts[leftIdx][0], apex[0], f), lerp(botPts[leftIdx][1], apex[1], f)];
      const m = [lerp(botPts[sIdx][0], apex[0], f), lerp(botPts[sIdx][1], apex[1], f)];
      const b = [lerp(botPts[rightIdx][0], apex[0], f), lerp(botPts[rightIdx][1], apex[1], f)];
      ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(m[0], m[1]); ctx.lineTo(b[0], b[1]); ctx.stroke();
    }
  }
}

function drawDome(dm, proj, mood) {
  const groundH = tileElevAt(dm.gx + dm.gw * 0.5, dm.gz + dm.gd * 0.5) * proj.elevPx;
  const y0 = groundH + dm.yBase;
  const center = proj.project(dm.gx + dm.gw * 0.5, dm.gz + dm.gd * 0.5, y0);
  const rx = Math.max(4, (dm.gw + dm.gd) * 0.25 * proj.tw * 0.5 * proj.zoom);
  const ry = Math.max(4, dm.hPx * proj.zoom);
  if (center[0] + rx < -24 || center[0] - rx > W + 24 || center[1] < -ry - 24 || center[1] - ry > H + 24) return;

  // Dome silhouette (upper semi-ellipse) with crisp SC2K sunlit left / shaded right
  ctx.save();
  ctx.beginPath();
  ctx.ellipse(center[0], center[1], rx, ry, 0, PI, TAU);
  ctx.ellipse(center[0], center[1], rx, rx * 0.38, 0, 0, PI);
  ctx.closePath();
  const grad = ctx.createLinearGradient(center[0] - rx, center[1] - ry, center[0] + rx, center[1]);
  grad.addColorStop(0, shadeHex(dm.base, mood.topMul * 1.12, mood.ambientTint, mood.ambientAmt));
  grad.addColorStop(0.52, shadeHex(dm.base, mood.leftMul, mood.ambientTint, mood.ambientAmt));
  grad.addColorStop(1, shadeHex(dm.base, mood.rightMul, mood.rightTint, mood.rightTintAmt));
  ctx.fillStyle = grad;
  ctx.fill();
  ctx.strokeStyle = mood.outline;
  ctx.lineWidth = 0.9;
  ctx.stroke();

  if (dm.ribs) {
    ctx.strokeStyle = 'rgba(20,26,38,0.28)';
    ctx.lineWidth = Math.max(0.8, 0.9 * proj.zoom);
    for (const f of [-0.55, 0, 0.55]) {
      ctx.beginPath();
      ctx.moveTo(center[0], center[1] - ry);
      ctx.quadraticCurveTo(center[0] + rx * f * 1.15, center[1] - ry * 0.45, center[0] + rx * f, center[1] + rx * 0.22);
      ctx.stroke();
    }
  }
  if (dm.lantern) {
    const lw = Math.max(2, rx * 0.22), lh = Math.max(3, ry * 0.26);
    ctx.fillStyle = shadeHex('#e8e4d8', mood.topMul);
    ctx.fillRect(Math.round(center[0] - lw * 0.5), Math.round(center[1] - ry - lh), Math.round(lw), Math.round(lh));
    ctx.strokeStyle = mood.outline;
    ctx.strokeRect(Math.round(center[0] - lw * 0.5), Math.round(center[1] - ry - lh), Math.round(lw), Math.round(lh));
  }
  ctx.restore();
}

function drawSpire(sp, proj, mood, time) {
  const groundH = tileElevAt(sp.gx, sp.gz) * proj.elevPx;
  const p0 = proj.project(sp.gx, sp.gz, groundH + sp.yBase);
  const p1 = proj.project(sp.gx, sp.gz, groundH + sp.yBase + sp.hPx);
  ctx.strokeStyle = shadeHex(sp.color, mood.topMul);
  ctx.lineWidth = Math.max(1.2, 1.8 * proj.zoom);
  ctx.beginPath(); ctx.moveTo(p0[0], p0[1]); ctx.lineTo(p1[0], p1[1]); ctx.stroke();
  if (sp.beacon) {
    const pulse = 0.5 + 0.5 * Math.sin(time * 4.2 + sp.phase);
    const r = Math.max(1.5, 2.2 * proj.zoom);
    ctx.fillStyle = sp.beaconColor;
    ctx.globalAlpha = 0.4 + 0.6 * pulse;
    ctx.beginPath(); ctx.arc(p1[0], p1[1], r, 0, TAU); ctx.fill();
    ctx.globalAlpha = 1;
  }
}

function drawBridge(br, proj, mood) {
  const yDeck = br.deckElev * proj.elevPx;
  const pA = proj.project(br.x0, br.z0, yDeck);
  const pB = proj.project(br.x1, br.z1, yDeck);
  const t1x = lerp(br.x0, br.x1, 0.28), t1z = lerp(br.z0, br.z1, 0.28);
  const t2x = lerp(br.x0, br.x1, 0.72), t2z = lerp(br.z0, br.z1, 0.72);
  const yTop = yDeck + br.towerHeight;

  // Roadway deck
  ctx.strokeStyle = shadeHex(br.deckColor, mood.topMul);
  ctx.lineWidth = Math.max(3, 6.5 * proj.zoom);
  ctx.beginPath(); ctx.moveTo(pA[0], pA[1]); ctx.lineTo(pB[0], pB[1]); ctx.stroke();
  ctx.strokeStyle = '#f5c742';
  ctx.lineWidth = Math.max(1, 1.1 * proj.zoom);
  ctx.beginPath(); ctx.moveTo(pA[0], pA[1]); ctx.lineTo(pB[0], pB[1]); ctx.stroke();

  // Twin gothic stone towers
  const towers = [[t1x, t1z], [t2x, t2z]];
  const tops = [];
  for (const [tx, tz] of towers) {
    const base = proj.project(tx, tz, 0);
    const top = proj.project(tx, tz, yTop);
    tops.push(top);
    const tw = Math.max(4, 7 * proj.zoom);
    ctx.fillStyle = shadeHex(br.towerColor, mood.leftMul, mood.ambientTint, mood.ambientAmt);
    ctx.strokeStyle = mood.outline;
    ctx.lineWidth = 1;
    ctx.fillRect(Math.round(top[0] - tw * 0.5), Math.round(top[1]), Math.round(tw), Math.round(base[1] - top[1]));
    ctx.strokeRect(Math.round(top[0] - tw * 0.5), Math.round(top[1]), Math.round(tw), Math.round(base[1] - top[1]));
    // Iconic twin gothic arch cutouts
    ctx.fillStyle = shadeHex('#2c3340', mood.rightMul);
    ctx.fillRect(Math.round(top[0] - tw * 0.3), Math.round(top[1] + 4 * proj.zoom), Math.max(1, Math.round(tw * 0.22)), Math.max(3, Math.round(9 * proj.zoom)));
    ctx.fillRect(Math.round(top[0] + tw * 0.08), Math.round(top[1] + 4 * proj.zoom), Math.max(1, Math.round(tw * 0.22)), Math.max(3, Math.round(9 * proj.zoom)));
  }

  // Parabolic suspension cables & vertical suspender wires
  const drawSpan = (a, b, sag) => {
    ctx.strokeStyle = shadeHex(br.cableColor, mood.topMul);
    ctx.lineWidth = Math.max(1, 1.3 * proj.zoom);
    ctx.beginPath();
    ctx.moveTo(a[0], a[1]);
    const steps = 12;
    for (let i = 1; i <= steps; i++) {
      const u = i / steps;
      const px = lerp(a[0], b[0], u);
      const py = lerp(a[1], b[1], u) + Math.sin(u * PI) * sag * proj.zoom;
      ctx.lineTo(px, py);
    }
    ctx.stroke();
    // Vertical suspender cables down to deck
    ctx.strokeStyle = 'rgba(200,210,224,0.45)';
    ctx.lineWidth = Math.max(0.7, 0.8 * proj.zoom);
    for (let i = 1; i < steps; i += 2) {
      const u = i / steps;
      const cx = lerp(a[0], b[0], u);
      const cy = lerp(a[1], b[1], u) + Math.sin(u * PI) * sag * proj.zoom;
      const deckY = lerp(pA[1], pB[1], clamp((cx - pA[0]) / ((pB[0] - pA[0]) || 1), 0, 1));
      ctx.beginPath(); ctx.moveTo(cx, cy); ctx.lineTo(cx, deckY); ctx.stroke();
    }
  };
  drawSpan(pA, tops[0], 6);
  drawSpan(tops[0], tops[1], 14);
  drawSpan(tops[1], pB, 6);
}

function drawProp(p, proj, mood, time) {
  const sp = stage.sprites.get(p.sprite);
  if (!sp || !sp.frames.length) return;
  const fi = sp.frames.length > 1 ? Math.floor(Math.max(0, time * (p.fps || sp.fps || 4) + p.phase)) % sp.frames.length : 0;
  const frame = sp.frames[fi];
  const groundH = tileElevAt(p.gx, p.gz) * proj.elevPx;
  const pt = proj.project(p.gx, p.gz, groundH + p.yBase);
  const swayX = p.sway ? Math.sin(time * 2.4 + p.phase) * p.sway * proj.zoom : 0;
  const dw = Math.max(2, Math.round(frame.w * p.scale * proj.zoom));
  const dh = Math.max(2, Math.round(frame.h * p.scale * proj.zoom));
  const dx = Math.round(pt[0] - dw * 0.5 + swayX);
  const dy = Math.round(pt[1] - dh * p.anchorY);

  if (p.shadow && mood.shadowAlpha > 0.05) {
    ctx.fillStyle = `rgba(10, 16, 28, ${mood.shadowAlpha})`;
    ctx.beginPath();
    ctx.ellipse(pt[0] + 2 * proj.zoom, pt[1], dw * 0.38, dh * 0.14, 0, 0, TAU);
    ctx.fill();
  }
  ctx.save();
  ctx.imageSmoothingEnabled = false;
  if (p.flipX) {
    ctx.translate(dx + dw * 0.5, dy);
    ctx.scale(-1, 1);
    ctx.drawImage(frame.canvas, -dw * 0.5, 0, dw, dh);
    if (frame.hasGlow && mood.nightFactor > 0.25) {
      ctx.globalCompositeOperation = 'lighter';
      ctx.globalAlpha = 0.75 * mood.nightFactor;
      ctx.drawImage(frame.glowCanvas, -dw * 0.5, 0, dw, dh);
    }
  } else {
    ctx.drawImage(frame.canvas, dx, dy, dw, dh);
    if (frame.hasGlow && mood.nightFactor > 0.25) {
      ctx.globalCompositeOperation = 'lighter';
      ctx.globalAlpha = 0.75 * mood.nightFactor;
      ctx.drawImage(frame.glowCanvas, dx, dy, dw, dh);
    }
  }
  ctx.restore();
}

function vehiclePosAt(v, time) {
  let dist = (v.phase * v.totalLen + time * v.speed);
  if (v.pingpong) {
    const cycle = dist % (v.totalLen * 2);
    dist = cycle <= v.totalLen ? cycle : (v.totalLen * 2 - cycle);
  } else {
    dist = ((dist % v.totalLen) + v.totalLen) % v.totalLen;
  }
  for (let i = 0; i < v.segLens.length; i++) {
    if (dist <= v.segLens[i] || i === v.segLens.length - 1) {
      const f = v.segLens[i] > 1e-5 ? clamp(dist / v.segLens[i], 0, 1) : 0;
      return {
        gx: lerp(v.pts[i][0], v.pts[i + 1][0], f),
        gz: lerp(v.pts[i][1], v.pts[i + 1][1], f),
        dx: v.pts[i + 1][0] - v.pts[i][0],
        dz: v.pts[i + 1][1] - v.pts[i][1],
      };
    }
    dist -= v.segLens[i];
  }
  return { gx: v.pts[0][0], gz: v.pts[0][1], dx: 1, dz: 0 };
}

function drawVehicle(v, vp, proj, mood, time) {
  const groundH = (v.kind === 'ferry' || v.kind === 'tug') ? 0 : tileElevAt(vp.gx, vp.gz) * proj.elevPx;
  const pt = proj.project(vp.gx, vp.gz, groundH + v.altPx);
  const z = proj.zoom;

  if (v.kind === 'ferry' || v.kind === 'tug') {
    // Pixel V-wake on water
    ctx.strokeStyle = 'rgba(210, 238, 255, 0.55)';
    ctx.lineWidth = Math.max(1, 1.2 * z);
    ctx.beginPath();
    ctx.moveTo(pt[0] - 8 * z, pt[1] + 2 * z);
    ctx.lineTo(pt[0], pt[1]);
    ctx.lineTo(pt[0] - 8 * z, pt[1] - 2 * z);
    ctx.stroke();
    // Hull + upper cabin
    const w = (v.kind === 'ferry' ? 11 : 7) * z;
    const h = (v.kind === 'ferry' ? 4.5 : 3.5) * z;
    ctx.fillStyle = shadeHex(v.color, mood.leftMul);
    ctx.fillRect(Math.round(pt[0] - w * 0.5), Math.round(pt[1] - h), Math.max(4, Math.round(w)), Math.max(2, Math.round(h)));
    ctx.fillStyle = shadeHex('#f2f5f8', mood.topMul);
    ctx.fillRect(Math.round(pt[0] - w * 0.32), Math.round(pt[1] - h - 2.5 * z), Math.max(3, Math.round(w * 0.64)), Math.max(2, Math.round(2.5 * z)));
  } else if (v.kind === 'heli') {
    // Ground shadow
    const sh = proj.project(vp.gx, vp.gz, groundH);
    ctx.fillStyle = `rgba(8,14,26,${mood.shadowAlpha})`;
    ctx.beginPath(); ctx.ellipse(sh[0], sh[1], 5 * z, 2.5 * z, 0, 0, TAU); ctx.fill();
    // Fuselage + spinning rotor
    ctx.fillStyle = shadeHex(v.color, mood.topMul);
    ctx.fillRect(Math.round(pt[0] - 4 * z), Math.round(pt[1] - 2.5 * z), Math.max(4, Math.round(8 * z)), Math.max(3, Math.round(4 * z)));
    const rotW = (4 + 4 * Math.abs(Math.sin(time * 28))) * z;
    ctx.strokeStyle = 'rgba(230,240,255,0.85)';
    ctx.lineWidth = Math.max(1, z);
    ctx.beginPath(); ctx.moveTo(pt[0] - rotW, pt[1] - 4 * z); ctx.lineTo(pt[0] + rotW, pt[1] - 4 * z); ctx.stroke();
  } else {
    // Classic tiny SimCity 2000 NYC yellow cab / bus / car / train
    const w = (v.kind === 'bus' || v.kind === 'train' ? 7.5 : 4.2) * z;
    const h = (v.kind === 'bus' || v.kind === 'train' ? 3.5 : 2.4) * z;
    ctx.fillStyle = shadeHex(v.color, mood.topMul);
    ctx.fillRect(Math.round(pt[0] - w * 0.5), Math.round(pt[1] - h), Math.max(2, Math.round(w)), Math.max(2, Math.round(h)));
    ctx.strokeStyle = mood.outline;
    ctx.lineWidth = 0.7;
    ctx.strokeRect(Math.round(pt[0] - w * 0.5), Math.round(pt[1] - h), Math.max(2, Math.round(w)), Math.max(2, Math.round(h)));
    if (mood.nightFactor > 0.35) {
      ctx.fillStyle = '#fff5b8';
      ctx.fillRect(Math.round(pt[0] + w * 0.4), Math.round(pt[1] - h * 0.5), Math.max(1, Math.round(1.6 * z)), Math.max(1, Math.round(1.4 * z)));
    }
  }
}

function drawClouds(proj, mood, time) {
  if (!stage.clouds.length) return;
  const spanW = stage.gridW * 1.4, spanD = stage.gridD * 1.4;
  for (const cl of stage.clouds) {
    const gx = ((((cl.x0 + cl.speedX * time) + stage.gridW * 0.2) % spanW) + spanW) % spanW - stage.gridW * 0.2;
    const gz = ((((cl.z0 + cl.speedZ * time) + stage.gridD * 0.2) % spanD) + spanD) % spanD - stage.gridD * 0.2;
    const sh = proj.project(gx, gz, 0);
    const pt = proj.project(gx, gz, cl.altPx);
    const z = proj.zoom;
    // Soft isometric shadow on city
    ctx.fillStyle = `rgba(10, 20, 38, ${(mood.shadowAlpha * 0.45).toFixed(3)})`;
    ctx.beginPath();
    ctx.ellipse(sh[0], sh[1], cl.rx * z * 0.9, cl.ry * z * 0.7, 0, 0, TAU);
    ctx.fill();
    // Crisp layered pixel cloud puffs
    ctx.fillStyle = `rgba(246, 250, 255, ${mood.cloudAlpha.toFixed(2)})`;
    for (let i = 0; i < cl.puffs; i++) {
      const ox = (i - (cl.puffs - 1) * 0.5) * cl.rx * 0.42 * z;
      const oy = Math.sin(i * 1.9 + cl.seed) * cl.ry * 0.25 * z;
      const prx = cl.rx * (0.45 + 0.15 * Math.cos(i + cl.seed)) * z;
      const pry = cl.ry * (0.55 + 0.15 * Math.sin(i + cl.seed)) * z;
      ctx.fillRect(Math.round(pt[0] + ox - prx * 0.65), Math.round(pt[1] + oy - pry * 0.5), Math.round(prx * 1.3), Math.round(pry));
    }
  }
}

/* ----------------------------------------------------- MAIN RENDER PASS */
function resize() {
  if (!canvas) return;
  const dpr = rig.capture ? 1 : Math.min(window.devicePixelRatio || 1, 2);
  const nw = Math.max(1, Math.round(canvas.clientWidth * dpr));
  const nh = Math.max(1, Math.round(canvas.clientHeight * dpr));
  if (nw === W && nh === H) return;
  W = nw; H = nh;
  canvas.width = W; canvas.height = H;
}

function renderNow() {
  if (!rendererReady || !ctx) return;
  resize();
  ctx.imageSmoothingEnabled = false;
  const mood = MOODS[rig.mood] || MOODS.day;
  const proj = makeProjector();

  // 1. Crisp VGA-style sky backdrop
  const g = ctx.createLinearGradient(0, 0, 0, H);
  g.addColorStop(0, mood.skyTop);
  g.addColorStop(1, mood.skyBot);
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, W, H);

  // Subtle stars at night
  if (mood.nightFactor > 0.5) {
    ctx.fillStyle = 'rgba(255, 250, 232, 0.72)';
    for (let i = 0; i < 60; i++) {
      const sx = ((i * 397 + 71) % 997) / 997 * W;
      const sy = ((i * 193 + 37) % 613) / 613 * H * 0.45;
      ctx.fillRect(Math.round(sx), Math.round(sy), 2, 2);
    }
  }

  // 2. Cached painter's-order isometric terrain grid (back-to-front by rotated depth rx + rz)
  const rIdx = ((rig.rot % 4) + 4) % 4;
  let tileOrder = stage.tileOrders[rIdx];
  if (!tileOrder) {
    tileOrder = stage.tiles.slice().sort((a, b) => proj.depth(a.gx, a.gz) - proj.depth(b.gx, b.gz));
    stage.tileOrders[rIdx] = tileOrder;
  }
  for (let i = 0; i < tileOrder.length; i++) {
    drawTileBase(tileOrder[i], proj, mood, rig.time);
  }

  // 3. Depth-sorted draw list with fast viewport culling for large 64x64..128x128 cities
  const drawables = [];
  const cullPadX = 160 * proj.zoom + 96;
  const cullPadY = 260 * proj.zoom + 128;
  for (const b of stage.boxes) {
    const cp = proj.project(b.gx + b.gw * 0.5, b.gz + b.gd * 0.5, b.yBase);
    if (cp[0] < -cullPadX || cp[0] > W + cullPadX || cp[1] < -cullPadY || cp[1] > H + cullPadY) continue;
    drawables.push({
      key: proj.depth(b.gx + b.gw * 0.5, b.gz + b.gd * 0.5) * 1000 + b.yBase * 0.5 + b.zBias,
      draw: () => drawBox(b, proj, mood, rig.time),
    });
  }
  for (const p of stage.pyramids) {
    const cp = proj.project(p.gx + p.gw * 0.5, p.gz + p.gd * 0.5, p.yBase);
    if (cp[0] < -cullPadX || cp[0] > W + cullPadX || cp[1] < -cullPadY || cp[1] > H + cullPadY) continue;
    drawables.push({
      key: proj.depth(p.gx + p.gw * 0.5, p.gz + p.gd * 0.5) * 1000 + p.yBase * 0.5 + 12,
      draw: () => drawPyramid(p, proj, mood),
    });
  }
  for (const dm of stage.domes) {
    drawables.push({
      key: proj.depth(dm.gx + dm.gw * 0.5, dm.gz + dm.gd * 0.5) * 1000 + dm.yBase * 0.5 + 14,
      draw: () => drawDome(dm, proj, mood),
    });
  }
  for (const sp of stage.spires) {
    drawables.push({
      key: proj.depth(sp.gx, sp.gz) * 1000 + sp.yBase * 0.5 + 24,
      draw: () => drawSpire(sp, proj, mood, rig.time),
    });
  }
  for (const br of stage.bridges) {
    drawables.push({
      key: proj.depth((br.x0 + br.x1) * 0.5, (br.z0 + br.z1) * 0.5) * 1000 + 8,
      draw: () => drawBridge(br, proj, mood),
    });
  }
  for (const pr of stage.props) {
    const cp = proj.project(pr.gx, pr.gz, pr.yBase);
    if (cp[0] < -96 || cp[0] > W + 96 || cp[1] < -120 || cp[1] > H + 120) continue;
    drawables.push({
      key: proj.depth(pr.gx, pr.gz) * 1000 + pr.yBase * 0.5 + 15,
      draw: () => drawProp(pr, proj, mood, rig.time),
    });
  }
  for (const v of stage.vehicles) {
    const vp = vehiclePosAt(v, rig.time);
    drawables.push({
      key: proj.depth(vp.gx, vp.gz) * 1000 + v.altPx * 2 + 18,
      draw: () => drawVehicle(v, vp, proj, mood, rig.time),
    });
  }
  drawables.sort((a, b) => a.key - b.key);
  for (const item of drawables) item.draw();

  // 4. Drifting pixel clouds
  drawClouds(proj, mood, rig.time);
}

/* ----------------------------------------------------- LOOP & PUBLIC WORLD */
let rafHandle = 0, lastFrame = 0;
function frameLoop(now) {
  rafHandle = 0;
  const dt = lastFrame ? clamp((now - lastFrame) / 1000, 0, 0.1) : 1 / 60;
  lastFrame = now;
  if (rig.playing) {
    rig.time += dt;
    if (stage.update) {
      try { stage.update(I, rig.time, dt); } catch (_) {}
    }
  }
  if (rig.autoOrbit && !rig.capture) {
    const spd = stage.settings.autoPanSpeed || 0.14;
    rig.goal[4] = (stage.hero[4] || 0) + Math.sin(rig.time * spd) * 16;
  }
  const k = 1 - Math.exp(-dt * 10);
  for (let i = 0; i < 7; i++) {
    rig.cam[i] += (rig.goal[i] - rig.cam[i]) * k;
  }
  renderNow();
  if (!rig.capture && rendererReady) rafHandle = requestAnimationFrame(frameLoop);
}

function initRenderer() {
  canvas = document.getElementById('stage');
  ctx = canvas.getContext('2d', { alpha: false });
  rig.capture = new URLSearchParams(location.search).has('capture');
  if (rig.capture) {
    document.body.classList.add('capture', 'hide-hud');
    rig.autoOrbit = false;
    rig.time = parseFloat(new URLSearchParams(location.search).get('t') || '0') || 0;
  }
  rig.cam = stage.hero.slice();
  rig.goal = stage.hero.slice();

  resize();
  rendererReady = true;
  stage.ready = true;

  const pixelMetric = stage.tiles.length * 64 + stage.boxes.length * 256 + totalTexels;
  const chipVox = document.getElementById('chipVox');
  if (chipVox) chipVox.textContent = `${stage.boxes.length} buildings · ${pixelMetric.toLocaleString()} px`;
  const loading = document.getElementById('loading');
  if (loading) loading.classList.add('done');

  const allShots = [stage.hero, ...stage.shots];
  const api = {
    ready: true,
    engine: 'isoforge-2000',
    count: pixelMetric,
    buildingCount: stage.boxes.length,
    tileCount: stage.tiles.length,
    texelCount: totalTexels,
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
      rot: rig.rot,
      mood: rig.mood,
      autoOrbit: rig.autoOrbit,
      capture: rig.capture,
      hud: !document.body.classList.contains('hide-hud'),
    }),
    setPlaying(v) { rig.playing = !!v; return rig.playing; },
    setAutoOrbit(v) { rig.autoOrbit = !!v; return rig.autoOrbit; },
    setHudVisible(v) { document.body.classList.toggle('hide-hud', !v); },
    rotateMap(delta = 1) {
      rig.rot = ((rig.rot + delta) % 4 + 4) % 4;
      renderNow();
      return rig.rot;
    },
    cycleMood() {
      const idx = (MOOD_ORDER.indexOf(rig.mood) + 1) % MOOD_ORDER.length;
      rig.mood = MOOD_ORDER[idx];
      renderNow();
      return rig.mood;
    },
    setMood(m) {
      if (MOODS[m]) { rig.mood = m; renderNow(); }
      return rig.mood;
    },
    goTo(c, immediate = false) {
      if (!c) return;
      rig.goal = [c[0] ?? stage.hero[0], c[1] ?? 0, c[2] ?? stage.hero[2], c[3] ?? 38, c[4] ?? 0, c[5] ?? 30, c[6] ?? 42];
      rig.autoOrbit = false;
      if (immediate || rig.capture) {
        rig.cam = rig.goal.slice();
        renderNow();
      }
    },
    setCamera(c) { api.goTo(c, true); },
    setShot(i) { if (allShots[i]) api.goTo(allShots[i], true); },
    reset() { rig.rot = 0; api.goTo(stage.hero, false); },
    orbit(dx, dy) {
      // In isometric 2D mode, left-drag smoothly pans across the city!
      api.pan(dx, dy);
    },
    zoom(factor) {
      rig.autoOrbit = false;
      rig.goal[3] = clamp((rig.goal[3] || 56) * factor, 8, 240);
    },
    pan(dx, dy) {
      rig.autoOrbit = false;
      const proj = makeProjector();
      const sX = -dx / Math.max(8, proj.hw * proj.zoom);
      const sY = -dy / Math.max(4, proj.hh * proj.zoom);
      const dRx = (sX + sY) * 0.5;
      const dRz = (sY - sX) * 0.5;
      const r = ((rig.rot % 4) + 4) % 4;
      let dGx = dRx, dGz = dRz;
      if (r === 1) { dGx = dRz; dGz = -dRx; }
      else if (r === 2) { dGx = -dRx; dGz = -dRz; }
      else if (r === 3) { dGx = -dRz; dGz = dRx; }
      rig.goal[0] = clamp(rig.goal[0] + dGx, -4, stage.gridW + 4);
      rig.goal[2] = clamp(rig.goal[2] + dGz, -4, stage.gridD + 4);
    },
    renderAt(t = rig.time, c = null) {
      if (c) {
        const nc = [c[0] ?? stage.hero[0], c[1] ?? 0, c[2] ?? stage.hero[2], c[3] ?? 38, c[4] ?? 0, c[5] ?? 30, c[6] ?? 42];
        rig.goal = nc.slice();
        rig.cam = nc.slice();
      }
      const prevT = rig.time;
      rig.time = Number(t) || 0;
      const dt = rig.time >= prevT ? clamp(rig.time - prevT, 0, 0.1) : 0;
      if (stage.update) { try { stage.update(I, rig.time, dt); } catch (_) {} }
      renderNow();
    },
    present(t = rig.time, c = null) {
      api.renderAt(t, c);
    },
    capture(t = rig.time, c = null, mime = 'image/png', quality) {
      api.renderAt(t, c);
      return canvas.toDataURL(mime, quality);
    },
    webglError: () => 0,
  };

  window.world = window.__VOXEL_BENCH__ = window.__ISO_WORLD__ = api;
  window.addEventListener('resize', () => { resize(); renderNow(); });

  if (rig.capture) {
    if (stage.update) { try { stage.update(I, rig.time, 0); } catch (_) {} }
    renderNow();
  } else {
    rafHandle = requestAnimationFrame(frameLoop);
  }
}
})();
