'use strict';
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
const state = {csrf:'',user:null,users:[],clients:[],clientsTotal:0,page:1,appointments:[],dashboard:null,selected:null,view:'dashboard'};
const STATUSES=['Nuevo','Call Back','Potencial',...Array.from({length:9},(_,i)=>`No Answer ${i+1}`),'Contactado','No interesado','Cerrado'];
const text=(value)=>String(value??'');
const esc=(s)=>text(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const initials=(s)=>text(s).trim().split(/\s+/).slice(0,2).map(a=>a[0]||'').join('').toUpperCase()||'?';
const fullname=(s)=>text(s).trim().split(/\s+/)[0]||'equipo';
const statusClass=(s)=>s==='Potencial'?'potential':s==='Call Back'?'callback':s.startsWith('No Answer')?'noanswer':s==='Cerrado'?'closed':'';
const statusBadge=(s)=>`<span class="badge-status ${statusClass(text(s))}">${esc(s)}</span>`;
const niceDate=(s,opts)=>{try{return new Intl.DateTimeFormat('es-CO',opts||{dateStyle:'medium',timeStyle:'short'}).format(new Date(s))}catch{return text(s)}};
const dayOf=(s)=>{const d=new Date(s);return isNaN(d)?'--':String(d.getDate()).padStart(2,'0')};
const monthOf=(s)=>{const d=new Date(s);return isNaN(d)?'--':new Intl.DateTimeFormat('es-CO',{month:'short'}).format(d).replace('.','')};
const timeOf=(s)=>niceDate(s,{hour:'2-digit',minute:'2-digit'});
const empty=(title,caption)=>`<div class="empty-state"><div class="empty-symbol">◈</div><strong>${esc(title)}</strong><p>${esc(caption)}</p></div>`;
function notify(message,error=false){let el=$('#toast');el.textContent=message;el.classList.toggle('error',error);el.hidden=false;clearTimeout(notify.t);notify.t=setTimeout(()=>el.hidden=true,4700)}
async function api(path,opts={}){
 const options={credentials:'same-origin',...opts,headers:{...opts.headers}};
 if(opts.body && typeof opts.body!=='string') {options.body=JSON.stringify(opts.body);options.headers['Content-Type']='application/json'}
 if(options.method && !['GET','HEAD'].includes(options.method)){options.headers['X-CSRF-Token']=state.csrf;}
 let res;try{res=await fetch(path,options)}catch{throw Error('Sin conexión con el servidor. Verifica que BassCRM esté encendido.')}
 let result;try{result=await res.json()}catch{throw Error('Respuesta inesperada del servidor.')}
 if(!res.ok){if(res.status===401 && path!=='/api/login'){state.user=null;showLogin()}throw Error(result.error||`Error ${res.status}`)}
 return result;
}
async function boot(){
 try{let r=await api('/api/session');state.csrf=r.csrf;state.user=r.user;$('#loading').hidden=true;if(state.user){await showApp()}else{showLogin()}}
 catch(e){$('#loading').innerHTML=`<p>No se puede abrir BassCRM.</p><p>${esc(e.message)}</p><button class="btn primary" id="reload-app">Reintentar</button>`;$('#reload-app').onclick=()=>location.reload()}
}
function showLogin(){$('#login-screen').hidden=false;$('#app').hidden=true;$('#loading').hidden=true;$('#login-password').value='';$('#login-username').focus()}
async function showApp(){
 $('#login-screen').hidden=true;$('#app').hidden=false;
 document.body.classList.toggle('agent-mode',state.user.role!=='admin');
 const first=fullname(state.user.full_name);
 $('#welcome-name').textContent=`Buen día, ${first}.`;
 $('#side-name').textContent=state.user.full_name;
 $('#side-role').textContent=state.user.role==='admin'?'Administrador':'Trabajador';
 $('#top-user').textContent=first;
 $('#side-avatar').textContent=initials(state.user.full_name);
 $('#top-avatar').textContent=initials(state.user.full_name);
 $('#password-warning').hidden=!state.user.must_change_password;
 const now=new Date();
 $('#today-label').textContent=new Intl.DateTimeFormat('es-CO',{day:'numeric',month:'short',year:'numeric'}).format(now);
 $('#dashboard-date').textContent=new Intl.DateTimeFormat('es-CO',{day:'numeric',month:'long',year:'numeric'}).format(now);
 renderStatusOptions();
 try{await refreshEverything()}catch(e){notify(e.message,true)}
 navigate(state.view);
}
function renderStatusOptions(){
 $('#filter-status').innerHTML='<option value="all">Todos los estados</option>'+STATUSES.map(s=>`<option value="${esc(s)}">${esc(s)}</option>`).join('');
 $$('.status-select').forEach(el=>el.innerHTML=STATUSES.map(s=>`<option value="${esc(s)}">${esc(s)}</option>`).join(''));
}
async function refreshEverything(){await Promise.all([loadUsers(),loadClients(),loadAppointments(),loadDashboard()]);renderTeam();renderProfile();}
async function loadUsers(){let d=await api('/api/users');state.users=d.users;const agentOpts=state.users.filter(u=>u.is_active).map(u=>`<option value="${u.id}">${esc(u.full_name)} (${esc(u.username)})</option>`).join('');
 $('.agent-select') && $$('.agent-select').forEach(el=>{let existing=el.value;el.innerHTML=`<option value="">Sin asignar / mi cuenta</option>`+agentOpts;el.value=existing||''});
 $('#filter-agent').innerHTML='<option value="">Todos los agentes</option><option value="unassigned">Sin asignar</option>'+state.users.map(u=>`<option value="${u.id}">${esc(u.full_name)}</option>`).join('');
}
async function loadClients(){
 const params=new URLSearchParams({search:$('#client-search').value.trim(),status:$('#filter-status').value||'all',page:state.page});
 if(state.user.role==='admin' && $('#filter-agent').value)params.set('assignee',$('#filter-agent').value);
 let result=await api('/api/clients?'+params);state.clients=result.clients;state.clientsTotal=result.total;renderClients();
}
function renderClients(){const body=$('#clients-body');
 if(!state.clients.length) body.innerHTML=`<tr><td colspan="6">${empty('No hay clientes en esta vista','Añade un cliente o modifica los filtros para ver resultados.')}</td></tr>`;
 else body.innerHTML=state.clients.map((c,i)=>`<tr><td><div class="client-person"><span class="client-initials ${i%3===1?'alt':i%3===2?'alt2':''}">${esc(initials(c.full_name))}</span><div><button type="button" data-open-client="${c.id}">${esc(c.full_name)}</button><small>ID #${c.id} · ${esc(c.campaign||'Sin campaña')}</small></div></div></td><td><div class="contact-lines">${esc(c.phone||'Sin teléfono')}<small>${esc(c.email||'Sin correo')}</small></div></td><td>${esc(c.country||'—')}</td><td>${statusBadge(c.status)}</td><td>${esc(c.assigned_name||'Sin asignar')}</td><td><button class="open-row" data-open-client="${c.id}" type="button">Ver ficha ↗</button></td></tr>`).join('');
 $('#clients-counter').textContent=`${state.clientsTotal} cliente${state.clientsTotal===1?'':'s'}`;
 $('#page-info').textContent=`Página ${state.page} de ${Math.max(1,Math.ceil(state.clientsTotal/100))}`;
 $('#prev-page').disabled=state.page<=1;
 $('#next-page').disabled=state.page*100>=state.clientsTotal;
}
async function loadDashboard(){state.dashboard=await api('/api/dashboard');renderDashboard()}
function renderDashboard(){const d=state.dashboard;if(!d)return;
 const map=Object.fromEntries(d.statuses.map(s=>[s.status,s.count]));
 $('#stat-total').textContent=d.total_clients;
 $('#stat-potencial').textContent=map.Potencial||0;
 $('#stat-callback').textContent=map['Call Back']||0;
 $('#stat-appointments').textContent=d.appointments_24h;
 $('#dash-appointments').innerHTML=d.appointments.length?d.appointments.map(a=>`<div class="appt-preview-row"><div class="date-square"><strong>${dayOf(a.starts_at)}</strong><small>${monthOf(a.starts_at)}</small></div><div class="appt-preview-main"><strong>${esc(a.client_name)} · ${esc(a.title)}</strong><span>${esc(a.agent_name)}</span></div><span class="appt-time">${timeOf(a.starts_at)}</span></div>`).join(''):empty('Agenda despejada','Aún no hay citas próximas. Abre un cliente para crear una.');
 const keys=['Potencial','Call Back','Nuevo','Contactado'];const colors=['green','orange','','blue'];
 $('#status-summary').innerHTML=d.total_clients?keys.map((key,i)=>`<div class="summary-item"><div class="summary-top"><span>${esc(key)}</span><b>${map[key]||0}</b></div><div class="progress-track"><div class="progress-fill ${colors[i]}" style="width:${Math.round(((map[key]||0)/d.total_clients)*100)}%"></div></div></div>`).join('')+'<p class="subtle" style="font-size:10px;color:#a5adbd">Otros estados incluidos en el total general.</p>':empty('Aún no hay actividad','Los estados aparecerán cuando agregues clientes.');
}
async function loadAppointments(){let d=await api('/api/appointments');state.appointments=d.appointments;renderAppointments()}
function renderAppointments(){const filter=$('#appointment-filter').value||'scheduled';let arr=state.appointments.filter(a=>filter==='all'||a.status===filter);
 if(filter==='scheduled')arr=arr.sort((a,b)=>new Date(a.starts_at)-new Date(b.starts_at));
 $('#appointments-list').innerHTML=arr.length?arr.map(a=>`<div class="appointment-row"><div class="date-square"><strong>${dayOf(a.starts_at)}</strong><small>${monthOf(a.starts_at)}</small></div><div class="appointment-content"><h4>${esc(a.title)}</h4><p><a href="#" data-open-client="${a.client_id}">${esc(a.client_name)}</a> · ${esc(a.client_phone||'Sin teléfono')} · ${esc(a.agent_name)}</p></div><div class="appointment-meta"><strong>${timeOf(a.starts_at)}</strong>${a.status==='scheduled'?'Programada':a.status==='completed'?'Finalizada':'Cancelada'}</div><div class="appointment-actions">${a.status==='scheduled'?`<button type="button" class="mini-btn" data-apid="${a.id}" data-apstatus="completed">Completar</button><button type="button" class="mini-btn red" data-apid="${a.id}" data-apstatus="cancelled">Cancelar</button>`:''}</div></div>`).join(''):empty('No hay citas con este filtro','Programa una cita desde la ficha de un cliente.');
}
function renderTeam(){if(state.user.role!=='admin')return;
 $('#team-list').innerHTML=state.users.map(u=>`<article class="team-card"><div class="team-head"><div class="team-avatar">${esc(initials(u.full_name))}</div><div><h3>${esc(u.full_name)}</h3><p>@${esc(u.username)} ${u.is_active?'':'· Desactivado'}</p></div></div><span class="role-chip">${u.role==='admin'?'Administrador':'Trabajador'}</span><div class="team-stats"><span>Clientes asignados</span><strong>${u.client_count}</strong></div><div class="team-stats"><span>Estado de cuenta</span><strong style="font-size:11px;color:${u.is_active?'#1dad8a':'#c65665'}">${u.is_active?'Activo':'Inactivo'}</strong></div><div class="team-actions"><button type="button" class="mini-btn" data-edit-user="${u.id}">Editar perfil</button><button type="button" class="mini-btn" data-reset-user="${u.id}">Contraseña</button></div></article>`).join('');
}
function renderProfile(){const u=state.user;
 $('#profile-avatar').textContent=initials(u.full_name);$('#profile-name').textContent=u.full_name;
 $('#profile-role').textContent=u.role==='admin'?'Administrador':'Trabajador';
 $('#profile-username').textContent=u.username;$('#profile-email').textContent=u.email||'—';
 $('#profile-client-count').textContent=state.users.find(a=>a.id===u.id)?.client_count??0;
}
function navigate(view){if(view==='team' && state.user?.role!=='admin')return;
 state.view=view;$$('.view').forEach(el=>el.hidden=el.id!==`view-${view}`);
 $$('.nav-link').forEach(el=>el.classList.toggle('active',el.dataset.view===view));
 const map={dashboard:['Resumen','Panel general'],clients:['Clientes','Base de clientes'],appointments:['Agenda de citas','Agenda de citas'],team:['Mi equipo','Gestión de trabajadores'],profile:['Mi perfil','Configuración personal']};
 $('#breadcrumb-title').textContent=map[view][0];$('#page-title').textContent=map[view][1];$('#sidebar').classList.remove('open');
 window.scrollTo({top:0,behavior:'smooth'});
}
function closeDrawer(){$('#client-drawer').hidden=true;$('#drawer-overlay').hidden=true;state.selected=null;}
function selectTab(tab){$$('.drawer-tab').forEach(b=>b.classList.toggle('active',b.dataset.tab===tab));
 ['information','comments','dates'].forEach(t=>$('#tab-'+t).hidden=t!==tab);
}
async function openClient(id,tab='information'){
 try{
  const data=await api('/api/clients/'+id);state.selected=data;
  const c=data.client;$('#drawer-title').textContent=c.full_name;$('#drawer-subtitle').textContent=`Cliente #${c.id} · ${c.country||'País no indicado'} · ${c.assigned_name||'Sin asignar'}`;
  let form=$('#edit-client-form');for(let field of ['full_name','phone','email','country','campaign','status'])form.elements[field].value=c[field]||'';
  const select=form.elements['assigned_to'];if(select){select.innerHTML='<option value="">Sin asignar</option>'+state.users.filter(u=>u.is_active).map(u=>`<option value="${u.id}">${esc(u.full_name)}</option>`).join('');select.value=c.assigned_to??''}
  $('#comment-total').textContent=data.comments.length;$('#date-total').textContent=data.appointments.length;
  $('#comments-list').innerHTML=data.comments.length?data.comments.map(m=>`<div class="comment-card"><div class="comment-card-head"><div><strong>${esc(m.author_name)}</strong>${m.is_private?'<span class="private-chip">Personal</span>':''}</div><small>${niceDate(m.created_at)}</small></div><p>${esc(m.body)}</p></div>`).join(''):empty('Sin comentarios todavía','El historial de llamadas y observaciones aparecerá aquí.');
  $('#client-appointments').innerHTML=data.appointments.length?data.appointments.map(a=>`<div class="client-date"><strong>${esc(a.title)}</strong> ${statusBadge(a.status==='scheduled'?'Programada':a.status==='completed'?'Finalizada':'Cancelada')}<p>${niceDate(a.starts_at)} · ${esc(a.agent_name)}</p></div>`).join(''):empty('Sin citas programadas','Agenda la primera reunión con este cliente.');
  const ownerSelect=$('#appointment-form').elements['user_id'];
  if(ownerSelect){ownerSelect.innerHTML=state.users.filter(u=>u.is_active).map(u=>`<option value="${u.id}">${esc(u.full_name)}</option>`).join('');ownerSelect.value=String(c.assigned_to||state.user.id)}
  const localDate=new Date(Date.now()+60*60*1000);localDate.setMinutes(0,0,0);
  const isoLocal=new Date(localDate.getTime()-localDate.getTimezoneOffset()*60000).toISOString().slice(0,16);
  $('#appointment-form').elements['starts_at_local'].value=isoLocal;
  $('#client-drawer').hidden=false;$('#drawer-overlay').hidden=false;selectTab(tab);
 }catch(e){notify(e.message,true)}
}
function closeModal(){$('#modal').hidden=true;$('#modal-overlay').hidden=true;$('#modal-body').innerHTML=''}
function openModal(title,eyebrow,html){$('#modal-title').textContent=title;$('#modal-eyebrow').textContent=eyebrow;$('#modal-body').innerHTML=html;$('#modal').hidden=false;$('#modal-overlay').hidden=false}
function statusOptions(selected='Nuevo'){return STATUSES.map(s=>`<option value="${esc(s)}" ${s===selected?'selected':''}>${esc(s)}</option>`).join('')}
function agentOptions(selected){return '<option value="">Sin asignar</option>'+state.users.filter(u=>u.is_active).map(u=>`<option value="${u.id}" ${Number(selected)===u.id?'selected':''}>${esc(u.full_name)} (@${esc(u.username)})</option>`).join('')}
function newClientModal(){openModal('Agregar nuevo cliente','NUEVO CONTACTO',`<form id="new-client-form" class="stack-form two-cols"><label class="wide">Nombre completo<input name="full_name" placeholder="Nombre y apellido" required maxlength="150"></label><label>Teléfono<input name="phone" type="tel" placeholder="+57..." maxlength="45"></label><label>País<input name="country" placeholder="Colombia" maxlength="100"></label><label class="wide">Correo electrónico<input name="email" type="email" placeholder="cliente@correo.com" maxlength="150"></label><label>Campaña<input name="campaign" placeholder="Campaña de origen" maxlength="150"></label><label>Estado inicial<select name="status">${statusOptions()}</select></label>${state.user.role==='admin'?`<label class="wide">Asignado a<select name="assigned_to">${agentOptions(state.user.id)}</select></label>`:''}<button type="submit" class="btn primary wide">Guardar cliente</button></form>`);
 $('#new-client-form').addEventListener('submit',async(e)=>{e.preventDefault();let form=e.currentTarget;try{let d=Object.fromEntries(new FormData(form));if(d.assigned_to==='')d.assigned_to=null;let r=await api('/api/clients',{method:'POST',body:d});closeModal();await refreshEverything();navigate('clients');notify('Cliente agregado correctamente.');await openClient(r.id)}catch(err){notify(err.message,true)}})
}
function newAgentModal(){openModal('Crear trabajador','PERFIL DEL EQUIPO',`<form id="new-agent-form" class="stack-form"><label>Nombre completo<input name="full_name" placeholder="Nombre del trabajador" required maxlength="150"></label><label>Nombre de usuario<input name="username" placeholder="usuario.agente" required minlength="3" maxlength="60"></label><label>Correo electrónico (opcional)<input name="email" type="email"></label><label>Tipo de acceso<select name="role"><option value="agent">Trabajador</option><option value="admin">Administrador</option></select></label><label>Contraseña inicial<input name="password" type="password" minlength="8" required autocomplete="new-password"></label><p class="form-hint">El trabajador podrá entrar con su usuario y contraseña. Comparte sus credenciales de forma privada.</p><button class="btn primary" type="submit">Crear perfil</button></form>`);
 $('#new-agent-form').addEventListener('submit',async e=>{e.preventDefault();try{await api('/api/users',{method:'POST',body:Object.fromEntries(new FormData(e.currentTarget))});closeModal();await refreshEverything();notify('Perfil de trabajador creado.')}catch(err){notify(err.message,true)}})
}
function editAgentModal(id){let u=state.users.find(u=>u.id===id);if(!u)return;
 openModal('Editar trabajador','CUENTA DE EQUIPO',`<form id="edit-agent-form" class="stack-form"><label>Nombre<input name="full_name" value="${esc(u.full_name)}" required></label><label>Correo<input type="email" name="email" value="${esc(u.email||'')}"></label><label>Estado de la cuenta<select name="is_active"><option value="1" ${u.is_active?'selected':''}>Activa</option><option value="0" ${!u.is_active?'selected':''}>Desactivada</option></select></label><p class="form-hint">Al desactivar una cuenta, su acceso se bloquea. Los clientes quedan asignados hasta que el administrador los reasigne.</p><button class="btn primary" type="submit">Guardar cambios</button></form>`);
 $('#edit-agent-form').addEventListener('submit',async e=>{e.preventDefault();let d=Object.fromEntries(new FormData(e.currentTarget));d.is_active=d.is_active==='1';try{await api(`/api/users/${id}`,{method:'PATCH',body:d});closeModal();await refreshEverything();notify('Perfil actualizado.')}catch(err){notify(err.message,true)}})
}
function resetAgentModal(id){let u=state.users.find(u=>u.id===id);if(!u)return;
 openModal('Restablecer contraseña','SEGURIDAD DE CUENTA',`<p class="form-hint">Trabajador: <b>${esc(u.full_name)}</b>. Se cerrarán sus otras sesiones y deberá cambiar la nueva contraseña.</p><form id="reset-agent-form" class="stack-form"><label>Nueva contraseña provisional<input name="password" type="password" minlength="8" required autocomplete="new-password"></label><button class="btn primary" type="submit">Restablecer contraseña</button></form>`);
 $('#reset-agent-form').addEventListener('submit',async e=>{e.preventDefault();try{await api(`/api/users/${id}/password`,{method:'POST',body:Object.fromEntries(new FormData(e.currentTarget))});closeModal();notify('Contraseña restablecida. Compártela de forma privada.')}catch(err){notify(err.message,true)}})
}
async function afterClientChange(message,tab='information'){const id=state.selected?.client?.id;await refreshEverything();if(id)await openClient(id,tab);notify(message)}
function registerEvents(){
 $('#login-form').addEventListener('submit',async e=>{e.preventDefault();$('#login-error').hidden=true;const btn=$('.login-submit');btn.disabled=true;
 try{let r=await api('/api/login',{method:'POST',body:Object.fromEntries(new FormData(e.currentTarget))});state.user=r.user;state.csrf=r.csrf;state.view='dashboard';await showApp()}
 catch(err){$('#login-error').textContent=err.message;$('#login-error').hidden=false}finally{btn.disabled=false}});
 $('#toggle-password').addEventListener('click',()=>{$('#login-password').type=$('#login-password').type==='password'?'text':'password'});
 $('#logout').addEventListener('click',async()=>{try{let r=await api('/api/logout',{method:'POST',body:{}});state.csrf=r.csrf;state.user=null;closeDrawer();closeModal();showLogin();notify('Sesión finalizada.')}catch(err){notify(err.message,true)}});
 $('#menu-toggle').addEventListener('click',()=>$('#sidebar').classList.toggle('open'));
 document.addEventListener('click',async e=>{
  const nav=e.target.closest('[data-view]');if(nav){navigate(nav.dataset.view);return}
  const act=e.target.closest('[data-action]');if(act){if(act.dataset.action==='new-client')newClientModal();if(act.dataset.action==='new-agent')newAgentModal();if(act.dataset.action==='upload-leads')$('#csv-file').click();return}
  const client=e.target.closest('[data-open-client]');if(client){e.preventDefault();await openClient(Number(client.dataset.openClient));return}
  const agent=e.target.closest('[data-edit-user]');if(agent){editAgentModal(Number(agent.dataset.editUser));return}
  const reset=e.target.closest('[data-reset-user]');if(reset){resetAgentModal(Number(reset.dataset.resetUser));return}
  const ap=e.target.closest('[data-apstatus]');if(ap){try{await api(`/api/appointments/${ap.dataset.apid}`,{method:'PATCH',body:{status:ap.dataset.apstatus}});await Promise.all([loadAppointments(),loadDashboard()]);notify('Cita actualizada.')}catch(err){notify(err.message,true)}}
 });
 $('#close-drawer').addEventListener('click',closeDrawer);$('#drawer-overlay').addEventListener('click',closeDrawer);
 $('#close-modal').addEventListener('click',closeModal);$('#modal-overlay').addEventListener('click',closeModal);
 document.addEventListener('keydown',e=>{if(e.key==='Escape'){if(!$('#modal').hidden)closeModal();else if(!$('#client-drawer').hidden)closeDrawer()}});
 $$('.drawer-tab').forEach(b=>b.addEventListener('click',()=>selectTab(b.dataset.tab)));
 $('#edit-client-form').addEventListener('submit',async e=>{e.preventDefault();let id=state.selected?.client?.id;if(!id)return;
 try{let d=Object.fromEntries(new FormData(e.currentTarget));if(state.user.role!=='admin')delete d.assigned_to;else if(!d.assigned_to)d.assigned_to=null;
 await api(`/api/clients/${id}`,{method:'PATCH',body:d});await afterClientChange('Cliente actualizado.')}catch(err){notify(err.message,true)}});
 $('#archive-client').addEventListener('click',async()=>{let id=state.selected?.client?.id;if(!id)return;
 if(!window.confirm('¿Archivar este cliente? Quedará oculto para todos, pero sus comentarios y citas permanecerán guardados.'))return;
 try{await api(`/api/clients/${id}`,{method:'DELETE',body:{}});closeDrawer();await refreshEverything();notify('Cliente archivado.')}catch(err){notify(err.message,true)}});
 $('#comment-form').addEventListener('submit',async e=>{e.preventDefault();const id=state.selected?.client?.id;if(!id)return;let f=e.currentTarget;
 try{await api(`/api/clients/${id}/comments`,{method:'POST',body:{body:f.elements.body.value,is_private:f.elements.is_private.checked}});
 f.reset();await afterClientChange('Comentario registrado.','comments')}catch(err){notify(err.message,true)}});
 $('#appointment-form').addEventListener('submit',async e=>{e.preventDefault();const id=state.selected?.client?.id;if(!id)return;let f=e.currentTarget;
 let starts=new Date(f.elements.starts_at_local.value);if(isNaN(starts)){notify('Selecciona fecha y hora válidas.',true);return}
 try{await api(`/api/clients/${id}/appointments`,{method:'POST',body:{title:f.elements.title.value,starts_at:starts.toISOString(),user_id:f.elements.user_id?.value||null}});
 f.elements.title.value='';await afterClientChange('Cita registrada.','dates')}catch(err){notify(err.message,true)}});
 let debounce;$('#client-search').addEventListener('input',()=>{clearTimeout(debounce);debounce=setTimeout(async()=>{state.page=1;try{await loadClients()}catch(e){notify(e.message,true)}},260)});
 $('#filter-status').addEventListener('change',async()=>{state.page=1;try{await loadClients()}catch(e){notify(e.message,true)}});
 $('#filter-agent').addEventListener('change',async()=>{state.page=1;try{await loadClients()}catch(e){notify(e.message,true)}});
 $('#prev-page').addEventListener('click',async()=>{if(state.page>1){state.page--;await loadClients()}});
 $('#next-page').addEventListener('click',async()=>{if(state.page*100<state.clientsTotal){state.page++;await loadClients()}});
 $('#appointment-filter').addEventListener('change',renderAppointments);
 $('#password-form').addEventListener('submit',async e=>{e.preventDefault();const d=Object.fromEntries(new FormData(e.currentTarget));
 if(d.new_password!==d.confirm_password){notify('Las contraseñas nuevas no coinciden.',true);return}
 try{await api('/api/me/password',{method:'POST',body:d});e.currentTarget.reset();state.user.must_change_password=0;$('#password-warning').hidden=true;notify('Contraseña actualizada correctamente.')}catch(err){notify(err.message,true)}});
 $('#export-btn').addEventListener('click',()=>{window.location.assign('/api/export')});
 $('#import-btn').addEventListener('click',()=>$('#csv-file').click());
 const readAsDataURL=file=>new Promise((ok,ko)=>{const fr=new FileReader();fr.onload=()=>ok(fr.result);fr.onerror=()=>ko(new Error('No se pudo leer el archivo.'));fr.readAsDataURL(file)});
 $('#csv-file').addEventListener('change',async e=>{const files=Array.from(e.target.files||[]);e.target.value='';if(!files.length)return;
 const names=files.map(f=>f.name).join(', ');
 if(!window.confirm(`¿Importar a BassCRM: ${names}?\n\nExcel (.xlsx): detecta solo las columnas de nombre, correo, teléfono, país y descripción (la descripción se guarda como comentario). La campaña será el nombre del archivo y los clientes quedan sin asignar.\nCSV: columnas nombre, telefono, correo, pais, campana, estado, asignado.\n\nSe omiten los repetidos.`))return;
 let total=0,skipped=0;const msgs=[];
 for(const file of files){
  try{
   if(/\.xlsx$/i.test(file.name)){
    if(file.size>10*1024*1024)throw new Error('pesa más de 10 MB');
    const r=await api('/api/import-xlsx',{method:'POST',body:{filename:file.name,data:await readAsDataURL(file)}});
    total+=r.inserted;skipped+=r.skipped;msgs.push(`${file.name}: ${r.inserted} nuevos, ${r.skipped} repetidos (columnas: ${r.columns.join(', ')})`);
   }else{
    if(file.size>2*1024*1024)throw new Error('el CSV no puede superar 2 MB');
    const r=await api('/api/import',{method:'POST',body:{csv:await file.text()}});
    total+=r.inserted;skipped+=r.skipped;msgs.push(`${file.name}: ${r.inserted} nuevos, ${r.skipped} omitidos`);
   }
  }catch(err){msgs.push(`${file.name}: ERROR — ${err.message}`)}
 }
 await refreshEverything();navigate('clients');
 notify(`Importados ${total} clientes. Omitidos: ${skipped}.`,msgs.some(m=>m.includes('ERROR')));
 window.alert('Resultado de la importación:\n\n'+msgs.join('\n'));
 });
}
registerEvents();boot();
