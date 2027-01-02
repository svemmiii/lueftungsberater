import assert from "node:assert/strict";
import vm from "node:vm";
import {source} from "./card_source.mjs";

const hour=3600000, start=Date.UTC(2026,10,1);
let now;
class Element {
  attachShadow(){
    this.shadowRoot={innerHTML:"",querySelector(){return null;},querySelectorAll(){return [];}};
    return this.shadowRoot;
  }
  getBoundingClientRect(){return {width:560};}
}
const scope=vm.createContext({
  console:{...console,warn(){}},HTMLElement:Element,
  Date:class extends Date { static now(){return now;} },
  customElements:{get(){},define(){}},window:{customCards:[],location:{pathname:"/"}},
  navigator:{language:"de-DE"},document:{documentElement:{lang:"de"}},
  setTimeout(){return 1;},clearTimeout(){},setInterval(){return 1;},clearInterval(){},
});
const {Card,csv}=vm.runInContext(source+
  "\n({Card:LueftungsberaterHistoryCard,csv:lbCsv})",scope);
const units={
  temp_out:"°C",humidity_out:"%",wind_out:"km/h",gust_out:"km/h",co2_out:"ppm",
  o3_out:"µg/m³",no2_out:"µg/m³",pm25_out:"µg/m³",pm10_out:"µg/m³",
};
async function read(key,direct,helpers=[],{fail=false,model=false}={}){
  now=start+24*hour;
  const card=new Card(),unit=units[key],room="r";
  const sensor="sensor.local",mirror="sensor.helper";
  const group=(id,records)=>records.map(([t,state,attrs])=>({
    entity_id:id,state:String(state),last_updated:new Date(start+t).toISOString(),
    attributes:{unit_of_measurement:unit,
      ...(id===mirror && attrs!==null?{history_metric:key,history_room:room}:{}),...attrs},
  }));
  const rows=[group(sensor,direct),group(mirror,helpers)];
  const original=JSON.stringify(rows);
  card._config={entity:"sensor.room",hours:24,metrics:[key],colors:{}};
  card._hass={user:{is_admin:false},language:"de",
    states:{"sensor.room":{state:"keep_closed",attributes:{room_name:"Wohnung"}}},
    async callWS(request){
      switch(request.type.split("/")[1]){
        case "history_metrics": return [{key,unit,low:null,high:null,
          ...(model?{history_source:sensor}:{recording:"direct",source:sensor})}];
        case "history_room_info": return {room,enabled:[key],helpers:{[key]:mirror}};
        case "history_recommendations": return {};
        default: throw Error(request.type);
      }
    },
    async callApi(method,path){
      if(fail && now>start+24*hour)throw Error("Recorder offline");
      const ids=new URL(path,"http://localhost/").searchParams.get("filter_entity_id").split(",");
      return rows.filter(group=>ids.includes(group[0]?.entity_id));
    },
  };
  await card._refresh();
  if(fail){
    now+=60000;
    await card._refresh();
  }
  assert.equal(card._historyFetchFailed.has(sensor),fail);
  assert.equal(JSON.stringify(rows),original);
  const data=card._series.get(key),svg=card.shadowRoot.innerHTML;
  assert.ok(data);
  const exported=csv(card,[key]).trim().split(/\r?\n/).slice(1).map(line=>{
    const [iso,,value]=line.split(";").map(s=>s.slice(1,-1));
    return [Date.parse(iso)-start,value===""?null:Number(value.replace(",","."))];
  });
  const samples=Array.from(data,p=>[p.t-start,p.v]);
  assert.deepEqual(exported,samples);
  const cursor=t=>card._atOrBefore(data,start+t);
  const detail=t=>card._cursorDetail(card._metrics,start+t,key=>key);
  return {samples,cursor,detail,boundaries:data.filter(p=>p.sourceBoundary).length,
    runs:card._outageRuns(data,start,card._end),
    circles:(svg.match(/data-history-point/g)||[]).length,
    orange:(svg.match(/data-history-outage/g)||[]).length};
}

for(const key of Object.keys(units)){
  const direct=Array.from({length:24},(_,i)=>[1000+i*hour,10+i%5]);
  for(const delay of [null,0,3000]){
    const copies=delay===null?[]:direct.map(([t,v])=>[t+delay,v.toFixed(1)]);
    const result=await read(key,direct,copies);
    assert.deepEqual(result.samples,direct,key);
    assert.equal(result.boundaries,0);
    assert.equal(result.circles,0);
    assert.equal(result.orange,0);
    assert.equal(result.cursor(4100).t,start+1000);
  }
  const offline=direct.slice();
  offline[8]=[direct[8][0],"unavailable"];
  for(const helpers of [[],offline.map(([t,v])=>[t+3000,v])]){
    const result=await read(key,offline,helpers);
    assert.equal(result.orange,1);
    assert.equal(result.runs[0].start,start+direct[8][0]);
    assert.equal(result.runs[0].end,start+direct[9][0]);
    assert.equal(result.cursor(8.5*hour).v,null);
    assert.match(result.detail(8.5*hour),/class="lb-technical">—<\/strong>/);
    assert.equal(result.cursor(9.5*hour).v,direct[9][1]);
  }
}

for(const key of ["temp_out","humidity_out"]){
  const direct=[[1000,11],[15000,12],[20000,12],[25000,13]];
  const copies=direct.map(([t,v])=>[t+200,v]);
  assert.deepEqual((await read(key,direct)).samples,direct);
  assert.deepEqual((await read(key,direct,copies)).samples,direct);
  const flat=direct.map(([t])=>[t,12]);
  const repeated=await read(key,flat,flat.map(([t,v])=>[t+3000,v]));
  assert.deepEqual(repeated.samples,flat);
  assert.equal(repeated.boundaries,0);
  assert.deepEqual((await read(key,direct,[[1000,99]])).samples,direct);
  for(const other of [[copies[0]],copies.map(([t,v])=>[t,v,{source:"model"}]),
      copies.map(([t,v])=>[t,v,null]),
      direct.map(([t,v])=>[t-200,v]),direct.map(([t,v])=>[t+5001,v]),
      [[1100,31],[15100,32]]]){
    const result=await read(key,direct,other);
    assert.equal(result.samples.length,direct.length+other.length);
    assert.ok(result.boundaries);
  }
  const fallback=await read(key,[[1000,11],[5000,"unknown"],[20000,13]],
    [[5000,11],[8000,14],[10000,"unavailable"],[16000,13]],{model:true});
  assert.deepEqual(fallback.samples,[[1000,11],[5000,11],[8000,14],[10000,null],[16000,13],[20000,13]]);
  assert.equal(fallback.boundaries,3);
  assert.equal(fallback.orange,1);
  assert.equal(fallback.runs[0].start,start+10000);
  assert.equal(fallback.runs[0].end,start+16000);
  assert.equal(fallback.cursor(12000).v,null);
  assert.equal(fallback.cursor(19000).v,13);
  assert.equal((await read(key,[[1000,11]])).orange,0);
  const recent=direct.map(([t,v])=>[t+hour,v]);
  const cached=await read(key,recent,[],{fail:true});
  assert.equal(cached.orange,0);
  assert.deepEqual(cached.samples,recent);
  const pending=await read(key,[[1000,11],[5000,"unknown"]],[[5000,17],[8000,"unknown"]]);
  assert.equal(pending.runs[0].start,start+8000);
  assert.equal(pending.runs[0].end,now);
  assert.equal(pending.cursor(9000).v,null);
}
