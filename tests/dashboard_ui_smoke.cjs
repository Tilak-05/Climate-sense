// Lightweight DOM/fetch fixture: verifies app behavior without a browser or broker.
// Run "node tests/dashboard_ui_smoke.cjs" from smart_backend.
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const html=fs.readFileSync('dashboard/static/index.html','utf8');
const js=fs.readFileSync('dashboard/static/app.js','utf8');
class Element{
 constructor(id=''){this.id=id;this.value='';this.textContent='';this.dataset={};this.hidden=false;this.checked=false;this.disabled=false;this.open=false;this.listeners={};this.classList={toggle(){}};this.clientWidth=0;this.clientHeight=0;this.children=[];}
 addEventListener(t,fn){(this.listeners[t]??=[]).push(fn);}
 emit(t){return Promise.all((this.listeners[t]||[]).map(fn=>fn({preventDefault(){}})));}
 setAttribute(){} removeAttribute(){} replaceChildren(){this.children=[];} append(...args){this.children.push(...args);}
 showModal(){this.open=true;} close(){this.open=false;this.emit('close');}
 getContext(){return {};}
}
const ids=Array.from(html.matchAll(/\bid="([^"]+)"/g),m=>m[1]);assert.equal(new Set(ids).size,ids.length);
const elements=Object.fromEntries(ids.map(id=>[id,new Element(id)]));
elements.target.value='24';elements['chart-type'].value='indoor';elements['schedule-source'].value='auto';
const modeBtns=['live','demo'].map(mode=>{const e=new Element();e.dataset.mode=mode;return e;});
const navBtns=['overview','history','alerts'].map(page=>{const e=new Element();e.dataset.page=page;return e;});
const row={timestamp:'2026-12-02T12:45:00+05:30',indoor_temperature:26.8,outdoor_temperature:27.7,indoor_humidity:51,motion:false,ac_power:false,ac_temperature:23,ac_state_known:true};
const demo={mode:'demo',latest:row,history:[row],recent:[row],fresh:false,schedule:{lecture_scheduled:false,minutes_to_next_lecture:30,is_holiday:false,next_60min_known:true},metrics:{},mqtt_connected:true,control_configured:true};
const calls=[];
const ctx=vm.createContext({console,URL,URLSearchParams,Intl,Date,JSON,Math,Number,String,Boolean,Promise,setTimeout,clearTimeout,setInterval:()=>0,devicePixelRatio:1,location:{href:'http://localhost/dashboard/?mode=demo',search:'?mode=demo'},history:{replaceState(){}},window:{addEventListener(){}},requestAnimationFrame:fn=>fn(),
 document:{getElementById(id){assert.ok(elements[id],'Missing element '+id);return elements[id];},querySelectorAll(sel){return sel==='[data-mode]'?modeBtns:sel==='.nav'?navBtns:sel==='.page'?['overview','history','alerts'].map(id=>elements[id]):[];},createElement:()=>new Element(),createDocumentFragment:()=>new Element()},
 fetch:async (url,opts)=>{calls.push([url,opts]);const data=url.includes('snapshot')?(url.includes('demo')?demo:{...demo,mode:'live',fresh:false}):url==='/api/control/plan'?{action:'TURN_ON',proposed_intent:{desired_ac_power:true,desired_setpoint_c:24},forecast_60min:{predicted_indoor_temperature_c:28.65,forecast_for:'2026-12-02T13:45:00+05:30'},reasons:['Precondition before lecture'],schedule:demo.schedule}:url.includes('/history')?{commands:[]}:{};return {ok:true,json:async()=>data};}});
const settle=()=>new Promise(resolve=>setTimeout(resolve,15));
(async()=>{
 vm.runInContext(js,ctx);await settle();
 assert.equal(elements.indoor.textContent,'26.8');
 assert.equal(elements['action'].textContent,'TURN ON');
 assert.equal(elements.apply.disabled,false);
 await elements['use-plan'].emit('click');
 assert.equal(elements['draft-temp'].textContent,24);
 assert.equal(elements['draft-power-label'].textContent,'Draft · ON');
 await elements.apply.emit('click');assert.equal(elements.confirm.open,true);
 assert.equal(calls.filter(([u])=>u==='/api/ac-command').length,0);
 await elements['confirm-form'].emit('submit');await settle();
 assert.equal(calls.filter(([u])=>u==='/api/ac-command').length,0);
 assert.match(elements['command-status'].textContent,/simulated only/);
 assert.equal(elements['tracked-state'].textContent,'Reported: OFF · 23°C (IR-tracked)');
 await modeBtns[0].emit('click');await settle();
 assert.equal(elements.apply.disabled,true);
 assert.match(elements.notice.textContent,/No fresh ESP32/);
 assert.equal(calls.filter(([u])=>u==='/api/ac-command').length,0);
 console.log('PASS: demo forecast, recommendation draft, confirmation, no physical command, source state unchanged, stale-live dispatch blocked.');
})().catch(e=>{console.error(e);process.exitCode=1;});
