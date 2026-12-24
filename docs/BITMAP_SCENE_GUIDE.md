# Pixel Forge HD-2D — Bitmap World Authoring Guide

This guide documents the locked HD-2D / 2.5D pixel-art WebGL 2 renderer in `src/engine.js` (copied from `src-bitmap/`).
Your job is to author `src/<world-id>.js` using the global **`B`** API to create a lush, tactile, *Octopath Traveler*-inspired 3D diorama built entirely from **procedural pixel-art bitmaps**, crisp nearest-neighbor tiled surfaces, alpha-cutout animated sprites, sculpted terrain, pitched roofs, dynamic lights, and atmospheric effects.

Do **not** edit `src/engine.js`, `src/controls.js`, or `src/frame.html`.

---

## Minimal Scene Skeleton

```js
B.setWorld({
  title: "Medieval Castle",
  subtitle: "Sunlit pixel-art keep above a misty river gorge",
  seed: 101,
  hero: [0, 7, 0, 44, 34, 24, 42],
  shots: [
    [0, 5, 4, 24, -18, 16, 44],   // Close detail
    [0, 8, 0, 62, 145, 34, 40],   // Rear vista
    [0, 4, 0, 72, 18, 56, 38],    // Aerial overview
  ],
  shotLabels: ["Hero", "Courtyard", "Rear Vista", "Aerial"],
  settings: {
    texelsPerUnit: 8,
    exposure: 1.08,
    sky: { zenith: "#1c3d72", horizon: "#e2a472", sunDir: [0.6, 0.48, 0.62], clouds: 0.42 },
    light: { sun: "#ffe2b0", sunIntensity: 2.35, ambientSky: "#7498cc", ambientGround: "#3b2e26" },
    fog: { color: "#d5a07a", density: 0.0022, start: 38, max: 0.5 },
    bloom: { strength: 0.3, threshold: 0.9, radius: 1.2 },
    grade: { contrast: 1.06, saturation: 1.14, vignette: 0.22, tiltShift: 0.28 },
    water: { level: 0.2, color: "#2d7c98", deepColor: "#143c56", alpha: 0.84 },
  },
  build(B) {
    // 1. Paint procedural pixel-art tiles & animated sprites
    // 2. Build terrain, blocks, roofs, cards, billboards, lights & particles
  },
  update(B, t, dt) {
    // Optional: animate B.group() transforms (airships, boats, windmills, trains)
  },
});
```

---

## 1. Procedural Pixel-Art Bitmaps (`B.bitmap`, `B.tile`, `B.sprite`)

All textures are uploaded with **`gl.NEAREST`** filtering for razor-sharp pixel art. Every pixel also has a dedicated **emissive glow channel** (`px.emissive(...)` or `glowChars`) so glowing windows, lanterns, neon kanji, runes, and torch flames bloom automatically!

### `B.tile(name, w, h, (px, w, h) => { ... })` / `B.bitmap(name, w, h, fn, opts)`
Creates a named pixel buffer (`w × h`, typically `16×16`, `32×32`, or `64×64`). Inside `fn(px, w, h)`:
- `px.fill(hex, glow?)` — fill whole bitmap
- `px.set(x, y, hex, alpha?, glow?)` — plot one pixel
- `px.rect(x, y, w, h, hex, glow?)` / `px.outline(x, y, w, h, hex, glow?)`
- `px.line(x0, y0, x1, y1, hex, glow?)`
- `px.circle(cx, cy, r, hex, glow?)` / `px.ellipse(cx, cy, rx, ry, hex, glow?)`
- `px.dither(x, y, w, h, hexA, hexB, density)` — crisp 4×4 Bayer dithering
- `px.gradient(x, y, w, h, hexTop, hexBot, bands)` — pixel-art color-banded gradient
- `px.noise(x, y, w, h, palette, density)` — scatter speckled pixel detail (`palette` = space-separated hex string or array)
- `px.bricks(x, y, w, h, palette, mortarHex, bw, bh)` — highlighted & shaded masonry courses
- `px.planks(x, y, w, h, palette, seamHex, plankW, horizontal)` — wood planks with grain seams
- `px.shingles(x, y, w, h, palette, shadowHex, sw, sh)` — overlapping roof tiles
- `px.windowGrid(x, y, w, h, cols, rows, frameHex, glassHex, litHex, litChance)` — architectural window grid with automatic warm emissive lit panes
- `px.archWindow(x, y, w, h, frameHex, glassHex, glowVal)` — arched castle/cathedral window with emissive glow
- `px.stamp(asciiRows, paletteMap, ox, oy, glowChars)` — draw ASCII pixel art onto a tile (e.g., glowing windows on a wall)
- `px.emissive(x, y, w, h, strength)` — mark a rectangular pixel region as self-illuminated (`0..1`)
- `px.addOutline(hex)` — add a 1px crisp silhouette outline around opaque pixels

### `B.sprite(name, rowsOrFrames, palette, opts)`
Defines a transparent alpha-cutout pixel-art sprite (single frame or multi-frame animation!):
```js
B.sprite("pine", [
  "......gg......",
  ".....gGGg.....",
  "....gGGGGg....",
  "...gGGgGGGg...",
  "..gGGGGgGGGg..",
  "....gGGGGg....",
  "...gGGGGGGg...",
  "..gGGGgGGGGg..",
  ".gGGGGGGGGGGg.",
  "......bb......",
  "......bB......",
  "......bb......",
], { g: "#234a36", G: "#3a724d", b: "#4b3222", B: "#6b472f" }, { outline: "#121b18" });

// Multi-frame animated sprite (e.g., flickering torch or villager):
B.sprite("torch", [
  [ "..Y..", ".OYO.", "..o..", "..b..", "..b.." ],
  [ ".Y...", ".OYO.", "..Y..", "..b..", "..b.." ],
  [ "...Y.", ".YOY.", "..o..", "..b..", "..b.." ],
], { Y: "#fff2a8", O: "#ff9b38", o: "#d94e1f", b: "#4d3422" }, { fps: 7, glowChars: "YOo" });
```
`opts`: `{ outline?: true | "#hex", fps?: 4, glowChars?: "YO*" }`.

---

## 2. 3D World Primitives

- **`B.block(x, y, z, w, h, d, texOrFaces, opts)`** — Textured 3D cuboid centered at `(x, y, z)`.
  - `texOrFaces`: single bitmap name OR `{ top, bottom, side, front, back, left, right }` (pass `false` to omit a hidden face).
  - `opts`: `{ rot: [rx, ry, rz], tint, glow, uvScale, stretch, solid, castShadow, group }`.
  - Automatically tiles world-space UVs at `texelsPerUnit` so walls of any size keep crisp, uniform pixel scale!
- **`B.roof(x, y, z, w, h, d, roofTex, opts)`** — Textured pitched gable roof (base at `y`, ridge at `y + h`).
  - `opts`: `{ axis: 'z' | 'x', overhang: 0.35, gableTex: 'stone_wall', tint, rot, group }`.
- **`B.cylinder(x, y, z, rTop, rBot, h, tex, opts)`** — Tapered or straight polygonal tower, lighthouse, column, barrel, or chimney (`sides: 12`, `topTex`, `bottomTex`, `rot`, `tint`, `glow`, `group`).
- **`B.cone(x, y, z, r, h, tex, opts)`** — Conical spire, turret roof, dome, or tent (`sides: 12`, `rot`, `tint`, `glow`, `group`).
- **`B.plane(x, y, z, w, d, tex, opts)`** — Horizontal textured surface (plazas, rugs, docks, paths, ice).
- **`B.terrain(cx, cz, w, d, segX, segZ, heightFn, topTex, opts)`** — Sculpted low-poly heightmap terrain!
  - `opts`: `{ cliffTex, cliffSlope: 0.68, tintFn: (x, y, z) => '#hex', uvScale, solid }`.
- **`B.card(x, y, z, w, h, spriteName, opts)`** — Upright pixel-art alpha-cutout card (bottom at `y`, height `h`).
  - `opts`: `{ billboard: false | 'y' | 'full', rotY, flipX, sway, fps, phase, glow, tint, castShadow, group }`.
- **`B.billboard(x, y, z, w, h, spriteName, opts)`** — Shorthand for `B.card(..., { billboard: 'y' })` — always faces the camera horizontally (*Octopath Traveler* characters, trees, lanterns, flowers, banners, market stalls, ships' crew).
- **`B.cross(x, y, z, w, h, spriteName, opts)`** — Crossed 2-plane (or `planes: 3`) upright cutout sprite — looks full from 360° orbit AND aerial views (ideal for trees, bushes, crops, crystals, campfires).
- **`B.group(x, y, z, opts)`** — Animated parent group (`g.set({ x, y, z, rot: [rx, ry, rz], scale, visible })` inside `update(B, t, dt)`).
- **`B.light(x, y, z, color, radius, intensity, opts?)`** — Dynamic point light (up to 32 per scene; pass `{ flicker: 0.15, speed: 6.5 }` for living torches, campfires, or neon signs!).
- **`B.particles(count, { min, max, vel, size, color, glow, sway, sprite })`** — Animated pixel-art particles (petals, embers, rain, snow, fireflies, steam).

---

## 3. HD-2D Craft Checklist

1. **Author at least 8–16 bespoke pixel-art bitmaps & sprites**: brick/stone walls, windowed facades with `px.emissive(...)` warm windows, roofs, terrain grass/sand/cobble, multi-layered trees (`B.cross`), lanterns/flames (`B.sprite` with `fps` + `glowChars`), and charming pixel characters/creatures (`B.billboard`).
2. **Use consistent pixel density**: keep `texelsPerUnit` around `6–10` so buildings, terrain, and character billboards feel like they belong to the same cohesive miniature HD-2D world.
3. **Layer depth like a theater diorama**: foreground trees/posts, midground hero architecture + characters + glowing pools of `B.light()`, background cliffs/hills/mountains (`B.terrain` or layered distant silhouettes) + atmospheric fog + warm bloom.
4. **Animate life**: animated multi-frame sprites (fire, lanterns, waterwheels, flags, villagers), gentle wind `sway` on trees/banners, drifting `B.particles`, and moving `B.group` props (boats, birds, trains, windmills).
5. **Zero z-fighting & crisp framing**: keep overlapping planes separated by at least `0.04` units, frame `hero` and `shots` cleanly with the landmark filling 55–75% of the viewport, and verify with:
   ```sh
   python3 tools/build.py <world-id>
   python3 tools/verify.py <world-id>
   ```
