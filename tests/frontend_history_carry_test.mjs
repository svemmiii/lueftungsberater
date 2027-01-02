import assert from "node:assert/strict";
import vm from "node:vm";
import {source} from "./card_source.mjs";

const H=3600000, now=Date.UTC(2026,11,30,12);
const room="sensor.room", sensor="sensor.outdoor", helper="sensor.history_room";
class Element {
  attachShadow(){
    this.shadowRoot={innerHTML:"",querySelector(){return null;},querySelectorAll(){return [];}};
    return this.shadowRoot;
  }
  getBoundingClientRect(){return {width:560};}
}
const scope=vm.createContext({
  console, HTMLElement:Element, customElements:{get(){},define(){}},
  Date:class extends Date { static now(){return now;} },
  window:{customCards:[],location:{pathname:"/"}},
  navigator:{language:"de-DE"},document:{documentElement:{lang:"de"}},
  setTimeout(){return 1;},clearTimeout(){},setInterval(){return 1;},clearInterval(){},
});
const {Card,csv}=vm.runInContext(source+
  "\n({Card:LueftungsberaterHistoryCard,csv:lbCsv})",scope);

function setup(key,local,helpers,overrides={},prior=rows=>rows){
  const card=new Card(),unit=key==="temp_out"?"°C":"%";
  const metric={key,unit,source:sensor,recording:"direct",...overrides};
  const rows=(id,data)=>data.map(([offset,state,attrs])=>({
    entity_id:id,last_updated:new Date(now+offset).toISOString(),state:String(state),
    attributes:{unit_of_measurement:unit,
      ...(id===helper?{history_room:"r",history_metric:key}:{}),...attrs},
  }));
  const records=[rows(sensor,local),rows(helper,helpers)];
  const calls=[];
  card._hass={language:"de",states:{[room]:{state:"keep_closed",attributes:{room_name:"Bad"}}},
    async callWS({type}){
      if(type.endsWith("history_metrics"))return [metric];
      if(type.endsWith("history_room_info"))return {room:"r",enabled:[key],helpers:{[key]:helper}};
      return {};
    },
    async callApi(method,path){
      const url=new URL(path,"http://localhost/");
      const ids=url.searchParams.get("filter_entity_id").split(",");
      const from=Date.parse(decodeURIComponent(url.pathname.split("/").at(-1)));
      const until=Date.parse(url.searchParams.get("end_time"))||now;
      const reply=records.filter(group=>ids.includes(group[0]?.entity_id)).map(group=>{
        const carry=group.filter(row=>Date.parse(row.last_updated)<from).at(-1);
        const result=group.filter(row=>Date.parse(row.last_updated)>=from&&Date.parse(row.last_updated)<=until);
        if(carry)result.unshift({...carry,last_updated:new Date(from).toISOString()});
        return result;
      }).filter(group=>group.length);
      calls.push({path,reply:JSON.stringify(reply)});
      return until===now?structuredClone(reply):prior(structuredClone(reply));
    },
  };
  return async hours=>{
    card._config={entity:room,metrics:[key],hours,colors:{}};
    await card._refresh();
    assert.ok(card._exportReady&&!card._notice);
    const data=card._series.get(key);
    const exported=csv(card,[key]).trim().split(/\r?\n/).slice(1).map(row=>{
      const [iso,,value]=row.replaceAll('"',"").split(";");
      return [Date.parse(iso)-now,value===""?null:Number(value.replace(",","."))];
    });
    return {calls:calls.slice(),exported,cursor:card._atOrBefore(data,now-4*H)?.v??null,
      end:card._atOrBefore(data,now)?.v??null};
  };
}

const scenarios=[
  ["Helfer neuer", -8,-7, true, null],
  ["Lokal neuer", -7,-8, true, null],
  ["Helfer konstant", -8,-7, false, null],
  ["Lokal konstant", -7,-8, false, null],
  ["Lokaler Ausfall", -8,-7, true, "unavailable"],
  ["Helfer inaktiv", -7,-8, true, "unknown"],
];
for(const [mode,options] of [
  ["manuell",{source:"weather.home",recording:null,history_source:sensor}],
  ["automatisch",{source:null,recording:null,history_source:sensor,helper_required:true}],
]){
  for(const [label,tLocal,tHelper,follow,marker] of scenarios){
    const tag={history_source:"room_helper"};
    const direct=[[tLocal*H,6]],model=[[tHelper*H,18,tag]];
    if(marker==="unavailable")direct.push([tHelper*H,"unavailable"]);
    if(marker==="unknown")model.push([tLocal*H,"unknown",tag]);
    if(follow)model.push([-2*H,17,tag]);
    const read=setup("temp_out",direct,model,options);
    const wide=await read(24);
    const cached=await read(6);
    const again=setup("temp_out",direct,model,options);
    const fresh=await again(6);
    assert.equal(wide.calls.length,1);
    assert.equal(cached.calls.length,1);
    assert.equal(fresh.calls.length,2);
    assert.equal(fresh.calls[1].path.includes(sensor)&&fresh.calls[1].path.includes(helper),!marker);
    assert.equal((await again(6)).calls.length,fresh.calls.length);
    const overlap=wide.exported.filter(([t])=>t>=-6*H);
    assert.deepEqual(cached.exported,overlap);
    assert.deepEqual(fresh.exported,overlap);
    for(const result of [wide,cached,fresh]){
      assert.equal(result.cursor,tLocal>tHelper?6:18,mode+" "+label);
      assert.equal(result.end,follow?17:result.cursor);
    }
  }
}

for(const lapse of [2,5]){
  const raw=[[-9*H,6],[-8*H,5]];
  const copies=[[-9*H+2000,6],[-8*H+2000,5],[-lapse*H,"unknown"]];
  const read=setup("temp_out",raw,copies);
  const wide=await read(24);
  assert.equal(wide.end,5);
  for(const narrow of [await read(6),await setup("temp_out",raw,copies)(6)]){
    assert.equal(narrow.cursor,5);
    assert.equal(narrow.end,5);
    assert.deepEqual(narrow.exported,[]);
    assert.equal(narrow.calls.length,1);
  }
}

const direct=[[-8*H,6]], fallback=[[-7*H,18],[-2*H,17]];
for(const change of [
  ()=>[],
  ()=>{throw Error("Recorder offline");},
  rows=>{rows[1][0].attributes.history_room="elsewhere";return rows;},
  rows=>{rows[0][0].attributes.unit_of_measurement="°F";return rows;},
]){
  const again=setup("temp_out",direct,fallback,{},change);
  const result=await again(6);
  assert.equal(result.cursor,null);
  assert.equal(result.end,17);
  assert.deepEqual(result.exported,[[-2*H,17]]);
  assert.equal((await again(6)).calls.length,2);
}
const old=await setup("temp_out",[[-40*H,6]],[[-38*H,18],[-2*H,17]])(6);
assert.equal(old.cursor,null);
assert.equal(old.end,17);
const bound=await setup("temp_out",direct,fallback,{history_from:now-9*H})(6);
assert.equal(bound.cursor,18);
assert.ok(decodeURIComponent(bound.calls[1].path).includes(new Date(now-9*H).toISOString()));
const edge=await setup("temp_out",[...direct,[-6*H,8]],fallback)(6);
assert.equal(edge.cursor,8);
assert.deepEqual(edge.exported,[[-6*H,8],[-2*H,17]]);
assert.equal(edge.calls.length,1);
const ids=["sensor.out_t","sensor.model_t","sensor.out_h","sensor.model_h"];
const metrics=[{key:"temp_out",unit:"°C",source:ids[0],recording:"direct"},
  {key:"humidity_out",unit:"%",source:ids[2],recording:"direct",history_from:now-6.5*H}];
const records=ids.map((id,i)=>({
  entity_id:id,last_updated:new Date(now+[-8,-9,-6.4,-6.2][i]*H).toISOString(),
  state:String([6,18,77,82][i]),
  attributes:{unit_of_measurement:metrics[Math.floor(i/2)].unit,
    ...(i%2?{history_room:"r",history_metric:metrics[Math.floor(i/2)].key,history_source:"room_helper"}:{})}
}));
for(const selected of [["temp_out"],["temp_out","humidity_out"]]){
  const card=new Card(), calls=[];
  card._config={entity:room,metrics:selected,hours:6,colors:{}};
  card._hass={language:"de",states:{[room]:{state:"keep_closed",attributes:{room_name:"Bad"}}},
    async callWS({type}){
      if(type.endsWith("history_metrics"))return metrics;
      if(type.endsWith("history_room_info"))return {room:"r",enabled:selected,helpers:{temp_out:ids[1],humidity_out:ids[3]}};
      return {};
    },
    async callApi(method,path){
      const url=new URL(path,"http://localhost/");
      const included=url.searchParams.get("filter_entity_id").split(",");
      const from=Date.parse(decodeURIComponent(url.pathname.split("/").at(-1)));
      calls.push((from-now)/H);
      return records.filter(r=>included.includes(r.entity_id)).map(r=>[Date.parse(r.last_updated)<from
         ?{...r,last_updated:new Date(from).toISOString()}:r]);
    },
  };
  await card._refresh();
  const values=selected.map(k=>card._atOrBefore(card._series.get(k),now-4*H)?.v??null);
  assert.deepEqual(values,selected.length===1?[6]:[6,82]);
  assert.deepEqual(calls.slice(1),selected.length===1?[-30]:[-30,-6.5]);
}
console.log("Outdoor history start and CSV checks passed");
