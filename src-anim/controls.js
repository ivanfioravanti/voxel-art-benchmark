/* Each standalone scene owns its keyboard, pointer capture and transport. */
(() => {
'use strict';
const world=window.world;
if (!world) return;
const {canvas,hero,shots,meta,duration}=world;
const byId=id=>document.getElementById(id);
const play=byId('play'), orbit=byId('orbit'), views=byId('views');
const seek=byId('seek'), elapsed=byId('elapsed');
const presets=[hero,...shots];
document.documentElement.style.setProperty('--accent',meta.accent);
presets.forEach((cam,i)=>{
  const label=meta.shotLabels[i] || (i ? 'View '+(i+1) : 'Hero');
  views.add(new Option((i<9 ? (i+1)+'  ' : '')+label,String(i)));
});
const free=new Option('Free','-1');
free.disabled=true;
views.add(free);

function timecode(t) {
  return Math.floor(t/60)+':'+String(Math.floor(t%60)).padStart(2,'0');
}
seek.max=String(duration);
byId('length').textContent=timecode(duration);
let scrubbing=false, resume=false;
function refresh() {
  const state=world.state();
  if (!state.hud) return;
  if (!scrubbing) seek.value=String(state.t);
  const label=timecode(state.t);
  if (elapsed.textContent!==label) elapsed.textContent=label;
  if (views.value!==String(state.view)) views.value=String(state.view);
  if (play.classList.contains('paused')===state.live) {
    play.classList.toggle('paused',!state.live);
    const action=state.live ? 'Pause' : 'Play';
    play.title=action+' (Space)';
    play.setAttribute('aria-label',action);
  }
  if (orbit.getAttribute('aria-pressed')!==String(state.autoOrbit))
    orbit.setAttribute('aria-pressed',String(state.autoOrbit));
}
refresh();
setInterval(refresh,50);

const togglePlay=()=>world.setPlaying(!world.state().live);
const toggleHud=()=>world.setHudVisible(!world.state().hud);
const replay=()=>{ world.renderAt(0,hero); world.setPlaying(true); };
const choose=i=>world.goTo(presets[i],matchMedia('(prefers-reduced-motion: reduce)').matches);
play.onclick=togglePlay;
byId('replay').onclick=replay;
orbit.onclick=()=>world.setAutoOrbit();
byId('hide').onclick=toggleHud;
views.onchange=()=>{ choose(Number(views.value)); canvas.focus(); };

seek.onpointerdown=e=>{
  seek.setPointerCapture(e.pointerId);
  scrubbing=true;
  resume=world.state().live;
  world.setPlaying(false);
};
seek.oninput=()=>world.setTime(Math.min(duration-.000001,seek.valueAsNumber));
seek.onlostpointercapture=()=>{
  scrubbing=false;
  if (resume) world.setPlaying(true);
};

const pointers=new Map();
function pinch() {
  const [a,b]=pointers.values();
  return {x:(a.x+b.x)/2, y:(a.y+b.y)/2, span:Math.hypot(a.x-b.x,a.y-b.y)};
}
canvas.oncontextmenu=e=>e.preventDefault();
canvas.onpointerdown=e=>{
  canvas.focus({preventScroll:true});
  canvas.setPointerCapture(e.pointerId);
  pointers.set(e.pointerId,{x:e.clientX,y:e.clientY,pan:e.button!==0 || e.shiftKey});
};
canvas.onpointermove=e=>{
  const p=pointers.get(e.pointerId);
  if (!p) return;
  const before=pointers.size===2 && pinch();
  const dx=e.clientX-p.x, dy=e.clientY-p.y;
  p.x=e.clientX; p.y=e.clientY;
  if (before) {
    const after=pinch();
    if (before.span>1 && after.span>1) world.zoom(before.span/after.span);
    world.pan(after.x-before.x,after.y-before.y);
  } else if (pointers.size===1) {
    if (p.pan || e.shiftKey) world.pan(dx,dy);
    else world.orbit(dx,dy);
  }
};
canvas.onlostpointercapture=canvas.onpointercancel=canvas.onpointerup=e=>pointers.delete(e.pointerId);
canvas.onclick=e=>{
  if (e.pointerType==='touch' && !world.state().capture) world.setHudVisible(true);
};
canvas.ondblclick=()=>world.reset();
canvas.addEventListener('wheel',e=>{
  e.preventDefault();
  const pixels=e.deltaY*(e.deltaMode===1 ? 16 : e.deltaMode===2 ? innerHeight : 1);
  world.zoom(Math.exp(Math.max(-1,Math.min(1,pixels*.0014))));
},{passive:false});

window.addEventListener('keydown',e=>{
  if (e.altKey || e.ctrlKey || e.metaKey || e.repeat) return;
  if (e.target===views && e.code==='Space') return;
  const actions={Space:togglePlay, KeyR:replay, KeyH:toggleHud,
    KeyO:()=>world.setAutoOrbit(), Home:()=>world.reset()};
  const i=/^Digit[1-9]$/.test(e.code) ? Number(e.code.slice(-1))-1 : -1;
  const action=presets[i] ? ()=>choose(i) : actions[e.code];
  if (!action) return;
  e.preventDefault();
  action();
  refresh();
});
})();
