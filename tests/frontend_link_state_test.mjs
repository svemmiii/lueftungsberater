import assert from 'node:assert/strict';
import vm from 'node:vm';
import {source} from "./card_source.mjs";
const zero=Date.parse('2026-12-28T10:00:00Z');
let now=zero;
const iso=t=>new Date(t).toISOString();
const logs=[];
const ctx=vm.createContext({
  console:{warn:(text)=>logs.push(text)}, HTMLElement:class { attachShadow(){this.shadowRoot={querySelector(){return null},querySelectorAll(){return []}, innerHTML:''}} },
  document:{documentElement:{lang:'de'}},navigator:{language:'de'},customElements:{get(){},define(){}},
  window:{customCards:[],location:{pathname:'/check'},localStorage:{getItem(){return null}}},
  Date:class extends Date {static now(){return now}},setTimeout,clearTimeout
});
const {History,t,Overview}=vm.runInContext(source+'\n({History:LueftungsberaterHistoryCard,t:lbT, Overview:LueftungsberaterOverviewCard})',ctx);
const advisor='sensor.room', decision='sensor.decision', co2='sensor.co2';
const results=[];
for(const language of ['de','en','tr']){
  now=zero;
  const card=new History();
  card._config={entity:advisor,metrics:['co2_in'],hours:24};
  card.isConnected=true;
  const row=(entity_id,timestamp,state,attributes)=>({entity_id,last_updated:iso(timestamp),state,attributes});
  const data=locked=>{
    const time=locked?zero+20000:zero-600000;
    const key=locked?'keep_closed':'open_now';
    const mode={safety_lock:locked,display_mode:'ventilation',ventilation_status:locked?'locked':'green'};
    return [row(advisor,time,key,{...mode,room_name:'Test',recommendation_key:key}),
            row(decision,time,key,{...mode,history_metric:'decision',history_room:'r'}),
            row(co2,time,locked?'975':'1800',{unit_of_measurement:'ppm'})];
  };
  let fail='',requests=[];
  const hass={language,connected:true,config:{time_zone:'Europe/Berlin'},connection:{},states:{},
    async callWS({type}){
      if(type.endsWith("translations"))return {};
      if(fail==='ws')throw Error('Metadaten nicht verfügbar');
      if(type.endsWith('history_metrics'))return [{key:'co2_in',unit:'ppm',source:co2,recording:'direct'}];
      if(type.endsWith('history_room_info'))return {room:'r',room_name:'Test',enabled:['decision'],helpers:{decision}};
      if(type.endsWith('history_recommendations'))return {};
      throw Error(type);
    },
    async callApi(method,url){
      const query=new URL(url,'https://example.invalid/');
      const ids=query.searchParams.get('filter_entity_id').split(',');
      const start=Date.parse(decodeURIComponent(query.pathname.split('/').at(-1)));
      const end=Date.parse(query.searchParams.get('end_time'));
      requests.push(ids);
      if(fail==='rest' && ids.includes(decision))throw Error('Entscheidung nicht abrufbar');
      return ids.map(id=>[...data(false),...(now>=zero+20000?data(true):[])].filter(r=>r.entity_id===id && Date.parse(r.last_updated)>start && Date.parse(r.last_updated)<end));
    }
  };

  const states=lock=>Object.fromEntries(data(lock).map(x=>[x.entity_id,x]));
  hass.states=states(false);
  card.hass=hass;
  while(card._loading)await new Promise(r=>setTimeout(r,2));
  function snap(name,expected){
    const detail=card.shadowRoot.innerHTML.split('data-cursor-detail').at(-1).slice(2).split('<p class="hint">')[0].replace(/<[^>]*>/g,' ').replace(/\s+/g,' ').trim();
    const actual=detail.includes(t(hass,'recommendation.open_now'))?'open_now':detail.includes(t(hass,'recommendation.keep_closed'))?'keep_closed':'unknown';
    const connected=card._hass.connected;
    const computed=card._historicalDecision(card._end)?.key||'unknown';
    results.push({name,language,connected,detail,actual,computed,expected,pass:actual===expected});
  }
  snap('start','open_now');
  now=zero+1000;
  card.hass={...hass,connected:false};
  snap('disconnect','unknown');
  now=zero+17000;
  card.hass={...hass,connected:false};
  snap('disconnect +16 s','unknown');
  now=zero+18000;
  card.hass={...hass,connected:true};
  snap('reconnected','open_now');
  now=zero+21000;
  card.hass={...hass,states:states(true)};
  snap('on lock','keep_closed');
  now=zero+22000;
  card.hass={...hass,states:states(true),connected:false};
  snap('disconnect while locked','unknown');
  now=zero+60000;
  fail='ws';
  await card._refresh();
  snap('refresh disconnected','unknown');
  now=zero+63000;
  card.hass={...hass,states:states(true),connected:true};
  snap('reconnected with lock','keep_closed');
  fail='';
  now=zero+80000;
  await card._refresh();
  snap('refresh connected','keep_closed');
  clearTimeout(card._stateRefreshTimer);
}
assert.equal(results.length,27);
for (const row of results){
  assert.equal(row.actual,row.expected,row.name);
  assert.equal(row.computed,row.expected,row.name);
}

for(const language of ["de","en","tr"]){
  const overview=new Overview();
  overview._hass={language};
  const group={available:true,id:"remote",remote:true};
  for(const schema of [1,2]){
    const attrs={display_mode:"ventilation",has_window_contacts:true,window_open:true,
      window_data_status:"current",reason_key:"incomplete_data",recommendation_key:"open_now",
      action_semantics_version:schema,native_ventilation_recommendation_key:"open_now"};
    for(const delta of [{},{recommendation_key:undefined},{safety_lock:true,status:"locked"}]){
      const raw={state:"unknown",attributes:{...attrs,...delta}};
      const row=overview._remoteRoom(group,raw,0);
      assert.equal(row.recommendation,t(overview._hass,"recommendation.unknown"));
      assert.equal(row.windowOpen,true);
    }
  }
}
