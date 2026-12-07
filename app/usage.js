/* Count foreground app visits, never background polls or service-worker pushes. */
(function(root){
  function create(send,now=()=>Date.now(),makeId=()=>crypto.randomUUID()){
    const visits=new Map();
    async function retry(username){
      const visit=visits.get(username);
      if(!visit || visit.saved || visit.busy)return;
      visit.busy=true;
      try{await send({id:visit.id});visit.saved=true;}catch{}finally{visit.busy=false;}
    }
    function visit(username){
      if(!username)return;
      const previous=visits.get(username),time=now();
      if(!previous || (previous.hiddenAt!==null && time-previous.hiddenAt>=30*60*1000)){
        visits.set(username,{id:makeId(),hiddenAt:null,saved:false,busy:false});
      }else previous.hiddenAt=null;
      return retry(username);
    }
    function hide(username){const visit=visits.get(username);if(visit)visit.hiddenAt=now();}
    return {visit,retry,hide};
  }
  if(typeof module!=='undefined' && module.exports)module.exports={create};
  else root.UsageTracker={create};
})(typeof window==='undefined'?globalThis:window);
