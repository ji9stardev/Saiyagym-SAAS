(()=>{
  const el=document.getElementById('cronometro'),button=document.getElementById('cronoPause');if(!el)return;
  let base=Number(el.dataset.segundos)||0,reference=Date.now();window.cronoPausado=el.dataset.pausada==='true';
  function render(){const seconds=Math.max(0,Math.floor(base+(window.cronoPausado?0:(Date.now()-reference)/1000)));const h=Math.floor(seconds/3600),m=String(Math.floor(seconds%3600/60)).padStart(2,'0'),s=String(seconds%60).padStart(2,'0');el.textContent=(h?h+':':'')+m+':'+s;button.setAttribute('aria-pressed',String(window.cronoPausado));button.innerHTML=window.cronoPausado?'<i class="bi bi-play-fill" aria-hidden="true"></i>':'<i class="bi bi-pause-fill" aria-hidden="true"></i>';}
  button.addEventListener('click',async()=>{
    button.disabled=true;const data=new FormData();data.set('csrfmiddlewaretoken',document.querySelector('#entrenamientoForm [name=csrfmiddlewaretoken]').value);data.set('control',window.cronoPausado?'reanudar':'pausar');
    try{const response=await fetch(location.pathname,{method:'POST',body:data,credentials:'same-origin'});if(!response.ok)throw new Error();const result=await response.json();base=result.segundos;reference=Date.now();window.cronoPausado=result.pausada;render();}
    catch{const status=document.querySelector('.workout-save-status');if(status)status.textContent='No pudimos cambiar la pausa. Revisa tu conexión.';}
    finally{button.disabled=false;}
  });render();setInterval(render,1000);
})();
