/* Direct image recognition: only the reviewed crop crosses the network. */
(function(root){
 'use strict';
 function cropBox(width,height,values){
  const [left,right,top,bottom]=values.map(Number);
  if(![left,right,top,bottom].every(Number.isFinite)||left<0||right>100||top<0||bottom>100||right-left<3||bottom-top<3)throw new Error('선택 영역을 조금 넓혀 주세요.');
  return {x:Math.floor(width*left/100),y:Math.floor(height*top/100),width:Math.max(1,Math.floor(width*(right-left)/100)),height:Math.max(1,Math.floor(height*(bottom-top)/100))};
 }
 function canUseImage(quota){return Boolean(quota?.image_enabled&&quota.capacity_available&&(quota.daily_exempt||quota.remaining>0));}
 function mount({getFile,getGeneration,onSubmit,onOcr}){
  const el=id=>document.getElementById(id),dialog=el('capture-image-dialog'),canvas=el('capture-image-canvas');
  let file=null,generation=0,image=null,url='',token=0,masks=[],start=null,busy=false;
  const current=()=>file&&getFile()===file&&generation===getGeneration();
  function draw(){
   if(!image)return;
   try{
    const box=cropBox(image.width,image.height,['left','right','top','bottom'].map(k=>el('capture-crop-'+k).value));
    const ratio=Math.min(1,1800/Math.max(box.width,box.height),Math.sqrt(2_900_000/(box.width*box.height)));canvas.width=Math.round(box.width*ratio);canvas.height=Math.round(box.height*ratio);
    const ctx=canvas.getContext('2d');ctx.fillStyle='#fff';ctx.fillRect(0,0,canvas.width,canvas.height);ctx.drawImage(image,box.x,box.y,box.width,box.height,0,0,canvas.width,canvas.height);
    ctx.fillStyle='#000';for(const mask of masks)ctx.fillRect(mask.x*canvas.width,mask.y*canvas.height,mask.w*canvas.width,mask.h*canvas.height);
    el('capture-image-error').textContent='';
   }catch(error){canvas.width=1;canvas.height=1;el('capture-image-error').textContent=error.message;}
   el('capture-image-consent').checked=false;
  }
  function close(){token++;dialog.close();if(url)URL.revokeObjectURL(url);url='';image=null;file=null;masks=[];canvas.width=1;canvas.height=1;}
  async function open(next){
   close();file=next;generation=getGeneration();const seq=token;el('capture-image-consent').checked=false;
   ['left','top'].forEach(k=>el('capture-crop-'+k).value=0);['right','bottom'].forEach(k=>el('capture-crop-'+k).value=100);
   el('capture-image-send').disabled=true;el('capture-image-error').textContent='사진을 읽고 있어요…';
   dialog.showModal();
   try{
    url=URL.createObjectURL(file);const nextImage=new Image();nextImage.src=url;await nextImage.decode();
    if(seq!==token||!current())return;
    if(nextImage.width*nextImage.height>20_000_000)throw new Error('이미지가 너무 큽니다. 종목 목록 부분만 잘라 다시 선택하세요.');
    image=nextImage;draw();el('capture-image-send').disabled=false;
   }catch(error){if(seq===token)el('capture-image-error').textContent=error.message;}
  }
  for(const side of ['left','right','top','bottom'])el('capture-crop-'+side).oninput=()=>{masks=[];draw();};
  const point=event=>{const r=canvas.getBoundingClientRect();return {x:Math.max(0,Math.min(1,(event.clientX-r.left)/r.width)),y:Math.max(0,Math.min(1,(event.clientY-r.top)/r.height))};};
  canvas.addEventListener('pointerdown',event=>{if(!image||busy)return;start=point(event);canvas.setPointerCapture(event.pointerId);event.preventDefault();});
  canvas.addEventListener('pointerup',event=>{if(!start||!image||busy)return;const end=point(event);masks.push({x:Math.min(start.x,end.x),y:Math.min(start.y,end.y),w:Math.max(.025,Math.abs(end.x-start.x)),h:Math.max(.012,Math.abs(end.y-start.y))});start=null;draw();});
  el('capture-image-undo').onclick=()=>{masks.pop();draw();};
  el('capture-image-close').onclick=close;dialog.addEventListener('cancel',event=>{event.preventDefault();close();});
  el('capture-image-ocr').onclick=()=>{const selected=file;close();if(selected===getFile())onOcr();};
  el('capture-image-send').onclick=async()=>{
   if(busy)return;
   if(!current()){close();return;}
   if(!el('capture-image-consent').checked){el('capture-image-error').textContent='전송할 부분과 동의 내용을 확인해 주세요.';return;}
   if(canvas.width<10||canvas.height<10){el('capture-image-error').textContent='종목명 영역을 다시 선택해 주세요.';return;}
   busy=true;el('capture-image-send').disabled=true;el('capture-image-error').textContent='Gemini가 이미지에서 종목명을 읽고 있어요…';
   const seq=token;
   try{
    const encoded=canvas.toDataURL('image/jpeg',.9).split(',')[1];if(encoded.length>1_100_000)throw new Error('전송 이미지가 큽니다. 영역을 더 작게 잘라 주세요.');
    const result=await onSubmit({image:encoded,mime_type:'image/jpeg',names_only_confirmed:true},()=>seq===token&&current()&&dialog.open);
    if(seq===token&&current()){close();result?.();}
   }catch(error){
    if(seq===token&&current()&&['AI_BUSY','AI_LIMIT'].includes(error.code)){const selected=file;close();if(selected===getFile())onOcr();}
    else if(seq===token)el('capture-image-error').textContent=error.message;
   }
   finally{busy=false;el('capture-image-send').disabled=false;}
  };
  return {open,close};
 }
 const api={mount,cropBox,canUseImage};if(typeof module!=='undefined')module.exports=api;else root.CaptureImage=api;
})(typeof window==='undefined'?{}:window);
