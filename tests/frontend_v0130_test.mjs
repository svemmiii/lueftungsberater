import assert from "node:assert/strict";
import vm from "node:vm";
import {source} from "./card_source.mjs";
const ctx={console,HTMLElement:class{attachShadow(){this.shadowRoot={querySelector(){},querySelectorAll(){return[]}}}},
  customElements:{get(){},define(){}},window:{customCards:[]},
  navigator:{language:"de-DE"},document:{documentElement:{lang:"de"}},setTimeout,clearTimeout};
vm.createContext(ctx);
vm.runInContext(source+`
globalThis.publicTest={lbCalendarDay,lbPeriods,lbCsv,lbHistoryRequest,lbRank,lbArea,lbSizeStyle,lbMove,lbDetails,
  lbViewEditorHtml,lbConfiguredFields,lbWindowMarkup,lbSource,LueftungsberaterCard,LueftungsberaterOverviewCard,
  LueftungsberaterHistoryCard};`,ctx);
const api=ctx.publicTest;
const hass={locale:{language:"de",number_format:"decimal_comma"},config:{time_zone:"Europe/Berlin"},states:{}};
for(const [date,hours] of [["2026-03-29",23],["2026-10-25",25],["2026-04-04",24]]){
  const [a,b]=api.lbCalendarDay(hass,date,Date.UTC(2026,11,1));
  assert.equal((b-a+1)/3600000,hours);
}
assert.equal(api.lbCalendarDay(hass,"2030-01-02",Date.UTC(2026,11,1)),null);
assert.equal(api.lbCalendarDay(hass,"2026-02-31",Date.UTC(2026,11,1)),null);
const A="cover.roof",B="binary_sensor.normal";
const row=(t,state,current_position)=>({state,last_updated:new Date(t).toISOString(),attributes:{current_position}});
const events=new Map([
  [A,[row(3,"opening",20),row(10,"closing",0),row(12,"unavailable"),row(14,"opening"),row(15,"open",0),row(16,"open",32)]],
  [B,[row(1,"on"),row(4,"unavailable"),row(7,"on"),row(11,"unknown")]]
]);
assert.equal(JSON.stringify(api.lbPeriods([A,B,A],events,0,20)),"[[1,11],[16,20]]");
assert.equal(JSON.stringify(api.lbPeriods([B],events,2,9)),"[[2,4],[7,9]]");
assert.match(api.lbWindowMarkup(hass,"open",true,true,"≥2"),/≥2/);
assert.match(api.lbSizeStyle({font_scale:100000,icon_scale:"1;display:none",stripe:999}),/--lb-font:1.35;--lb-icon:1;--lb-stripe:10px/);
assert.deepEqual(api.lbMove(["a","b","c"],"a","c"),["b","c","a"]);
const fields=api.lbConfiguredFields({co2_ppm:1400,has_window_contacts:true});
for(const on of [false,true]){
  const content=api.lbViewEditorHtml(hass,{display_settings:{show_reason:on,hidden:on?[]:["window_state"]}},fields,s=>s);
  assert.equal(content.includes('data-lb-set="reason_detail"'),on);
  assert.equal(content.includes('data-lb-set="show_window_count"'),on);
}
const room={co2_ppm:1399,outdoor_co2_ppm:420,co2_difference:979,has_co2:true,decision_metrics:["co2_in"],decision_need:"co2_high",co2_high_demand:true};
assert.ok(api.lbDetails(hass,room).includes("1.350"));
assert.ok(!api.lbDetails(hass,{...room,safety_lock:true}).includes("1.350"));
const card=new api.LueftungsberaterCard();
card._hass=hass;
const outside={air_quality_values:{o3:34},source_o3_outside:"cams_air_quality_model"};
const model=card._metricItems(outside,"°C").o3_out;
assert.match(model,/lb-source/);
assert.match(model,/CAMS/);
assert.doesNotMatch(model,/lb-missing/);
const station=card._metricItems({...outside,source_o3_outside:"uba_station:DE10:Test <script>:18.1km"},"°C").o3_out;
assert.match(station,/UBA · DE10/);
assert.doesNotMatch(station,/<script>/);
assert.match(card._metricItems({...room,co2_ppm:NaN},"°C").co2_delta,/lb-missing/);
const opts={value_first:true,highlight:true,extra:["co2_delta"]};
for(const method of ["_classicFacts","_customFacts"]){
  const out=card[method](room,"°C",opts);
  assert.match(out,/979/);
  assert.match(out,/lb-emphasis/);
  assert.ok(out.indexOf("979")<out.indexOf("CO₂-Differenz"));
  assert.match(card[method]({...room,outdoor_co2_ppm:null},"°C",opts),/lb-missing/);
}
const restored=new api.LueftungsberaterOverviewCard();
restored._config={};
const state={entity_id:"sensor.room",state:"open_now",attributes:{status:"yellow",mode:"a",recommendation:"open",reason:"air",room_name:"Bad",instance_id:"home",co2_ppm:2100}};
restored._hass={...hass,states:{"sensor.room":state}};
restored._discoverLocalAdvisors(restored._hass);
restored._hass.states["sensor.room"]={...state,state:"unavailable",attributes:{}};
restored._discoverLocalAdvisors(restored._hass);
const offline=restored._localGroups()[0].rooms[0];
assert.ok(restored._offline(offline)&&offline.name==="Bad"&&!offline.attributes.co2_ppm);
assert.ok(restored._roomRow(offline,"local:home").includes("disabled"));
restored._hass.states["sensor.room"]=state;
restored._discoverLocalAdvisors(restored._hass);
assert.ok(!restored._offline(restored._localGroups()[0].rooms[0]));
restored._hass.states={};
restored._discoverLocalAdvisors(restored._hass);
assert.equal(restored._advisorNames.size,0);
assert.equal(restored._localGroups().length,0);
assert.match(api.lbDetails({...hass,locale:{language:"de",number_format:"none"}},room),/1350/);
const overview=new api.LueftungsberaterOverviewCard();
overview._config={display_settings:{priority:true,summary:true}};
overview._hass=hass;
const r=(id,key)=>({key:id,state:key,attributes:{room_recommendation_key:key}});
overview._localGroups=()=>[{id:"local",available:true,rooms:[r("a","room_good"),r("b","room_need"),r("c","room_need")]}];
overview._normalizedRemoteGroups=()=>[{id:"remote",available:true,rooms:[r("x","room_urgent")]}];
const groups=overview._groups();
const local=groups.find(g=>g.id==="local");
assert.equal(local.rooms.map(r=>r.key).join(","),"b,c,a");
assert.match(overview._summary(local),/2 · Handlungsbedarf/);
assert.equal(overview._offline({remote:true,stale:true,state:"unavailable",unreachable:false}),false);
assert.equal(overview._offline({state:"unavailable"}),true);
assert.equal(overview._offline({state:"open_now"}),false);
assert.match(api.lbArea({entities:{id:{device_id:"d"}},devices:{d:{area_id:"a"}},areas:{a:{icon:"mdi:home"}}},{entityId:"id"}),/mdi:home/);
assert.equal(api.lbArea({entities:{id:{area_id:"a"}},areas:{a:{icon:"mdi:x<script>"}}},{entityId:"id"}),"");

const series=new Map([["co2_in",[{t:1,carriedFrom:0,v:1000},{t:2,v:1399.5},{t:3,v:null},{t:4,v:123,rawUnit:"=1+2"},{t:6,v:1234}]],["o3_out",[{t:2,v:99}]]]);
const exportCard={_hass:hass,_series:series,_start:1,_end:5,_metrics:[{key:"co2_in",unit:"ppm"},{key:"o3_out",unit:"µg/m³"}]};
const csv=api.lbCsv(exportCard,["co2_in"]);
assert.equal(csv.trim().split("\r\n").length,4);
assert.ok(csv.includes("1399,5")&&!csv.includes("o3_out")&&!csv.includes("1234")&&!csv.includes("1000"));
assert.ok(csv.includes('"";"ppm"')&&csv.includes("'=1+2"));
let count=0,running=0,peak=0;
const client={callApi:async()=>{
  ++count;peak=Math.max(peak,++running);
  await new Promise(done=>setTimeout(done,3));--running;return [];
}};
await Promise.all(Array.from({length:24},(_,i)=>api.lbHistoryRequest(client,"test"+(i%8))));
assert.equal(count,8);
assert.equal(peak,3);
const hist=new api.LueftungsberaterHistoryCard();
hist._config={entity:"sensor.room",metrics:["co2_in"]};
hist._sourceIds=new Map([["co2_in",["sensor.co2"]]]);
hist._historyCache.set("sensor.co2",{});
hist._historyCacheScope="sensor.room";
hist._series.set("co2_in",[1,2]);
hist.setConfig({entity:"sensor.room",metrics:[]});
assert.equal(hist._historyCache.size,0);
assert.equal(hist._series.size,0);
console.log("PASS 0.13.0 display, priority, windows, dates, export, cache and concurrency");

