# Authoring a fixed-engine animation

Read `<scenario-id>/prompt.md`. Write one browser script at `src/<scenario-id>.js` in the run directory. The builder embeds it between the engine and controls. Use the global `V` and call `V.setWorld` once. Keep assets procedural and offline. Leave the template, engine, tools, prompt and generated HTML alone.

## Working example · Keep-ups

Paste this entire block into your scene file. A player taps the ball once per second. Each flight starts and ends at the same boot, and the camera completes a gentle arc over the full loop.

```js
V.setWorld({
  title: "Keep-ups", subtitle: "A touch every second",
  seed: 7, duration: 14, accent: "#ffcb59",
  features: ["Boot control", "Spinning ball", "Bent knee", "Tracking shot"],
  hero: [0, 1.24, .28, 5.65, -43, 9, 36],
  shots: [[0, 1.1, .2, 6, 58, 7], [0, 1, .35, 5.8, -23, 47]],
  shotLabels: ["Follow", "Touchline", "Overhead"],
  settings: { shadow: {span: 6}, fog: {start: 9, density: .016} },
  build(V) {
    for (let i=-12; i<=12; i++)
      V.box(i, -.1, 0, 1, .2, 24, i%2 ? "#228664" : "#28976b");
    V.box(0, .006, -1.5, 24, .012, .075, "#eff9de");
    V.box(0, .7, -6, 24, 1.4, .4, "#172847");
    for (let i=-11; i<=11; i++) V.box(i, .72, -5.78, .54, .12, .05, "#8aefff", {glow:.55});
    for (let i=-20; i<=20; i++) for (let j=0; j<4; j++)
      V.box(i*.52, 1.46+j*.38, -6.6-j*.72, .46, .74, .44, "#275980 #ffa854 #b13d50 #123256");

    const body = V.group({y:1});
    V.box(0, .37, 0, .59, .66, .35, "#ec4726", {group:body});
    V.text("7", 0, .24, .189, {size:.037, thickness:.022, align:"center", group:body});
    V.box(0, .015, 0, .61, .22, .37, "#162a50", {group:body});
    const skin = "#bf7142";
    const head = V.group({parent:body, y:.75, rot:[12,0,0]});
    V.box(0, .18, 0, .44, .45, .43, skin, {group:head});
    V.box(0, .4, -.02, .49, .15, .5, "#281d29", {group:head});
    for (const side of [-1,1]) {
      V.box(.11*side, .19, .22, .058, .07, .025, "#202134", {group:head});
      const arm = V.group({parent:body, x:.38*side, y:.6, rot:[0,0,23*side]});
      V.box(0, -.12, 0, .2, .26, .29, "#ec4726", {group:arm});
      V.box(0, -.46, 0, .17, .45, .21, skin, {group:arm});
      const hip = V.group({parent:body, x:.16*side});
      V.box(0, -.24, 0, .23, .48, .24, "#182e52", {group:hip});
      const knee = V.group({parent:hip, y:-.48});
      V.box(0, -.2, 0, .2, .43, .2, "#f5f2dc", {group:knee});
      V.box(0, -.43, .07, .245, .18, .4, "#ffb524", {group:knee});
      if (side===1) Object.assign(this,{hip,knee});
    }
    this.ball = V.group();
    for (let x=-1; x<=1; x++) for (let y=-1; y<=1; y++) for (let z=-1; z<=1; z++) {
      const r=x*x+y*y+z*z;
      if (r<3) V.box(x*.1, y*.1, z*.1, .1, .1, .1, r===1 ? "#14203a" : "#fff", {group:this.ball});
    }
  },
  update(V,t) {
    const u=t%1, kick=Math.cos(2*Math.PI*u);
    this.hip.set({rot:[-38-10*kick,0,0]});
    this.knee.set({rot:[31-9*kick,0,0]});
    this.ball.set({x:.19, y:.62+5.2*u*(1-u), z:.74, rot:[360*t,0,0]});
  },
  camera(t,base,view) {
    if (view===0) base[4]+=9*Math.sin(2*Math.PI*t/this.duration);
    return base;
  }
});
```

## Build, pose and direct

`build(V)` runs once. Store handles on `this`, which is shared by all callbacks. Each frame starts from the original local poses and post-build random seed. The engine calls `update(V,t)`, samples effects, composes the rig, then calls the optional `camera(t,base,view)`. Use absolute seconds for every change, including the ball's flight and spin. Never accumulate positions or velocities on `this`. Capture can visit frames in any order.

The period defaults to 14 seconds. Match the first and last positions, rotations and velocities. Use a whole number of steps or rotations per loop. For a projectile between positions A and B, interpolate by flight fraction `u` and add `4*height*u*(1-u)` to Y. Use that same function for the ball, camera target and trail.

- Cameras are `[targetX,targetY,targetZ,distance,yaw,pitch,fov]` in degrees. Y points up. Yaw 0 looks from +Z, positive yaw moves toward +X, positive pitch raises the camera. Vertical FOV defaults to 42°.
- `base` is a fresh copy. Return a camera array. View 0 means hero and views 1 onward correspond to `shots`. Manual orbit, zoom and pan detach from the rail. Home or double-click returns to the hero. Use distinct base cameras.
- Film and storyboard capture always pass the hero. Direct the entire play in view 0. Match four short `features` captions to the four 3.5-second film segments. Allow room for the lower third. Check poses near 0.5, 2.2, 4.4 and 6.8 seconds and check every preset at 2 seconds.

## Geometry and motion

| Build call | Behavior |
| --- | --- |
| `V.box(x,y,z,w,h,d,color,opts)` | Center and full dimensions. Static unless attached to a moving group. |
| `V.group({x,y,z,rot,scale,parent})` | Joint with local pivot. Pose it with `joint.set({x,y,z,rot,scale,visible})`. Visibility propagates. Use `dynamic:false` for a fixed branch with static ancestors. |
| `V.dyn(...boxArgs)` | Independent moving box. Its `.set(patch)` accepts position, rotation, scale and visibility like a joint, plus `w,h,d,color,glow`. |
| `V.light({x,y,z,color,intensity,radius,group,visible})` | Up to eight point lights. Call `.set(patch)` with any of these fields in `update`. Each frame starts from the build values. |
| `V.line(x1,y1,z1,x2,y2,z2,width,color,opts)` | Oriented beam. For `V.rope`, insert sag before width. `opts.segments` defaults to 12. |
| `V.text(str,x,y,z,opts)` | Upright 5×7 glyphs from the bottom edge. Options include `size,thickness,color,glow,group`, `align:"center"`, `plane:"xy"` or `"zy"`, and `dir:-1` for reverse reading. |
| `V.grid(cols,rows,point,opts)` | A connected net. Return local XYZ from `point(u,v,t)` with u,v in [0,1]. Options include `width,color,group`. |
| `V.particles(count,sample,opts)` | Fixed pool for confetti and impacts. `sample(t,index,seed)` returns a dynamic box patch or null to hide. Each particle has a stable seed in [0,1). Options include `size,color,glow,group`. |
| `V.trail(path,opts)` | Tapered samples of `path(t)` returning XYZ or null. Set `count`, `span` in seconds and `size,color,glow,group`. The default `loop:false` skips history before t = 0. Use `loop:true` for a cyclic path. |

Geometry options are optional. Pass `{group,rot:[rx,ry,rz],visible,glow,layer}`. Rotations apply X, Y, Z in degrees. Use hex colors, linear RGB triples or a seeded palette like `"#257452 #29805c"`. Keep broad surfaces matte and use glow around 1 for small lights. Separate overlapping faces physically. For intentional flush markings use `layer:1` on the foreground box.

Set `scale` to a number or `[sx,sy,sz]` (default 1 on each axis). A box scales about its center before rotation. A group scales its entire subtree about the pivot, including child offsets. For a brief impact use `this.ball.set({scale:[1.12,.8,1.12]})`. Any zero axis hides the branch for that pose.

### Timing helpers

- `V.loop(t,period)` wraps negative and positive times. `V.phase(t,start,end,ease)` clamps the input fraction before easing. `V.ease` provides `linear` (default), `smooth`, `smoother`, `inQuad`, `outQuad`, `inCubic`, `outCubic`, `inOutCubic`, `outBack` (overshoot), `outBounce` (damped rebounds) and `hold`.
- `V.track([[seconds,value,ease], ...], defaultEase)` returns a function of seconds. Use increasing times with scalar or equal-length array values. Each optional ease controls the outgoing segment. Values hold before and after the keys.
- `V.spline(points,u,closed=false)` samples a Catmull–Rom path by normalized fraction. For a closed loop omit the repeated endpoint and pass `t/this.duration,true`.
- `V.seed(n)`, `V.rand()`, `V.rand(max)`, `V.rand(min,max)`, `V.pick(array)`, `V.chance(p)`, `V.clamp(x,min,max)`, `V.lerp(a,b,u)`, `V.mix(colorA,colorB,u)`, `V.shade(color,factor)` and `V.palette(...colors)` are available. Use the assigned scenario seed when provided.

For a goal net, put this inside `build`. The two sine factors pin the edges. The wave decays after a strike at 8 seconds.

```js
V.grid(32, 16, (u,v,t) => {
  const age = Math.max(0, t-8);
  const wave = Math.sin(16*age)*Math.exp(-4*age);
  return [7*u-3.5, 2.5*v, -6-wave*Math.sin(Math.PI*u)*Math.sin(Math.PI*v)];
}, {width:.022, color:"#edf6ff"});
```

## Lighting and performance

For a traveling light, build `this.flash = V.light({group:this.ball,color:"#68dbff",radius:3,intensity:0})` and call `if (t >= 8) this.flash.set({intensity:6*(1-V.phase(t,8,8.4))})` in `update`. The position follows the group. Radius stays in world units. Lights default to white, intensity 1 and radius 5, with quadratic falloff and no local shadows.

Use `glow` for a luminous surface and `V.light` to illuminate its surroundings. Matte boxes stay out of bloom even under bright lights. Bloom radius and AO sampling use a 900-pixel reference height. AO also accounts for the active vertical FOV.

Settings are merged by section. Set `shadow.center` and `shadow.span` to cover the play, including the flight and landing. The span is the **half-width** of the fixed light projection. Defaults use the hero target and 1.35 times its distance. Keep it tight for detail. Tune `shadow.resolution` (2048), `strength`, `softness` and `bias` for the scene. The direct light uses `sun.{azimuth,elevation,color,intensity}`. Fill comes from `ambient.{sky,ground,intensity}`.

Set `sky.{zenith,horizon,ground,sunColor,sunSize}`, `fog.{start,density,max,color}`, `bloom.{threshold,strength,radius}`, `ao`, `bevel`, `exposure` and `vignette` to grade the shot. Use hex lighting colors. Use `camera.{minDist,maxDist,minPitch,maxPitch,near,far}` for limits and clipping. Keep the near plane as far out as framing permits.

Use ungrouped boxes for stadium seating. Only moving instances upload each frame. Group members count individually. Lower `samples` (default 4), `pixelRatio` (cap 2) or shadow resolution if GPU time is tight. Set `bloom.strength:0` or `shadow.enabled:false` to skip those passes.

## Playback and checks

Drag to orbit, right-drag or Shift-drag to pan, scroll to zoom. Two fingers pan and pinch. Space toggles playback, R replays, 1 selects hero, 2–9 select other shots, O orbits once per loop, H hides or restores the HUD. The slider scrubs. Open with `?capture` for a paused, HUD-free canvas at viewport resolution.

`window.world`, `window.__VOXEL_ANIM__` and `window.__VOXEL_BENCH__` reference the same object.

- Inspect `ready, count, duration, hero, shots, meta, settings, canvas`. Count includes allocated particle slots. `state()` returns `t, live, capture, hud, autoOrbit, goal, cam, view, error`. Goal is the base camera and cam is the evaluated camera. `webglError()` reads the GL error code.
- `setPlaying(bool)`, `setTime(seconds)`, `setHudVisible(bool)`, `setCamera(cam)`, `goTo(cam,immediate=false)`, `setShot(i)` (zero-based into shots), `reset()` (hero), `setAutoOrbit(bool)`, `orbit(dx,dy)`, `pan(dx,dy)` in CSS pixels and `zoom(factor)` control playback and view.
- `renderAt(t,cam)` and `present(t,cam)` synchronously seek and draw. `capture(t,cam,mime,quality)` also returns a data URL (PNG by default). Seeking preserves the play flag. Pause first to hold a pose.

Run these from the run root, replacing the ID as needed.

```sh
python3 tools/build.py soccer-super-goal
python3 tools/preview.py soccer-super-goal
python3 tools/verify.py soccer-super-goal
```

Inspect `.captures/agents/<scenario-id>/strip.jpg` and `hero.jpg` for clear contact, silhouettes, framing and flicker. Watch a full loop. Respect the run's preview budget and record `started_at`, `finished_at` and `iterations` in that directory's `timing.json`.
