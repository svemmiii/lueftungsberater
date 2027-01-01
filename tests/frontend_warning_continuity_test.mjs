import assert from "node:assert/strict";
import vm from "node:vm";
import {source} from "./card_source.mjs";

const ctx = vm.createContext({
  HTMLElement: class {
    attachShadow() { this.shadowRoot = {querySelector() {}, querySelectorAll() {return [];}}; }
  },
  document: {documentElement: {lang: "de"}},
  window: {customCards: []}, customElements: {get() {}, define() {}},
  navigator: {language: "de"}, console, setTimeout, clearTimeout
});
const {Room, Overview, History, t} = vm.runInContext(source + `
  ({Room:LueftungsberaterCard, Overview:LueftungsberaterOverviewCard,
    History:LueftungsberaterHistoryCard, t:lbT})`, ctx);

for (const language of ["de", "en", "tr"]) {
  const entity = "sensor.room";
  const attributes = {room_name:"Test", display_mode:"ventilation", safety_lock:true,
    recommendation_key:"keep_closed", ventilation_status:"locked"};
  const live = {entity_id:entity, state:"keep_closed", attributes};
  const hass = {language, states:{[entity]:live}, config:{time_zone:"Europe/Berlin"}};
  const card = new History();
  card._config = {entity};
  card._hass = hass;
  card._history = [{kind:"decision", key:"open_now", t:1000, attrs:{ventilation_status:"green"}}];
  card._decisionTo = 2000;
  card._end = 3000;
  assert.equal(card._historicalDecision(2000).key, "open_now");
  assert.equal(card._historicalDecision(2001), null);
  assert.equal(card._historicalDecision(3000).color, "locked");
  assert.equal(card._historicalDecision(3000).key, "keep_closed");
  card._cursor = 2000;
  assert.equal(card._historicalDecision(card._cursor).key, "open_now");
  card._cursor = null;
  hass.connected = false;
  assert.equal(card._historicalDecision(3000), null);
  hass.connected = true;
  live.state = "open_now";
  Object.assign(attributes,{safety_lock:false, recommendation_key:"open_now", ventilation_status:"green"});
  card._history[0].attrs.safety_lock = true;
  card._history[0].key = "keep_closed";
  assert.equal(card._historicalDecision(3000).key, "open_now");
  assert.equal(card._historicalDecision(2000).color, "locked");
  live.state = "unknown";
  assert.equal(card._historicalDecision(3000), null);
  live.state = "open_now";
  const room = new Room();
  room._config = {entity, display_settings:{show_reason:false}};
  room._hass = hass;
  const message = t(hass,"warning.impact_uncertain_detail");
  for (const notice of [{interpretation_uncertain:true}, {safety_impact:"uncertain",relevant:true}]) {
    attributes.warning_notices = [notice];
    room._render();
    assert.equal(room.shadowRoot.innerHTML.split(message).length - 1, 1);
  }
  const overview = new Overview();
  overview._hass = hass;
  overview._config = {display_settings:{summary:true}};
  const group = {available:true, id:"remote:1", remote:true};
  for (const legacy of [true,false]) {
    const attrs = {...attributes, warning_notices:[], native_ventilation_recommendation_key:"open_now",
      ...(legacy ? {action_semantics_version:1, recommendation_key:"keep_closed"}
                 : {perspective_semantics_version:2})};
    const raw = {attributes:attrs, state:attrs.recommendation_key, name:"Test"};
    const row = overview._remoteRoom(group,raw,0);
    group.rooms = [row];
    assert.equal(row.recommendation, t(hass,"recommendation.open_now"));
    assert.ok(overview._summary(group).includes(t(hass,"overview.act")));
    const stale = overview._remoteRoom(group,{...raw,state:"unknown"},0);
    assert.equal(stale.status,"yellow");
    assert.equal(stale.recommendation,t(hass,"recommendation.unknown"));
  }
}
