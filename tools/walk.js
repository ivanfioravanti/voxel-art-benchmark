/* ============================================================================
   Voxel Art Benchmark — Universal First-Person Walk Runtime (tools/walk.js)
   Walk inside any voxel world right in the 3D Preview:
     - Voxel Forge (src/engine.js & archived fixed-engine/studio runs)
     - Voxel Animation (src-anim/engine.js)
     - Three.js scratch scenes (window.__XR_THREE__)
   Features grounded voxel physics, stair/ledge step-up, wall sliding, jumping,
   water wading, Walk <-> Fly toggle (F / double-tap Space), Pointer Lock or
   drag-to-look, scale presets (1:1 / Tiny / Giant), and parent postMessage API.
   ========================================================================== */
(() => {
'use strict';

if (window.__VOXEL_WALK_LOADED__) return;
const qs = new URLSearchParams(location.search);
if (qs.has('capture') || qs.get('xr') === '1' || qs.get('xr') === 'true') return;
window.__VOXEL_WALK_LOADED__ = true;

const RAD = Math.PI / 180;
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));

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

function camEyeFromSpherical(cam) {
  const yaw = (cam[4] || 0) * RAD;
  const pitch = (cam[5] || 20) * RAD;
  const d = cam[3] || 50;
  const cp = Math.cos(pitch), sp = Math.sin(pitch);
  return [
    (cam[0] || 0) + d * cp * Math.sin(yaw),
    (cam[1] || 0) + d * sp,
    (cam[2] || 0) + d * cp * Math.cos(yaw),
  ];
}

/* ------------------------------------------------ Spatial Hash Voxel Collider */
class SpatialBoxes {
  constructor(cellSize = 4) {
    this.cell = cellSize;
    this.boxes = []; // flat Float32Array chunks pushed as [minX, maxX, minY, maxY, minZ, maxZ]
    this.grid = new Map();
    this.min = [1e9, 1e9, 1e9];
    this.max = [-1e9, -1e9, -1e9];
  }

  addAABB(minX, maxX, minY, maxY, minZ, maxZ) {
    const sx = maxX - minX, sy = maxY - minY, sz = maxZ - minZ;
    if (sx <= 0.001 || sy <= 0.001 || sz <= 0.001) return;
    if (sx > 1500 || sy > 1500 || sz > 1500) return; // ignore giant skyboxes
    const idx = this.boxes.length;
    this.boxes.push([minX, maxX, minY, maxY, minZ, maxZ]);
    if (minX < this.min[0]) this.min[0] = minX;
    if (minY < this.min[1]) this.min[1] = minY;
    if (minZ < this.min[2]) this.min[2] = minZ;
    if (maxX > this.max[0]) this.max[0] = maxX;
    if (maxY > this.max[1]) this.max[1] = maxY;
    if (maxZ > this.max[2]) this.max[2] = maxZ;

    const c = this.cell;
    const gx0 = Math.floor(minX / c), gx1 = Math.floor(maxX / c);
    const gz0 = Math.floor(minZ / c), gz1 = Math.floor(maxZ / c);
    // Cap huge slabs so we don't blow up memory; huge slabs get stored in a separate list
    if ((gx1 - gx0 + 1) * (gz1 - gz0 + 1) > 400) {
      if (!this.large) this.large = [];
      this.large.push(idx);
      return;
    }
    for (let gx = gx0; gx <= gx1; gx++) {
      for (let gz = gz0; gz <= gz1; gz++) {
        const key = gx * 73856093 ^ gz * 19349663;
        let bucket = this.grid.get(key);
        if (!bucket) {
          bucket = [];
          this.grid.set(key, bucket);
        }
        bucket.push(idx);
      }
    }
  }

  static fromVoxelForge(staticBytes, staticCount) {
    const sp = new SpatialBoxes(4);
    if (!staticBytes || !staticCount) return sp;
    for (let i = 0; i < staticCount; i++) {
      const o = i * 14;
      const w = staticBytes[o + 3], h = staticBytes[o + 4], d = staticBytes[o + 5];
      if (w <= 0.001 || h <= 0.001 || d <= 0.001) continue;
      const px = staticBytes[o], py = staticBytes[o + 1], pz = staticBytes[o + 2];
      const qx = staticBytes[o + 10], qy = staticBytes[o + 11], qz = staticBytes[o + 12], qw = staticBytes[o + 13];
      // World-space AABB half-extents of oriented box
      const xx = qx * qx, yy = qy * qy, zz = qz * qz;
      const xy = qx * qy, xz = qx * qz, yz = qy * qz;
      const wx = qw * qx, wy = qw * qy, wz = qw * qz;
      const r00 = 1 - 2 * (yy + zz), r01 = 2 * (xy - wz),     r02 = 2 * (xz + wy);
      const r10 = 2 * (xy + wz),     r11 = 1 - 2 * (xx + zz), r12 = 2 * (yz - wx);
      const r20 = 2 * (xz - wy),     r21 = 2 * (yz + wx),     r22 = 1 - 2 * (xx + yy);
      const hx = 0.5 * (Math.abs(r00) * w + Math.abs(r01) * h + Math.abs(r02) * d);
      const hy = 0.5 * (Math.abs(r10) * w + Math.abs(r11) * h + Math.abs(r12) * d);
      const hz = 0.5 * (Math.abs(r20) * w + Math.abs(r21) * h + Math.abs(r22) * d);
      sp.addAABB(px - hx, px + hx, py - hy, py + hy, pz - hz, pz + hz);
    }
    return sp;
  }

  static fromVoxelAnim(fixedData, fixedCount, stride = 17) {
    const sp = new SpatialBoxes(4);
    if (!fixedData || !fixedCount) return sp;
    for (let i = 0; i < fixedCount; i++) {
      const o = i * stride;
      const cx = fixedData[o], cy = fixedData[o + 1], cz = fixedData[o + 2];
      const b0 = fixedData[o + 3], b1 = fixedData[o + 4],  b2 = fixedData[o + 5];
      const b3 = fixedData[o + 6], b4 = fixedData[o + 7],  b5 = fixedData[o + 8];
      const b6 = fixedData[o + 9], b7 = fixedData[o + 10], b8 = fixedData[o + 11];
      const hx = 0.5 * (Math.abs(b0) + Math.abs(b3) + Math.abs(b6));
      const hy = 0.5 * (Math.abs(b1) + Math.abs(b4) + Math.abs(b7));
      const hz = 0.5 * (Math.abs(b2) + Math.abs(b5) + Math.abs(b8));
      sp.addAABB(cx - hx, cx + hx, cy - hy, cy + hy, cz - hz, cz + hz);
    }
    return sp;
  }

  _visitCandidates(minX, maxX, minZ, maxZ, fn) {
    const c = this.cell;
    const gx0 = Math.floor(minX / c), gx1 = Math.floor(maxX / c);
    const gz0 = Math.floor(minZ / c), gz1 = Math.floor(maxZ / c);
    const boxes = this.boxes;
    if (this.large) {
      for (let i = 0; i < this.large.length; i++) {
        const b = boxes[this.large[i]];
        if (b[1] >= minX && b[0] <= maxX && b[5] >= minZ && b[4] <= maxZ) {
          if (fn(b) === false) return;
        }
      }
    }
    for (let gx = gx0; gx <= gx1; gx++) {
      for (let gz = gz0; gz <= gz1; gz++) {
        const bucket = this.grid.get(gx * 73856093 ^ gz * 19349663);
        if (!bucket) continue;
        for (let i = 0; i < bucket.length; i++) {
          const b = boxes[bucket[i]];
          if (b[1] >= minX && b[0] <= maxX && b[5] >= minZ && b[4] <= maxZ) {
            if (fn(b) === false) return;
          }
        }
      }
    }
  }

  sampleGround(x, z, footY, maxStep, radius) {
    let bestY = -1e9;
    const ceilLimit = footY + maxStep;
    this._visitCandidates(x - radius, x + radius, z - radius, z + radius, (b) => {
      const topY = b[3];
      if (topY <= ceilLimit && topY > bestY) {
        bestY = topY;
      }
    });
    return bestY > -1e8 ? bestY : null;
  }

  sampleHighestFloor(x, z, radius, minY = -1e9, maxY = 1e9) {
    let bestY = -1e9;
    this._visitCandidates(x - radius, x + radius, z - radius, z + radius, (b) => {
      const topY = b[3];
      if (topY >= minY && topY <= maxY && topY > bestY) {
        bestY = topY;
      }
    });
    return bestY > -1e8 ? bestY : null;
  }

  isBlocked(x, z, footY, stepHeight, eyeHeight, radius) {
    const low = footY + stepHeight;
    const high = footY + eyeHeight * 1.05;
    let blocked = false;
    this._visitCandidates(x - radius, x + radius, z - radius, z + radius, (b) => {
      if (b[3] > low && b[2] < high) {
        blocked = true;
        return false;
      }
    });
    return blocked;
  }

  getBounds() {
    if (!this.boxes.length) {
      return { min: [-20, 0, -20], max: [20, 20, 20], center: [0, 8, 0], radius: 30 };
    }
    const min = this.min.slice(), max = this.max.slice();
    return {
      min,
      max,
      center: [(min[0] + max[0]) * 0.5, (min[1] + max[1]) * 0.5, (min[2] + max[2]) * 0.5],
      radius: Math.hypot(max[0] - min[0], max[1] - min[1], max[2] - min[2]) * 0.5 + 2,
    };
  }
}

/* ------------------------------------------------ Engine Adapters */
function createVoxelForgeAdapter() {
  const w = window.world;
  if (!w || !w._xr || !String(w._xr.engine || '').startsWith('voxel-forge')) return null;
  const xr = w._xr;
  let spatial = null;
  function getSpatial() {
    if (!spatial) spatial = SpatialBoxes.fromVoxelForge(xr.staticBytes, xr.staticCount);
    return spatial;
  }
  const b = xr.bounds || w.bounds || { min: [-30, 0, -30], max: [30, 24, 30], center: [0, 8, 0], radius: 40 };
  const shots = [xr.hero || w.hero, ...(xr.shots || w.shots || [])].filter(Boolean);
  const labels = ['Hero', ...((w.meta && w.meta.shotLabels) || []).slice(1)];
  const waterLevel = typeof xr.waterLevel === 'number' ? xr.waterLevel : null;

  return {
    kind: 'voxel-forge',
    label: 'Voxel Forge',
    canvas: xr.canvas,
    bounds: b,
    waterLevel,
    shots,
    labels,
    getOrbitCam() {
      const st = typeof w.state === 'function' ? w.state() : null;
      return (st && (st.cam || st.goal)) || shots[0] || [b.center[0], b.center[1], b.center[2], b.radius * 1.4, 35, 25, 45];
    },
    togglePlay() {
      if (typeof w.setPlaying === 'function' && typeof w.state === 'function') {
        w.setPlaying(!w.state().live);
        return !!w.state().live;
      }
      return true;
    },
    setActive(on) {
      xr.setActive(on);
    },
    sampleGround(x, z, footY, maxStep, radius) {
      return getSpatial().sampleGround(x, z, footY, maxStep, radius);
    },
    sampleHighestFloor(x, z, radius, minY, maxY) {
      return getSpatial().sampleHighestFloor(x, z, radius, minY, maxY);
    },
    isBlocked(x, z, footY, stepHeight, eyeHeight, radius) {
      return getSpatial().isBlocked(x, z, footY, stepHeight, eyeHeight, radius);
    },
    hasCollider() {
      return getSpatial().boxes.length > 0;
    },
    renderFirstPerson(dt, eye, yaw, pitch, fovDeg) {
      xr.step(dt);
      xr.beginFrame();
      const cw = xr.canvas.width, ch = xr.canvas.height;
      const cp = Math.cos(pitch), sp = Math.sin(pitch);
      const cy = Math.cos(yaw), sy = Math.sin(yaw);
      const right = [cy, 0, -sy];
      const fwd = [-sy * cp, sp, -cy * cp];
      const up = [
        right[1] * fwd[2] - right[2] * fwd[1],
        right[2] * fwd[0] - right[0] * fwd[2],
        right[0] * fwd[1] - right[1] * fwd[0],
      ];
      const view = new Float32Array([
        right[0], up[0], -fwd[0], 0,
        right[1], up[1], -fwd[1], 0,
        right[2], up[2], -fwd[2], 0,
        -(right[0] * eye[0] + right[1] * eye[1] + right[2] * eye[2]),
        -(up[0] * eye[0] + up[1] * eye[1] + up[2] * eye[2]),
        (fwd[0] * eye[0] + fwd[1] * eye[1] + fwd[2] * eye[2]),
        1,
      ]);
      const aspect = cw / Math.max(1, ch);
      const fov = (fovDeg || 72) * RAD;
      const proj = m4Perspective(fov, aspect, 0.08, Math.max(900, (b.radius || 40) * 14));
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
        viewport: { x: 0, y: 0, width: cw, height: ch },
      });
    },
  };
}

function createVoxelAnimAdapter() {
  const w = window.world;
  if (!w || !w._walk || w._walk.engine !== 'voxel-anim') return null;
  const wk = w._walk;
  let spatial = null;
  function getSpatial() {
    if (!spatial) spatial = SpatialBoxes.fromVoxelAnim(wk.fixedData, wk.fixedCount, wk.stride || 17);
    return spatial;
  }
  const b = getSpatial().getBounds();
  const shots = [wk.hero || w.hero, ...(wk.shots || w.shots || [])].filter(Boolean);
  const labels = ['Hero', ...((wk.meta && wk.meta.shotLabels) || []).slice(1)];

  return {
    kind: 'voxel-anim',
    label: 'Voxel Animation',
    canvas: wk.canvas,
    bounds: b,
    waterLevel: null,
    shots,
    labels,
    getOrbitCam() {
      const st = typeof w.state === 'function' ? w.state() : null;
      return (st && (st.cam || st.goal)) || shots[0] || [b.center[0], b.center[1], b.center[2], b.radius * 1.4, 24, 14, 45];
    },
    togglePlay() {
      if (typeof w.setPlaying === 'function' && typeof w.state === 'function') {
        return !!w.setPlaying(!w.state().live);
      }
      return true;
    },
    setActive(on) {
      if (!on) wk.setFirstPerson(null);
    },
    sampleGround(x, z, footY, maxStep, radius) {
      return getSpatial().sampleGround(x, z, footY, maxStep, radius);
    },
    sampleHighestFloor(x, z, radius, minY, maxY) {
      return getSpatial().sampleHighestFloor(x, z, radius, minY, maxY);
    },
    isBlocked(x, z, footY, stepHeight, eyeHeight, radius) {
      return getSpatial().isBlocked(x, z, footY, stepHeight, eyeHeight, radius);
    },
    hasCollider() {
      return getSpatial().boxes.length > 0;
    },
    renderFirstPerson(_dt, eye, yaw, pitch, fovDeg) {
      wk.setFirstPerson({ eye, yaw, pitch, fov: fovDeg || 72 });
    },
  };
}

function createThreeAdapter() {
  const ctx = window.__XR_THREE__;
  if (!ctx || !ctx.THREE || !ctx.renderer || !ctx.scene || !ctx.camera) return null;
  const { THREE, renderer, scene, camera, controls, dome, views } = ctx;
  const meshes = [];
  const box = new THREE.Box3();
  scene.traverse(obj => {
    if (obj === dome || (dome && obj.parent === dome)) return;
    if (obj.isMesh && obj.visible && obj.geometry) {
      if (!obj.geometry.boundingBox) obj.geometry.computeBoundingBox();
      if (obj.geometry.boundingBox) {
        const bb = obj.geometry.boundingBox.clone().applyMatrix4(obj.matrixWorld);
        if (bb.getSize(new THREE.Vector3()).length() < 1500) {
          box.union(bb);
          meshes.push(obj);
        }
      }
    }
  });
  const cVec = new THREE.Vector3(), sVec = new THREE.Vector3();
  if (box.isEmpty()) {
    cVec.set(0, 8, 0);
    sVec.set(80, 30, 80);
  } else {
    box.getCenter(cVec);
    box.getSize(sVec);
  }
  const b = {
    min: box.isEmpty() ? [-40, 0, -40] : [box.min.x, box.min.y, box.min.z],
    max: box.isEmpty() ? [40, 30, 40] : [box.max.x, box.max.y, box.max.z],
    center: [cVec.x, cVec.y, cVec.z],
    radius: Math.max(15, sVec.length() * 0.5),
  };
  const raycaster = new THREE.Raycaster();
  const downDir = new THREE.Vector3(0, -1, 0);
  const rayOrig = new THREE.Vector3();
  let savedCam = null;

  const shotList = (Array.isArray(views) && views.length ? views : []).map(v => {
    const t = v.target || b.center;
    const p = v.pos || [b.center[0] + b.radius, b.center[1] + b.radius * 0.5, b.center[2] + b.radius];
    const dx = p[0] - t[0], dy = p[1] - t[1], dz = p[2] - t[2];
    const dist = Math.hypot(dx, dy, dz) || 30;
    const yaw = Math.atan2(dx, dz) / RAD;
    const pitch = Math.asin(clamp(dy / dist, -0.99, 0.99)) / RAD;
    return [t[0], t[1], t[2], dist, yaw, pitch, 50];
  });
  const labels = (Array.isArray(views) ? views : []).map((v, i) => v.name || `View ${i + 1}`);

  return {
    kind: 'three',
    label: 'Three.js',
    canvas: renderer.domElement,
    bounds: b,
    waterLevel: null,
    shots: shotList.length ? shotList : [[b.center[0], b.center[1], b.center[2], b.radius * 1.4, 35, 22, 50]],
    labels: labels.length ? labels : ['Hero'],
    getOrbitCam() {
      const t = controls && controls.target ? [controls.target.x, controls.target.y, controls.target.z] : b.center;
      const p = [camera.position.x, camera.position.y, camera.position.z];
      const dx = p[0] - t[0], dy = p[1] - t[1], dz = p[2] - t[2];
      const dist = Math.hypot(dx, dy, dz) || 30;
      return [t[0], t[1], t[2], dist, Math.atan2(dx, dz) / RAD, Math.asin(clamp(dy / dist, -0.99, 0.99)) / RAD, camera.fov || 50];
    },
    togglePlay() { return true; },
    setActive(on) {
      if (on) {
        if (ctx.stopTour) ctx.stopTour();
        savedCam = {
          pos: camera.position.clone(),
          quat: camera.quaternion.clone(),
          fov: camera.fov,
          near: camera.near,
          far: camera.far,
          ctrlEnabled: controls ? controls.enabled : null,
        };
        if (controls) controls.enabled = false;
        camera.fov = 72;
        camera.near = 0.08;
        camera.far = Math.max(camera.far || 500, b.radius * 14);
        camera.updateProjectionMatrix();
      } else if (savedCam) {
        camera.position.copy(savedCam.pos);
        camera.quaternion.copy(savedCam.quat);
        camera.fov = savedCam.fov;
        camera.near = savedCam.near;
        camera.far = savedCam.far;
        camera.updateProjectionMatrix();
        if (controls && savedCam.ctrlEnabled !== null) controls.enabled = savedCam.ctrlEnabled;
        savedCam = null;
      }
    },
    sampleGround(x, z, footY, maxStep) {
      if (!meshes.length) return null;
      rayOrig.set(x, footY + maxStep, z);
      raycaster.set(rayOrig, downDir);
      raycaster.near = 0;
      raycaster.far = maxStep + 180;
      const hits = raycaster.intersectObjects(meshes, false);
      return hits.length ? hits[0].point.y : null;
    },
    sampleHighestFloor(x, z, _r, minY = -1e9, maxY = 1e9) {
      if (!meshes.length) return null;
      rayOrig.set(x, Math.min(maxY, b.max[1] + 20), z);
      raycaster.set(rayOrig, downDir);
      raycaster.near = 0;
      raycaster.far = (b.max[1] - b.min[1]) + 60;
      const hits = raycaster.intersectObjects(meshes, false);
      for (let i = 0; i < hits.length; i++) {
        if (hits[i].point.y >= minY && hits[i].point.y <= maxY) return hits[i].point.y;
      }
      return null;
    },
    isBlocked() { return false; },
    hasCollider() { return meshes.length > 0; },
    renderFirstPerson(_dt, eye, yaw, pitch, fovDeg) {
      if (camera.fov !== (fovDeg || 72)) {
        camera.fov = fovDeg || 72;
        camera.updateProjectionMatrix();
      }
      camera.position.set(eye[0], eye[1], eye[2]);
      camera.rotation.order = 'YXZ';
      camera.rotation.set(pitch, yaw, 0);
    },
  };
}

function createBitmapAdapter() {
  const w = window.world;
  if (!w || !w._walk || w._walk.engine !== 'pixel-forge-hd2d') return null;
  const wk = w._walk;
  let spatial = null;
  function getSpatial() {
    if (!spatial) {
      spatial = new SpatialBoxes(4);
      const boxes = wk.colliderBoxes || [];
      for (let i = 0; i < boxes.length; i++) {
        const b = boxes[i];
        spatial.addAABB(b[0], b[1], b[2], b[3], b[4], b[5]);
      }
    }
    return spatial;
  }
  const b = wk.bounds || w.bounds || { min: [-24, 0, -24], max: [24, 24, 24], center: [0, 8, 0], radius: 36 };
  const shots = [wk.hero || w.hero, ...(wk.shots || w.shots || [])].filter(Boolean);
  const labels = ['Hero', ...((wk.meta && wk.meta.shotLabels) || []).slice(1)];
  const waterLevel = typeof wk.waterLevel === 'number' ? wk.waterLevel : null;

  return {
    kind: 'pixel-forge-hd2d',
    label: 'Pixel Forge HD-2D',
    canvas: wk.canvas,
    bounds: b,
    waterLevel,
    shots,
    labels,
    getOrbitCam() {
      const st = typeof w.state === 'function' ? w.state() : null;
      return (st && (st.cam || st.goal)) || shots[0] || [b.center[0], b.center[1], b.center[2], b.radius * 1.4, 32, 24, 42];
    },
    togglePlay() {
      if (typeof w.setPlaying === 'function' && typeof w.state === 'function') {
        return !!w.setPlaying(!w.state().live);
      }
      return true;
    },
    setActive(on) {
      if (!on) wk.setFirstPerson(null);
    },
    sampleGround(x, z, footY, maxStep, radius) {
      return getSpatial().sampleGround(x, z, footY, maxStep, radius);
    },
    sampleHighestFloor(x, z, radius, minY, maxY) {
      return getSpatial().sampleHighestFloor(x, z, radius, minY, maxY);
    },
    isBlocked(x, z, footY, stepHeight, eyeHeight, radius) {
      return getSpatial().isBlocked(x, z, footY, stepHeight, eyeHeight, radius);
    },
    hasCollider() {
      return getSpatial().boxes.length > 0;
    },
    renderFirstPerson(_dt, eye, yaw, pitch, fovDeg) {
      wk.setFirstPerson({ eye, yaw, pitch, fov: fovDeg || 72 });
    },
  };
}

function detectAdapter() {
  return createVoxelForgeAdapter() || createVoxelAnimAdapter() || createBitmapAdapter() || createThreeAdapter();
}

/* ------------------------------------------------ Main Walk Controller */
function initWalk(adapter) {
  const b = adapter.bounds || { min: [-30, 0, -30], max: [30, 24, 30], center: [0, 8, 0], radius: 40 };
  const worldR = Math.max(8, Number(b.radius) || 40);
  const baseEyeHeight = clamp(worldR * 0.044, 1.35, 3.0);

  const SCALES = [
    { id: 'normal', label: '1:1', mult: 1.0 },
    { id: 'tiny',   label: 'Tiny', mult: 0.52 },
    { id: 'giant',  label: 'Giant', mult: 1.9 },
  ];
  let scaleIdx = 0;

  let active = false;
  let flyMode = false;
  let rafId = 0;
  let lastT = 0;
  let pointerLocked = false;
  let dragLook = null;
  let lastSpaceDown = 0;
  let bobPhase = 0;
  let smoothEyeY = 0;
  let inWater = false;

  const player = {
    x: b.center[0],
    y: b.min[1], // feet Y
    z: b.center[2],
    vx: 0,
    vy: 0,
    vz: 0,
    yaw: 0,
    pitch: -0.05,
    onGround: false,
  };

  const keys = new Set();

  function dims() {
    const mult = SCALES[scaleIdx].mult;
    const eyeHeight = baseEyeHeight * mult;
    return {
      eyeHeight,
      radius: Math.max(0.28, eyeHeight * 0.24),
      stepHeight: Math.max(0.65, eyeHeight * 0.62),
      walkSpeed: Math.max(4.5, eyeHeight * 4.4),
      flySpeed: Math.max(9.0, eyeHeight * 7.2),
      jumpVel: Math.sqrt(2 * (eyeHeight * 11.5) * (eyeHeight * 1.15)),
      gravity: eyeHeight * 11.5,
    };
  }

  function postWalkState() {
    try {
      if (window.parent && window.parent !== window) {
        window.parent.postMessage({
          type: 'voxel-walk-state',
          active,
          flyMode,
          scale: SCALES[scaleIdx].id,
          supported: true,
          engine: adapter.kind,
        }, '*');
      }
    } catch (_) {}
  }

  function spawnNearCamera(cam) {
    const d = dims();
    const c = cam || adapter.getOrbitCam();
    const target = [c[0] || b.center[0], c[1] || b.center[1], c[2] || b.center[2]];
    const camEye = camEyeFromSpherical(c);
    // Pick a natural spot slightly back from the focal point along the camera ray so we stand facing the landmark
    const dx = camEye[0] - target[0];
    const dz = camEye[2] - target[2];
    const hLen = Math.hypot(dx, dz) || 1;
    const ux = dx / hLen, uz = dz / hLen;
    const startDist = clamp(Math.min(hLen * 0.42, worldR * 0.36), d.eyeHeight * 2.0, worldR * 0.55);
    const anchorX = target[0] + ux * startDist;
    const anchorZ = target[2] + uz * startDist;
    const waterY = adapter.waterLevel;
    const minSafeY = waterY !== null ? waterY - 0.15 : b.min[1] - 2;
    const maxSafeY = b.max[1] + 2;

    let best = null;
    if (adapter.hasCollider()) {
      const rings = [0, 1.8, 3.8, 6.5, 10, 14, 20, 28, worldR * 0.45, worldR * 0.65];
      outer: for (let rIdx = 0; rIdx < rings.length; rIdx++) {
        const rad = rings[rIdx];
        const steps = rad === 0 ? 1 : Math.min(20, Math.max(8, Math.round(rad * 1.6)));
        for (let s = 0; s < steps; s++) {
          const ang = (s / steps) * Math.PI * 2;
          const tx = anchorX + Math.cos(ang) * rad;
          const tz = anchorZ + Math.sin(ang) * rad;
          const floorY = adapter.sampleHighestFloor(tx, tz, d.radius, minSafeY, maxSafeY);
          if (floorY === null) continue;
          // Prefer surfaces that aren't right at the very top of a thin spire
          if (adapter.isBlocked(tx, tz, floorY + 0.05, d.stepHeight * 0.6, d.eyeHeight, d.radius)) continue;
          best = { x: tx, y: floorY, z: tz };
          break outer;
        }
      }
      // Fallback: check directly around world center
      if (!best) {
        const cy = adapter.sampleHighestFloor(b.center[0], b.center[2], d.radius, b.min[1] - 2, maxSafeY);
        if (cy !== null) best = { x: b.center[0], y: cy, z: b.center[2] };
      }
    }

    if (best) {
      player.x = best.x;
      player.y = best.y;
      player.z = best.z;
      player.onGround = true;
      flyMode = false;
    } else {
      player.x = anchorX;
      player.y = Math.max(b.min[1], target[1]);
      player.z = anchorZ;
      player.onGround = false;
      flyMode = true;
    }
    player.vx = player.vy = player.vz = 0;
    // Face the focal landmark
    const lookDx = target[0] - player.x;
    const lookDz = target[2] - player.z;
    const lookDy = (target[1] + d.eyeHeight * 0.4) - (player.y + d.eyeHeight);
    const lookH = Math.hypot(lookDx, lookDz) || 1;
    player.yaw = Math.atan2(-lookDx, -lookDz);
    player.pitch = clamp(Math.atan2(lookDy, lookH), -0.45, 0.55);
    smoothEyeY = player.y + d.eyeHeight;
    bobPhase = 0;
  }

  function stepPhysics(dt) {
    const d = dims();
    const sprint = keys.has('ShiftLeft') || keys.has('ShiftRight');
    const speed = (flyMode ? d.flySpeed : d.walkSpeed) * (sprint ? 2.15 : 1.0);

    let inFwd = 0, inStrafe = 0, inUp = 0;
    if (keys.has('KeyW') || keys.has('ArrowUp')) inFwd += 1;
    if (keys.has('KeyS') || keys.has('ArrowDown')) inFwd -= 1;
    if (keys.has('KeyD') || keys.has('ArrowRight')) inStrafe += 1;
    if (keys.has('KeyA') || keys.has('ArrowLeft')) inStrafe -= 1;
    if (flyMode) {
      if (keys.has('Space') || keys.has('KeyE')) inUp += 1;
      if (keys.has('KeyQ') || keys.has('KeyC')) inUp -= 1;
    }

    const cy = Math.cos(player.yaw), sy = Math.sin(player.yaw);
    const fwdX = -sy, fwdZ = -cy;
    const rightX = cy, rightZ = -sy;

    let wishX = fwdX * inFwd + rightX * inStrafe;
    let wishZ = fwdZ * inFwd + rightZ * inStrafe;
    const wishLen = Math.hypot(wishX, wishZ);
    if (wishLen > 1) { wishX /= wishLen; wishZ /= wishLen; }

    const accel = flyMode ? 12 : (player.onGround ? 18 : 6.5);
    const blend = 1 - Math.exp(-accel * dt);
    player.vx += (wishX * speed - player.vx) * blend;
    player.vz += (wishZ * speed - player.vz) * blend;

    if (flyMode) {
      const targetVy = inUp * speed * 0.85;
      player.vy += (targetVy - player.vy) * blend;
      player.x += player.vx * dt;
      player.y += player.vy * dt;
      player.z += player.vz * dt;
      player.onGround = false;
      inWater = false;
      smoothEyeY = player.y + d.eyeHeight;
      return;
    }

    // Horizontal move with gentle wall sliding
    const nx = player.x + player.vx * dt;
    const nz = player.z + player.vz * dt;
    const hasCol = adapter.hasCollider();
    if (!hasCol || !adapter.isBlocked(nx, nz, player.y, d.stepHeight, d.eyeHeight, d.radius)) {
      player.x = nx;
      player.z = nz;
    } else {
      if (!adapter.isBlocked(nx, player.z, player.y, d.stepHeight, d.eyeHeight, d.radius)) {
        player.x = nx;
        player.vz *= 0.25;
      } else if (!adapter.isBlocked(player.x, nz, player.y, d.stepHeight, d.eyeHeight, d.radius)) {
        player.z = nz;
        player.vx *= 0.25;
      } else {
        player.vx *= 0.2;
        player.vz *= 0.2;
      }
    }

    // Ground & water sampling
    const waterY = adapter.waterLevel;
    const groundY = hasCol ? adapter.sampleGround(player.x, player.z, player.y, d.stepHeight, d.radius) : null;
    const swimFloorY = waterY !== null ? waterY - d.eyeHeight * 0.42 : null;
    const effectiveFloor = (groundY !== null && swimFloorY !== null)
      ? Math.max(groundY, swimFloorY)
      : (groundY !== null ? groundY : swimFloorY);
    inWater = Boolean(waterY !== null && (player.y + d.eyeHeight * 0.45) <= waterY + 0.08 && (groundY === null || groundY < waterY - 0.1));

    // Gravity + jump
    if (inWater) {
      player.vy -= d.gravity * 0.25 * dt;
      player.vy *= Math.exp(-3.5 * dt);
      if (keys.has('Space')) player.vy = d.walkSpeed * 0.55;
    } else {
      player.vy -= d.gravity * dt;
    }
    player.y += player.vy * dt;

    if (effectiveFloor !== null && player.y <= effectiveFloor + 0.04 && player.vy <= 0.05) {
      player.y = effectiveFloor;
      player.vy = 0;
      player.onGround = true;
    } else if (effectiveFloor !== null && player.onGround && effectiveFloor <= player.y && (player.y - effectiveFloor) <= d.stepHeight * 0.75) {
      // Smoothly follow descending stairs / slopes without tiny hops
      player.y = effectiveFloor;
      player.vy = 0;
      player.onGround = true;
    } else {
      player.onGround = false;
    }

    // Safety net for floating islands / abyss edges: catch gracefully into Fly mode instead of falling forever
    if (player.y < b.min[1] - Math.max(14, worldR * 0.35)) {
      player.y = Math.max(b.min[1] + 2, b.center[1] - 2);
      player.vy = 0;
      flyMode = true;
      syncUI();
      postWalkState();
      showToast('Reached world edge — switched to Fly mode (press F to walk)');
    }

    // Smooth vertical camera easing (softens stair climbs) + subtle walk head-bob
    const horizSpeed = Math.hypot(player.vx, player.vz);
    if (player.onGround && !inWater && horizSpeed > 0.35) {
      bobPhase += dt * (sprint ? 11.5 : 8.2) * clamp(horizSpeed / d.walkSpeed, 0.3, 1.6);
    } else {
      bobPhase *= Math.exp(-6 * dt);
    }
    const targetEyeY = player.y + d.eyeHeight + (player.onGround && !inWater ? Math.sin(bobPhase) * d.eyeHeight * 0.022 : 0);
    smoothEyeY += (targetEyeY - smoothEyeY) * (1 - Math.exp(-16 * dt));
  }

  function tick(now) {
    if (!active) return;
    const dt = lastT ? Math.min(0.08, Math.max(0.001, (now - lastT) / 1000)) : 1 / 60;
    lastT = now;
    stepPhysics(dt);
    const eye = [player.x, smoothEyeY, player.z];
    adapter.renderFirstPerson(dt, eye, player.yaw, player.pitch, 72);
    rafId = requestAnimationFrame(tick);
  }

  function enterWalk(camOverride = null) {
    if (active) return;
    active = true;
    keys.clear();
    dragLook = null;
    spawnNearCamera(camOverride);
    adapter.setActive(true);
    document.body.classList.add('voxel-walking');
    lastT = 0;
    rafId = requestAnimationFrame(tick);
    try { adapter.canvas.focus({ preventScroll: true }); } catch (_) {}
    syncUI();
    postWalkState();
    showToast(flyMode
      ? 'Walk / Fly Mode · WASD move · Drag or Click canvas to look · F toggle gravity · Esc exit'
      : 'Walk Mode · WASD walk · Drag or Click to look · Space jump · F fly · Esc exit', 3400);
  }

  function exitWalk() {
    if (!active) return;
    active = false;
    keys.clear();
    dragLook = null;
    if (rafId) cancelAnimationFrame(rafId);
    rafId = 0;
    if (document.pointerLockElement === adapter.canvas && document.exitPointerLock) {
      try { document.exitPointerLock(); } catch (_) {}
    }
    document.body.classList.remove('voxel-walking', 'voxel-walk-locked');
    adapter.setActive(false);
    syncUI();
    postWalkState();
  }

  function toggleFly() {
    if (!active) return;
    flyMode = !flyMode;
    player.vy = 0;
    syncUI();
    postWalkState();
    showToast(flyMode ? 'Fly Mode · WASD + E/Q up/down · Shift boost' : 'Walk Mode · Gravity ON · Space jump');
  }

  function cycleScale() {
    scaleIdx = (scaleIdx + 1) % SCALES.length;
    const d = dims();
    smoothEyeY = player.y + d.eyeHeight;
    syncUI();
    postWalkState();
    showToast(`Scale: ${SCALES[scaleIdx].label} (eye height ${d.eyeHeight.toFixed(1)} voxels)`);
  }

  /* ------------------------------------------------ Input Handling */
  document.addEventListener('pointerlockchange', () => {
    pointerLocked = document.pointerLockElement === adapter.canvas;
    document.body.classList.toggle('voxel-walk-locked', active && pointerLocked);
    syncUI();
  });

  adapter.canvas.addEventListener('pointerdown', (e) => {
    if (!active) return;
    e.stopImmediatePropagation();
    e.preventDefault();
    try { adapter.canvas.focus({ preventScroll: true }); } catch (_) {}
    dragLook = { x: e.clientX, y: e.clientY, moved: 0, pointerId: e.pointerId };
    try { adapter.canvas.setPointerCapture(e.pointerId); } catch (_) {}
  }, true);

  adapter.canvas.addEventListener('pointermove', (e) => {
    if (!active) return;
    if (pointerLocked) {
      e.stopImmediatePropagation();
      player.yaw -= (e.movementX || 0) * 0.0024;
      player.pitch = clamp(player.pitch - (e.movementY || 0) * 0.0022, -1.42, 1.42);
      return;
    }
    if (!dragLook) return;
    e.stopImmediatePropagation();
    const dx = e.clientX - dragLook.x;
    const dy = e.clientY - dragLook.y;
    dragLook.moved += Math.hypot(dx, dy);
    dragLook.x = e.clientX;
    dragLook.y = e.clientY;
    player.yaw -= dx * 0.0042;
    player.pitch = clamp(player.pitch - dy * 0.0038, -1.42, 1.42);
  }, true);

  function endDrag(e) {
    if (!active) return;
    if (dragLook) {
      const wasQuickClick = dragLook.moved < 5 && !pointerLocked && e.button === 0 && e.pointerType === 'mouse';
      try { adapter.canvas.releasePointerCapture(dragLook.pointerId); } catch (_) {}
      dragLook = null;
      if (wasQuickClick && adapter.canvas.requestPointerLock) {
        try { adapter.canvas.requestPointerLock(); } catch (_) {}
      }
    }
  }
  adapter.canvas.addEventListener('pointerup', endDrag, true);
  adapter.canvas.addEventListener('pointercancel', endDrag, true);

  adapter.canvas.addEventListener('wheel', (e) => {
    if (!active) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    if (e.deltaY > 12) {
      scaleIdx = Math.min(SCALES.length - 1, scaleIdx + 1);
      syncUI();
    } else if (e.deltaY < -12) {
      scaleIdx = Math.max(0, scaleIdx - 1);
      syncUI();
    }
  }, { capture: true, passive: false });

  window.addEventListener('keydown', (e) => {
    if (!active) return;
    const c = e.code;
    if (['KeyW', 'KeyA', 'KeyS', 'KeyD', 'KeyQ', 'KeyE', 'KeyC', 'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'ShiftLeft', 'ShiftRight'].includes(c)) {
      keys.add(c);
      e.preventDefault();
      e.stopImmediatePropagation();
      return;
    }
    if (c === 'Space') {
      e.preventDefault();
      e.stopImmediatePropagation();
      if (!e.repeat) {
        const now = performance.now();
        if (now - lastSpaceDown < 300) {
          lastSpaceDown = 0;
          toggleFly();
          return;
        }
        lastSpaceDown = now;
        if (!flyMode && player.onGround) {
          player.vy = dims().jumpVel;
          player.onGround = false;
        }
      }
      keys.add(c);
      return;
    }
    if (c === 'KeyF') {
      e.preventDefault();
      e.stopImmediatePropagation();
      toggleFly();
    } else if (c === 'Tab') {
      e.preventDefault();
      e.stopImmediatePropagation();
      cycleScale();
    } else if (c === 'KeyR') {
      e.preventDefault();
      e.stopImmediatePropagation();
      spawnNearCamera(adapter.shots[0]);
      syncUI();
      showToast('Respawned near Hero view');
    } else if (c === 'KeyP') {
      e.preventDefault();
      e.stopImmediatePropagation();
      const playing = adapter.togglePlay();
      showToast(playing ? 'Animation resumed' : 'Animation paused (walk around frozen moment!)');
    } else if (/^Digit[1-9]$/.test(c)) {
      const idx = Number(c.slice(-1)) - 1;
      if (adapter.shots[idx]) {
        e.preventDefault();
        e.stopImmediatePropagation();
        spawnNearCamera(adapter.shots[idx]);
        syncUI();
        showToast(`Dropped near ${adapter.labels[idx] || `View ${idx + 1}`}`);
      }
    } else if (c === 'Escape') {
      e.preventDefault();
      e.stopImmediatePropagation();
      if (pointerLocked && document.exitPointerLock) {
        try { document.exitPointerLock(); } catch (_) {}
      } else {
        exitWalk();
      }
    }
  }, true);

  window.addEventListener('keyup', (e) => {
    keys.delete(e.code);
  }, true);

  window.addEventListener('blur', () => {
    keys.clear();
    dragLook = null;
  });

  window.addEventListener('message', (ev) => {
    const msg = ev && ev.data;
    if (!msg || typeof msg !== 'object') return;
    if (msg.type === 'voxel-walk-enter') enterWalk();
    else if (msg.type === 'voxel-walk-exit') exitWalk();
    else if (msg.type === 'voxel-walk-toggle') (active ? exitWalk() : enterWalk());
    else if (msg.type === 'voxel-walk-fly') { if (active) toggleFly(); }
    else if (msg.type === 'voxel-walk-query') postWalkState();
  });

  /* ------------------------------------------------ In-Scene UI */
  const style = document.createElement('style');
  style.textContent = `
    body.voxel-walking #hud {
      opacity: 0 !important;
      pointer-events: none !important;
    }
    body.voxel-walking #stage {
      cursor: crosshair !important;
    }
    body.voxel-walk-locked #stage {
      cursor: none !important;
    }
    #voxelWalkReticle {
      display: none;
      position: fixed;
      left: 50%;
      top: 50%;
      width: 6px;
      height: 6px;
      margin: -3px 0 0 -3px;
      border-radius: 50%;
      background: rgba(255, 255, 255, 0.85);
      box-shadow: 0 0 0 1.5px rgba(7, 11, 20, 0.65);
      z-index: 9990;
      pointer-events: none;
    }
    body.voxel-walk-locked #voxelWalkReticle {
      display: block;
    }
    #voxelWalkFab {
      position: fixed;
      right: 18px;
      top: 18px;
      z-index: 9991;
      appearance: none;
      border: 1px solid rgba(56, 189, 248, 0.55);
      border-radius: 999px;
      background: rgba(10, 16, 28, 0.78);
      backdrop-filter: blur(12px);
      -webkit-backdrop-filter: blur(12px);
      color: #e0f2fe;
      font: 600 12px/1 -apple-system, BlinkMacSystemFont, "Segoe UI", Inter, sans-serif;
      padding: 8px 13px;
      cursor: pointer;
      box-shadow: 0 8px 24px rgba(0, 0, 0, 0.42);
      transition: background 0.15s, border-color 0.15s, opacity 0.25s;
    }
    #voxelWalkFab:hover {
      background: rgba(56, 189, 248, 0.24);
      border-color: rgba(125, 211, 252, 0.85);
      color: #fff;
    }
    body.hide-hud #voxelWalkFab,
    body.capture #voxelWalkFab,
    body.voxel-walking #voxelWalkFab {
      display: none !important;
    }
    .voxel-walk-hud-pill {
      border-color: rgba(56, 189, 248, 0.55) !important;
      background: rgba(14, 34, 56, 0.62) !important;
      color: #bae6fd !important;
    }
    .voxel-walk-hud-pill:hover {
      background: rgba(56, 189, 248, 0.28) !important;
      border-color: rgba(125, 211, 252, 0.85) !important;
      color: #fff !important;
    }
    #voxelWalkBar {
      display: none;
      position: fixed;
      left: 50%;
      bottom: 14px;
      transform: translateX(-50%);
      z-index: 9992;
      align-items: center;
      gap: 6px;
      padding: 6px 10px;
      border-radius: 999px;
      background: rgba(9, 14, 24, 0.86);
      border: 1px solid rgba(56, 189, 248, 0.42);
      box-shadow: 0 12px 34px rgba(0, 0, 0, 0.55);
      backdrop-filter: blur(14px);
      -webkit-backdrop-filter: blur(14px);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Inter, sans-serif;
      color: #eef4ff;
      max-width: 96vw;
      overflow-x: auto;
      white-space: nowrap;
    }
    body.voxel-walking #voxelWalkBar {
      display: flex;
    }
    #voxelWalkBar .vw-btn {
      appearance: none;
      border: 1px solid rgba(255, 255, 255, 0.16);
      background: rgba(255, 255, 255, 0.06);
      color: #e6eefc;
      font: 600 11.5px/1 inherit;
      padding: 6px 11px;
      border-radius: 999px;
      cursor: pointer;
      white-space: nowrap;
      transition: background 0.14s, border-color 0.14s, color 0.14s;
    }
    #voxelWalkBar .vw-btn:hover {
      background: rgba(255, 255, 255, 0.15);
      border-color: rgba(255, 255, 255, 0.35);
    }
    #voxelWalkBar .vw-btn.active {
      background: rgba(52, 211, 153, 0.22);
      border-color: rgba(52, 211, 153, 0.65);
      color: #bbf7d0;
    }
    #voxelWalkBar .vw-btn.danger {
      background: rgba(251, 113, 133, 0.16);
      border-color: rgba(251, 113, 133, 0.48);
      color: #fecdd3;
    }
    #voxelWalkBar .vw-btn.danger:hover {
      background: rgba(251, 113, 133, 0.28);
    }
    #voxelWalkBar .vw-hint {
      font-size: 11px;
      color: rgba(186, 204, 228, 0.88);
      padding: 0 5px;
    }
    #voxelWalkBar .vw-hint b {
      color: #7dd3fc;
      font-weight: 650;
    }
    #voxelWalkToast {
      position: fixed;
      left: 50%;
      top: 16px;
      transform: translateX(-50%);
      z-index: 9995;
      padding: 7px 14px;
      border-radius: 999px;
      background: rgba(9, 14, 24, 0.9);
      border: 1px solid rgba(56, 189, 248, 0.42);
      color: #eef4ff;
      font: 500 12px/1.3 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      opacity: 0;
      pointer-events: none;
      transition: opacity 0.22s ease;
      max-width: 92vw;
      text-align: center;
    }
    #voxelWalkToast.show { opacity: 1; }
  `;
  document.head.appendChild(style);

  const reticle = document.createElement('div');
  reticle.id = 'voxelWalkReticle';
  document.body.appendChild(reticle);

  const toast = document.createElement('div');
  toast.id = 'voxelWalkToast';
  document.body.appendChild(toast);
  let toastTimer = 0;
  function showToast(msg, ms = 2400) {
    toast.textContent = msg;
    toast.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toast.classList.remove('show'), ms);
  }

  // Integrate Walk entry button cleanly into existing HUD if present, otherwise float top-right
  const vfActions = document.getElementById('actions');
  const animNav = document.querySelector('#hud nav');
  let inlineEntryBtn = null;
  if (vfActions) {
    inlineEntryBtn = document.createElement('button');
    inlineEntryBtn.type = 'button';
    inlineEntryBtn.className = 'pill voxel-walk-hud-pill';
    inlineEntryBtn.id = 'voxelWalkHudBtn';
    inlineEntryBtn.textContent = '🚶 Walk';
    inlineEntryBtn.title = 'Walk inside this voxel world in first person (WASD + mouse look + Space jump)';
    inlineEntryBtn.addEventListener('click', () => { inlineEntryBtn.blur(); enterWalk(); });
    vfActions.insertBefore(inlineEntryBtn, vfActions.firstChild);
  } else if (animNav) {
    inlineEntryBtn = document.createElement('button');
    inlineEntryBtn.type = 'button';
    inlineEntryBtn.id = 'voxelWalkHudBtn';
    inlineEntryBtn.title = 'Walk inside this voxel animation (WASD + mouse look + Space jump)';
    inlineEntryBtn.setAttribute('aria-label', 'Walk inside scene');
    inlineEntryBtn.style.cssText = 'width:auto;padding:0 10px;font-size:12px;font-weight:700;color:#7dd3fc;gap:4px;';
    inlineEntryBtn.textContent = '🚶 Walk';
    inlineEntryBtn.addEventListener('click', () => { inlineEntryBtn.blur(); enterWalk(); });
    const hideEl = document.getElementById('hide');
    if (hideEl && hideEl.parentNode === animNav) animNav.insertBefore(inlineEntryBtn, hideEl);
    else animNav.appendChild(inlineEntryBtn);
  } else {
    const fab = document.createElement('button');
    fab.type = 'button';
    fab.id = 'voxelWalkFab';
    fab.textContent = '🚶 Walk Inside';
    fab.title = 'Walk inside this voxel world in first person (WASD + mouse look + Space jump)';
    fab.addEventListener('click', () => { fab.blur(); enterWalk(); });
    document.body.appendChild(fab);
  }

  const bar = document.createElement('div');
  bar.id = 'voxelWalkBar';
  bar.innerHTML = `
    <button type="button" class="vw-btn active" id="vwModeBtn" title="Toggle Walk (gravity) vs Fly (F or double-tap Space)">🚶 Walk</button>
    <button type="button" class="vw-btn" id="vwScaleBtn" title="Cycle explorer size: 1:1 / Tiny / Giant (Tab)">Scale: 1:1</button>
    <button type="button" class="vw-btn" id="vwRespawnBtn" title="Respawn on ground near Hero view (R)">↺ Spawn</button>
    <span class="vw-hint" id="vwHint"><b>WASD</b> move · <b>Click/Drag</b> look · <b>Space</b> jump · <b>F</b> fly · <b>Esc</b> exit</span>
    <button type="button" class="vw-btn danger" id="vwExitBtn" title="Exit Walk Mode back to Orbit view (Esc)">✕ Exit</button>
  `;
  document.body.appendChild(bar);

  const vwModeBtn = bar.querySelector('#vwModeBtn');
  const vwScaleBtn = bar.querySelector('#vwScaleBtn');
  const vwRespawnBtn = bar.querySelector('#vwRespawnBtn');
  const vwHint = bar.querySelector('#vwHint');
  const vwExitBtn = bar.querySelector('#vwExitBtn');

  vwModeBtn.addEventListener('click', () => { vwModeBtn.blur(); toggleFly(); });
  vwScaleBtn.addEventListener('click', () => { vwScaleBtn.blur(); cycleScale(); });
  vwRespawnBtn.addEventListener('click', () => {
    vwRespawnBtn.blur();
    spawnNearCamera(adapter.shots[0]);
    syncUI();
    showToast('Respawned near Hero view');
  });
  vwExitBtn.addEventListener('click', () => { vwExitBtn.blur(); exitWalk(); });

  function syncUI() {
    vwModeBtn.textContent = flyMode ? '🕊 Fly' : '🚶 Walk';
    vwModeBtn.classList.toggle('active', !flyMode);
    vwScaleBtn.textContent = `Scale: ${SCALES[scaleIdx].label}`;
    if (flyMode) {
      vwHint.innerHTML = '<b>WASD</b> fly · <b>E/Q</b> up/down · <b>Shift</b> boost · <b>F</b> walk · <b>Esc</b> exit';
    } else if (pointerLocked) {
      vwHint.innerHTML = '<b>WASD</b> walk · <b>Mouse</b> look · <b>Space</b> jump · <b>Shift</b> sprint · <b>F</b> fly · <b>Esc</b> unlock';
    } else {
      vwHint.innerHTML = '<b>WASD</b> walk · <b>Click/Drag</b> look · <b>Space</b> jump · <b>F</b> fly · <b>Esc</b> exit';
    }
  }
  syncUI();

  window.__VOXEL_WALK__ = {
    ready: true,
    engine: adapter.kind,
    enter: enterWalk,
    exit: exitWalk,
    toggle: () => (active ? exitWalk() : enterWalk()),
    toggleFly,
    cycleScale,
    respawn: () => spawnNearCamera(adapter.shots[0]),
    getState: () => ({
      active,
      flyMode,
      scale: SCALES[scaleIdx].id,
      engine: adapter.kind,
      pos: [player.x, player.y, player.z],
      yaw: player.yaw,
      pitch: player.pitch,
      onGround: player.onGround,
      inWater,
    }),
  };

  postWalkState();
  if (qs.get('walk') === '1' || qs.get('walk') === 'true') {
    setTimeout(() => enterWalk(), 80);
  }
}

let tries = 0;
function boot() {
  const adapter = detectAdapter();
  if (adapter) {
    initWalk(adapter);
    return;
  }
  if (++tries < 80) setTimeout(boot, 50);
}
if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', () => setTimeout(boot, 40));
} else {
  setTimeout(boot, 40);
}
})();
