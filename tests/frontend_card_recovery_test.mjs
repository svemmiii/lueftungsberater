import assert from "node:assert/strict";
import vm from "node:vm";
import {source} from "./card_source.mjs";

const ctx = vm.createContext({
  console, setTimeout, clearTimeout,
  HTMLElement: class { attachShadow() { this.shadowRoot = {}; } },
  customElements: { get() {}, define() {} },
  window: {customCards: [], location: {pathname: "/"}, addEventListener() {},
    removeEventListener() {}, localStorage: {getItem() {return null;}}},
  document: {documentElement: {lang: "de"}}, navigator: {language: "de"}
});
const {History, Overview, invalid, legacy} = vm.runInContext(source + `
  ({History: LueftungsberaterHistoryCard, Overview: LueftungsberaterOverviewCard,
    invalid: lbInvalidRemoteAdvice, legacy: lbLegacyVentilationRecommendation})
`, ctx);

for (const version of [1, 2]) {
  for (const display_mode of ["ventilation", "room_air"]) {
    const field = display_mode === "room_air" ? "room_status"
      : version === 1 ? "ventilation_suitability_status" : "ventilation_status";
    for (const flags of [{}, {safety_lock: false, status: "green"}]) {
      const record = {display_mode, ...flags, [field]: "locked",
        action_semantics_version: version, native_ventilation_recommendation_key:"open_now"};
      assert.equal(invalid("open_now", record), true);
      assert.equal(invalid("keep_open", record), true);
      assert.equal(legacy(record), null);
      assert.equal(invalid("keep_closed", record), false);
      assert.equal(invalid("open_now", {...record, [field]:"green"}), false);
    }
  }
}

const card = new Overview();
const events = [];
card._hass = {connected: true, connection: {}};
card._ensureRemoteTimer = card._destroyDialog = () => {};
card._renderOverview = () => events.push(["display", card._remoteReadFailed]);
card._refreshRemoteDialog = () => events.push(["dialog", card._remoteReadFailed]);
card._fetchRemote = () => events.push(["read"]);
card._remoteLastRead = Date.now() - 120000;
card.disconnectedCallback();
card.connectedCallback();
assert.deepEqual(events, [["display", true], ["dialog", true], ["read"]]);

for (const change of ["user", "instance", "room", "none", "live"]) {
  const view = new History();
  view._config = {entity:"sensor.room", hours:24};
  view._render = view._refresh = view._scheduleStateRefresh = () => {};
  const hass = {connected:true, language:"de", connection:{}, user:{id:"a"}, states:{}};
  const source = {state:"open_now", attributes:{instance_id:"home", room_id:"r"}};
  hass.states["sensor.room"] = source;
  view.hass = hass;
  view._roomId = "r";
  view._visibleScope = "sensor.room:24";
  view._cursor = 120000;
  view._history = [{key:"open_now"}];
  delete hass.states["sensor.room"];
  view.hass = hass;
  assert.equal(view._cursor, null);
  assert.equal(view._history.length, 0);
  assert.equal(view._savedCursor.time, 120000);
  if (change === "user") hass.user.id = "b";
  if (change === "instance") source.attributes.instance_id = "other";
  if (change === "room") source.attributes.room_id = "other";
  if (change === "live") view._returnLive();
  hass.states["sensor.room"] = source;
  view.hass = hass;
  assert.equal(!!view._savedCursor, change === "none");
  assert.equal(view._cursor, null);
}

