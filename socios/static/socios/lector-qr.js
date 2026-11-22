(()=>{
  const start=document.getElementById('scanStart'),stop=document.getElementById('scanStop'),video=document.getElementById('scanVideo'),note=document.getElementById('scanStatus');
  if(!start)return;
  let stream,frame,active=false;
  const canvas=document.createElement('canvas'),ctx=canvas.getContext('2d',{willReadFrequently:true});
  function close(){active=false;cancelAnimationFrame(frame);stream?.getTracks().forEach(track=>track.stop());stream=null;video.srcObject=null;video.hidden=true;stop.hidden=true;start.disabled=false;}
  async function scan(){
    if(!active)return;
    if(video.readyState>=2){
      const scale=Math.min(1,640/video.videoWidth);canvas.width=video.videoWidth*scale;canvas.height=video.videoHeight*scale;
      ctx.drawImage(video,0,0,canvas.width,canvas.height);const pixels=ctx.getImageData(0,0,canvas.width,canvas.height);
      const code=window.jsQR(pixels.data,pixels.width,pixels.height,{inversionAttempts:'dontInvert'});
      if(code?.data?.startsWith('SG1:')){const input=document.getElementById('id_codigo');input.value=code.data;close();note.textContent='Pase leído. Comprobando acceso…';input.form.requestSubmit();return;}
    }
    frame=requestAnimationFrame(scan);
  }
  start.addEventListener('click',async()=>{
    if(!navigator.mediaDevices?.getUserMedia){note.textContent='La cámara requiere HTTPS o localhost. También puedes usar el RUT, el código o un lector QR.';return;}
    start.disabled=true;note.textContent='Permite el uso de cámara y apunta al pase del socio.';
    try{stream=await navigator.mediaDevices.getUserMedia({video:{facingMode:'environment'},audio:false});video.srcObject=stream;video.hidden=false;await video.play();active=true;stop.hidden=false;scan();}
    catch{close();note.textContent='No se pudo abrir la cámara. Revisa el permiso o ingresa el RUT o código del socio.';}
  });
  stop.addEventListener('click',()=>{close();note.textContent='Cámara cerrada.';});
  window.addEventListener('pagehide',close);document.addEventListener('visibilitychange',()=>{if(document.hidden)close();});
})();
