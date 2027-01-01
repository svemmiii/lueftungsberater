import assert from "node:assert/strict";
import vm from "node:vm";
import {source} from "./card_source.mjs";

const ctx = vm.createContext({
  console, setTimeout, clearTimeout,
  HTMLElement: class { attachShadow() { this.shadowRoot = {}; } },
  customElements: { get() {}, define() {} },
  window: {customCards: [], location: {pathname: "/"}, localStorage: {getItem() {return null;}}},
  document: {documentElement: {lang: "de"}}, navigator: {language: "de"}
});
const {History, Overview, invalid, legacy} = vm.runInContext(source + `
  ({History: LueftungsberaterHistoryCard, Overview: LueftungsberaterOverviewCard,
    invalid: lbInvalidRemoteAdvice, legacy: lbLegacyVentilationRecommendation})
`, ctx);

for (const safety_lock of [undefined, false, true]) {
  const attrs = {status:"locked", safety_lock, display_mode:"ventilation", action_semantics_version:1,
    native_ventilation_recommendation_key:"open_now"};
  assert.equal(legacy(attrs), null);
  assert.equal(invalid("open_now", attrs), true);
  assert.equal(invalid("keep_closed", attrs), false);
}
for (const availability of ["stale", "unavailable"]) {
  assert.equal(invalid("open_now", {availability}), true);
}

const settle = () => new Promise(resolve => setImmediate(resolve));
for (const oldFirst of [true, false]) {
  const requests = [];
  const hass = {language:"de", connected:true, connection:{}, states:{},
    callWS: () => new Promise(resolve => requests.push(resolve))};
  const overview = new Overview();
  overview._localSignatureFor = () => "";
  overview._ensureShell = overview._renderOverview = overview._refreshRemoteDialog = () => {};
  overview.hass = hass;
  assert.equal(requests.length, 1);
  hass.connected = false;
  overview.hass = hass;
  hass.connected = true;
  overview.hass = hass;
  assert.equal(requests.length, 2);
  assert.equal(overview._remoteReadFailed, true);
  if (oldFirst) {
    requests[0](["open_now"]);
    await settle();
    assert.equal(overview._remoteFetchBusy, true);
    assert.equal(overview._remoteReadFailed, true);
    assert.equal(overview._remoteGroups.length, 0);
  }
  requests[1](["keep_closed"]);
  await settle();
  if (!oldFirst) {
    requests[0](["open_now"]);
    await settle();
  }
  assert.equal(overview._remoteReadFailed, false);
  assert.equal(overview._remoteGroups[0], "keep_closed");
}

const card = new History();
card._config = {entity:"sensor.room", hours:24};
card._refresh = card._scheduleStateRefresh = () => {};
card.shadowRoot.activeElement = {matches: selector => selector === "[data-range]"};
const state = {state:"open_now", attributes:{instance_id:"home", safety_lock:false}};
const hass = {language:"de", connection:{}, connected:true, user:{id:"a"}, states:{"sensor.room":state}};
card.hass = hass;
card._end = Date.now();
card._history = [];
let visible;
card._updateCursorReadout = () => {visible = card._historicalDecision(card._end)?.key;};
state.attributes.safety_lock = true;
card.hass = hass;
assert.equal(visible, "keep_closed");
hass.connected = false;
card.hass = hass;
assert.equal(visible, undefined);
const at = card._end - 60000;
card._cursor = at;
hass.connected = true;
hass.connection = {};
card.hass = hass;
assert.equal(card._cursor, at);
hass.user = {id:"b"};
card.hass = hass;
assert.equal(card._cursor, null);
assert.equal(card._series.size, 0);

