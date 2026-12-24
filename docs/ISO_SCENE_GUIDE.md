# IsoForge 2000 — SimCity 2000 Isometric 2D Bitmap Authoring Guide

This guide documents the locked **SimCity 2000-style Isometric 2D Bitmap** renderer in `src/engine.js` (copied from `src-iso/`).
Your job is to author `src/<world-id>.js` using the global **`I`** API to build a richly detailed, crisp 2:1 orthographic isometric pixel-art diorama/city with stepped terrain, waterfront seawalls, road grids, bridges, Art Deco & modern buildings with sheared pixel window grids, rooftop water towers, animated sprites, living traffic, and drifting clouds.

Do **not** edit `src/engine.js`, `src/controls.js`, or `src/frame.html`.

---

## Minimal Scene Skeleton

```js
I.setWorld({
  title: "New York City — SimCity 2000",
  subtitle: "Manhattan skyline, Brooklyn Bridge, Central Park & East River ferries",
  seed: 2000,
  hero: [36, 0, 36, 68, 0, 30, 42],
  shots: [
    [32, 0, 34, 24, 0, 30, 42],   // Downtown skyscrapers close-up
    [46, 0, 48, 28, 0, 30, 42],   // Waterfront & suspension bridge
    [24, 0, 20, 28, 0, 30, 42],   // Park & historic district
  ],
  shotLabels: ["Metropolis", "Downtown", "Bridge & Harbor", "Park"],
  settings: {
    gridW: 72,
    gridD: 72,
    tileW: 32,
    tileH: 16,
    elevPx: 10,
    mood: "day", // "day" | "golden" | "night" (user can also press L to toggle!)
  },
  build(I) {
    // 1. Sculpt stepped isometric island/terrain & water
    // 2. Lay out avenues, cross streets, parks, piers & suspension bridges
    // 3. Build multi-tier landmarks, skyscrapers, brownstones & rooftop details
    // 4. Add pixel-art sprites (trees, Liberty statue, billboards) & living traffic!
  },
});
```

---

## 1. Terrain, Water, Roads & Bridges

- **`I.terrain(w, d, (gx, gz) => ({ h, type, color?, cliffColor? }))`**
  - Builds a large `w × d` (supports up to `160×160`; recommended **`64×64` to `96×96`** for rich multi-district metropolises!) stepped isometric tile map with fast viewport culling.
  - `h`: elevation (`0` for water, `1..6` for land/hills/seawalls).
  - `type`: `'water' | 'deepwater' | 'grass' | 'park' | 'sand' | 'concrete' | 'plaza' | 'pier' | 'baseball' | 'fountain'`.
- **`I.park(x0, z0, x1, z1, { lake, fountain, baseball, treeSprite, trees })`** — Carves a lush green park with a central lake, fountain, baseball diamond, and scattered pixel trees in one call!
- **`I.district(x0, z0, x1, z1, { palette, minH, maxH, density, heightFn, skipFn, glassRate, waterTowerRate })`** — Populates an entire city neighborhood with varied buildings, towers, brownstones, and rooftop water towers while automatically skipping roads, water, and parks!
- **`I.tile(gx, gz, type, opts?)`** — Set a specific tile's type/height/color (including `'baseball'`, `'fountain'`, `'plaza'`, `'park'`, `'pier'`).
- **`I.road(x0, z0, x1, z1, opts?)`** / **`I.avenue(x0, z0, x1, z1, opts?)`**
  - Draws straight roads or yellow-striped 4-lane avenues with automatic crosswalk intersections and sidewalks!
- **`I.bridge(x0, z0, x1, z1, { towerColor, deckColor, cableColor, towerHeight, deckElev })`**
  - Iconic SimCity 2000 suspension bridge with twin gothic stone towers, parabolic cables, and vertical suspender wires.

---

## 2. Isometric Architecture & Landmarks

- **`I.box(gx, gz, gw, gd, hPx, style, opts?)`**
  - Crisp 3-tone isometric building block at grid `(gx, gz)` with footprint `gw × gd` and pixel height `hPx`.
  - Stack multiple `I.box()` calls with increasing `yBase` (pixels above ground) to build **stepped Art Deco setbacks** (Empire State Building, Chrysler Building, Rockefeller Center)!
  - `style`: single hex color OR `{ top, left, right, trim, windows, roofDetail, beacon }`.
  - `windows`: `{ cols, rows, style: 'grid' | 'strip', lit: 0.45, color, litColor }` — automatically sheared to the exact 2:1 isometric facades and lights up automatically at Sunset & Night!
  - `roofDetail`: `'watertower' | 'hvac' | 'helipad'`.
- **`I.pyramid(gx, gz, gw, gd, hPx, style, opts?)`**
  - Tapered isometric roof or Art Deco sunburst crown (`ribs: true`, `glow: true`, `yBase`).
- **`I.dome(gx, gz, gw, gd, hPx, style, opts?)`**
  - Sunlit/shaded architectural dome with optional ribs and cupola lantern (cathedrals, capitols, stadiums, rotundas).
- **`I.spire(gx, gz, yBase, hPx, color, { beacon: true, beaconColor: '#ff3b30' })`**
  - Tall rooftop mast/antenna with a pulsing red aviation beacon.

---

## 3. Pixel-Art Sprites, Traffic & Atmosphere

- **`I.sprite(name, rowsOrFrames, palette, { outline: true, fps: 4, glowChars: 'YO' })`**
  - Crisp pixel-art sprites (trees, Statue of Liberty, billboards, boats, cranes, fountains, lampposts).
- **`I.bitmap(name, w, h, (px, w, h) => { ... }, { outline })`**
  - Procedural pixel canvas (`px.fill`, `px.rect`, `px.line`, `px.circle`, `px.set`).
- **`I.prop(gx, gz, spriteName, { yBase, scale, flipX, shadow, sway, fps })`**
  - Places a depth-sorted pixel sprite on terrain or on a rooftop.
- **`I.vehicle(path, { kind, color, speed, phase, altPx, pingpong })`**
  - Animated traffic gliding smoothly along grid waypoints (`path: [[x0, z0], [x1, z1], ...]`)!
  - `kind`: `'taxi' | 'car' | 'bus' | 'ferry' | 'tug' | 'train' | 'heli'`.
- **`I.clouds(count, { speedX, speedZ, altPx })`**
  - Drifting pixel clouds casting soft isometric shadows across the city.

---

## 4. SimCity 2000 Craft Checklist

1. **Iconic silhouette hierarchy**: pair a few unmistakable hero landmarks (multi-tier Art Deco towers, suspension bridge, waterfront statue/monument) with dense neighborhoods of varied heights, colors, and rooftop water towers.
2. **True urban readability**: crisp street grid with avenues, crosswalks, green parks/lakes, and concrete waterfront seawalls & piers separating the city from shimmering animated water.
3. **Day + Night beauty**: use `windows: { ... }` on towers and `glowChars` on neon signs/billboards so pressing **`L`** (Day / Golden Hour / Night) transforms the skyline dramatically!
4. **Living city motion**: add yellow cabs & buses along avenues, ferries/tugboats with pixel wakes in the rivers, helicopters, blinking beacons, and drifting clouds.
5. **Verify cleanly** with `python3 tools/build.py <world-id>` and `python3 tools/verify.py <world-id>`.
