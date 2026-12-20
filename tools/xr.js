/* ============================================================================
   Voxel Art Benchmark — Universal WebXR Navigation Runtime (tools/xr.js)
   Works on Apple Vision Pro (visionOS Safari), Meta Quest, PICO, Android XR,
   PCVR (SteamVR), and Desktop (WASD Fly + Side-by-Side Stereo Preview).
   Supports both Voxel Forge / Lumina WebGL2 engines and Three.js scenes,
   with 3D articulated voxel hands, two-hand pinch-to-zoom, and an interactive
   in-VR floating 3D Help & Controls panel.
   ========================================================================== */
(() => {
'use strict';

if (window.__VOXEL_XR_LOADED__) return;
window.__VOXEL_XR_LOADED__ = true;

const RAD = Math.PI / 180;
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));

const HAND_CHAINS = [
  ['wrist', 'thumb-metacarpal', 'thumb-phalanx-proximal', 'thumb-phalanx-distal', 'thumb-tip'],
  ['wrist', 'index-finger-metacarpal', 'index-finger-phalanx-proximal', 'index-finger-phalanx-intermediate', 'index-finger-phalanx-distal', 'index-finger-tip'],
  ['wrist', 'middle-finger-metacarpal', 'middle-finger-phalanx-proximal', 'middle-finger-phalanx-intermediate', 'middle-finger-phalanx-distal', 'middle-finger-tip'],
  ['wrist', 'ring-finger-metacarpal', 'ring-finger-phalanx-proximal', 'ring-finger-phalanx-intermediate', 'ring-finger-phalanx-distal', 'ring-finger-tip'],
  ['wrist', 'pinky-finger-metacarpal', 'pinky-finger-phalanx-proximal', 'pinky-finger-phalanx-intermediate', 'pinky-finger-phalanx-distal', 'pinky-finger-tip'],
];

const HAND_JOINTS = Array.from(new Set(HAND_CHAINS.flat()));

/* ------------------------------------------------ 4x4 Column-Major Mat4 */
function m4Mul(a, b) {
  const o = new Float32Array(16);
  for (let c = 0; c < 4; c++) {
    const b0 = b[c * 4], b1 = b[c * 4 + 1], b2 = b[c * 4 + 2], b3 = b[c * 4 + 3];
    o[c * 4]     = a[0] * b0 + a[4] * b1 + a[8]  * b2 + a[12] * b3;
    o[c * 4 + 1] = a[1] * b0 + a[5] * b1 + a[9]  * b2 + a[13] * b3;
    o[c * 4 + 2] = a[2] * b0 + a[6] * b1 + a[10] * b2 + a[14] * b3;
    o[c * 4 + 3] = a[3] * b0 + a[7] * b1 + a[11] * b2 + a[15] * b3;
  }
  return o;
}

function m4Perspective(fovRad, aspect, near, far) {
  const f = 1 / Math.tan(fovRad * 0.5);
  const nf = 1 / (near - far);
  return new Float32Array([
    f / aspect, 0, 0, 0,
    0, f, 0, 0,
    0, 0, (far + near) * nf, -1,
    0, 0, 2 * far * near * nf, 0,
  ]);
}

function m4WorldToXr(origin, yawRad, voxelsPerMeter) {
  const invS = 1 / voxelsPerMeter;
  const c = Math.cos(-yawRad), s = Math.sin(-yawRad);
  const ox = origin[0], oy = origin[1], oz = origin[2];
  const r00 = c * invS, r02 = s * invS;
  const r20 = -s * invS, r22 = c * invS;
  const tx = -(r00 * ox + r02 * oz);
  const ty = -invS * oy;
  const tz = -(r20 * ox + r22 * oz);
  return new Float32Array([
    r00, 0,    r20, 0,
    0,   invS, 0,   0,
    r02, 0,    r22, 0,
    tx,  ty,   tz,  1,
  ]);
}

function rotY(v, yaw) {
  const c = Math.cos(yaw), s = Math.sin(yaw);
  return [c * v[0] + s * v[2], v[1], -s * v[0] + c * v[2]];
}

function v3Sub(a, b) { return [a[0] - b[0], a[1] - b[1], a[2] - b[2]]; }
function v3Dot(a, b) { return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]; }
function v3Dist(a, b) { return Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]); }
function v3Norm(v) {
  const l = Math.hypot(v[0], v[1], v[2]) || 1;
  return [v[0] / l, v[1] / l, v[2] / l];
}
function v3Cross(a, b) {
  return [
    a[1] * b[2] - a[2] * b[1],
    a[2] * b[0] - a[0] * b[2],
    a[0] * b[1] - a[1] * b[0],
  ];
}

function camEyeFromSpherical(cam) {
  const yaw = (cam[4] || 0) * RAD;
  const pitch = (cam[5] || 20) * RAD;
  const d = cam[3] || 60;
  const cp = Math.cos(pitch), sp = Math.sin(pitch);
  return [
    cam[0] + d * cp * Math.sin(yaw),
    cam[1] + d * sp,
    cam[2] + d * cp * Math.cos(yaw),
  ];
}

/* ------------------------------------------------ 3D Spatial Help Panel */
function createSpatialHelpPanel() {
  const canvas = document.createElement('canvas');
  canvas.width = 1024;
  canvas.height = 640;
  const ctx = canvas.getContext('2d');

  // Expanded panel buttons in normalized UV space (u: 0..1 left->right, v: 0..1 top->bottom)
  const EXPANDED_BUTTONS = [
    { id: 'scale',      label: 'Diorama / 1:1', u0: 0.04,  u1: 0.22,  v0: 0.77, v1: 0.89, accent: 'cyan' },
    { id: 'zoomOut',    label: 'Zoom −',        u0: 0.235, u1: 0.365, v0: 0.77, v1: 0.89 },
    { id: 'zoomIn',     label: 'Zoom +',        u0: 0.38,  u1: 0.51,  v0: 0.77, v1: 0.89 },
    { id: 'nextView',   label: 'Next View',     u0: 0.525, u1: 0.67,  v0: 0.77, v1: 0.89 },
    { id: 'reset',      label: 'Reset',         u0: 0.685, u1: 0.795, v0: 0.77, v1: 0.89 },
    { id: 'toggleHelp', label: '✕ Hide Help',   u0: 0.81,  u1: 0.96,  v0: 0.77, v1: 0.89, accent: 'gold' },
  ];
  const COLLAPSED_BUTTONS = [
    { id: 'toggleHelp', label: '❓ Help & Controls', u0: 0.0, u1: 1.0, v0: 0.0, v1: 1.0, accent: 'cyan' },
  ];

  const state = {
    open: true, // Opens gently on VR entry so users immediately see Move/Zoom/Scale controls
    pos: [0, 1.35, -1.25],
    right: [1, 0, 0],
    up: [0, 1, 0],
    normal: [0, 0, 1], // Points toward the user
    width: 0.86,
    height: 0.5375,
    yaw: 0,
    hoveredId: null,
    scaleMode: 'diorama',
    viewLabel: 'Hero',
    zoomPct: 100,
    handsVisible: false,
    version: 0,
    lastSig: '',
  };

  function roundRectPath(x, y, w, h, r) {
    const rr = Math.min(r, w / 2, h / 2);
    ctx.beginPath();
    ctx.moveTo(x + rr, y);
    ctx.arcTo(x + w, y, x + w, y + h, rr);
    ctx.arcTo(x + w, y + h, x, y + h, rr);
    ctx.arcTo(x, y + h, x, y, rr);
    ctx.arcTo(x, y, x + w, y, rr);
    ctx.closePath();
  }

  function redraw() {
    const sig = `${state.open}|${state.hoveredId || ''}|${state.scaleMode}|${state.viewLabel}|${state.zoomPct}|${state.handsVisible}`;
    if (sig === state.lastSig) return false;
    state.lastSig = sig;
    state.version++;

    const W = canvas.width, H = canvas.height;
    ctx.clearRect(0, 0, W, H);

    if (!state.open) {
      // Collapsed pill: fills canvas with a crisp rounded floating badge
      const hov = state.hoveredId === 'toggleHelp';
      roundRectPath(18, 96, W - 36, H - 192, 160);
      ctx.fillStyle = hov ? 'rgba(18, 36, 62, 0.94)' : 'rgba(10, 16, 28, 0.86)';
      ctx.fill();
      ctx.lineWidth = hov ? 12 : 8;
      ctx.strokeStyle = hov ? '#7dd3fc' : 'rgba(125, 211, 252, 0.65)';
      ctx.stroke();

      ctx.fillStyle = '#ffffff';
      ctx.font = '700 112px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText('?  Help & Controls', W / 2, H / 2 - 22);

      ctx.fillStyle = '#93c5fd';
      ctx.font = '600 56px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';
      ctx.fillText(`${state.scaleMode === 'diorama' ? 'Diorama' : '1:1 Explorer'} · Look & Pinch to open`, W / 2, H / 2 + 92);
      return true;
    }

    // Expanded visionOS-inspired glass panel
    roundRectPath(10, 10, W - 20, H - 20, 34);
    const bg = ctx.createLinearGradient(0, 0, W, H);
    bg.addColorStop(0, 'rgba(11, 17, 30, 0.93)');
    bg.addColorStop(1, 'rgba(15, 22, 38, 0.94)');
    ctx.fillStyle = bg;
    ctx.fill();
    ctx.lineWidth = 4;
    ctx.strokeStyle = 'rgba(125, 211, 252, 0.48)';
    ctx.stroke();

    // Header
    ctx.textAlign = 'left';
    ctx.textBaseline = 'middle';
    ctx.fillStyle = '#f8fafc';
    ctx.font = '700 34px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';
    ctx.fillText('Voxel World VR Controls', 44, 62);

    // Status pills in top-right
    const modeTxt = state.scaleMode === 'diorama' ? 'DIORAMA' : '1:1 EXPLORER';
    const modeBg = state.scaleMode === 'diorama' ? 'rgba(56, 189, 248, 0.22)' : 'rgba(52, 211, 153, 0.22)';
    const modeBd = state.scaleMode === 'diorama' ? 'rgba(125, 211, 252, 0.7)' : 'rgba(52, 211, 153, 0.75)';
    const modeCol = state.scaleMode === 'diorama' ? '#bae6fd' : '#bbf7d0';
    roundRectPath(W - 430, 36, 176, 46, 23);
    ctx.fillStyle = modeBg; ctx.fill();
    ctx.lineWidth = 2; ctx.strokeStyle = modeBd; ctx.stroke();
    ctx.fillStyle = modeCol;
    ctx.font = '700 20px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';
    ctx.textAlign = 'center';
    ctx.fillText(modeTxt, W - 342, 60);

    roundRectPath(W - 240, 36, 198, 46, 23);
    ctx.fillStyle = 'rgba(255, 255, 255, 0.08)'; ctx.fill();
    ctx.lineWidth = 2; ctx.strokeStyle = 'rgba(255, 255, 255, 0.22)'; ctx.stroke();
    ctx.fillStyle = '#e2e8f0';
    ctx.font = '600 19px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';
    const shortView = String(state.viewLabel || 'Hero').slice(0, 16);
    ctx.fillText(`${shortView} · ${state.zoomPct}%`, W - 141, 60);

    // Divider
    ctx.strokeStyle = 'rgba(255, 255, 255, 0.12)';
    ctx.lineWidth = 2;
    ctx.beginPath(); ctx.moveTo(42, 102); ctx.lineTo(W - 42, 102); ctx.stroke();

    // Two-column controls cards
    function drawCard(x, y, w, h, title, titleColor, rows) {
      roundRectPath(x, y, w, h, 20);
      ctx.fillStyle = 'rgba(255, 255, 255, 0.045)';
      ctx.fill();
      ctx.lineWidth = 1.5;
      ctx.strokeStyle = 'rgba(255, 255, 255, 0.1)';
      ctx.stroke();

      ctx.textAlign = 'left';
      ctx.fillStyle = titleColor;
      ctx.font = '700 22px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';
      ctx.fillText(title, x + 22, y + 34);

      let ry = y + 76;
      for (const [k, v] of rows) {
        ctx.fillStyle = '#f8fafc';
        ctx.font = '700 20px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';
        ctx.fillText(k, x + 22, ry);
        ctx.fillStyle = '#cbd5e1';
        ctx.font = '500 18.5px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';
        ctx.fillText(v, x + 22, ry + 26);
        ry += 70;
      }
    }

    drawCard(42, 122, 460, 344, 'Apple Vision Pro · Hands & Pinch', '#7dd3fc', [
      ['Orbit & Move (Diorama)', 'Pinch & drag to rotate, lift, or pull closer'],
      ['Walk / Fly (1:1 Explorer)', 'Hold pinch to glide · Short pinch steps forward'],
      ['Zoom / Resize World', 'Two-hand pinch & spread — or Zoom − / + below'],
      ['Diorama ↔ 1:1 Scale', 'Double-pinch anywhere or tap button below'],
    ]);

    drawCard(522, 122, 460, 344, 'Quest · PICO · Controllers / Gamepad', '#fcd34d', [
      ['Move / Fly', 'Left thumbstick (walks/flies in gaze direction)'],
      ['Turn & Elevation', 'Right stick left/right (turn) · up/down (height)'],
      ['Zoom / Scale', 'Hold Grip + stick · or L1 / R1 on gamepad'],
      ['Quick Actions', 'A/X = 1:1 Scale · B/Y = Next View · Menu = Help'],
    ]);

    // Interactive action buttons
    for (const b of EXPANDED_BUTTONS) {
      const bx = b.u0 * W, by = b.v0 * H, bw = (b.u1 - b.u0) * W, bh = (b.v1 - b.v0) * H;
      const hov = state.hoveredId === b.id;
      roundRectPath(bx, by, bw, bh, 18);
      if (b.accent === 'cyan') {
        ctx.fillStyle = hov ? 'rgba(56, 189, 248, 0.45)' : 'rgba(56, 189, 248, 0.24)';
        ctx.strokeStyle = hov ? '#e0f2fe' : 'rgba(125, 211, 252, 0.72)';
      } else if (b.accent === 'gold') {
        ctx.fillStyle = hov ? 'rgba(245, 199, 107, 0.42)' : 'rgba(245, 199, 107, 0.22)';
        ctx.strokeStyle = hov ? '#fef3c7' : 'rgba(245, 205, 126, 0.75)';
      } else {
        ctx.fillStyle = hov ? 'rgba(255, 255, 255, 0.24)' : 'rgba(255, 255, 255, 0.1)';
        ctx.strokeStyle = hov ? '#ffffff' : 'rgba(255, 255, 255, 0.28)';
      }
      ctx.fill();
      ctx.lineWidth = hov ? 3.5 : 2;
      ctx.stroke();

      ctx.fillStyle = '#ffffff';
      ctx.font = '700 22px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      const label = b.id === 'scale'
        ? (state.scaleMode === 'diorama' ? 'Enter 1:1' : 'Diorama')
        : b.label;
      ctx.fillText(label, bx + bw / 2, by + bh / 2);
    }

    // Footer tip
    ctx.fillStyle = '#94a3b8';
    ctx.font = '500 18px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';
    ctx.textAlign = 'center';
    ctx.fillText(
      state.handsVisible
        ? '3D Hands active · Look at any button & pinch · Reopen anytime via the lower "? Help" pill'
        : 'Look at any button & pinch · Enable Safari "WebXR Hand Input" flag for full 25-joint 3D hands',
      W / 2,
      H - 28
    );
    return true;
  }

  function updateDimensions() {
    if (state.open) {
      state.width = 0.86;
      state.height = 0.5375;
    } else {
      state.width = 0.29;
      state.height = 0.088;
    }
  }

  function anchorToHead(head) {
    updateDimensions();
    const hx = head ? head.x : 0;
    const hy = head ? head.y : 1.5;
    const hz = head ? head.z : 0;
    const hYaw = head ? head.yaw : 0;
    state.yaw = hYaw;
    const dist = state.open ? 1.26 : 1.32;
    const yOff = state.open ? -0.05 : -0.37;
    const fx = -Math.sin(hYaw), fz = -Math.cos(hYaw);
    state.pos = [hx + fx * dist, hy + yOff, hz + fz * dist];
    // Panel faces toward the user (slightly tilted upward when collapsed below eye line)
    const tilt = state.open ? 0.04 : 0.24;
    const ct = Math.cos(tilt), st = Math.sin(tilt);
    const nx = -fx * ct, ny = st, nz = -fz * ct;
    state.normal = v3Norm([nx, ny, nz]);
    state.right = v3Norm([Math.cos(hYaw), 0, -Math.sin(hYaw)]);
    state.up = v3Norm(v3Cross(state.normal, state.right));
  }

  function followHeadIfCollapsed(head) {
    if (state.open || !head) return;
    let dYaw = head.yaw - state.yaw;
    while (dYaw > Math.PI) dYaw -= Math.PI * 2;
    while (dYaw < -Math.PI) dYaw += Math.PI * 2;
    const distToPanel = v3Dist([head.x, head.y, head.z], state.pos);
    if (Math.abs(dYaw) > 0.62 || distToPanel > 2.3 || distToPanel < 0.65) {
      anchorToHead(head);
    }
  }

  function raycast(origin, dir) {
    const denom = v3Dot(dir, state.normal);
    if (Math.abs(denom) < 1e-4) return null;
    const t = v3Dot(v3Sub(state.pos, origin), state.normal) / denom;
    if (t < 0.1 || t > 6.0) return null;
    const hit = [origin[0] + dir[0] * t, origin[1] + dir[1] * t, origin[2] + dir[2] * t];
    const rel = v3Sub(hit, state.pos);
    const u = v3Dot(rel, state.right) / state.width + 0.5;
    const v = 0.5 - v3Dot(rel, state.up) / state.height;
    if (u < 0 || u > 1 || v < 0 || v > 1) return null;
    const buttons = state.open ? EXPANDED_BUTTONS : COLLAPSED_BUTTONS;
    let button = null;
    for (const b of buttons) {
      if (u >= b.u0 && u <= b.u1 && v >= b.v0 && v <= b.v1) {
        button = b;
        break;
      }
    }
    return { t, hit, u, v, button };
  }

  function getModelMatrix() {
    const w = state.width, h = state.height;
    const r = state.right, u = state.up, n = state.normal, p = state.pos;
    return new Float32Array([
      r[0] * w, r[1] * w, r[2] * w, 0,
      u[0] * h, u[1] * h, u[2] * h, 0,
      n[0],     n[1],     n[2],     0,
      p[0],     p[1],     p[2],     1,
    ]);
  }

  redraw();
  return { canvas, state, redraw, anchorToHead, followHeadIfCollapsed, raycast, getModelMatrix };
}

/* ------------------------------------------------ WebGL2 XR Overlay (for Voxel Forge) */
function createGlOverlayRenderer(gl) {
  function compile(type, src) {
    const sh = gl.createShader(type);
    gl.shaderSource(sh, src);
    gl.compileShader(sh);
    if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
      throw new Error(gl.getShaderInfoLog(sh) || 'XR overlay shader error');
    }
    return sh;
  }
  function link(vs, fs) {
    const p = gl.createProgram();
    gl.attachShader(p, compile(gl.VERTEX_SHADER, vs));
    gl.attachShader(p, compile(gl.FRAGMENT_SHADER, fs));
    gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) {
      throw new Error(gl.getProgramInfoLog(p) || 'XR overlay link error');
    }
    return p;
  }

  const progLine = link(
    `#version 300 es
    precision highp float;
    layout(location=0) in vec3 aPos;
    layout(location=1) in vec3 aCol;
    uniform mat4 uVP;
    out vec3 vCol;
    void main(){ vCol = aCol; gl_Position = uVP * vec4(aPos, 1.0); }`,
    `#version 300 es
    precision highp float;
    in vec3 vCol;
    out vec4 outColor;
    void main(){ outColor = vec4(vCol, 0.92); }`
  );
  const uLineVP = gl.getUniformLocation(progLine, 'uVP');

  const progQuad = link(
    `#version 300 es
    precision highp float;
    layout(location=0) in vec2 aPos;
    layout(location=1) in vec2 aUv;
    uniform mat4 uMVP;
    out vec2 vUv;
    void main(){ vUv = aUv; gl_Position = uMVP * vec4(aPos, 0.0, 1.0); }`,
    `#version 300 es
    precision highp float;
    in vec2 vUv;
    uniform sampler2D uTex;
    out vec4 outColor;
    void main(){
      vec4 c = texture(uTex, vUv);
      if (c.a < 0.02) discard;
      outColor = c;
    }`
  );
  const uQuadMVP = gl.getUniformLocation(progQuad, 'uMVP');
  const uQuadTex = gl.getUniformLocation(progQuad, 'uTex');

  // Quad VAO (centered [-0.5, 0.5])
  const quadVao = gl.createVertexArray();
  const quadVbo = gl.createBuffer();
  gl.bindVertexArray(quadVao);
  gl.bindBuffer(gl.ARRAY_BUFFER, quadVbo);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([
    -0.5, -0.5, 0, 1,
     0.5, -0.5, 1, 1,
     0.5,  0.5, 1, 0,
    -0.5, -0.5, 0, 1,
     0.5,  0.5, 1, 0,
    -0.5,  0.5, 0, 0,
  ]), gl.STATIC_DRAW);
  gl.enableVertexAttribArray(0);
  gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 16, 0);
  gl.enableVertexAttribArray(1);
  gl.vertexAttribPointer(1, 2, gl.FLOAT, false, 16, 8);

  // Dynamic triangles + lines VAO for voxel hand cubes & bones/rays
  const dynVao = gl.createVertexArray();
  const dynVbo = gl.createBuffer();
  gl.bindVertexArray(dynVao);
  gl.bindBuffer(gl.ARRAY_BUFFER, dynVbo);
  gl.enableVertexAttribArray(0);
  gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 24, 0);
  gl.enableVertexAttribArray(1);
  gl.vertexAttribPointer(1, 3, gl.FLOAT, false, 24, 12);
  gl.bindVertexArray(null);

  const panelTex = gl.createTexture();
  gl.bindTexture(gl.TEXTURE_2D, panelTex);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  let uploadedVersion = -1;

  // Unit cube 36 vertices (pos only, expanded per joint)
  const CUBE_VERTS = [
    [-0.5,-0.5, 0.5],[ 0.5,-0.5, 0.5],[ 0.5, 0.5, 0.5],[-0.5,-0.5, 0.5],[ 0.5, 0.5, 0.5],[-0.5, 0.5, 0.5],
    [ 0.5,-0.5,-0.5],[-0.5,-0.5,-0.5],[-0.5, 0.5,-0.5],[ 0.5,-0.5,-0.5],[-0.5, 0.5,-0.5],[ 0.5, 0.5,-0.5],
    [-0.5, 0.5, 0.5],[ 0.5, 0.5, 0.5],[ 0.5, 0.5,-0.5],[-0.5, 0.5, 0.5],[ 0.5, 0.5,-0.5],[-0.5, 0.5,-0.5],
    [-0.5,-0.5,-0.5],[ 0.5,-0.5,-0.5],[ 0.5,-0.5, 0.5],[-0.5,-0.5,-0.5],[ 0.5,-0.5, 0.5],[-0.5,-0.5, 0.5],
    [ 0.5,-0.5, 0.5],[ 0.5,-0.5,-0.5],[ 0.5, 0.5,-0.5],[ 0.5,-0.5, 0.5],[ 0.5, 0.5,-0.5],[ 0.5, 0.5, 0.5],
    [-0.5,-0.5,-0.5],[-0.5,-0.5, 0.5],[-0.5, 0.5, 0.5],[-0.5,-0.5,-0.5],[-0.5, 0.5, 0.5],[-0.5, 0.5,-0.5],
  ];
  const FACE_SHADE = [0.92, 0.78, 1.0, 0.65, 0.85, 0.85];

  function renderEye(view, viewport, targetFbo, panel, visuals) {
    gl.bindFramebuffer(gl.FRAMEBUFFER, targetFbo || null);
    gl.viewport(viewport.x | 0, viewport.y | 0, viewport.width | 0, viewport.height | 0);
    gl.enable(gl.SCISSOR_TEST);
    gl.scissor(viewport.x | 0, viewport.y | 0, viewport.width | 0, viewport.height | 0);
    gl.colorMask(true, true, true, true);
    gl.disable(gl.CULL_FACE);
    gl.disable(gl.DEPTH_TEST);
    gl.depthMask(false);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);

    const vp = m4Mul(view.projectionMatrix, view.transform.inverse.matrix);

    // 1. Draw 3D Help Panel quad
    if (panel) {
      if (uploadedVersion !== panel.state.version) {
        uploadedVersion = panel.state.version;
        gl.activeTexture(gl.TEXTURE0);
        gl.bindTexture(gl.TEXTURE_2D, panelTex);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, panel.canvas);
      }
      const mvp = m4Mul(vp, panel.getModelMatrix());
      gl.useProgram(progQuad);
      gl.uniformMatrix4fv(uQuadMVP, false, mvp);
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, panelTex);
      gl.uniform1i(uQuadTex, 0);
      gl.bindVertexArray(quadVao);
      gl.drawArrays(gl.TRIANGLES, 0, 6);
    }

    // 2. Draw 3D Voxel Hand Cubes + Bones + Pointer Rays
    if (visuals && (visuals.joints.length || visuals.lines.length)) {
      gl.useProgram(progLine);
      gl.uniformMatrix4fv(uLineVP, false, vp);
      gl.bindVertexArray(dynVao);
      gl.bindBuffer(gl.ARRAY_BUFFER, dynVbo);

      if (visuals.joints.length) {
        const triData = new Float32Array(visuals.joints.length * 36 * 6);
        let o = 0;
        for (const j of visuals.joints) {
          const px = j.pos[0], py = j.pos[1], pz = j.pos[2], sz = j.size;
          const cr = j.color[0], cg = j.color[1], cb = j.color[2];
          for (let vi = 0; vi < 36; vi++) {
            const v = CUBE_VERTS[vi];
            const sh = FACE_SHADE[(vi / 6) | 0];
            triData[o++] = px + v[0] * sz;
            triData[o++] = py + v[1] * sz;
            triData[o++] = pz + v[2] * sz;
            triData[o++] = cr * sh;
            triData[o++] = cg * sh;
            triData[o++] = cb * sh;
          }
        }
        gl.bufferData(gl.ARRAY_BUFFER, triData, gl.DYNAMIC_DRAW);
        gl.drawArrays(gl.TRIANGLES, 0, visuals.joints.length * 36);
      }

      if (visuals.lines.length) {
        const lineData = new Float32Array(visuals.lines.length * 2 * 6);
        let o = 0;
        for (const l of visuals.lines) {
          lineData[o++] = l.a[0]; lineData[o++] = l.a[1]; lineData[o++] = l.a[2];
          lineData[o++] = l.color[0]; lineData[o++] = l.color[1]; lineData[o++] = l.color[2];
          lineData[o++] = l.b[0]; lineData[o++] = l.b[1]; lineData[o++] = l.b[2];
          lineData[o++] = l.color[0]; lineData[o++] = l.color[1]; lineData[o++] = l.color[2];
        }
        gl.bufferData(gl.ARRAY_BUFFER, lineData, gl.DYNAMIC_DRAW);
        gl.drawArrays(gl.LINES, 0, visuals.lines.length * 2);
      }
    }

    gl.bindVertexArray(null);
    gl.disable(gl.SCISSOR_TEST);
    gl.disable(gl.BLEND);
    gl.enable(gl.DEPTH_TEST);
    gl.depthMask(true);
  }

  function dispose() {
    gl.deleteProgram(progLine);
    gl.deleteProgram(progQuad);
    gl.deleteBuffer(quadVbo);
    gl.deleteVertexArray(quadVao);
    gl.deleteBuffer(dynVbo);
    gl.deleteVertexArray(dynVao);
    gl.deleteTexture(panelTex);
  }

  return { renderEye, dispose };
}

/* ------------------------------------------------ Adapter Detection */
function detectAdapter() {
  if (window.world && window.world._xr) {
    return createVoxelForgeAdapter(window.world._xr, window.world);
  }
  if (window.__XR_THREE__) {
    return createThreeAdapter(window.__XR_THREE__);
  }
  return null;
}

function createVoxelForgeAdapter(xr, worldApi) {
  const b = xr.bounds || { center: [0, 8, 0], radius: 42, min: [-30, 0, -30], max: [30, 24, 30] };
  const center = b.center ? b.center.slice() : [0, 8, 0];
  const radius = Math.max(12, b.radius || 42);
  const minY = b.min ? b.min[1] : 0;
  const maxY = b.max ? b.max[1] : center[1] + radius * 0.5;
  const hero = xr.hero || worldApi.hero || [center[0], center[1], center[2], radius * 1.6, 32, 22];
  const shots = [hero, ...(xr.shots || worldApi.shots || []).filter(Boolean)];
  const labels = ['Hero', ...((worldApi.meta && worldApi.meta.shotLabels) || []).slice(1)];
  let glOverlay = null;

  return {
    kind: 'voxel-forge',
    label: 'Voxel Forge WebGL2',
    gl: xr.gl,
    canvas: xr.canvas,
    center,
    radius,
    minY,
    maxY,
    shots,
    labels,
    getShotPose(index, mode, head) {
      const cam = shots[index % shots.length] || hero;
      const yaw = (cam[4] || 0) * RAD;
      const heroDist = Math.max(20, cam[3] || radius * 1.4);
      const hx = head ? head.x : 0;
      const hy = head ? head.y : 1.55;
      const hz = head ? head.z : 0;
      const hYaw = head ? head.yaw : 0;
      if (mode === 'diorama') {
        const vpm = clamp(heroDist / 1.75, 10, Math.max(14, radius * 1.05));
        const rigYaw = yaw - hYaw;
        const localOff = [
          hx - Math.sin(hYaw) * 1.65,
          hy - 0.18,
          hz - Math.cos(hYaw) * 1.65,
        ];
        const worldOff = rotY([localOff[0] * vpm, localOff[1] * vpm, localOff[2] * vpm], rigYaw);
        return {
          origin: [cam[0] - worldOff[0], cam[1] - worldOff[1], cam[2] - worldOff[2]],
          yaw: rigYaw,
          voxelsPerMeter: vpm,
        };
      }
      const vpm = clamp(heroDist / 26, 2.0, 4.2);
      const eye = camEyeFromSpherical(cam);
      const dx = eye[0] - cam[0], dz = eye[2] - cam[2];
      const horiz = Math.hypot(dx, dz) || 1;
      const desiredDist = Math.min(horiz, Math.max(heroDist * 0.42, 16));
      const px = cam[0] + (dx / horiz) * desiredDist;
      const pz = cam[2] + (dz / horiz) * desiredDist;
      const py = clamp(Math.max(minY + vpm * 1.6, cam[1] + heroDist * 0.12), minY + vpm * 1.4, maxY + 18);
      const desiredYaw = Math.atan2(px - cam[0], pz - cam[2]);
      const rigYaw = desiredYaw - hYaw;
      const headWorldOff = rotY([hx * vpm, hy * vpm, hz * vpm], rigYaw);
      return {
        origin: [px - headWorldOff[0], py - headWorldOff[1], pz - headWorldOff[2]],
        yaw: rigYaw,
        voxelsPerMeter: vpm,
      };
    },
    async startXrSession(session, onFrame) {
      await xr.gl.makeXRCompatible();
      const layer = new XRWebGLLayer(session, xr.gl, {
        alpha: true,
        depth: true,
        antialias: false,
      });
      await session.updateRenderState({
        baseLayer: layer,
        depthNear: 0.05,
        depthFar: 600.0,
      });
      if (!glOverlay) glOverlay = createGlOverlayRenderer(xr.gl);
      xr.setActive(true);
      let active = true;
      session.addEventListener('end', () => { active = false; });
      let lastT = 0;
      const tick = (t, frame) => {
        if (!active) return;
        session.requestAnimationFrame(tick);
        const dt = lastT ? Math.min(0.1, (t - lastT) / 1000) : 1 / 72;
        lastT = t;
        try {
          onFrame(dt, frame, layer);
        } catch (err) {
          window.__VOXEL_XR_ERR__ = String(err && err.message ? err.message : err);
        }
      };
      session.requestAnimationFrame(tick);
    },
    endXrSession() {
      xr.setActive(false);
    },
    step(dt) {
      xr.step(dt);
    },
    beginFrame() {
      xr.beginFrame();
    },
    renderXrView(view, viewport, targetFbo, rig, panel, visuals) {
      const mWorldToXr = m4WorldToXr(rig.origin, rig.yaw, rig.voxelsPerMeter);
      const viewMat = m4Mul(view.transform.inverse.matrix, mWorldToXr);
      const vp = m4Mul(view.projectionMatrix, viewMat);

      const t = view.transform.matrix;
      const eyeXr = [t[12] * rig.voxelsPerMeter, t[13] * rig.voxelsPerMeter, t[14] * rig.voxelsPerMeter];
      const eyeRot = rotY(eyeXr, rig.yaw);
      const eye = [rig.origin[0] + eyeRot[0], rig.origin[1] + eyeRot[1], rig.origin[2] + eyeRot[2]];

      const right = rotY([t[0], t[1], t[2]], rig.yaw);
      const up = rotY([t[4], t[5], t[6]], rig.yaw);
      const fwd = rotY([-t[8], -t[9], -t[10]], rig.yaw);

      const P = view.projectionMatrix;
      const tanHalf = 1 / (P[5] || 1);
      const aspect = (P[5] || 1) / (P[0] || 1);
      const offX = P[8] / (P[0] || 1);
      const offY = P[9] / (P[5] || 1);
      const skyFwd = [
        fwd[0] + offX * right[0] + offY * up[0],
        fwd[1] + offX * right[1] + offY * up[1],
        fwd[2] + offX * right[2] + offY * up[2],
      ];

      xr.renderEye({ eye, right, up, fwd, skyFwd, tanHalf, aspect, vp, targetFbo, viewport });
      if (glOverlay && (panel || visuals)) {
        glOverlay.renderEye(view, viewport, targetFbo, panel, visuals);
      }
    },
    setDesktopFlyActive(on) {
      xr.setActive(on);
    },
    renderDesktopView(camPos, yaw, pitch, viewport, ipdOffsetMeters, rig) {
      const cp = Math.cos(pitch), sp = Math.sin(pitch);
      const cy = Math.cos(yaw), sy = Math.sin(yaw);
      const right = [cy, 0, -sy];
      const fwd = [-sy * cp, sp, -cy * cp];
      const up = [
        right[1] * fwd[2] - right[2] * fwd[1],
        right[2] * fwd[0] - right[0] * fwd[2],
        right[0] * fwd[1] - right[1] * fwd[0],
      ];
      const ipdW = ipdOffsetMeters * rig.voxelsPerMeter;
      const eye = [
        camPos[0] + right[0] * ipdW,
        camPos[1] + right[1] * ipdW,
        camPos[2] + right[2] * ipdW,
      ];
      const invS = 1 / rig.voxelsPerMeter;
      const ex = eye[0] * invS, ey = eye[1] * invS, ez = eye[2] * invS;
      const view = new Float32Array([
        right[0] * invS, up[0] * invS, -fwd[0] * invS, 0,
        right[1] * invS, up[1] * invS, -fwd[1] * invS, 0,
        right[2] * invS, up[2] * invS, -fwd[2] * invS, 0,
        -(right[0] * ex + right[1] * ey + right[2] * ez),
        -(up[0] * ex + up[1] * ey + up[2] * ez),
        (fwd[0] * ex + fwd[1] * ey + fwd[2] * ez),
        1,
      ]);
      const aspect = viewport.width / Math.max(1, viewport.height);
      const fov = 72 * RAD;
      const proj = m4Perspective(fov, aspect, 0.05, 600.0);
      const vp = m4Mul(proj, view);
      xr.renderEye({
        eye,
        right,
        up,
        fwd,
        skyFwd: fwd,
        tanHalf: Math.tan(fov * 0.5),
        aspect,
        vp,
        targetFbo: null,
        viewport,
      });
    },
  };
}

function createThreeAdapter(ctx) {
  const { THREE, renderer, scene, camera, controls, dome, ups, views } = ctx;
  const box = new THREE.Box3();
  scene.traverse(obj => {
    if (obj === dome || (dome && obj.parent === dome)) return;
    if (obj.isMesh && obj.geometry) {
      if (!obj.geometry.boundingBox) obj.geometry.computeBoundingBox();
      if (obj.geometry.boundingBox) {
        const b = obj.geometry.boundingBox.clone().applyMatrix4(obj.matrixWorld);
        if (b.getSize(new THREE.Vector3()).length() < 2000) box.union(b);
      }
    }
  });
  const cVec = new THREE.Vector3();
  const sVec = new THREE.Vector3();
  if (box.isEmpty()) {
    cVec.set(0, 12, 0);
    sVec.set(120, 60, 120);
  } else {
    box.getCenter(cVec);
    box.getSize(sVec);
  }
  const center = [cVec.x, cVec.y, cVec.z];
  const radius = Math.max(20, sVec.length() * 0.5);
  const minY = box.isEmpty() ? 0 : box.min.y;
  const maxY = box.isEmpty() ? 40 : box.max.y;
  const shotList = Array.isArray(views) && views.length ? views : [{ name: 'Hero', pos: [center[0] + radius, center[1] + radius * 0.6, center[2] + radius], target: center }];
  const labels = shotList.map((v, i) => v.name || `View ${i + 1}`);

  // Keep camera at 1:1 native meters and wrap the voxel world inside xrWorldPivot -> worldGroup.
  const xrWorldPivot = new THREE.Group();
  xrWorldPivot.name = 'VoxelXRWorldPivot';
  const worldGroup = new THREE.Group();
  worldGroup.name = 'VoxelXRWorldGroup';
  xrWorldPivot.add(worldGroup);

  // Native 1:1 meter overlay group for 3D Voxel Hands + Floating Help Panel
  const xrOverlayGroup = new THREE.Group();
  xrOverlayGroup.name = 'VoxelXROverlayGroup';
  const MAX_JOINTS = 80;
  const jointGeo = new THREE.BoxGeometry(1, 1, 1);
  const jointMat = new THREE.MeshBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.92, depthTest: false, depthWrite: false });
  const jointMesh = new THREE.InstancedMesh(jointGeo, jointMat, MAX_JOINTS);
  jointMesh.frustumCulled = false;
  jointMesh.renderOrder = 950;
  jointMesh.count = 0;
  xrOverlayGroup.add(jointMesh);

  const MAX_LINE_VERTS = 240;
  const linePosArr = new Float32Array(MAX_LINE_VERTS * 3);
  const lineColArr = new Float32Array(MAX_LINE_VERTS * 3);
  const lineGeo = new THREE.BufferGeometry();
  lineGeo.setAttribute('position', new THREE.BufferAttribute(linePosArr, 3));
  lineGeo.setAttribute('color', new THREE.BufferAttribute(lineColArr, 3));
  const lineMat = new THREE.LineBasicMaterial({ vertexColors: true, transparent: true, opacity: 0.9, depthTest: false, depthWrite: false });
  const lineSegments = new THREE.LineSegments(lineGeo, lineMat);
  lineSegments.frustumCulled = false;
  lineSegments.renderOrder = 945;
  xrOverlayGroup.add(lineSegments);

  let panelMesh = null;
  let panelTex = null;
  let panelUploadedVer = -1;
  const tmpObj = new THREE.Object3D();
  const tmpCol = new THREE.Color();
  const tmpMat4 = new THREE.Matrix4();

  function ensurePanelMesh(panel) {
    if (panelMesh || !panel) return;
    panelTex = new THREE.CanvasTexture(panel.canvas);
    panelTex.colorSpace = THREE.SRGBColorSpace;
    panelTex.minFilter = THREE.LinearFilter;
    panelTex.magFilter = THREE.LinearFilter;
    panelMesh = new THREE.Mesh(
      new THREE.PlaneGeometry(1, 1),
      new THREE.MeshBasicMaterial({
        map: panelTex,
        transparent: true,
        depthTest: false,
        depthWrite: false,
        side: THREE.DoubleSide,
      })
    );
    panelMesh.matrixAutoUpdate = false;
    panelMesh.frustumCulled = false;
    panelMesh.renderOrder = 1000;
    xrOverlayGroup.add(panelMesh);
  }

  function syncOverlay(panel, visuals) {
    if (panel) {
      ensurePanelMesh(panel);
      if (panelUploadedVer !== panel.state.version && panelTex) {
        panelUploadedVer = panel.state.version;
        panelTex.needsUpdate = true;
      }
      if (panelMesh) {
        tmpMat4.fromArray(panel.getModelMatrix());
        panelMesh.matrix.copy(tmpMat4);
        panelMesh.matrixWorld.copy(tmpMat4);
        panelMesh.visible = true;
      }
    }
    if (visuals) {
      const nJ = Math.min(MAX_JOINTS, visuals.joints.length);
      jointMesh.count = nJ;
      for (let i = 0; i < nJ; i++) {
        const j = visuals.joints[i];
        tmpObj.position.set(j.pos[0], j.pos[1], j.pos[2]);
        if (j.quat) tmpObj.quaternion.set(j.quat[0], j.quat[1], j.quat[2], j.quat[3]);
        else tmpObj.quaternion.identity();
        tmpObj.scale.setScalar(j.size);
        tmpObj.updateMatrix();
        jointMesh.setMatrixAt(i, tmpObj.matrix);
        jointMesh.setColorAt(i, tmpCol.setRGB(j.color[0], j.color[1], j.color[2]));
      }
      jointMesh.instanceMatrix.needsUpdate = true;
      if (jointMesh.instanceColor) jointMesh.instanceColor.needsUpdate = true;

      const nL = Math.min(MAX_LINE_VERTS / 2, visuals.lines.length);
      let vo = 0;
      for (let i = 0; i < nL; i++) {
        const l = visuals.lines[i];
        linePosArr[vo] = l.a[0]; lineColArr[vo] = l.color[0]; vo++;
        linePosArr[vo] = l.a[1]; lineColArr[vo] = l.color[1]; vo++;
        linePosArr[vo] = l.a[2]; lineColArr[vo] = l.color[2]; vo++;
        linePosArr[vo] = l.b[0]; lineColArr[vo] = l.color[0]; vo++;
        linePosArr[vo] = l.b[1]; lineColArr[vo] = l.color[1]; vo++;
        linePosArr[vo] = l.b[2]; lineColArr[vo] = l.color[2]; vo++;
      }
      lineGeo.setDrawRange(0, nL * 2);
      lineGeo.attributes.position.needsUpdate = true;
      lineGeo.attributes.color.needsUpdate = true;
    }
  }

  let wrappedChildren = [];
  let savedLights = [];
  let savedFog = null;
  let savedBg = null;
  let savedShadowEnabled = renderer.shadowMap ? renderer.shadowMap.enabled : false;
  let savedDomeState = null;
  let origCamPos = new THREE.Vector3();
  let origCamQuat = new THREE.Quaternion();
  let origCamFov = camera.fov;
  let origCamNear = camera.near;
  let origCamFar = camera.far;
  let threeElapsed = performance.now() / 1000;

  function syncWorldTransform(rig, mode, headPos) {
    const s = 1 / rig.voxelsPerMeter;
    worldGroup.position.set(-rig.origin[0], -rig.origin[1], -rig.origin[2]);
    xrWorldPivot.rotation.set(0, -rig.yaw, 0);
    xrWorldPivot.scale.setScalar(s);
    xrWorldPivot.updateMatrixWorld(true);

    for (const sl of savedLights) {
      if (sl.light.isPointLight) {
        sl.light.distance = sl.distance ? sl.distance * s : 0;
        sl.light.intensity = sl.intensity * Math.pow(s, sl.decay);
      } else if (sl.light.isDirectionalLight && sl.light.shadow) {
        sl.light.shadow.normalBias = sl.normalBias * s;
        const sc = sl.light.shadow.camera;
        if (sc && sl.cam) {
          sc.left = sl.cam.left * s;
          sc.right = sl.cam.right * s;
          sc.top = sl.cam.top * s;
          sc.bottom = sl.cam.bottom * s;
          sc.near = Math.max(0.05, sl.cam.near * s);
          sc.far = Math.max(20, sl.cam.far * s);
          sc.updateProjectionMatrix();
        }
      }
    }
    if (savedFog && scene.fog) {
      if (savedFog.isFogExp2) {
        scene.fog.density = mode === 'diorama' ? 0 : savedFog.density / s;
      } else {
        scene.fog.near = mode === 'diorama' ? 80 : Math.max(4, savedFog.near * s);
        scene.fog.far = mode === 'diorama' ? 400 : Math.max(20, savedFog.far * s);
      }
    }
    if (dome) {
      dome.scale.setScalar(0.05);
      dome.rotation.set(0, -rig.yaw, 0);
      if (headPos) dome.position.set(headPos.x, headPos.y, headPos.z);
      else dome.position.set(0, 1.5, 0);
      dome.updateMatrixWorld(true);
    }
  }

  return {
    kind: 'threejs',
    label: 'Three.js WebGL',
    gl: renderer.getContext(),
    canvas: renderer.domElement,
    center,
    radius,
    minY,
    maxY,
    shots: shotList,
    labels,
    getShotPose(index, mode, head) {
      const v = shotList[index % shotList.length];
      const tgt = v.target || center;
      const pos = v.pos || [tgt[0] + radius, tgt[1] + radius * 0.5, tgt[2] + radius];
      const heroDist = Math.max(25, Math.hypot(pos[0] - tgt[0], pos[1] - tgt[1], pos[2] - tgt[2]));
      const yaw = Math.atan2(pos[0] - tgt[0], pos[2] - tgt[2]);
      const hx = head ? head.x : 0;
      const hy = head ? head.y : 1.55;
      const hz = head ? head.z : 0;
      const hYaw = head ? head.yaw : 0;
      if (mode === 'diorama') {
        const vpm = clamp(heroDist / 1.75, 12, Math.max(18, radius * 1.05));
        const rigYaw = yaw - hYaw;
        const localOff = [
          hx - Math.sin(hYaw) * 1.65,
          hy - 0.18,
          hz - Math.cos(hYaw) * 1.65,
        ];
        const worldOff = rotY([localOff[0] * vpm, localOff[1] * vpm, localOff[2] * vpm], rigYaw);
        return {
          origin: [tgt[0] - worldOff[0], tgt[1] - worldOff[1], tgt[2] - worldOff[2]],
          yaw: rigYaw,
          voxelsPerMeter: vpm,
        };
      }
      const vpm = clamp(heroDist / 28, 2.2, 5.0);
      const dx = pos[0] - tgt[0], dz = pos[2] - tgt[2];
      const horiz = Math.hypot(dx, dz) || 1;
      const dist = Math.min(horiz, Math.max(heroDist * 0.42, 22));
      const px = tgt[0] + (dx / horiz) * dist;
      const pz = tgt[2] + (dz / horiz) * dist;
      const py = clamp(Math.max(minY + vpm * 1.6, tgt[1] + heroDist * 0.12), minY + vpm * 1.4, maxY + 25);
      const desiredYaw = Math.atan2(px - tgt[0], pz - tgt[2]);
      const rigYaw = desiredYaw - hYaw;
      const headWorldOff = rotY([hx * vpm, hy * vpm, hz * vpm], rigYaw);
      return {
        origin: [px - headWorldOff[0], py - headWorldOff[1], pz - headWorldOff[2]],
        yaw: rigYaw,
        voxelsPerMeter: vpm,
      };
    },
    async startXrSession(session, onFrame) {
      if (ctx.stopTour) ctx.stopTour();
      if (ctx.setManual) ctx.setManual(true);
      origCamPos.copy(camera.position);
      origCamQuat.copy(camera.quaternion);
      origCamFov = camera.fov;
      origCamNear = camera.near;
      origCamFar = camera.far;

      wrappedChildren = scene.children.filter(obj => obj !== camera && obj !== dome && obj !== xrWorldPivot && obj !== xrOverlayGroup);
      savedLights = [];
      for (const obj of wrappedChildren) {
        worldGroup.add(obj);
      }
      worldGroup.traverse(obj => {
        if (obj.isPointLight) {
          savedLights.push({ light: obj, distance: obj.distance, intensity: obj.intensity, decay: obj.decay ?? 2 });
        } else if (obj.isDirectionalLight && obj.shadow) {
          const sc = obj.shadow.camera;
          savedLights.push({
            light: obj,
            normalBias: obj.shadow.normalBias,
            cam: sc ? { left: sc.left, right: sc.right, top: sc.top, bottom: sc.bottom, near: sc.near, far: sc.far } : null,
          });
        }
      });
      scene.add(xrWorldPivot);
      scene.add(xrOverlayGroup);

      savedBg = scene.background;
      if (dome) {
        savedDomeState = {
          pos: dome.position.clone(),
          rot: dome.rotation.clone(),
          scale: dome.scale.clone(),
          frustumCulled: dome.frustumCulled,
        };
        dome.frustumCulled = false;
        if (dome.material && dome.material.uniforms && dome.material.uniforms.mid && dome.material.uniforms.mid.value) {
          scene.background = dome.material.uniforms.mid.value.clone();
        }
      }
      if (scene.fog) {
        savedFog = scene.fog.isFogExp2
          ? { isFogExp2: true, density: scene.fog.density }
          : { isFogExp2: false, near: scene.fog.near, far: scene.fog.far };
      }

      savedShadowEnabled = renderer.shadowMap ? renderer.shadowMap.enabled : false;
      camera.position.set(0, 0, 0);
      camera.quaternion.identity();
      camera.near = 0.05;
      camera.far = 500;
      camera.updateProjectionMatrix();

      renderer.xr.enabled = true;
      renderer.xr.setReferenceSpaceType('local-floor');
      try {
        await renderer.xr.setSession(session);
      } catch (_) {
        renderer.xr.setReferenceSpaceType('local');
        await renderer.xr.setSession(session);
      }
      let lastT = 0;
      renderer.setAnimationLoop((t, frame) => {
        const dt = lastT ? Math.min(0.1, (t - lastT) / 1000) : 1 / 72;
        lastT = t;
        onFrame(dt, frame, null);
      });
    },
    endXrSession() {
      renderer.setAnimationLoop(null);
      renderer.xr.enabled = false;
      scene.remove(xrOverlayGroup);
      for (const sl of savedLights) {
        if (sl.light.isPointLight) {
          sl.light.distance = sl.distance;
          sl.light.intensity = sl.intensity;
        } else if (sl.light.isDirectionalLight && sl.light.shadow) {
          sl.light.shadow.normalBias = sl.normalBias;
          const sc = sl.light.shadow.camera;
          if (sc && sl.cam) {
            sc.left = sl.cam.left;
            sc.right = sl.cam.right;
            sc.top = sl.cam.top;
            sc.bottom = sl.cam.bottom;
            sc.near = sl.cam.near;
            sc.far = sl.cam.far;
            sc.updateProjectionMatrix();
          }
        }
      }
      savedLights = [];
      for (const obj of wrappedChildren) {
        scene.add(obj);
      }
      wrappedChildren = [];
      scene.remove(xrWorldPivot);
      worldGroup.position.set(0, 0, 0);
      xrWorldPivot.rotation.set(0, 0, 0);
      xrWorldPivot.scale.setScalar(1);

      scene.background = savedBg;
      if (dome && savedDomeState) {
        dome.position.copy(savedDomeState.pos);
        dome.rotation.copy(savedDomeState.rot);
        dome.scale.copy(savedDomeState.scale);
        dome.frustumCulled = savedDomeState.frustumCulled;
        savedDomeState = null;
      }
      if (savedFog && scene.fog) {
        if (savedFog.isFogExp2) scene.fog.density = savedFog.density;
        else { scene.fog.near = savedFog.near; scene.fog.far = savedFog.far; }
        savedFog = null;
      }
      if (renderer.shadowMap) renderer.shadowMap.enabled = savedShadowEnabled;

      camera.position.copy(origCamPos);
      camera.quaternion.copy(origCamQuat);
      camera.fov = origCamFov;
      camera.near = origCamNear;
      camera.far = origCamFar;
      camera.updateProjectionMatrix();
      if (controls) controls.update();
      if (ctx.resumeLoop) ctx.resumeLoop();
      else if (ctx.setManual) ctx.setManual(false);
    },
    step(dt) {
      threeElapsed += dt;
      if (ctx.UT) ctx.UT.value = threeElapsed;
      if (Array.isArray(ups)) {
        for (const fn of ups) {
          try { fn(threeElapsed); } catch (_) {}
        }
      }
    },
    beginFrame() {},
    renderThreeXr(rig, mode, headPos, panel, visuals) {
      syncWorldTransform(rig, mode, headPos);
      syncOverlay(panel, visuals);
      renderer.render(scene, camera);
    },
    setDesktopFlyActive(on) {
      if (on) {
        if (ctx.stopTour) ctx.stopTour();
        if (ctx.setManual) ctx.setManual(true);
        origCamPos.copy(camera.position);
        origCamQuat.copy(camera.quaternion);
        origCamFov = camera.fov;
        origCamNear = camera.near;
        origCamFar = camera.far;
      } else {
        renderer.setScissorTest(false);
        renderer.setViewport(0, 0, window.innerWidth, window.innerHeight);
        camera.position.copy(origCamPos);
        camera.quaternion.copy(origCamQuat);
        camera.fov = origCamFov;
        camera.near = origCamNear;
        camera.far = origCamFar;
        camera.aspect = window.innerWidth / Math.max(1, window.innerHeight);
        camera.updateProjectionMatrix();
        if (controls) controls.update();
        if (ctx.resumeLoop) ctx.resumeLoop();
        else if (ctx.setManual) ctx.setManual(false);
      }
    },
    renderDesktopView(camPos, yaw, pitch, viewport, ipdOffsetMeters, rig) {
      const pr = renderer.getPixelRatio ? renderer.getPixelRatio() : 1;
      const vx = viewport.x / pr, vy = viewport.y / pr;
      const vw = viewport.width / pr, vh = viewport.height / pr;
      const right = [Math.cos(yaw), 0, -Math.sin(yaw)];
      const ipdW = ipdOffsetMeters * rig.voxelsPerMeter;
      camera.position.set(
        camPos[0] + right[0] * ipdW,
        camPos[1] + right[1] * ipdW,
        camPos[2] + right[2] * ipdW
      );
      camera.rotation.order = 'YXZ';
      camera.rotation.set(pitch, yaw, 0);
      camera.fov = 72;
      camera.aspect = vw / Math.max(1, vh);
      camera.near = Math.max(0.1, 0.05 * rig.voxelsPerMeter);
      camera.far = Math.max(4000, 600 * rig.voxelsPerMeter);
      camera.updateProjectionMatrix();
      if (dome) dome.position.copy(camera.position);
      renderer.setScissorTest(true);
      renderer.setScissor(vx, vy, vw, vh);
      renderer.setViewport(vx, vy, vw, vh);
      renderer.render(scene, camera);
      renderer.setScissorTest(false);
    },
  };
}

/* ------------------------------------------------ Main XR Controller */
function initXR() {
  const adapter = detectAdapter();
  if (!adapter) {
    renderFallbackNotice();
    return;
  }

  const spatialHelp = createSpatialHelpPanel();

  let scaleMode = 'diorama'; // 'diorama' | 'explorer'
  let shotIndex = 0;
  let lastHeadPose = null; // { x, y, z, yaw, fwd } in active XR reference space
  let needsHeadRecenter = false;
  let rig = adapter.getShotPose(0, scaleMode, null);
  let baseDioramaVpm = rig.voxelsPerMeter;
  let xrSession = null;
  let refSpace = null;
  let xrSupported = false;

  // Desktop fly / stereo preview state
  let desktopFly = false;
  let stereoPreview = false;
  let flyPitch = -0.14;
  let flyRaf = 0;
  let flyLastT = 0;
  const keys = new Set();
  let dragLook = null;

  // XR input, hands, two-hand zoom, and panel interaction state
  const activeSelects = new Map(); // inputSource -> { startTime, lastPos, moved, uiConsumed, checkedUi }
  let lastSelectTapTime = 0;
  let snapTurnCooldown = 0;
  let prevButtons = {};
  let twoHandPrevDist = null;
  let prevHandPinch = { left: false, right: false };

  function zoomScale(factor) {
    // factor > 1 makes the world appear LARGER (smaller voxelsPerMeter)
    const oldVpm = rig.voxelsPerMeter;
    const newVpm = clamp(oldVpm / factor, 1.2, adapter.radius * 3.0);
    if (Math.abs(newVpm - oldVpm) < 1e-4) return;
    // Keep the point directly in front of the user anchored while zooming!
    const anchorLocal = lastHeadPose
      ? [lastHeadPose.x - Math.sin(lastHeadPose.yaw) * 1.5, lastHeadPose.y - 0.15, lastHeadPose.z - Math.cos(lastHeadPose.yaw) * 1.5]
      : [0, 1.35, -1.5];
    const oldOff = rotY([anchorLocal[0] * oldVpm, anchorLocal[1] * oldVpm, anchorLocal[2] * oldVpm], rig.yaw);
    const newOff = rotY([anchorLocal[0] * newVpm, anchorLocal[1] * newVpm, anchorLocal[2] * newVpm], rig.yaw);
    rig.origin[0] += oldOff[0] - newOff[0];
    rig.origin[1] += oldOff[1] - newOff[1];
    rig.origin[2] += oldOff[2] - newOff[2];
    rig.voxelsPerMeter = newVpm;
    syncHelpPanelState();
  }

  function syncHelpPanelState() {
    spatialHelp.state.scaleMode = scaleMode;
    spatialHelp.state.viewLabel = adapter.labels[shotIndex] || `View ${shotIndex + 1}`;
    const refVpm = Math.max(1, baseDioramaVpm || 40);
    spatialHelp.state.zoomPct = Math.round(clamp((refVpm / rig.voxelsPerMeter) * 100, 15, 2500));
    spatialHelp.redraw();
  }

  function applyPose(newShotIdx, newMode) {
    if (newShotIdx !== undefined) shotIndex = ((newShotIdx % adapter.shots.length) + adapter.shots.length) % adapter.shots.length;
    if (newMode !== undefined) scaleMode = newMode;
    rig = adapter.getShotPose(shotIndex, scaleMode, xrSession ? lastHeadPose : null);
    if (scaleMode === 'diorama') baseDioramaVpm = rig.voxelsPerMeter;
    flyPitch = scaleMode === 'diorama' ? -0.14 : -0.04;
    syncDock();
    syncHelpPanelState();
    showToast(`${scaleMode === 'diorama' ? 'Diorama Scale' : '1:1 Explorer Scale'} · ${adapter.labels[shotIndex] || `View ${shotIndex + 1}`}`);
  }

  function toggleScale() {
    applyPose(shotIndex, scaleMode === 'diorama' ? 'explorer' : 'diorama');
  }

  function nextShot() {
    applyPose(shotIndex + 1, scaleMode);
  }

  function toggleSpatialHelp() {
    spatialHelp.state.open = !spatialHelp.state.open;
    spatialHelp.state.hoveredId = null;
    spatialHelp.anchorToHead(lastHeadPose);
    spatialHelp.redraw();
  }

  function handleSpatialButton(actionId) {
    if (actionId === 'toggleHelp') toggleSpatialHelp();
    else if (actionId === 'scale') toggleScale();
    else if (actionId === 'zoomIn') zoomScale(1.32);
    else if (actionId === 'zoomOut') zoomScale(1 / 1.32);
    else if (actionId === 'nextView') nextShot();
    else if (actionId === 'reset') applyPose(0, scaleMode);
  }

  function moveRigLocal(forwardMeters, strafeMeters, upMeters, lookYaw) {
    const yaw = lookYaw !== undefined ? lookYaw : rig.yaw;
    const fwd = [-Math.sin(yaw), 0, -Math.cos(yaw)];
    const right = [Math.cos(yaw), 0, -Math.sin(yaw)];
    const s = rig.voxelsPerMeter;
    rig.origin[0] += (fwd[0] * forwardMeters + right[0] * strafeMeters) * s;
    rig.origin[1] += upMeters * s;
    rig.origin[2] += (fwd[2] * forwardMeters + right[2] * strafeMeters) * s;
  }

  /* ---------------- Collect 3D Voxel Hands, Rays & Panel Hover */
  function collectXrVisuals(frame, activeRefSpace) {
    const joints = [];
    const lines = [];
    const trackedPinches = [];
    let hoveredBtnId = null;
    let sawArticulatedHand = false;

    if (xrSession && frame && activeRefSpace) {
      for (const src of xrSession.inputSources) {
        const sel = activeSelects.get(src);
        let isPinching = Boolean(sel);

        // 1. Articulated 25-joint WebXR Hand Tracking (Apple Vision Pro / Meta Quest)
        if (src.hand && typeof frame.getJointPose === 'function') {
          const jointMap = new Map();
          for (const jName of HAND_JOINTS) {
            const jSpace = src.hand.get(jName);
            if (!jSpace) continue;
            const jp = frame.getJointPose(jSpace, activeRefSpace);
            if (!jp) continue;
            sawArticulatedHand = true;
            const p = jp.transform.position;
            const q = jp.transform.orientation;
            jointMap.set(jName, {
              pos: [p.x, p.y, p.z],
              quat: [q.x, q.y, q.z, q.w],
              radius: jp.radius || 0.008,
            });
          }

          if (jointMap.size > 0) {
            const thumbTip = jointMap.get('thumb-tip');
            const indexTip = jointMap.get('index-finger-tip');
            let pinchStrength = 0;
            if (thumbTip && indexTip) {
              const pd = v3Dist(thumbTip.pos, indexTip.pos);
              pinchStrength = clamp(1 - (pd - 0.014) / 0.036, 0, 1);
              if (pd < 0.025) isPinching = true;
              const sideKey = src.handedness === 'left' ? 'left' : 'right';
              if (pd < 0.024) {
                trackedPinches.push({
                  id: sideKey,
                  pos: [
                    (thumbTip.pos[0] + indexTip.pos[0]) * 0.5,
                    (thumbTip.pos[1] + indexTip.pos[1]) * 0.5,
                    (thumbTip.pos[2] + indexTip.pos[2]) * 0.5,
                  ],
                });
              }
              prevHandPinch[sideKey] = pd < 0.024;
            }

            // Voxel cubes for each joint (cyan -> warm gold while pinching)
            for (const [jName, jd] of jointMap) {
              const isTip = jName.endsWith('-tip');
              const isPinchTip = jName === 'thumb-tip' || jName === 'index-finger-tip';
              const isWrist = jName === 'wrist';
              const sz = isWrist ? Math.max(0.022, jd.radius * 1.5) : (isTip ? Math.max(0.012, jd.radius * 1.35) : Math.max(0.011, jd.radius * 1.15));
              const glow = isPinchTip ? pinchStrength : pinchStrength * 0.35;
              const col = [
                0.35 + glow * 0.65,
                0.82 + glow * 0.04,
                0.98 - glow * 0.62,
              ];
              joints.push({ pos: jd.pos, quat: jd.quat, size: sz, color: col });
            }

            // Luminous bone lines connecting finger chains
            const boneCol = isPinching ? [1.0, 0.84, 0.42] : [0.48, 0.85, 1.0];
            for (const chain of HAND_CHAINS) {
              for (let i = 0; i < chain.length - 1; i++) {
                const a = jointMap.get(chain[i]);
                const b = jointMap.get(chain[i + 1]);
                if (a && b) lines.push({ a: a.pos, b: b.pos, color: boneCol });
              }
            }
          }
        } else if (src.gripSpace) {
          // 6DoF Controller fallback voxel hand marker
          const gp = frame.getPose(src.gripSpace, activeRefSpace);
          if (gp) {
            const p = gp.transform.position;
            const q = gp.transform.orientation;
            joints.push({
              pos: [p.x, p.y, p.z],
              quat: [q.x, q.y, q.z, q.w],
              size: 0.036,
              color: isPinching ? [1.0, 0.82, 0.38] : [0.46, 0.84, 1.0],
            });
          }
        }

        // 2. Pointer Ray + Panel Hover & Hit Detection
        if (src.targetRaySpace) {
          const rp = frame.getPose(src.targetRaySpace, activeRefSpace);
          if (rp) {
            const rm = rp.transform.matrix;
            const orig = [rm[12], rm[13], rm[14]];
            const dir = v3Norm([-rm[8], -rm[9], -rm[10]]);
            const hit = spatialHelp.raycast(orig, dir);
            if (hit && hit.button) hoveredBtnId = hit.button.id;

            // Show crisp pointer ray + cursor dot when pinching, hitting panel, or using tracked controller
            if (sel || hit || src.targetRayMode === 'tracked-pointer') {
              const rayLen = hit ? hit.t : 1.6;
              const end = hit ? hit.hit : [orig[0] + dir[0] * rayLen, orig[1] + dir[1] * rayLen, orig[2] + dir[2] * rayLen];
              const rayCol = hit ? [1.0, 0.86, 0.42] : [0.5, 0.88, 1.0];
              lines.push({ a: orig, b: end, color: rayCol });
              joints.push({ pos: end, quat: null, size: hit ? 0.018 : 0.012, color: rayCol });
            }
          }
        }
      }

      // 3. Gaze hover feedback on the floating Help panel (so Vision Pro users see button highlight before pinching!)
      if (!hoveredBtnId && lastHeadPose && lastHeadPose.fwd) {
        const gazeHit = spatialHelp.raycast([lastHeadPose.x, lastHeadPose.y, lastHeadPose.z], lastHeadPose.fwd);
        if (gazeHit && gazeHit.button) {
          hoveredBtnId = gazeHit.button.id;
        }
      }
    }

    spatialHelp.state.handsVisible = sawArticulatedHand;
    spatialHelp.state.hoveredId = hoveredBtnId;
    spatialHelp.followHeadIfCollapsed(lastHeadPose);
    spatialHelp.redraw();

    return { joints, lines, trackedPinches };
  }

  /* ---------------- XR Input Processing (Vision Pro + Quest + Gamepad) */
  function processXrInputs(dt, frame, activeRefSpace, visuals) {
    snapTurnCooldown = Math.max(0, snapTurnCooldown - dt);

    // 1. Head orientation in world space
    let headYaw = rig.yaw;
    let headFwdWorld = [-Math.sin(rig.yaw), 0, -Math.cos(rig.yaw)];
    if (lastHeadPose && lastHeadPose.fwd) {
      headFwdWorld = rotY(lastHeadPose.fwd, rig.yaw);
      headYaw = Math.atan2(-headFwdWorld[0], -headFwdWorld[2]);
    }

    const moveSpeedM = scaleMode === 'diorama' ? 1.8 : 4.2;

    // 2. Two-Hand Pinch-to-Zoom (works with BOTH XRHand pinches AND dual select/transient-pointer!)
    const activePinchPts = [];
    if (xrSession && frame && activeRefSpace) {
      for (const [src, sel] of activeSelects.entries()) {
        if (sel.uiConsumed) continue;
        const rp = src.targetRaySpace ? frame.getPose(src.targetRaySpace, activeRefSpace) : null;
        if (rp) {
          const p = rp.transform.position;
          activePinchPts.push([p.x, p.y, p.z]);
        }
      }
    }
    if (activePinchPts.length < 2 && visuals && visuals.trackedPinches.length >= 2) {
      activePinchPts.length = 0;
      activePinchPts.push(visuals.trackedPinches[0].pos, visuals.trackedPinches[1].pos);
    }

    let twoHandZooming = false;
    if (activePinchPts.length >= 2) {
      const dist = v3Dist(activePinchPts[0], activePinchPts[1]);
      if (dist > 0.04) {
        twoHandZooming = true;
        if (twoHandPrevDist !== null && Math.abs(dist - twoHandPrevDist) > 0.001) {
          const ratio = clamp(dist / twoHandPrevDist, 0.85, 1.18);
          zoomScale(ratio);
          for (const sel of activeSelects.values()) sel.moved = true;
        }
        twoHandPrevDist = dist;
      }
    } else {
      twoHandPrevDist = null;
    }

    // 3. XR Input Sources (Panel UI Clicks + 1-Hand Drag/Glide + VR Controllers)
    if (xrSession && frame && activeRefSpace) {
      for (const src of xrSession.inputSources) {
        const sel = activeSelects.get(src);
        if (sel) {
          const rayPose = src.targetRaySpace ? frame.getPose(src.targetRaySpace, activeRefSpace) : null;

          // On the first frame of a pinch/select, check if the user tapped a 3D Help Panel button!
          if (!sel.checkedUi) {
            sel.checkedUi = true;
            let hitBtn = null;
            if (rayPose) {
              const rm = rayPose.transform.matrix;
              const hit = spatialHelp.raycast([rm[12], rm[13], rm[14]], v3Norm([-rm[8], -rm[9], -rm[10]]));
              if (hit && hit.button) hitBtn = hit.button;
            }
            if (!hitBtn && lastHeadPose && lastHeadPose.fwd) {
              const gHit = spatialHelp.raycast([lastHeadPose.x, lastHeadPose.y, lastHeadPose.z], lastHeadPose.fwd);
              if (gHit && gHit.button) hitBtn = gHit.button;
            }
            if (hitBtn) {
              sel.uiConsumed = true;
              sel.moved = true;
              handleSpatialButton(hitBtn.id);
              continue;
            }
          }

          if (sel.uiConsumed || twoHandZooming) continue;

          const p = rayPose ? rayPose.transform.position : null;
          if (scaleMode === 'diorama') {
            if (p && sel.lastPos) {
              const dx = p.x - sel.lastPos.x;
              const dy = p.y - sel.lastPos.y;
              const dz = p.z - sel.lastPos.z;
              if (Math.abs(dx) > 0.0005 || Math.abs(dy) > 0.0005 || Math.abs(dz) > 0.0005) {
                sel.moved = true;
                // Orbit diorama around scene center + lift + pull closer/push away
                const dYaw = dx * 2.6;
                const relX = rig.origin[0] - adapter.center[0];
                const relZ = rig.origin[2] - adapter.center[2];
                const c = Math.cos(dYaw), s = Math.sin(dYaw);
                rig.origin[0] = adapter.center[0] + relX * c + relZ * s;
                rig.origin[2] = adapter.center[2] - relX * s + relZ * c;
                rig.yaw += dYaw;
                rig.origin[1] -= dy * rig.voxelsPerMeter * 1.4;
                if (Math.abs(dz) > 0.001) {
                  moveRigLocal(-dz * 1.5, 0, 0, headYaw);
                }
              }
            }
            if (p) sel.lastPos = { x: p.x, y: p.y, z: p.z };
          } else {
            // Explorer mode: hold pinch/trigger (>160ms) to glide forward along gaze/pointer ray
            if (performance.now() - sel.startTime > 160) {
              sel.moved = true;
              let dir = headFwdWorld;
              if (rayPose) {
                const rm = rayPose.transform.matrix;
                dir = rotY([-rm[8], -rm[9], -rm[10]], rig.yaw);
              }
              const step = moveSpeedM * dt * rig.voxelsPerMeter;
              rig.origin[0] += dir[0] * step;
              rig.origin[1] += dir[1] * step * 0.65;
              rig.origin[2] += dir[2] * step;
            }
          }
        }

        // Standard 6DoF VR Controllers (Meta Quest, PICO, Index, PSVR2 Sense)
        const gp = src.gamepad;
        if (!gp) continue;
        const axes = gp.axes || [];
        const btns = gp.buttons || [];
        const stickX = Math.abs(axes[2] || 0) > 0.14 ? axes[2] : (Math.abs(axes[0] || 0) > 0.14 ? axes[0] : 0);
        const stickY = Math.abs(axes[3] || 0) > 0.14 ? axes[3] : (Math.abs(axes[1] || 0) > 0.14 ? axes[1] : 0);

        if (src.handedness === 'left') {
          if (stickX || stickY) {
            moveRigLocal(-stickY * moveSpeedM * dt, stickX * moveSpeedM * dt, 0, headYaw);
          }
        } else if (src.handedness === 'right') {
          if (Math.abs(stickX) > 0.65 && snapTurnCooldown <= 0) {
            rig.yaw -= Math.sign(stickX) * (30 * RAD);
            snapTurnCooldown = 0.28;
          }
          if (Math.abs(stickY) > 0.18) {
            moveRigLocal(0, 0, -stickY * moveSpeedM * 0.75 * dt, headYaw);
          }
        }

        const keyBase = src.handedness || 'any';
        const btnA = Boolean(btns[4] && btns[4].pressed);
        const btnB = Boolean(btns[5] && btns[5].pressed);
        const btnMenu = Boolean(btns[3] && btns[3].pressed);
        const grip = Boolean(btns[1] && btns[1].pressed);
        if (btnA && !prevButtons[keyBase + 'A']) toggleScale();
        if (btnB && !prevButtons[keyBase + 'B']) nextShot();
        if (btnMenu && !prevButtons[keyBase + 'M']) toggleSpatialHelp();
        if (grip && stickY) {
          zoomScale(Math.exp(-stickY * dt * 1.1));
        }
        prevButtons[keyBase + 'A'] = btnA;
        prevButtons[keyBase + 'B'] = btnB;
        prevButtons[keyBase + 'M'] = btnMenu;
      }
    }

    // 4. Paired Bluetooth Gamepad (DualSense / Xbox on Vision Pro, Quest, Desktop!)
    const pads = navigator.getGamepads ? navigator.getGamepads() : [];
    for (let i = 0; i < pads.length; i++) {
      const gp = pads[i];
      if (!gp || !gp.connected) continue;
      const lx = Math.abs(gp.axes[0] || 0) > 0.15 ? gp.axes[0] : 0;
      const ly = Math.abs(gp.axes[1] || 0) > 0.15 ? gp.axes[1] : 0;
      const rx = Math.abs(gp.axes[2] || 0) > 0.15 ? gp.axes[2] : 0;
      const ry = Math.abs(gp.axes[3] || 0) > 0.15 ? gp.axes[3] : 0;
      if (lx || ly) moveRigLocal(-ly * moveSpeedM * dt, lx * moveSpeedM * dt, 0, headYaw);
      if (rx) rig.yaw -= rx * 1.8 * dt;
      if (ry) moveRigLocal(0, 0, -ry * moveSpeedM * 0.75 * dt, headYaw);

      const b0 = Boolean(gp.buttons[0] && gp.buttons[0].pressed);
      const b1 = Boolean(gp.buttons[1] && gp.buttons[1].pressed);
      const b3 = Boolean(gp.buttons[3] && gp.buttons[3].pressed);
      const b9 = Boolean(gp.buttons[9] && gp.buttons[9].pressed);
      const lb = Boolean(gp.buttons[4] && gp.buttons[4].pressed);
      const rb = Boolean(gp.buttons[5] && gp.buttons[5].pressed);
      if (b0 && !prevButtons['gp0']) toggleScale();
      if (b1 && !prevButtons['gp1']) nextShot();
      if ((b3 && !prevButtons['gp3']) || (b9 && !prevButtons['gp9'])) toggleSpatialHelp();
      if (lb) zoomScale(Math.exp(-dt * 0.9));
      if (rb) zoomScale(Math.exp(dt * 0.9));
      prevButtons['gp0'] = b0;
      prevButtons['gp1'] = b1;
      prevButtons['gp3'] = b3;
      prevButtons['gp9'] = b9;
    }
  }

  /* ---------------- Enter / Exit Real WebXR Session */
  async function enterVR() {
    if (!navigator.xr) {
      showToast(
        location.protocol !== 'https:' && location.hostname !== 'localhost' && location.hostname !== '127.0.0.1'
          ? 'WebXR requires HTTPS on LAN — open the port 8766 HTTPS URL from Mission Control'
          : 'WebXR not detected in this browser — try Desktop Fly / Stereo Preview below!',
        5200
      );
      return;
    }
    if (xrSession) {
      try { await xrSession.end(); } catch (_) {}
      return;
    }
    if (desktopFly) stopDesktopFly();
    try {
      const session = await navigator.xr.requestSession('immersive-vr', {
        optionalFeatures: ['local-floor', 'bounded-floor', 'hand-tracking'],
      });
      xrSession = session;
      document.body.classList.add('xr-presenting');
      lastHeadPose = null;
      needsHeadRecenter = true;
      twoHandPrevDist = null;
      spatialHelp.state.open = true;
      rig = adapter.getShotPose(shotIndex, scaleMode, null);
      baseDioramaVpm = rig.voxelsPerMeter;

      try {
        refSpace = await session.requestReferenceSpace('local-floor');
      } catch (_) {
        refSpace = await session.requestReferenceSpace('local');
      }

      session.addEventListener('selectstart', (ev) => {
        const now = performance.now();
        activeSelects.set(ev.inputSource, {
          startTime: now,
          lastPos: null,
          moved: false,
          checkedUi: false,
          uiConsumed: false,
        });
      });
      session.addEventListener('selectend', (ev) => {
        const info = activeSelects.get(ev.inputSource);
        activeSelects.delete(ev.inputSource);
        if (info && info.uiConsumed) return;
        const now = performance.now();
        if (info && !info.moved && now - info.startTime < 260) {
          if (now - lastSelectTapTime < 380) {
            toggleScale();
            lastSelectTapTime = 0;
          } else {
            lastSelectTapTime = now;
            if (scaleMode === 'explorer') {
              const stepYaw = lastHeadPose ? (rig.yaw + lastHeadPose.yaw) : rig.yaw;
              moveRigLocal(2.4, 0, 0, stepYaw);
            }
          }
        }
      });
      session.addEventListener('squeezeend', () => {
        toggleScale();
      });
      session.addEventListener('end', () => {
        activeSelects.clear();
        twoHandPrevDist = null;
        xrSession = null;
        refSpace = null;
        lastHeadPose = null;
        needsHeadRecenter = false;
        document.body.classList.remove('xr-presenting');
        adapter.endXrSession();
        syncDock();
      });

      await adapter.startXrSession(session, (dt, frame, glLayer) => {
        let activeRefSpace = refSpace;
        if (adapter.kind === 'threejs' && window.__XR_THREE__ && window.__XR_THREE__.renderer.xr.getReferenceSpace) {
          activeRefSpace = window.__XR_THREE__.renderer.xr.getReferenceSpace() || refSpace;
        }
        if (frame && activeRefSpace) {
          const pose = frame.getViewerPose(activeRefSpace);
          if (pose) {
            const m = pose.transform.matrix;
            const localFwd = v3Norm([-m[8], -m[9], -m[10]]);
            const headYaw = Math.atan2(-localFwd[0], -localFwd[2]);
            lastHeadPose = { x: m[12], y: m[13], z: m[14], yaw: headYaw, fwd: localFwd };
            if (needsHeadRecenter) {
              needsHeadRecenter = false;
              rig = adapter.getShotPose(shotIndex, scaleMode, lastHeadPose);
              if (scaleMode === 'diorama') baseDioramaVpm = rig.voxelsPerMeter;
              spatialHelp.anchorToHead(lastHeadPose);
              syncHelpPanelState();
            }
          }
        }
        const visuals = collectXrVisuals(frame, activeRefSpace);
        processXrInputs(dt, frame, activeRefSpace, visuals);
        adapter.step(dt);
        if (adapter.kind === 'threejs') {
          adapter.renderThreeXr(rig, scaleMode, lastHeadPose, spatialHelp, visuals);
          return;
        }
        if (!frame || !activeRefSpace || !glLayer) return;
        const pose = frame.getViewerPose(activeRefSpace);
        if (!pose) return;
        adapter.beginFrame();
        // Clear XR swapchain framebuffer once per frame (required by WebKit Metal XR compositor)
        const xgl = adapter.gl;
        if (xgl) {
          xgl.bindFramebuffer(xgl.FRAMEBUFFER, glLayer.framebuffer);
          xgl.disable(xgl.SCISSOR_TEST);
          xgl.colorMask(true, true, true, true);
          xgl.depthMask(true);
          xgl.clearColor(0, 0, 0, 1);
          xgl.clearDepth(1);
          xgl.clear(xgl.COLOR_BUFFER_BIT | xgl.DEPTH_BUFFER_BIT);
        }
        for (const view of pose.views) {
          const viewport = glLayer.getViewport(view);
          if (!viewport || viewport.width <= 0 || viewport.height <= 0) continue;
          adapter.renderXrView(view, viewport, glLayer.framebuffer, rig, spatialHelp, visuals);
        }
      });
      syncDock();
    } catch (err) {
      xrSession = null;
      document.body.classList.remove('xr-presenting');
      showToast('Could not start WebXR session: ' + (err && err.message ? err.message : String(err)), 5000);
      syncDock();
    }
  }

  /* ---------------- Desktop Fly & Side-by-Side Stereo Preview */
  function startDesktopFly(withStereo) {
    if (xrSession) return;
    stereoPreview = !!withStereo;
    if (!desktopFly) {
      desktopFly = true;
      rig = adapter.getShotPose(shotIndex, scaleMode, null);
      flyPitch = scaleMode === 'diorama' ? -0.14 : -0.04;
      adapter.setDesktopFlyActive(true);
      document.body.classList.add('xr-desktop-fly');
      flyLastT = 0;
      flyRaf = requestAnimationFrame(desktopFlyTick);
    }
    syncDock();
    showToast(stereoPreview
      ? 'Split-Stereo Preview · WASD fly · Q/E up/down · Drag look · Scroll zoom · Tab scale'
      : 'Desktop Fly Preview · WASD fly · Q/E up/down · Drag look · Scroll zoom · Tab scale');
  }

  function stopDesktopFly() {
    if (!desktopFly) return;
    desktopFly = false;
    stereoPreview = false;
    if (flyRaf) cancelAnimationFrame(flyRaf);
    flyRaf = 0;
    document.body.classList.remove('xr-desktop-fly');
    adapter.setDesktopFlyActive(false);
    syncDock();
  }

  function desktopFlyTick(now) {
    if (!desktopFly) return;
    const dt = flyLastT ? Math.min(0.1, (now - flyLastT) / 1000) : 1 / 60;
    flyLastT = now;

    const speed = (keys.has('ShiftLeft') || keys.has('ShiftRight') ? 2.4 : 1.0) * (scaleMode === 'diorama' ? 2.0 : 5.5);
    let fwd = 0, strafe = 0, up = 0;
    if (keys.has('KeyW') || keys.has('ArrowUp')) fwd += 1;
    if (keys.has('KeyS') || keys.has('ArrowDown')) fwd -= 1;
    if (keys.has('KeyD') || keys.has('ArrowRight')) strafe += 1;
    if (keys.has('KeyA') || keys.has('ArrowLeft')) strafe -= 1;
    if (keys.has('KeyE') || keys.has('Space')) up += 1;
    if (keys.has('KeyQ') || keys.has('KeyC')) up -= 1;
    if (fwd || strafe || up) {
      moveRigLocal(fwd * speed * dt, strafe * speed * dt, up * speed * 0.75 * dt, rig.yaw);
    }
    processXrInputs(dt, null, null, null);
    adapter.step(dt);
    adapter.beginFrame();

    const eyePos = [
      rig.origin[0],
      rig.origin[1] + 1.55 * rig.voxelsPerMeter,
      rig.origin[2],
    ];
    const cw = adapter.canvas.width;
    const ch = adapter.canvas.height;
    if (stereoPreview) {
      const halfW = Math.floor(cw / 2);
      adapter.renderDesktopView(eyePos, rig.yaw, flyPitch, { x: 0, y: 0, width: halfW, height: ch }, -0.032, rig);
      adapter.renderDesktopView(eyePos, rig.yaw, flyPitch, { x: halfW, y: 0, width: cw - halfW, height: ch }, 0.032, rig);
    } else {
      adapter.renderDesktopView(eyePos, rig.yaw, flyPitch, { x: 0, y: 0, width: cw, height: ch }, 0, rig);
    }
    flyRaf = requestAnimationFrame(desktopFlyTick);
  }

  /* Capture pointer drag + keyboard while in Desktop Fly mode */
  adapter.canvas.addEventListener('pointerdown', (e) => {
    if (!desktopFly) return;
    e.stopImmediatePropagation();
    dragLook = { x: e.clientX, y: e.clientY };
    try { adapter.canvas.setPointerCapture(e.pointerId); } catch (_) {}
  }, true);
  adapter.canvas.addEventListener('pointermove', (e) => {
    if (!desktopFly || !dragLook) return;
    e.stopImmediatePropagation();
    const dx = e.clientX - dragLook.x;
    const dy = e.clientY - dragLook.y;
    dragLook.x = e.clientX;
    dragLook.y = e.clientY;
    rig.yaw -= dx * 0.0045;
    flyPitch = clamp(flyPitch - dy * 0.004, -1.35, 1.35);
  }, true);
  adapter.canvas.addEventListener('pointerup', () => {
    if (!desktopFly) return;
    dragLook = null;
  }, true);
  adapter.canvas.addEventListener('wheel', (e) => {
    if (!desktopFly) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    zoomScale(Math.exp(-e.deltaY * 0.001));
  }, { capture: true, passive: false });

  window.addEventListener('keydown', (e) => {
    if (!desktopFly) return;
    if (['KeyW', 'KeyA', 'KeyS', 'KeyD', 'KeyQ', 'KeyE', 'KeyC', 'Space', 'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'ShiftLeft', 'ShiftRight'].includes(e.code)) {
      keys.add(e.code);
      e.preventDefault();
      e.stopImmediatePropagation();
    } else if (e.code === 'Tab' || e.code === 'KeyV') {
      e.preventDefault();
      e.stopImmediatePropagation();
      toggleScale();
    } else if (e.code === 'KeyX') {
      e.preventDefault();
      e.stopImmediatePropagation();
      stereoPreview = !stereoPreview;
      syncDock();
    } else if (e.code === 'Escape') {
      e.preventDefault();
      e.stopImmediatePropagation();
      stopDesktopFly();
    } else if (/^Digit[1-9]$/.test(e.code)) {
      const idx = Number(e.code.slice(-1)) - 1;
      if (idx < adapter.shots.length) {
        e.preventDefault();
        e.stopImmediatePropagation();
        applyPose(idx, scaleMode);
      }
    }
  }, true);
  window.addEventListener('keyup', (e) => { keys.delete(e.code); }, true);

  /* ---------------- Floating 2D XR Entry Dock UI */
  const style = document.createElement('style');
  style.textContent = `
    #voxelXrDock {
      position: fixed;
      left: 50%;
      bottom: 14px;
      transform: translateX(-50%);
      z-index: 9999;
      display: flex;
      align-items: center;
      gap: 6px;
      padding: 6px 10px;
      border-radius: 999px;
      background: rgba(10, 14, 24, 0.84);
      border: 1px solid rgba(125, 211, 252, 0.34);
      box-shadow: 0 12px 36px rgba(0, 0, 0, 0.52);
      backdrop-filter: blur(14px);
      -webkit-backdrop-filter: blur(14px);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Inter, sans-serif;
      color: #eef4ff;
      max-width: 96vw;
      overflow-x: auto;
      white-space: nowrap;
      justify-content: center;
    }
    body.xr-presenting #voxelXrDock,
    body.xr-presenting #hud {
      display: none !important;
    }
    body.xr-desktop-fly #hud {
      opacity: 0.16;
      pointer-events: none;
    }
    #voxelXrDock .xr-btn {
      appearance: none;
      border: 1px solid rgba(255, 255, 255, 0.16);
      background: rgba(255, 255, 255, 0.06);
      color: #e6eefc;
      font: 600 12px/1 inherit;
      padding: 8px 12px;
      border-radius: 999px;
      cursor: pointer;
      white-space: nowrap;
      transition: background 0.15s, border-color 0.15s, color 0.15s;
    }
    #voxelXrDock .xr-btn:hover {
      background: rgba(255, 255, 255, 0.14);
      border-color: rgba(255, 255, 255, 0.34);
    }
    #voxelXrDock .xr-btn.primary {
      background: linear-gradient(135deg, rgba(56, 189, 248, 0.32), rgba(139, 92, 246, 0.34));
      border-color: rgba(125, 211, 252, 0.62);
      color: #ffffff;
    }
    #voxelXrDock .xr-btn.primary:hover {
      background: linear-gradient(135deg, rgba(56, 189, 248, 0.48), rgba(139, 92, 246, 0.5));
    }
    #voxelXrDock .xr-btn.active {
      background: rgba(52, 211, 153, 0.22);
      border-color: rgba(52, 211, 153, 0.65);
      color: #bbf7d0;
    }
    #voxelXrDock .xr-sep {
      width: 1px;
      height: 18px;
      background: rgba(255, 255, 255, 0.14);
    }
    #voxelXrDock .xr-tag {
      font-size: 10.5px;
      font-weight: 700;
      letter-spacing: 0.06em;
      text-transform: uppercase;
      color: #7dd3fc;
      padding: 0 4px;
      white-space: nowrap;
    }
    #voxelXrToast {
      position: fixed;
      left: 50%;
      top: 18px;
      transform: translateX(-50%);
      z-index: 10000;
      padding: 8px 14px;
      border-radius: 999px;
      background: rgba(10, 14, 24, 0.9);
      border: 1px solid rgba(125, 211, 252, 0.4);
      color: #eef4ff;
      font: 500 12px/1.3 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      opacity: 0;
      pointer-events: none;
      transition: opacity 0.22s ease;
      max-width: 90vw;
      text-align: center;
    }
    #voxelXrToast.show { opacity: 1; }
    #voxelXrHelp {
      position: fixed;
      left: 50%;
      bottom: 72px;
      transform: translateX(-50%);
      z-index: 10001;
      width: min(490px, 92vw);
      padding: 16px 18px;
      border-radius: 14px;
      background: rgba(10, 14, 24, 0.94);
      border: 1px solid rgba(125, 211, 252, 0.35);
      box-shadow: 0 18px 48px rgba(0, 0, 0, 0.6);
      backdrop-filter: blur(16px);
      -webkit-backdrop-filter: blur(16px);
      font: 12px/1.55 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      color: #d6e2f5;
      display: none;
    }
    #voxelXrHelp.open { display: block; }
    #voxelXrHelp h4 { margin: 0 0 8px; font-size: 13.5px; color: #fff; }
    #voxelXrHelp ul { margin: 0; padding-left: 16px; }
    #voxelXrHelp li { margin-bottom: 5px; }
    #voxelXrHelp b { color: #7dd3fc; }
  `;
  document.head.appendChild(style);

  const dock = document.createElement('div');
  dock.id = 'voxelXrDock';
  dock.innerHTML = `
    <span class="xr-tag">WebXR</span>
    <button type="button" class="xr-btn primary" id="xrEnterBtn">🥽 Enter VR</button>
    <span class="xr-sep"></span>
    <button type="button" class="xr-btn" id="xrScaleBtn" title="Toggle Diorama tabletop scale vs 1:1 Explorer scale">Scale: Diorama</button>
    <button type="button" class="xr-btn" id="xrViewBtn" title="Cycle scenic camera viewpoints">View: Hero</button>
    <span class="xr-sep"></span>
    <button type="button" class="xr-btn" id="xrFlyBtn" title="Test first-person fly navigation on desktop (WASD + drag)">Fly Preview</button>
    <button type="button" class="xr-btn" id="xrStereoBtn" title="Preview side-by-side stereo rendering on desktop">Split Stereo</button>
    <button type="button" class="xr-btn" id="xrHelpBtn" title="VR & Vision Pro controls">?</button>
  `;
  document.body.appendChild(dock);

  const toast = document.createElement('div');
  toast.id = 'voxelXrToast';
  document.body.appendChild(toast);
  let toastTimer = 0;
  function showToast(msg, ms = 2600) {
    toast.textContent = msg;
    toast.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toast.classList.remove('show'), ms);
  }

  const help = document.createElement('div');
  help.id = 'voxelXrHelp';
  help.innerHTML = `
    <h4>🥽 WebXR Controls &amp; 3D In-VR Help (${adapter.label})</h4>
    <ul>
      <li><b>In-VR Help Panel:</b> Opens automatically on VR entry — look at any 3D button &amp; pinch (<b>Diorama / 1:1</b>, <b>Zoom − / +</b>, <b>Next View</b>, <b>Reset</b>, <b>Hide Help</b>). Reopen anytime via the floating lower <b>? Help</b> pill.</li>
      <li><b>3D Voxel Hands:</b> Shown live in VR when Safari's <b>WebXR Hand Input Module</b> flag is enabled (or controller/pinch rays otherwise).</li>
      <li><b>Zoom / Move (Vision Pro):</b> Two-hand pinch &amp; spread zooms smoothly · 1-hand pinch &amp; drag orbits/moves Diorama · Hold pinch in 1:1 to glide · Double-pinch toggles Diorama ↔ 1:1.</li>
      <li><b>Quest / PICO / Gamepad:</b> Left stick move/fly · Right stick turn &amp; height · <b>Grip + stick</b> (or L1/R1) zoom · <b>A/X</b> 1:1 · <b>B/Y</b> views · <b>Menu</b> help.</li>
    </ul>
  `;
  document.body.appendChild(help);

  const enterBtn = dock.querySelector('#xrEnterBtn');
  const scaleBtn = dock.querySelector('#xrScaleBtn');
  const viewBtn = dock.querySelector('#xrViewBtn');
  const flyBtn = dock.querySelector('#xrFlyBtn');
  const stereoBtn = dock.querySelector('#xrStereoBtn');
  const helpBtn = dock.querySelector('#xrHelpBtn');

  function syncDock() {
    if (xrSession) {
      enterBtn.textContent = 'Exit VR';
    } else if (xrSupported) {
      enterBtn.textContent = '🥽 Enter VR';
    } else if (location.protocol !== 'https:' && location.hostname !== 'localhost' && location.hostname !== '127.0.0.1') {
      enterBtn.textContent = '🔒 Needs HTTPS';
    } else {
      enterBtn.textContent = '🥽 Enter VR (No Headset)';
    }
    scaleBtn.textContent = scaleMode === 'diorama' ? 'Scale: Diorama' : 'Scale: 1:1 Explorer';
    scaleBtn.classList.toggle('active', scaleMode === 'explorer');
    viewBtn.textContent = `View: ${adapter.labels[shotIndex] || `View ${shotIndex + 1}`}`;
    flyBtn.classList.toggle('active', desktopFly && !stereoPreview);
    flyBtn.textContent = desktopFly && !stereoPreview ? 'Exit Fly' : 'Fly Preview';
    stereoBtn.classList.toggle('active', desktopFly && stereoPreview);
    stereoBtn.textContent = desktopFly && stereoPreview ? 'Exit Stereo' : 'Split Stereo';
  }

  enterBtn.addEventListener('click', enterVR);
  scaleBtn.addEventListener('click', toggleScale);
  viewBtn.addEventListener('click', nextShot);
  flyBtn.addEventListener('click', () => {
    if (desktopFly && !stereoPreview) stopDesktopFly();
    else startDesktopFly(false);
  });
  stereoBtn.addEventListener('click', () => {
    if (desktopFly && stereoPreview) stopDesktopFly();
    else startDesktopFly(true);
  });
  helpBtn.addEventListener('click', () => help.classList.toggle('open'));

  if (navigator.xr && typeof navigator.xr.isSessionSupported === 'function') {
    navigator.xr.isSessionSupported('immersive-vr').then((ok) => {
      xrSupported = !!ok;
      syncDock();
    }).catch(() => syncDock());
  } else {
    syncDock();
  }

  window.__VOXEL_XR__ = {
    ready: true,
    adapter: adapter.kind,
    enterVR,
    toggleScale,
    nextShot,
    zoomScale,
    toggleSpatialHelp,
    startDesktopFly,
    stopDesktopFly,
    getHelpCanvas: () => spatialHelp.canvas,
    getState: () => ({
      adapter: adapter.kind,
      scaleMode,
      shotIndex,
      presenting: Boolean(xrSession),
      desktopFly,
      stereoPreview,
      xrSupported,
      helpOpen: spatialHelp.state.open,
      origin: rig.origin.slice(),
      yaw: rig.yaw,
      voxelsPerMeter: rig.voxelsPerMeter,
    }),
  };
}

function renderFallbackNotice() {
  const bar = document.createElement('div');
  bar.style.cssText = 'position:fixed;left:50%;bottom:18px;transform:translateX(-50%);z-index:9999;padding:9px 14px;border-radius:999px;background:rgba(10,14,24,0.88);border:1px solid rgba(245,205,126,0.45);color:#fef3c7;font:600 12px/1.3 -apple-system,BlinkMacSystemFont,sans-serif;backdrop-filter:blur(10px);';
  bar.textContent = 'WebXR stereo hook unavailable for this custom scratch shader — use standard orbit controls or open a Voxel Forge / Three.js world.';
  document.body.appendChild(bar);
}

let attempts = 0;
function boot() {
  if (detectAdapter()) {
    initXR();
    return;
  }
  if (++attempts < 80) {
    setTimeout(boot, 50);
  } else {
    renderFallbackNotice();
  }
}
if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', () => setTimeout(boot, 30));
} else {
  setTimeout(boot, 30);
}
})();
