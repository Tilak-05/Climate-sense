'use strict';
const $ = id => document.getElementById(id);
const set = (id, value) => { $(id).textContent = value; };
const num = (n, digits=1, suffix='') => typeof n==='number' && Number.isFinite(n) ? n.toFixed(digits)+suffix : '—';
const label = x => x ? String(x).replaceAll('_',' ') : '—';
const stamp = (t, full=true) => t && Number.isFinite(Date.parse(t)) ? new Intl.DateTimeFormat('en-IN', {timeZone:'Asia/Kolkata', ...(full ? {day:'2-digit',month:'short'} : {}),hour:'2-digit',minute:'2-digit',hour12:true}).format(new Date(t)) : '—';
const power = v => v == null ? 'Unknown' : v ? 'ON' : 'OFF';
let mode = new URLSearchParams(location.search).get('mode') === 'demo' ? 'demo' : 'live';
let page='overview', snapshot=null, planResult=null, draft={power:false,temp:24}, dirty=false, generation=0, lastBucket=null;
let loading=false, planning=false, commands=[], demoCommands=[], commandError='', planError='', draftRevision=0, requestSeq=0;
let confirmedDraft=null, sending=false, lastCommandId=null;
let autoState={mode:'off',estop:false,policy:'predictive',target:24,onAbove:26,offBelow:23,precool:30,offRule:'vacancy_pir',interval:3,manualHold:20,minOff:10,minOn:15,setpointHold:15,guards:{stale:true,unknown:true,ack:true,remote:true}};
let autoLog=[{time:'12:45 PM',mode:'dry_run',temp:'26.8°C',decision:'TURN ON',target:'24°C',reason:'Preview: lecture in 30 min · would pre-cool'},{time:'12:48 PM',mode:'dry_run',temp:'26.1°C',decision:'HOLD DWELL',target:'—',reason:'Preview: min ON dwell guard active'},{time:'12:51 PM',mode:'dry_run',temp:'25.4°C',decision:'KEEP',target:'24°C',reason:'Preview: inside 23–26°C comfort band'}];
const clamp = (n,lo,hi) => Math.max(lo,Math.min(hi,n));
async function request(url, options={}) {
  const res=await fetch(url,{cache:'no-store',...options});
  let data;
  try { data=await res.json(); } catch { throw new Error('Backend response unavailable ('+res.status+')'); }
  if(!res.ok) {
    let detail=data.detail;
    if(Array.isArray(detail)) detail=detail.map(x=>x.msg).join('; ');
    if(typeof detail==='object') detail=detail.message || JSON.stringify(detail);
    throw new Error(detail || 'Request failed ('+res.status+')');
  }
  return data;
}
function pill(id,text,tone=''){const el=$(id);el.textContent=text;el.className='pill'+(tone?' '+tone:'');}
function clock(){const now=new Date();set('clock',stamp(now.toISOString(),false));set('date',new Intl.DateTimeFormat('en-IN',{timeZone:'Asia/Kolkata',weekday:'short',day:'numeric',month:'short'}).format(now)+' · IST');}
function showPage(p){page=p;document.querySelectorAll('.page').forEach(el=>el.hidden=el.id!==p);document.querySelectorAll('.nav').forEach(b=>{const active=b.dataset.page===p;b.classList.toggle('active',active);if(active)b.setAttribute('aria-current','page');else b.removeAttribute('aria-current');});if(p==='overview')requestAnimationFrame(drawAll);if(p==='automation')renderAutomation();if(p==='history')refreshCommands();}
document.querySelectorAll('.nav').forEach(b=>b.addEventListener('click',()=>showPage(b.dataset.page)));
function switchMode(next){
 if(sending)return;if($('confirm').open)$('confirm').close();mode=next;generation++;snapshot=null;planResult=null;planError='';lastBucket=null;commands=[];commandError='';dirty=false;draft={power:false,temp:24};lastCommandId=null;loading=false;planning=false;requestSeq++;draftRevision++;
 $('schedule-source').value='auto';$('manual-schedule').disabled=true;$('vacancy').checked=false;$('override').checked=false;
 document.querySelectorAll('[data-mode]').forEach(b=>{const on=b.dataset.mode===mode;b.classList.toggle('selected',on);b.setAttribute('aria-pressed',String(on));});
 const url=new URL(location.href);url.searchParams.set('mode',mode);history.replaceState(null,'',url);
 render();refresh();
}
document.querySelectorAll('[data-mode]').forEach(b=>b.addEventListener('click',()=>switchMode(b.dataset.mode)));
function canSend(){return !!snapshot && (mode==='demo'||(snapshot.fresh&&snapshot.mqtt_connected&&snapshot.control_configured));}
function render(){
 const s=snapshot, r=s?.latest;
 const demo=mode==='demo';
 pill('source-status',demo?'Synthetic demo':!s?'Connecting':s.fresh?'Live telemetry':'Historical / stale',demo?'warn':s?.fresh?'good':'warn');
 pill('sensor-badge',demo?'Sample dataset':s?.fresh?'Fresh reading':r?'Stale reading':'No readings',s?.fresh&&!demo?'good':'warn');
 set('indoor',num(r?.indoor_temperature));set('humidity',num(r?.indoor_humidity,0,'%'));set('outdoor',num(r?.outdoor_temperature,1,'°C'));set('motion',r?.motion==null?'Unknown':r.motion?'Detected':'Quiet');
 set('sample-time',r?'Recorded '+stamp(r.timestamp):'No timestamp');
 const temp=r?.indoor_temperature;
 set('comfort-status',temp==null?'Waiting for readings':temp>26?'Above 26°C reference comfort':temp<23?'Below 23°C reference comfort':'Within 23–26°C reference comfort');
 const actualKnown=r?.ac_state_known===true;
 pill('actual-power',actualKnown?'Reported '+power(r.ac_power):'State unknown',actualKnown&&r.ac_power?'good':'warn');
 set('tracked-state',actualKnown?'Reported: '+power(r.ac_power)+' · '+num(r.ac_temperature,0,'°C')+' (IR-tracked)':'Reported AC state unknown'+(r?.ac_temperature!=null?' · legacy setpoint '+num(r.ac_temperature,0,'°C'):''));
 set('draft-temp',draft.temp);set('draft-power-label','Draft · '+power(draft.power));$('power-switch').setAttribute('aria-checked',String(draft.power));set('power-switch-text',draft.power?'Power on':'Power off');
 $('minus').disabled=draft.temp<=17||sending;$('plus').disabled=draft.temp>=32||sending;$('power-switch').disabled=sending;
 $('apply').disabled=!canSend()||sending;$('apply').textContent=demo?'Simulate AC settings':'Apply AC settings';
 const n=$('notice');n.className='notice'+(s?.fresh&&!demo?' good':'');
 n.textContent=demo?'Demo mode · held-out synthetic classroom readings. No physical AC commands are sent.':!s?'Waiting for the backend. If this persists, run FastAPI and reload.':!s.fresh?'No fresh ESP32 readings. Showing stored history; AC dispatch is disabled.':!s.mqtt_connected?'Fresh readings received. MQTT disconnected; AC dispatch is disabled.':!s.control_configured?'Live data connected. Configure a server control token to enable manual commands.':'Live room connected · Latest readings refresh every 5 seconds. No autonomous AC commands.';
 const last=commands.find(c=>c.id===lastCommandId);
 set('command-status',commandError|| (last?'Command #'+last.id+' · '+label(last.delivery_status):lastCommandId?'Command #'+lastCommandId+' · awaiting history':demo?'Simulation only.':!canSend()?'Live dispatch requires fresh data, MQTT and token configuration.':'Manual approval required; IR is not physical feedback.'));
 set('footer-status',demo?'Synthetic demonstration · No physical actuation':'Advisory engine · '+(s?.mqtt_connected?'MQTT connected':'MQTT offline'));
 renderPlan();renderAutomation();renderHistory();renderAlerts();drawAll();
}
function renderPlan(){
 const p=planResult,s=snapshot,fc=p?.forecast_60min;
 set('prediction',num(fc?.predicted_indoor_temperature_c,1,'°C'));
 set('prediction-label',fc?'At '+stamp(fc.forecast_for,false)+' · RF':'60-minute forecast');
 pill('action',planning?'Calculating…':p?label(p.action).toUpperCase():planError?'Plan unavailable':'Waiting for data',p?.proposed_intent?'good':'warn');
 set('reason',planning?'Calculating the room forecast and pre-conditioning policy…':planError||p?.reasons?.join(' ')||'Fresh, complete sensor history is needed. Try Demo to explore the model.');
 const sc=p?.schedule||s?.schedule;
 set('lecture',sc?.lecture_scheduled?'In progress':sc?.minutes_to_next_lecture!=null?'In '+sc.minutes_to_next_lecture+' min':sc?.is_holiday?'Holiday':sc?'No upcoming time known':'Not configured');
 set('comfort-target',(p?.comfort?.setpoint_c||$('target').value)+'°C target');
 const pc=p?.preconditioning_plan;
 set('precondition',pc?(pc.start_in_minutes==null?'Cooling start not determined.':pc.start_in_minutes===0?'Suggested start: now.':'Suggested start in '+pc.start_in_minutes+' min.')+(pc.arrival_comfort_reachable_in_scenario===false?' Scenario may not reach comfort by arrival.':''):p?.manual_override_protection?'Manual hold active.':s?.schedule_error||'');
 $('plan').disabled=planning||!s||(mode==='live'&&!s.fresh);
 $('use-plan').disabled=!p?.proposed_intent||planning||!s||(mode==='live'&&!s.fresh);
 const ex=fc?.forecast_explanation, features=$('feature-list');features.replaceChildren();$('explanation').hidden=!ex;
 if(ex)ex.contributions.slice(0,5).forEach(f=>{const div=document.createElement('div');div.className='feature';const a=document.createElement('span'),b=document.createElement('strong');a.textContent=label(f.feature);b.textContent=(f.contribution>=0?'+':'')+num(f.contribution,2,'°C');div.append(a,b);features.append(div);});
}
function fillTable(id, rows, cols, empty){
 const body=$(id);body.replaceChildren();
 if(!rows.length){const tr=document.createElement('tr'),td=document.createElement('td');td.colSpan=cols;td.textContent=empty;tr.append(td);body.append(tr);return;}
 const frag=document.createDocumentFragment();
 rows.forEach(row=>{const tr=document.createElement('tr');row.forEach(value=>{const td=document.createElement('td');td.textContent=value;tr.append(td);});frag.append(tr);});body.append(frag);
}
function renderHistory(){
 const s=snapshot;
 set('history-note',mode==='demo'?'Synthetic test history · fixed sample window':s?.recent?.length?'Most recent '+s.recent.length+' stored readings · real SQLite records':'No readings yet.');
 fillTable('sensor-rows',(s?.recent||[]).map(r=>[stamp(r.timestamp),num(r.indoor_temperature,1,'°C'),num(r.indoor_humidity,1,'%'),num(r.outdoor_temperature,1,'°C'),r.motion==null?'—':r.motion?'Detected':'Quiet',r.ac_state_known===true?power(r.ac_power):'Unknown',r.ac_state_known===true?num(r.ac_temperature,0,'°C'):'—']),7,'No sensor records available.');
 set('history-command-note',mode==='demo'?'Local simulation only · cleared when this page reloads.':'ESP32 acknowledgement means device processing / IR transmission, not physical AC confirmation.');
 fillTable('command-rows',commands.map(c=>[String(c.id),stamp(c.timestamp),c.desired_ac_power==null?label(c.command):power(Boolean(c.desired_ac_power))+' · '+num(c.desired_ac_temperature,0,'°C'),label(c.delivery_status),c.ack_reason||'—']),5,'No commands recorded.');
}
function renderAlerts(){
 const s=snapshot,r=s?.latest,p=planResult,arr=[];
 if(mode==='demo')arr.push(['Demo mode','Synthetic telemetry; physical commands are impossible in this mode.','info']);
 else{
  if(!s?.fresh)arr.push(['Telemetry stale or unavailable','Connect ESP32 and collect fresh readings to enable live dispatch.','warn']);
  if(!s?.mqtt_connected)arr.push(['MQTT disconnected','Check EMQX connection, TLS and credentials.','warn']);
  if(!s?.control_configured)arr.push(['Control token not configured','Set CLIMATESENSE_CONTROL_TOKEN on the backend before manual commands.','warn']);
  if(r?.ac_state_known!==true)arr.push(['AC state unknown','Use the physical remote to establish the IR-tracked state, or follow firmware instructions.','warn']);
 }
 if(s?.schedule_error)arr.push(['Timetable error',s.schedule_error,'warn']);
 else if(!s?.schedule&&mode==='live')arr.push(['Timetable unavailable','Configure an actual room schedule or supply a manual schedule for planning.','info']);
 if(p?.manual_override_protection||r?.manual_override_remaining_s>0)arr.push(['Manual override protection','Planner respects physical/local or manual-command hold.','warn']);
 if(p?.forecast_60min?.fault?.experimental_flag)arr.push(['Experimental anomaly flag','Uncalibrated prototype signal; inspect AC and sensors manually. Not a diagnosis.','warn']);
 for(const c of commands.slice(0,5))if(['rejected','not_queued','ack_unknown_expired','duplicate_unknown','failed'].includes(c.delivery_status))arr.push(['Command #'+c.id+' · '+label(c.delivery_status),c.ack_reason||'No confirmed result. Review command history before retrying.','warn']);
 if(commandError)arr.push(['Command / history error',commandError,'warn']);
 if(!arr.length)arr.push(['No current connectivity warnings','Reported device state is not physical AC confirmation.','info']);
 const count=arr.filter(a=>a[2]==='warn').length;$('alert-count').hidden=!count;set('alert-count',count);pill('alerts-state',count?count+' warnings':'No warnings',count?'warn':'good');
 const list=$('alert-list');list.replaceChildren();for(const [title,desc,tone] of arr){const div=document.createElement('div');div.className='alert-item';const i=document.createElement('span');i.className='alert-icon';i.textContent=tone==='warn'?'!':'i';const text=document.createElement('div'),h=document.createElement('b'),p=document.createElement('p');h.textContent=title;p.textContent=desc;text.append(h,p);div.append(i,text);list.append(div);}
 const m=s?.metrics;set('live-mae',num(m?.forecast_live?.mae_c,3,'°C'));set('schedule-mae',num(m?.forecast_schedule?.mae_c,3,'°C'));set('r2',num(m?.forecast_schedule?.r2,3));set('thermal-mae',num(m?.thermal?.mae_c,3,'°C'));set('recall',m?.fault_recall==null?'—':num(m.fault_recall*100,0,'%'));
}
async function refresh(){
 if(loading)return;loading=true;const g=generation;const thisMode=mode;
 try{
  const s=await request('/api/dashboard/snapshot?mode='+thisMode);
  if(g!==generation)return;snapshot=s;
  if(!dirty&&s.latest?.ac_state_known===true){draft={power:!!s.latest.ac_power,temp:clamp(Math.round(s.latest.ac_temperature??24),17,32)};}
  if(thisMode==='live'&&!s.fresh){planResult=null;planError='Fresh sensor readings required for live planning.';lastBucket=null;}
  render();
  const bucket=s.latest?Math.floor(Date.parse(s.latest.timestamp)/180000):null;
  if(!planning&&(thisMode==='demo'||s.fresh)&&bucket!==null&&lastBucket!==bucket){lastBucket=bucket;calculate();}
  refreshCommands();
 }catch(e){if(g===generation){snapshot=null;planResult=null;planError=e.message;lastBucket=null;render();set('notice','Backend unavailable: '+e.message);}}
 finally{if(g===generation)loading=false;}
}
async function refreshCommands(){
 if(mode==='demo'){commands=demoCommands.slice();renderHistory();renderAlerts();return;}
 const g=generation;
 try{const data=await request('/api/ac-command/room_01/history?limit=50');if(g!==generation)return;commands=data.commands||[];if(commandError.startsWith('History unavailable:'))commandError='';renderHistory();renderAlerts();const c=commands.find(c=>c.id===lastCommandId);if(c&&!commandError)set('command-status','Command #'+c.id+' · '+label(c.delivery_status));}
 catch(e){if(g===generation){commandError='History unavailable: '+e.message;renderAlerts();}}
}
function settings(){
 let schedule=null, known=false;
 if($('schedule-source').value==='manual'){
  const t=$('minutes').value;const n=t===''?null:Number(t);
  if(n!==null&&(!Number.isInteger(n)||n<0||n>525600))throw new Error('Enter a valid whole number of minutes (0–525600).');
  schedule={lecture_scheduled:$('lecture-active').checked,minutes_to_next_lecture:n,is_holiday:$('holiday').checked};
  known=$('known').checked;
 }else if(mode==='demo'&&snapshot?.schedule){const {lecture_scheduled,minutes_to_next_lecture,is_holiday,next_60min_known}=snapshot.schedule;schedule={lecture_scheduled,minutes_to_next_lecture,is_holiday};known=next_60min_known;}
 return {schedule,next_60min_known:known,vacancy_confirmed:$('vacancy').checked,manual_override:$('override').checked,comfort_target_c:Number($('target').value),explain:$('explain').checked};
}
async function calculate(){
 if(!snapshot||planning||(mode==='live'&&!snapshot.fresh))return;
 let opts;try{opts=settings();}catch(e){planError=e.message;renderPlan();return;}
 const g=generation, seq=++requestSeq, thisMode=mode;planning=true;planError='';planResult=null;renderPlan();drawChart();
 try{
  let result;
  if(thisMode==='demo')result=await request('/api/control/plan',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({...opts,history:snapshot.history})});
  else{
   const q=new URLSearchParams();Object.entries(opts).forEach(([key,val])=>{if(key==='schedule'){if(val)Object.entries(val).forEach(([k,v])=>{if(v!==null)q.set(k,String(v));});}else q.set(key,String(val));});
   result=await request('/api/control/latest?'+q.toString());
  }
  if(g===generation&&seq===requestSeq&&(thisMode==='demo'||snapshot?.fresh))planResult=result;
 }catch(e){if(g===generation&&seq===requestSeq)planError=e.message;}
 finally{if(g===generation&&seq===requestSeq){planning=false;renderPlan();renderAlerts();drawChart();}}
}
$('plan').addEventListener('click',calculate);
$('schedule-source').addEventListener('change',()=>{$('manual-schedule').disabled=$('schedule-source').value!=='manual';});
document.querySelectorAll('.settings input,.settings select').forEach(el=>el.addEventListener('change',()=>{planResult=null;planError='Settings changed. Calculate a new plan.';requestSeq++;planning=false;renderPlan();drawChart();}));
function changeDraft(next){draft=next;dirty=true;draftRevision++;render();}
$('minus').addEventListener('click',()=>changeDraft({...draft,temp:clamp(draft.temp-1,17,32)}));$('plus').addEventListener('click',()=>changeDraft({...draft,temp:clamp(draft.temp+1,17,32)}));$('power-switch').addEventListener('click',()=>changeDraft({...draft,power:!draft.power}));
$('use-plan').addEventListener('click',()=>{const i=planResult?.proposed_intent;if(i)changeDraft({power:i.desired_ac_power,temp:clamp(Math.round(i.desired_setpoint_c??draft.temp),17,32)});});
$('apply').addEventListener('click',()=>{
 if(!canSend()||sending)return;
 confirmedDraft={...draft,mode,generation,revision:draftRevision};set('confirm-title',mode==='demo'?'Simulate AC settings?':'Apply AC settings?');set('confirm-summary',power(draft.power)+' · absolute setpoint '+draft.temp+'°C');
 $('token-field').hidden=mode==='demo';$('token').value='';$('token').required=mode==='live';
 set('confirm-note',mode==='demo'?'This adds a local demo history entry only; no MQTT or physical action.':'This sends a manual absolute-state command to your ESP32. An acknowledgement is not proof that the AC changed.');set('confirm-error','');$('confirm').showModal();
});
$('cancel').addEventListener('click',()=>{if(!sending)$('confirm').close();});
$('confirm').addEventListener('cancel',event=>{if(sending)event.preventDefault();});
$('confirm').addEventListener('close',()=>{$('token').value='';confirmedDraft=null;});
$('confirm-form').addEventListener('submit',async event=>{
 event.preventDefault();const d=confirmedDraft;if(sending)return;
 if(!d||d.generation!==generation||d.revision!==draftRevision||!canSend()){set('confirm-error','State changed or connection unavailable. Cancel and review again.');return;}
 sending=true;$('confirm-send').disabled=true;$('cancel').disabled=true;commandError='';render();
 try{
  if(d.mode==='demo'){const id=Date.now();demoCommands.unshift({id,timestamp:new Date().toISOString(),desired_ac_power:d.power,desired_ac_temperature:d.temp,delivery_status:'simulated_only',ack_reason:'No MQTT or IR transmission'});lastCommandId=id;commands=demoCommands.slice();}
  else {const result=await request('/api/ac-command',{method:'POST',headers:{'Content-Type':'application/json','x-control-token':$('token').value},body:JSON.stringify({device_id:'room_01',command:'SET_STATE',ac_power:d.power,ac_temperature:d.temp})});lastCommandId=result.command_id;set('command-status','Command #'+lastCommandId+' queued; waiting for ESP32.');}
  $('confirm').close();refreshCommands();
 }catch(e){set('confirm-error',e.message+' Review command history before retrying.');commandError=e.message;refreshCommands();}
 finally{sending=false;$('confirm-send').disabled=false;$('cancel').disabled=false;render();}
});
$('refresh-commands').addEventListener('click',refreshCommands);
$('export').addEventListener('click',()=>{
 if(mode==='live'){window.location.assign('/api/export/csv');return;}
 const rows=snapshot?.recent||[];const keys=['timestamp','indoor_temperature','indoor_humidity','outdoor_temperature','motion','ac_power','ac_temperature','ac_state_known'];
 const blob=new Blob([keys.join(',')+'\n'+rows.map(r=>keys.map(k=>r[k]??'').join(',')).join('\n')],{type:'text/csv'});const href=URL.createObjectURL(blob),a=document.createElement('a');a.href=href;a.download='climatesense-demo.csv';a.click();setTimeout(()=>URL.revokeObjectURL(href),1000);
});
function drawDial(){
 if(page!=='overview')return;const c=$('dial'),ctx=c.getContext('2d');if(!ctx)return;
 const dpr=Math.min(devicePixelRatio||1,2),w=c.clientWidth,h=c.clientHeight;if(!w||!h)return;c.width=w*dpr;c.height=h*dpr;ctx.scale(dpr,dpr);
 const x=w/2,y=h*.50,r=Math.min(w*.38,h*.42),start=Math.PI*.76,end=Math.PI*2.24,angle=start+(end-start)*(draft.temp-17)/15;
 ctx.lineCap='round';ctx.strokeStyle='#c9e9d824';ctx.lineWidth=11;ctx.beginPath();ctx.arc(x,y,r,start,end);ctx.stroke();
 const grad=ctx.createLinearGradient(x-r,y+r,x+r,y-r);grad.addColorStop(0,'#6fbca6');grad.addColorStop(1,'#d3f5d9');ctx.strokeStyle=grad;ctx.beginPath();ctx.arc(x,y,r,start,angle);ctx.stroke();
 for(let i=0;i<=15;i++){const a=start+(end-start)*i/15,inner=r-15,outer=inner-(i%5===0?8:4);ctx.strokeStyle=i<=(draft.temp-17)?'#b7efd5':'#a7bfb460';ctx.lineWidth=i%5===0?1.8:1;ctx.beginPath();ctx.moveTo(x+Math.cos(a)*inner,y+Math.sin(a)*inner);ctx.lineTo(x+Math.cos(a)*outer,y+Math.sin(a)*outer);ctx.stroke();}
 ctx.fillStyle='#ecfff2';ctx.beginPath();ctx.arc(x+Math.cos(angle)*r,y+Math.sin(angle)*r,5,0,2*Math.PI);ctx.fill();
 ctx.fillStyle='#c0d3c8';ctx.font='11px Manrope, sans-serif';ctx.textAlign='center';ctx.fillText('17°',x-r*.72,y+r*.94);ctx.fillText('32°',x+r*.72,y+r*.94);
}
function drawChart(){
 if(page!=='overview')return;const c=$('chart'),ctx=c.getContext('2d');if(!ctx)return;const w=c.clientWidth,h=c.clientHeight;if(!w||!h)return;const dpr=Math.min(devicePixelRatio||1,2);c.width=w*dpr;c.height=h*dpr;ctx.scale(dpr,dpr);
 const type=$('chart-type').value, s=snapshot, p=planResult, data=s?.history||[], lines=[];let axisType='time', note='', legend='';
 if(type==='scenario'){
  axisType='minute';const sc=p?.thermal_scenarios;
  if(sc){lines.push({points:sc.off_trace.map(z=>[z.minute,z.temperature_c]),color:'#e6c397'},{points:sc.on_now_trace.map(z=>[z.minute,z.temperature_c]),color:'#b0ead6'});}
  note='Experimental thermal scenarios; not validated causal effects or guaranteed cooling.';
  legend='Cooling off / cooling on';
 }else{
  const key=type==='outdoor'?'outdoor_temperature':'indoor_temperature';
  const points=data.filter(r=>r[key]!=null).map(r=>[Date.parse(r.timestamp),r[key]]);
  if(points.length)lines.push({points,color:'#b0ead6'});
  const forecast=p?.forecast_60min;
  if(type==='indoor'&&forecast){const from=Date.parse(forecast.as_of),to=Date.parse(forecast.forecast_for);lines.push({points:[[from,forecast.current_indoor_temperature_c],[to,forecast.predicted_indoor_temperature_c]],color:'#e6c397',dashed:true});}
  legend=type==='outdoor'?'Outdoor readings':'Recorded indoor readings'+(forecast?' / +60 min RF endpoint':'');
  note=type==='outdoor'?'Stored outdoor readings from the backend; no invented future weather.':'Dashed guide connects the model input to its single +60-minute endpoint; no intermediate RF predictions.';
 }
 const legendEl=$('chart-legend');legendEl.replaceChildren();
 const item=(title,style)=>{const i=document.createElement('i');if(style)i.className=style;const span=document.createElement('span');span.textContent=title;legendEl.append(i,span);};
 if(type==='scenario'){item('Cooling off','warm');item('Cooling on','');}
 else{item(type==='outdoor'?'Outdoor readings':'Recorded indoor readings','');if(type==='indoor'&&p?.forecast_60min)item('+60 min RF endpoint','dashed');}
 set('chart-note',note);
 const all=lines.flatMap(l=>l.points).filter(([x,y])=>Number.isFinite(x)&&Number.isFinite(y));
 $('chart-empty').hidden=all.length>0;if(!all.length){set('chart-empty',type==='scenario'?'Calculate a plan with a thermal scenario':'Waiting for temperature readings');return;}
 const pad={l:36,r:13,t:13,b:28},x0=Math.min(...all.map(a=>a[0])),x1=Math.max(...all.map(a=>a[0])),rawMin=Math.min(...all.map(a=>a[1])),rawMax=Math.max(...all.map(a=>a[1]));
 const ymin=Math.floor(rawMin-0.4),ymax=Math.max(ymin+2,Math.ceil(rawMax+0.4));const X=x=>pad.l+(x-x0)/(x1-x0||1)*(w-pad.l-pad.r),Y=y=>h-pad.b-(y-ymin)/(ymax-ymin)*(h-pad.t-pad.b);
 ctx.font='10px Manrope, sans-serif';ctx.fillStyle='#b8c7c0';ctx.lineWidth=1;ctx.textAlign='right';
 for(let i=0;i<=4;i++){const v=ymin+(ymax-ymin)*i/4,y=Y(v);ctx.strokeStyle='#d5e8dc1f';ctx.beginPath();ctx.moveTo(pad.l,y);ctx.lineTo(w-pad.r,y);ctx.stroke();ctx.fillText(v.toFixed(1)+'°',pad.l-5,y+3);}
 ctx.textAlign='center';const ticks=x1===x0?1:(w<350?3:4);for(let i=0;i<ticks;i++){const x=x0+(x1-x0)*i/(ticks-1||1);ctx.textAlign=i===0?'left':i===ticks-1?'right':'center';ctx.fillText(axisType==='minute'?Math.round(x)+'m':stamp(new Date(x).toISOString(),false),X(x),h-7);}
 for(const l of lines){ctx.strokeStyle=l.color;ctx.lineWidth=2.2;ctx.lineJoin='round';ctx.setLineDash(l.dashed?[5,5]:[]);ctx.beginPath();let previous=null;for(const [x,y] of l.points){if(!Number.isFinite(x)||!Number.isFinite(y)){previous=null;continue;}if(previous===null||(!l.dashed&&axisType==='time'&&x-previous>360000))ctx.moveTo(X(x),Y(y));else ctx.lineTo(X(x),Y(y));previous=x;}ctx.stroke();ctx.setLineDash([]);if(l.dashed||l.points.length===1){const [x,y]=l.points.at(-1);if(Number.isFinite(y)){ctx.fillStyle=l.color;ctx.beginPath();ctx.arc(X(x),Y(y),4,0,Math.PI*2);ctx.fill();}}}
 c.setAttribute('aria-label',legend+'. Range '+num(rawMin,1,'°C')+' to '+num(rawMax,1,'°C')+'. '+note);
}
function drawAll(){drawDial();drawChart();}
$('chart-type').addEventListener('change',drawChart);window.addEventListener('resize',drawAll);
function renderAutomation(){
 if(!$('auto-status-pill'))return;
 const s=snapshot;
 const m=autoState.estop?'stopped':autoState.mode;
 pill('auto-status-pill',m==='stopped'?'Preview · E-Stop':m==='off'?'Preview · Off':m==='dry_run'?'Preview · Dry-run':'Preview · Live Auto',m==='stopped'?'bad':m==='dry_run'?'good':'warn');
 pill('auto-next-eval',m==='stopped'?'Loop: halted':m==='off'?'Loop: idle':'Loop: every '+autoState.interval+'m (preview)',m==='dry_run'?'good':'');
 const banner=$('auto-banner');
 banner.className='notice auto-banner'+(m==='dry_run'?' good':'');
 banner.textContent=m==='stopped'?'Emergency stop preview active — automation would stay halted until manually cleared. (Backend scheduler not connected yet.)':m==='live'?'Live Auto selected in preview only — requires backend auto-scheduler and ESP32 source: "auto" before any command can be sent.':m==='dry_run'?'Dry-run preview — shows how decisions would be logged without sending MQTT/IR commands. (Backend scheduler not connected yet.)':'Design preview only — backend auto-scheduler is not connected yet. Changing settings here will not send commands to your AC.';
 document.querySelectorAll('[data-auto-mode]').forEach(b=>{const on=!autoState.estop&&b.dataset.autoMode===autoState.mode;b.classList.toggle('selected',on);b.setAttribute('aria-pressed',String(on));});
 const eb=$('auto-estop');eb.classList.toggle('active',autoState.estop);eb.textContent=autoState.estop?'Clear emergency stop':'Emergency stop';
 const pred=autoState.policy==='predictive';
 $('auto-predictive-panel').hidden=!pred;$('auto-ladder-panel').hidden=pred;
 set('auto-summary-policy',pred?'AI predictive':'Temp ladder');
 set('auto-summary-interval','Every '+autoState.interval+' min');
 set('auto-summary-target',pred?autoState.target+'°C':'22–25°C');
 set('auto-summary-last',autoLog.length?autoLog[0].decision+' · '+autoLog[0].time:'None (preview)');
 pill('ready-telemetry',!s?'Checking':s.fresh?'Ready':'Stale',s?.fresh?'good':'warn');
 pill('ready-mqtt',!s?'Checking':s.mqtt_connected?'Connected':'Offline',s?.mqtt_connected?'good':'warn');
 pill('ready-token',!s?'Checking':s.control_configured?'Configured':'Missing',s?.control_configured?'good':'warn');
 pill('ready-backend','Not connected','warn');
 const readyCount=(s?.fresh?1:0)+(s?.mqtt_connected?1:0)+(s?.control_configured?1:0);
 pill('auto-ready-pill',readyCount+'/4 ready','warn');
 fillTable('auto-log-rows',autoLog.map(r=>[r.time,label(r.mode),r.temp,r.decision,r.target,r.reason]),6,'No preview decisions logged.');
}
function addAutoPreviewLog(decision,reason,target='—'){
 const t=stamp(new Date().toISOString(),false);
 const room=snapshot?.latest?.indoor_temperature!=null?num(snapshot.latest.indoor_temperature,1,'°C'):'—';
 autoLog.unshift({time:t,mode:autoState.estop?'estop':autoState.mode,temp:room,decision,target,reason});
 autoLog=autoLog.slice(0,20);
}
function initAutomation(){
 if(!$('auto-policy'))return;
 document.querySelectorAll('[data-auto-mode]').forEach(b=>b.addEventListener('click',()=>{
  autoState.estop=false;autoState.mode=b.dataset.autoMode;
  addAutoPreviewLog('MODE → '+label(autoState.mode).toUpperCase(),'Preview mode switched (no backend action)');
  renderAutomation();
 }));
 $('auto-estop').addEventListener('click',()=>{
  autoState.estop=!autoState.estop;
  addAutoPreviewLog(autoState.estop?'EMERGENCY STOP':'E-STOP CLEARED',autoState.estop?'All auto commands would halt immediately':'Returned to '+label(autoState.mode)+' preview');
  renderAutomation();
 });
 $('auto-policy').addEventListener('change',()=>{autoState.policy=$('auto-policy').value;renderAutomation();});
 $('auto-target').addEventListener('change',()=>{autoState.target=Number($('auto-target').value);renderAutomation();});
 $('auto-interval').addEventListener('change',()=>{autoState.interval=Number($('auto-interval').value);renderAutomation();});
 $('auto-save').addEventListener('click',()=>{
  autoState.onAbove=Number($('auto-on-above').value);autoState.offBelow=Number($('auto-off-below').value);
  autoState.precool=Number($('auto-precool').value);autoState.offRule=$('auto-off-rule').value;
  autoState.manualHold=Number($('auto-manual-hold').value);autoState.minOff=Number($('auto-min-off').value);
  autoState.minOn=Number($('auto-min-on').value);autoState.setpointHold=Number($('auto-setpoint-hold').value);
  autoState.guards={stale:$('guard-stale').checked,unknown:$('guard-unknown').checked,ack:$('guard-ack').checked,remote:$('guard-remote').checked};
  addAutoPreviewLog('DRAFT SAVED','Stored locally in browser only',autoState.policy==='predictive'?autoState.target+'°C':'Ladder');
  set('auto-save-status','Draft saved in browser only at '+stamp(new Date().toISOString(),false)+' (backend not connected).');
  renderAutomation();
 });
 $('auto-reset').addEventListener('click',()=>{
  autoState={mode:'off',estop:false,policy:'predictive',target:24,onAbove:26,offBelow:23,precool:30,offRule:'vacancy_pir',interval:3,manualHold:20,minOff:10,minOn:15,setpointHold:15,guards:{stale:true,unknown:true,ack:true,remote:true}};
  $('auto-policy').value='predictive';$('auto-target').value='24';$('auto-on-above').value='26';$('auto-off-below').value='23';$('auto-precool').value='30';$('auto-off-rule').value='vacancy_pir';
  $('auto-interval').value='3';$('auto-manual-hold').value='20';$('auto-min-off').value='10';$('auto-min-on').value='15';$('auto-setpoint-hold').value='15';
  $('guard-stale').checked=true;$('guard-unknown').checked=true;$('guard-ack').checked=true;$('guard-remote').checked=true;
  set('auto-save-status','Defaults restored (browser preview only).');
  renderAutomation();
 });
 $('auto-clear-log').addEventListener('click',()=>{autoLog=[];renderAutomation();});
}
initAutomation();
clock();setInterval(clock,1000);switchMode(mode);setInterval(refresh,5000);
