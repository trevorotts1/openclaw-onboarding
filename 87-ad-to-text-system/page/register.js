if (!root) return;
function prepare(){
 const text=root.querySelector('pre'), link=root.querySelector('.ats-link');
 const draft=wireTextLink(link,text,config);
 const qr=root.querySelector('[data-qr="'+draft.code[5]+'"]');
 if(qr)qr.hidden=false;
 const copy=root.querySelector('button');
 copy.hidden=!navigator.clipboard;
 copy.onclick=async()=>{
   const note=root.querySelector('[role="status"]');
   try{await navigator.clipboard.writeText(draft.body);note.textContent=' Copied.';}
   catch{note.textContent=' Select and copy the text above.';}
 };
 function record(kind){
   const body=JSON.stringify({visitScope:config.visitScope,code:draft.code,kind,eventId:crypto.randomUUID()});
   fetch(config.endpoint,{method:'POST',credentials:'omit',mode:'cors',redirect:'error',referrerPolicy:'no-referrer',keepalive:true,body}).catch(()=>{});
 }
 record('view');
 link.onclick=()=>{record('tap');};
}
prepare();
window.addEventListener('pageshow',e=>{if(e.persisted && root.isConnected)prepare();});
