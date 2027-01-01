import assert from "node:assert/strict";
import vm from "node:vm";
import {source} from "./card_source.mjs";

const scope=vm.createContext({
  console, setTimeout, clearTimeout, Event,
  HTMLElement:class {},
  navigator:{language:"de-DE"},
  document:{documentElement:{lang:"de"}},
  window:{customCards:[]},
  customElements:{get(){},define(){}},
});
const {history,csv}=vm.runInContext(source+
  "\n({history:LueftungsberaterHistoryCard.prototype,csv:lbCsv})",scope);
const samples=values=>values.map((v,t)=>({t,v}));
const local=samples([13,null,14,null,15]);
const model=samples([null,27,null,29,null]);
const points=history._mergeOutdoorHistory(local,model);
assert.deepEqual(Array.from(points,p=>p.v),[13,27,14,29,15]);
for(const key of ["o3_out","no2_out","pm25_out","pm10_out"]){
  const card={_hass:{language:"de"},_start:0,_end:4,
    _metrics:[{key,unit:"µg/m³"}],_series:new Map([[key,points]])};
  const data=csv(card,[key]).trim().split(/\r?\n/).slice(1);
  assert.deepEqual(data.map(line=>line.split(";")[2]),['"13"','"27"','"14"','"29"','"15"']);
}
const gaps=history._mergeOutdoorHistory(local,[
  {t:0.1,v:null},{t:1.1,v:27},{t:2.1,v:null},
  {t:3.1,v:null,invalidUnit:true},{t:4.1,v:null},
]);
assert.deepEqual(Array.from(gaps,p=>p.v),[13,null,27,14,null,null,15]);
assert.equal(gaps[5].invalidUnit,true);
assert.equal(gaps[3].sourceBoundary,true);

const steady=history._mergeOutdoorHistory(samples([13,null,null,null,15,null]),[
  {t:1,v:27},{t:4.1,v:null},
]);
assert.deepEqual(Array.from(steady,p=>[p.t,p.v]),[[0,13],[1,27],[4,15],[5,null]]);
assert.equal(steady[2].sourceBoundary,true);
const outage=history._mergeOutdoorHistory(samples([null,null,null,null]),[
  {t:0,v:27},{t:2,v:null},
]);
assert.equal(outage[0].v,27);
assert.equal(outage[1].t,2);
assert.equal(outage[1].v,null);
const prior=Object.assign([{t:4,v:14}],{outageContext:{from:-7,start:-2,value:13}});
const recovered=history._mergeOutdoorHistory(prior,[{t:0,v:null},{t:4.1,v:null}]);
assert.equal(recovered.outageContext,prior.outageContext);
assert.deepEqual(Array.from(recovered,p=>p.v),[null,14]);
