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

function setup(key,local,helpers,overrides={}){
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
      calls.push(ids);
      return records.filter(group=>ids.includes(group[0]?.entity_id)).map(group=>{
        const carry=group.filter(row=>Date.parse(row.last_updated)<from).at(-1);
        const result=group.filter(row=>Date.parse(row.last_updated)>=from);
        if(carry)result.unshift({...carry,last_updated:new Date(from).toISOString()});
        return result;
      }).filter(group=>group.length);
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
    return {calls,exported,at:t=>card._atOrBefore(data,now+t)?.v??null,
      orange:(card.shadowRoot.innerHTML.match(/data-history-outage/g)||[]).length};
  };
}

for(const [key,a,b] of [["temp_out",6,5],["humidity_out",76,77]]){
  for(const [wide,narrow,age] of [[48,24,30],[24,6,18]]){
    for(const outage of [false,true]){
      const raw=[[-age*H,a],[-3*H,b]];
      const copies=raw.map(([t,v])=>[t+2000,v]);
      copies.push([-2*H,"unknown"]);
      if(outage)raw.push([-2*H,"unavailable"]);
      const read=setup(key,raw,copies);
      const full=await read(wide);
      const overlap=full.exported.filter(([t])=>t>=-narrow*H);
      assert.deepEqual(overlap,outage?[[-3*H,b],[-2*H,null]]:[[-3*H,b]]);
      for(const chart of [await read(narrow),await setup(key,raw,copies)(narrow)]){
        assert.equal(chart.calls.length,1);
        assert.equal(chart.at(-H),outage?null:b);
        assert.equal(chart.at(0),outage?null:b);
        assert.equal(chart.orange,outage?1:0);
        assert.deepEqual(chart.exported,overlap);
      }
    }
  }

  const raw=[[-18*H,a],[-3*H,b]];
  const close=[-3*H+2000,b];
  const stale=[-2*H,"unknown"];
  for(const extra of [
    [close,stale],
    [[-17*H,a],close],
    [[-18*H+2000,a],[...close,{history_source:"room_helper"}],stale],
    [[-18*H+2000,a,{source:"model"}],close,stale],
    [[-18*H+2000,a],[-3*H+6000,b],stale],
  ]){
    const value=await setup(key,raw,extra)(6);
    assert.ok(value.exported.some(([t,v])=>v===b && t>-3*H));
  }
  const repeated=await setup(key,[[-18*H,b],[-3*H,b]],[[-17*H,b],close,stale])(6);
  assert.deepEqual(repeated.exported,[[-3*H,b],close,[-2*H,null]]);
  const differentTimes=setup(key,raw,[[-17*H,a],close,stale]);
  await differentTimes(24);
  assert.deepEqual((await differentTimes(6)).exported,[[-3*H,b],close,[-2*H,null]]);

  const actual=[[-18*H+2000,a,{history_source:"room_helper"}],
    [...close,{history_source:"room_helper"}]];
  assert.equal((await setup(key,raw,actual)(24)).exported.length,4);

  const local=[[-4*H,a],[-3*H,b],[-2*H,"unavailable"]];
  const model=[[-2*H,18,{history_source:"room_helper"}]];
  const options={source:"weather.home",recording:null,history_source:sensor};
  const fallback=await setup(key,local,model,options)(6);
  assert.ok(fallback.calls[0].includes(sensor));
  assert.ok(!fallback.calls[0].includes(options.source));
  assert.equal(fallback.at(-3*H),b);
  assert.deepEqual(fallback.exported,[[-4*H,a],[-3*H,b],[-2*H,18]]);
  const assigned=await setup(key,local,model,{...options,history_from:now-3*H})(6);
  assert.deepEqual(assigned.exported,[[-3*H,b],[-2*H,18]]);
  for(const changes of [{history_source:null},{recording:"excluded"}]){
    const denied=await setup(key,local,model,{...options,...changes})(6);
    assert.ok(!denied.calls.flat().includes(sensor));
  }
}
