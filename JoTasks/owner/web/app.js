'use strict';
const $ = id => document.getElementById(id);
let needsSetup=false;
const statuses = {queued:'Wartet',running:'Läuft',done:'Erledigt',failed:'Fehler',paused:'Pausiert',cancelled:'Abgebrochen'};
function message(s){$('msg').textContent=s;}
async function api(path, method='GET', obj){
 const options={method,credentials:'same-origin',headers:{'X-JoTasks':'1'}};
 if(obj!==undefined){options.headers['Content-Type']='application/json';options.body=JSON.stringify(obj);}
 const res=await fetch('/api/'+path,options);
 const data=await res.json();
 if(!res.ok)throw Error(data.error||'HTTP '+res.status);
 return data;
}
async function check(){const x=await api('me');needsSetup=x.needs_setup;$('auth').hidden=x.authenticated;$('main').hidden=!x.authenticated;$('authTitle').textContent=needsSetup?'Ersteinrichtung':'Anmeldung';$('pairLabel').hidden=!needsSetup;$('help').textContent=needsSetup?'Einmaligen Einrichtungscode am PC mit python3 /home/jo-operator/JoTasks/jotasks.py setup-code anzeigen und ein sicheres Passwort festlegen.':'Bitte mit deinem lokalen JoTasks-Passwort anmelden.'; if(x.authenticated)await refresh();}
$('authForm').addEventListener('submit',async e=>{e.preventDefault();try{if(needsSetup)await api('setup','POST',{pairing:$('pair').value,password:$('password').value});const x=await api('login','POST',{password:$('password').value});$('password').value='';message('');await check();}catch(err){message(err.message);}});
$('createForm').addEventListener('submit',async e=>{e.preventDefault();try{await api('jobs','POST',{kind:$('kind').value,title:$('title').value,priority:Number($('priority').value),repeat_seconds:Number($('every').value)*3600});$('title').value='';message('Auftrag gespeichert.');await refresh();}catch(err){message(err.message);}});
$('refresh').addEventListener('click',refresh);
$('logout').addEventListener('click',async()=>{await api('logout','POST',{});await check();});
function el(tag,text){const n=document.createElement(tag);if(text!==undefined)n.textContent=text;return n;}
async function refresh(){try{const d=await api('jobs');$('github').textContent='GitHub-Auftragskanal: '+(d.github_enabled?'aktiv':'noch nicht aktiv');const sel=$('kind');if(!sel.options.length)for(const [k,label] of Object.entries(d.kinds)){const opt=el('option',label);opt.value=k;sel.append(opt);}const root=$('jobs');root.replaceChildren();if(!d.jobs.length)root.append(el('p','Noch keine Aufträge.'));for(const j of d.jobs){const div=el('article');div.className='job';const head=el('strong','#'+j.id+' · '+j.title);const state=el('span',j.status==='queued'&&j.last_outcome==='failed'?'Wartet · letzter Lauf fehlerhaft':(statuses[j.status]||j.status));state.className='status '+(j.status==='queued'&&j.last_outcome==='failed'?'failed':j.status);head.append(state);div.append(head,el('div',j.kind+' · Priorität '+j.priority+' · '+(j.origin==='github'?'GitHub':'Lokal')+' · '+j.created));div.lastChild.className='meta';if(j.result){const details=el('details');details.append(el('summary','Ergebnis ansehen'),el('pre',j.result));div.append(details);}for(const [label,action] of j.status==='queued'?[['Pausieren','pause'],['Abbrechen','cancel']]:j.status==='paused'?[['Fortsetzen','resume'],['Abbrechen','cancel']]:j.status==='failed'?[['Erneut versuchen','retry']]:[]){const b=el('button',label);b.className='secondary';b.onclick=async()=>{try{await api('jobs/'+j.id+'/'+action,'POST',{});await refresh();}catch(e){message(e.message);}};div.append(b);}root.append(div);}}catch(err){message(err.message);}}
check().catch(e=>message(e.message));setInterval(()=>{if(!$('main').hidden)refresh();},15000);
