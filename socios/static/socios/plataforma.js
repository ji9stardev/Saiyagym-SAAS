/* Comportamiento compartido: navegación, confirmaciones y pase temporal. */
document.querySelectorAll('.sidebar .nav-link,.offcanvas .nav-link').forEach(link=>{
  if(link.getAttribute('href')===location.pathname){link.classList.add('active');link.setAttribute('aria-current','page');}
});
document.addEventListener('submit',event=>{
  const prompt=event.target.dataset.confirm;
  if(prompt&&!window.confirm(prompt))event.preventDefault();
});
document.querySelectorAll('a[href$="#mis-pagos"]').forEach(link=>link.addEventListener('click',()=>{
  const details=document.getElementById('mis-pagos');if(details)details.open=true;
}));
if(location.hash==='#mis-pagos'){const details=document.getElementById('mis-pagos');if(details)details.open=true;}
const modal=document.getElementById('qrModal');
if(modal){
  let expiry;
  modal.addEventListener('shown.bs.modal',async()=>{
    const container=document.getElementById('qrContainer');
    clearTimeout(expiry);container.replaceChildren();container.textContent='Preparando tu pase…';
    try{
      const response=await fetch('/mi-pase/',{credentials:'same-origin',cache:'no-store'});
      if(!response.ok)throw new Error();
      const data=await response.json();container.replaceChildren();
      new QRCode(container,{text:data.token,width:220,height:220,colorDark:'#000',colorLight:'#fff'});
      const note=document.createElement('p');note.textContent='Válido durante 5 minutos. Muéstralo en recepción.';note.className='small mt-3';container.append(note);
      expiry=setTimeout(()=>{container.replaceChildren();container.textContent='Tu pase venció. Cierra y vuelve a abrirlo para renovarlo.';},data.vence_en*1000);
    }catch{container.textContent='No pudimos generar tu pase. Revisa tu conexión y vuelve a intentarlo.';}
  });
  modal.addEventListener('show.bs.modal',()=>{const panel=document.getElementById('mobileSidebar');if(panel&&window.bootstrap)bootstrap.Offcanvas.getInstance(panel)?.hide();});
  modal.addEventListener('hidden.bs.modal',()=>{clearTimeout(expiry);document.getElementById('qrContainer').replaceChildren();});
}
