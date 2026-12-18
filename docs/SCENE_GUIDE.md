# Voxel Forge — Scene Authoring Guide

You are authoring ONE world for the **8-World Voxel Art Benchmark**. The renderer, controls, HUD, build system, preview and verification tools already exist and are tested. Your job is the art: write a single file `src/<scene-id>.js` (the file is concatenated after the shared engine and runs in the browser).

## Ground rules

- **Only write `src/<scene-id>.js`** and files under `.captures/agents/<scene-id>/`. Do not edit `src/engine.js`, `src/controls.js`, `src/frame.html`, `tools/*`, other scenes, `index.html`, `prompt.md`, `AGENTS.md`, or `README.md`. If you believe the engine has a bug, message `lead` instead of patching it.
- No external libraries, fonts, images or network access. Everything is procedural.
- The final HTML is assembled from `src/frame.html` + `src/engine.js` + `src/<scene-id>.js` + `src/controls.js`. It must work standalone.
- Read `<scene-id>/prompt.md` carefully and satisfy every noun in it, then go beyond.
- Keep it deterministic: `V.seed(n)` before procedural generation; no `Math.random()`, no `Date.now()` in build; animation must be a pure function of `t` (the time argument in seconds) and must look good at `t=0` and `t=2`.

## Commands

Run from the repo root (`/Users/ifioravanti/projects/world8astra64`). Use the bundled `.venv` Python.

```sh
# Build + render hero and 3 shot previews (also writes strip.jpg and metrics.json)
.venv/bin/python tools/preview.py <scene-id> --t 2.0
# Inspect the output with the read_image tool:
#   .captures/agents/<scene-id>/hero.png
#   .captures/agents/<scene-id>/strip.jpg
# Full interaction / offline / portrait / capture-mode verification (must pass):
.venv/bin/python tools/verify.py <scene-id>
```

`preview.py` exits non-zero if there are browser errors or blank frames. The rendered HTML is written to `<scene-id>/index.html` automatically; do not edit that file by hand.

## What to deliver

1. A visually stunning, dense, readable voxel world matching the prompt. Aim for **20,000–65,000 rendered cuboids** (the engine counts each instanced box, including scenery and animated boxes). Seek depth: terrain, layered architecture, props, foliage, particles, signage, lighting, atmosphere.
2. **4 carefully composed cameras**: `hero` (used on the contact sheet and video intro) and 3 `shots`. The film tool plays 14 s in 4 × 3.5 s segments: `hero` → `shots[0]` → `shots[1]` → `shots[2]`, paired with your 4 `features` captions:
   - feature 0 must be visible in `hero`
   - feature 1 must be visible in `shots[0]`
   - feature 2 must be visible in `shots[1]`
   - feature 3 must be visible in `shots[2]`
   Each camera should be a strong, unobstructed hero angle for what it shows; no camera inside geometry.
3. A short `subtitle` (≤ 90 chars) and 4 `features` (≤ 48 chars each) used in HUD, contact sheet and captions. Pick a signature `accent` hex color.
4. Live animation in `update(V, t)`: at least 2–3 moving elements appropriate to the scene (e.g. smoke, water, ships, flags, windmill, train, rain, steam, hover vehicles, fireflies, birds, lantern sway). Your water, sky clouds, sun shimmer and emissive glow already animate via the engine.
5. `.captures/agents/<scene-id>/timing.json` at the end:
   ```json
   {"scene":"<id>","started_at":"2026-12-14T22:20:00Z","finished_at":"2026-12-14T22:55:00Z","iterations":4,"reviewed_previews":["hero","strip"],"notes":"..."}
   ```

## Engine API (`V` is global)

Coordinates are right-handed, **Y is up**. Camera looks at target; yaw 0 looks from +Z toward the target; positive yaw moves the camera toward +X; pitch is degrees above horizontal.

### `V.setWorld(config)` — call exactly once at the end/top of your file

```js
V.setWorld({
  title: "Medieval Castle",
  subtitle: "A hillside fortress above a mirror moat.",
  accent: "#e9b56b",
  features: ["...feature 0..", "...1..", "...2..", "...3.."],
  seed: 101,
  hero:  [0, 10, 0, 100, 33, 9],       // [targetX, targetY, targetZ, distance, yawDeg, pitchDeg, optionalFov]
  shots: [
    [0, 8, 18, 38, 16, 9],             // feature 1
    [0, 22, -2, 48, 54, 22],           // feature 2 (may be more aerial)
    [0, 9, 0, 78, -42, 8],             // feature 3
  ],
  shotLabels: ["Hero", "Gatehouse", "Keep", "Alpine view"], // optional, 4 labels
  settings: { /* deep-merged over defaults, see below */ },
  build(V) { /* add all static geometry + register dynamic handles/groups */ },
  update(V, t, dt) { /* animate dynamic handles/groups from absolute time t */ },
});
```

`this` inside `build` and `update` is the same scene-owned object, so you can store handles on `this` (e.g. `this.flag = V.dyn(...)`). `build` runs before `update`; `update` is then called every frame with `t` (seconds). `dt` may be 0 in capture; use `t` for all animation.

### Geometry

- `V.box(x, y, z, w, h, d, color, opts?)` — static cuboid centered at `(x,y,z)` with full dimensions `(w,h,d)`.
  - `color`: `"#rrggbb"`, `"rrggbb"`, a **space-separated palette** `"#a #b #c"` (random choice per box), or an array `["#a","#b"]` (random choice). Deterministic via seeded RNG.
  - `opts`: `{ glow: 0..2.5, rot: [rx,ry,rz] degrees (Rx then Ry then Rz), group: <group>, visible: true }`.
  - Normal boxes: `glow` 0. Emissive windows/torches/neon: `glow` 0.8–2.2. Emissive boxes are not darkened by shadow; values > ~0.7 bloom.
- `V.line(x1,y1,z1,x2,y2,z2, thickness, color, opts?)` — oriented beam/rope segment from p1 to p2 (local Y aligns with the segment). Great for masts, branches, cables, rails, spokes, struts.
- `V.rope(x1,y1,z1,x2,y2,z2, sag, thickness, color, opts?)` — sagging catenary-ish rope made of line segments (`opts.segments` default 12, `opts.group` supported).
- `V.text(str, x, y, z, opts?)` — 5×7 pixel-font signage built from glowing boxes. `str` A–Z, 0–9, `. , - ! ' : / ? & + = _ * < > ( ) #` and space.
  - `opts`: `{ size: 0.5, thickness: 0.3, color: "#fff", glow: 1.4, plane: "xy"|"zy", align: "left"|"center"|"right", dir: 1|-1, gap: 1, fill: 0.94, group }`.
  - `plane:"xy"` reads along X, stands upright facing ±Z; `x` is the left/center/right edge, `y` is the **bottom** of the text, `z` is the wall plane. Use `dir:-1` when the sign faces the −Z direction so it reads correctly from that side.
  - `plane:"zy"` reads along Z, stands upright facing ±X; `x` is the wall plane, `y` bottom, `z` start. `dir:-1` for signs facing −X.
  - Always put text on a dark wall/billboard with `sz = thickness + 0.05` offset so it has contrast.
- `V.group({ x, y, z, rot, dynamic: true })` — transform group. Add boxes/lines/text with `{ group: g }` in **local coordinates** relative to the group origin. Static groups are baked once; **only `dynamic: true` groups can move**. In `update`, call `g.set({ x, y, z, rot: [rx, ry, rz], visible })`. Put the group origin at the pivot (e.g. windmill hub, ship waterline, train base, car center). Groups compose with child boxes' own `rot`/`group`.
- `V.dyn(x, y, z, w, h, d, color, opts?)` — dynamic individual box. Returns a handle; call `h.set({ x, y, z, w, h, d, color, glow, rot, visible })` in `update`. Accepts `opts.group` too. Use for particles: smoke puffs, fireflies, rain streaks, snow, embers, birds, flags, clouds, etc. Allocate a pool once in `build` (e.g. 60 smoke puffs, 140 rain drops, 80 fireflies), then reposition them in `update` with deterministic formulas of `t` and index.
  - Updating ~1,300 dynamic handles per frame is fine. Avoid thousands.
- Helpers: `V.rand(min, max)` (defaults 0..1) — seeded uniform random; `V.pick(array)`, `V.chance(p)`, `V.seed(n)`, `V.clamp(v,a,b)`, `V.lerp(a,b,t)`, `V.mix(colorA,colorB,t)`, `V.shade(color,factor)` (returns a linear RGB triple accepted by `V.box`), `V.palette(a,b,c...)`.

**Determinism note:** `V.rand` is only deterministic during `build` (seeded). Do **not** call `V.rand` inside `update` — use `t` and index-based math (`Math.sin(t*2 + i*1.7)`) instead. Palette strings are resolved once at `V.box` call time.

### Settings (all optional; defaults shown/described; deep-merged)

```js
settings: {
  fov: 38,
  exposure: 1.0,
  grade: { contrast: 1.035, saturation: 1.07 },
  vignette: 0.34,
  grain: 0.018,
  sun: { azimuth: -38, elevation: 36, color: "#fff0d2", intensity: 2.25 },
  // azimuth: 0 = sun in +Z (front from default camera), positive = toward +X; elevation 0..90
  sky: {
    zenith: "#3d74c4", horizon: "#ffd8b2", ground: "#d6a27e",
    sunColor: "#ffe4b8", sunSize: 0.03, sunGlow: 0.85,
    stars: 0,            // 0..1.5, use for night scenes
    clouds: 0,           // 0..0.8 soft procedural clouds
    cloudColor: "#ffffff", cloudSpeed: 0.004
  },
  ambient: { sky: "#a7c2ee", ground: "#786a58", intensity: 0.62 },
  fog: { color: null /* defaults to horizon */, density: 0.0026, start: 95, max: 0.82 },
  bloom: { strength: 0.55, threshold: 1.0, knee: 0.45, radius: 1.25 },
  shadow: { enabled: true, center: null, span: 0 /* auto from bounds */, strength: 0.88, resolution: 2048, bias: 0.0005, normalBias: 0.12, softness: 1.6 },
  water: null,           // set to an object to enable the planar water/reflection plane, e.g.:
  // water: { level: 0, deep: "#11455b", shallow: "#2ea9b8", reflect: true, alpha: 0.87, ripple: 0.55, spec: 1.3, reflectMix: 0.95 },
  camera: { minDist: 10, maxDist: 320, minPitch: 3, maxPitch: 86, autoOrbit: 1.35 },
  timeSpeed: 1.0,
  fxaa: true,
}
```

### Lighting / sky / camera craft

- **Sky visibility:** the top edge of the camera sees elevation `pitch - fov/2` above the horizon. To show sky in the hero, use e.g. `pitch 8–14` with `fov 44–48` (or lower pitch); to see a deep zenith color, give the sky some elevation (pitch 4–10, fov 46–50) or use a wider `fov`. Aerial shots (pitch 25–45) can hide the horizon — fill that frame with terrain/architecture.
- **Sky palette:** zenith should be deep/saturated (e.g. `#1c55ad` day, `#131c4a` dusk, `#070b1c` night); horizon warm (e.g. `#ffc28a`, `#ff9e6e`, `#ff6f91`). ACES tonemapping lifts/desaturates bright colors, so go a little deeper than you think. Haze/fog uses the horizon color.
- **Sun direction:** default sun is front-left-ish (`azimuth -38`, `elevation 36`), so shadows fall back-right, visible from the hero camera. For backlit drama set azimuth ~150–200 and a low elevation; for neon night set sun intensity 0.6–1.2 and rely on emissives/ambient.
- **Shadows:** auto bounds over all static boxes can get huge if you add distant mountains/clouds. For crisp shadows, set `shadow.center` to the main subject and `shadow.span` to about 1.1–1.4× the subject's half-extent (e.g. 55–85 for a town). If you see striping/acne, raise `normalBias` slightly (0.14–0.2) or `bias` (0.0008).
- **Glow:** windows 1.0–1.7, torches/campfires 1.6–2.4, neon signs 1.2–2.2, candles 1.0–1.5. White-hot cores look better with a saturated halo box behind them. Do not glow large surfaces (bloom washes out).
- **Voxel look:** combine mid-size structural boxes with 1–4 unit detail voxels. Avoid enormous single boxes for hero elements; build stepped, layered forms. Use color variation (`"#a #b #c"` palettes) on stone, foliage, soil, roofs. Add trim, trim shadows, railings, props, clutter. Avoid coplanar faces (z-fighting) — offset by ≥ 0.03.
- **Water:** put the plane at `water.level`; build shore/terrain around/above it. Reflections work for upright objects near the water; keep `alpha` 0.82–0.92 so shallow terrain reads through. `reflect:false` is cheaper and fine for dark neon puddles; for sea/harbor/moat keep reflections on. `ripple` 0.35–0.8; `spec` 0.8–1.8.
- **Text/signage:** back every sign with a dark box; glow 1.2–2.0; keep `size` 0.32–0.65 so it doesn't dominate. `V.text` is ideal for neon signs, inn names, harbor names, shop signs.

### Performance budget

- Static boxes: 20k–65k target (hard cap ~80k). Each box is 1 instance; 60k is fine. Prefer detail density near the camera and along silhouettes; you can use larger boxes for hidden/underwater/distant fill.
- Dynamic handles: ≤ ~1,500; group members inside dynamic groups count as dynamic too. Use one dynamic group for a whole moving assembly (ship, train, airship, windmill) instead of dozens of handles.
- Reflection doubles scene draw cost and shadow map adds a depth pass; both are fine on the M5/metal test machine at 30–60k boxes. Keep `shadow.resolution` 2048 (4096 only if needed).
- Build time should stay under ~2 s; page load under ~3 s.

## Scene-specific creative direction (read your prompt too!)

Each world should feel like a distinct, handcrafted miniature with a strong silhouette, a clear focal point, layered depth (foreground → subject → background), a signature palette and at least 2–3 animations. Avoid generic “boxes on a plane”; build a real place.

1. **medieval-castle** — A dramatic multi-tier hilltop castle: keep + corner towers with slate/terracotta conical roofs, crenellated curtain walls, gatehouse with portcullis, lowered drawbridge over a mirror moat, banners, torchlit windows, terraced autumn forest, distant snow peaks, maybe a waterfall feeding the moat. Rich stone palette, warm golden-hour glow.
2. **mediterranean-harbor** — A dense pastel cliffside town: stacked houses in whites/ochres/peach/terracotta, domed church + bell tower, winding stone staircases, arched quay, turquoise sea with sailboats and a striped lighthouse; cypress/palm accents. Bright airy sky, strong color harmony.
3. **floating-sky-island** — True 3D suspended island: grassy top, rocky underside with hanging roots/crystals, twin waterfalls pouring off the edge into clouds, ancient tower or windmill, blossom trees, rope bridge, docked steampunk airship with propellers/balloon; cloud sea below and drifting voxel clouds. Make the underside as interesting as the top.
4. **pirate-cove** — A hidden turquoise cove ringed by cliffs: detailed galleon (hull, masts, sails, rigging, cannons) moored at a wooden pier, palm-lined beach, treasure cave with glowing gold, clifftop watchtower/fort, campfire, rowboats, gulls. Warm sunset/dusk or bright tropical light.
5. **jungle-temple** — A stepped stone pyramid/temple half-swallowed by rainforest: serpent stairway, roof-comb shrine, carved glyphs, hanging vines, dense multi-layer canopy, twin waterfalls, glowing turquoise cenote, torchlit terraces, macaws/butterflies/fireflies. Humid green-gold atmosphere, mist.
6. **treehouse-village** — Enchanted forest with giant gnarled trees (not boxy: branches via `V.line`, massive roots, layered canopies), 3–4 cozy huts with glowing windows, swaying rope bridges, hanging lanterns, glowing mushrooms, winding stream, fireflies, purple/teal dusk palette.
7. **cyberpunk-alley** — Rain-slick neon canyon: stacked towers with fire escapes/pipes/AC units, dense vertical kanji-like or English neon signage (`V.text`), noodle shop with red lanterns/steam/awning/counter, tangled cables, wet reflective street (water plane or emissive puddles), rain streaks, steam vents, hovering cars, holographic billboards. Electric magenta/cyan/amber glow against deep blue.
8. **alpine-village** — Dusk snowbound valley: timber chalets with warm windows and snow-laden roofs, chimney smoke, pine forest, frozen river, arched stone viaduct with a tiny moving steam train (dynamic group), snowy peaks catching pink alpenglow, maybe a church spire and a snowman. Cozy warm-vs-cool contrast.

## Review loop (required)

1. `preview.py` → view `hero.png` and `strip.jpg` with `read_image`. Judge silhouette, framing, color, detail density, lighting, whether every prompt element reads.
2. Fix the biggest issue, rebuild/preview again. Repeat at least **3 quality passes** (more if needed). Don't settle for a first pass.
3. Run `verify.py <scene-id>` until PASS (zero errors, controls, offline, portrait, capture mode, HUD toggle).
4. Check the hero at full resolution for artifacts: floating objects, z-fighting, misplaced text, blown-out bloom, buried props, empty foreground, camera clipping.
5. Save `timing.json` and send a concise final report: what you built, voxel count, features, camera design, motion list, remaining weaknesses (if any), and elapsed time.

If something is genuinely blocked by the engine, message `lead` early with the exact error/behavior instead of working around it silently.
