/* Borrador de sesión y guardado automático serializado contra el formset de Django. */
(()=>{
  const form=document.getElementById('entrenamientoForm');if(!form)return;
  const key='saiyagym:borrador:'+location.pathname;
  const status=document.createElement('span');status.className='workout-save-status';status.setAttribute('role','status');status.textContent='Tus cambios se guardan automáticamente.';document.querySelector('.tw-topbar').insertAdjacentElement('afterend',status);
  let revision=0,saved=0,timer,pending=Promise.resolve(),submitting=false;
  const inputs=()=>[...form.querySelectorAll('input[name]')].filter(el=>/form-\d+-(peso|repeticiones|rpe|completada)$/.test(el.name));
  try{const draft=JSON.parse(sessionStorage.getItem(key)||'null');if(draft){for(const el of inputs()){if(Object.hasOwn(draft,el.name)){if(el.type==='checkbox')el.checked=draft[el.name];else el.value=draft[el.name];}}revision++;status.textContent='Cambios recuperados. Guardando…';}}catch{}
  function persistLocal(){const values={};for(const el of inputs())values[el.name]=el.type==='checkbox'?el.checked:el.value;try{sessionStorage.setItem(key,JSON.stringify(values));}catch{}}
  function save(){
    if(submitting||revision===saved)return pending;
    const version=revision,data=new FormData(form);data.set('autosave','1');status.textContent='Guardando…';
    pending=pending.catch(()=>{}).then(async()=>{
      try{const response=await fetch(location.pathname,{method:'POST',body:data,credentials:'same-origin'});const result=await response.json();if(!response.ok||!result.guardado)throw new Error('validation');saved=version;if(revision===version){sessionStorage.removeItem(key);status.textContent='Progreso guardado.';}}
      catch(error){status.textContent=error.message==='validation'?'Revisa los valores de tus series. Tus cambios siguen en este dispositivo.':'Sin conexión. Conservamos tus cambios en este dispositivo.';}
    });return pending;
  }
  function changed(){if(submitting)return;revision++;persistLocal();clearTimeout(timer);timer=setTimeout(save,650);}
  form.addEventListener('input',changed);
  document.getElementById('finishSetBtn')?.addEventListener('click',()=>setTimeout(changed,0));
  document.querySelectorAll('.tw-step').forEach(button=>button.addEventListener('click',()=>setTimeout(changed,0)));
  form.addEventListener('submit',event=>{
    if(submitting)return;
    event.preventDefault();clearTimeout(timer);submitting=true;
    const button=event.submitter;persistLocal();
    // La navegación todavía puede fallar: conservar el borrador hasta confirmar un guardado.
    pending.finally(()=>{form.requestSubmit(button);});
  });
  window.addEventListener('online',save);
  window.addEventListener('beforeunload',event=>{if(!submitting&&revision!==saved){persistLocal();event.preventDefault();event.returnValue='';}});
  if(revision)timer=setTimeout(save,300);
})();
