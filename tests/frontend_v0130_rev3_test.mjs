// Variants, calendar ownership and local group identity across HA updates.
import assert from "node:assert/strict";
import vm from "node:vm";
import {source} from "./card_source.mjs";

const scope=vm.createContext({
  console, Blob, setTimeout, clearTimeout, Event,
  window: {customCards: []},
  navigator: {language:"de-DE"},
  document: {documentElement:{lang:"de"}},
  customElements:{get(){},define(){}},
  HTMLElement:class { attachShadow(){this.shadowRoot={};} },
});
const api=vm.runInContext(source+"\n({lbAirValue,lbExport,lbViewKey,lbTrackView,lbHistoryView,Editor:LueftungsberaterHistoryCardEditor,Overview:LueftungsberaterOverviewCard})",scope);
for (const gas of ["o3","no2","voc"]) {
  const values={[gas]:26,[gas+"_parts"]:150};
  const choices=[[gas,"µg/m³",false],[gas+"_parts","ppb",false]];
  const attrs={air_quality_variants:{[gas]:gas+"_parts"},air_quality_values:values};
  const selected=api.lbAirValue(attrs,"outside",choices);
  assert.equal(selected.unit,"ppb");
  assert.equal(selected.value,150);
  delete values[gas+"_parts"];
  assert.equal(api.lbAirValue(attrs,"outside",choices).value,26);
  values[gas+"_parts"]=13;
  assert.equal(api.lbAirValue(attrs,"outside",choices).value,13);
}
const hass={connection:{},states:{},language:"de",connected:true};
function view(hours){
  const cfg={entity:"sensor.room",hours};
  const card={_hass:hass,isConnected:true,_config:cfg,_inputConfig:cfg,_viewKey:api.lbViewKey(cfg)};
  api.lbTrackView(card);
  return card;
}
const a=view(24), b=view(48);
const editor=new api.Editor();
editor._hass=hass;
editor._inputConfig=a._config;
editor._config={...a._config};
editor.dispatchEvent=e=>editor.setConfig(e.detail.config);
assert.equal(api.lbHistoryView(editor),a);
editor._changed({hours:48});
assert.equal(api.lbHistoryView(editor),b);
assert.equal(editor._pendingView,a);
b._exportReady=true;
b._day="2026-05-08";
Object.defineProperty(b,"_loading",{get(){throw new Error("Unrelated card accessed");}});
assert.equal(api.lbExport(editor),false);
a._viewKey=api.lbViewKey(editor._inputConfig);
a._inputConfig=editor._inputConfig;
assert.equal(api.lbHistoryView(editor),a);

const overview=Object.create(api.Overview.prototype);
overview._hass=hass;
overview._config={entities:["sensor.room"]};
hass.states["sensor.room"]={entity_id:"sensor.room",state:"unavailable",attributes:{}};
overview._discoverLocalAdvisors(hass);
assert.equal(overview._localGroups().length,0);
hass.connected=false;
assert.equal(overview._groupClass({available:true,remote:false,rooms:[{status:"green"}]}),"yellow");
hass.connected=true;
assert.equal(overview._groupClass({available:true,remote:false,rooms:[{status:"green"}]}),"green");
console.log("PASS gas variants, CSV during editor changes, offline installations");


// HA can recreate the edited card rather than call setConfig on the old
// element. Only explicit identity may rebind an editor to a replacement.
const changed=new api.Editor();
changed._hass=hass;
const prior=view(168);
changed._inputConfig=prior._inputConfig;
changed._config={...prior._config};
changed.dispatchEvent=e=>changed.setConfig(e.detail.config);
changed._changed({hours:48,metrics:["co2_in"]});
prior.isConnected=false;
api.lbTrackView(prior,true);
assert.equal(api.lbExport(changed),false);
const replacement=view(48);
replacement._inputConfig=changed._inputConfig;
replacement._viewKey=api.lbViewKey(changed._inputConfig);
replacement._metrics=[{key:"co2_in",unit:"ppm"}];
replacement._series=new Map([["co2_in",[{t:1000,v:925}]]]);
replacement._start=0;
replacement._end=2000;
replacement._exportReady=true;
const files=[];
replacement._day="2026-04-04";
scope.document.createElement=()=>({click(){files.push(this.download);}});
scope.URL={createObjectURL(){return "blob:local";},revokeObjectURL(){}};
assert.equal(api.lbHistoryView(changed),replacement);
assert.equal(api.lbExport(changed),true);
assert.equal(files.length,1);
assert.ok(files[0].endsWith("2026-04-04.csv"));

