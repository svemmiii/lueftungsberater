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
const {History, Overview} = vm.runInContext(source + `
  ({History: LueftungsberaterHistoryCard, Overview: LueftungsberaterOverviewCard})
`, ctx);

let wall = Date.now(), elapsed = 0;
ctx.Date = class extends Date {static now() {return wall;}};
ctx.performance = {now: () => elapsed};
for (const [age, duration, changed, accepted] of [
  [14999, 14999, false, true], [15000, 15000, false, false],
  [103000, 10, false, false], [10, 103000, false, false],
  [-1, 10, false, false], [10, 10, true, false]
]) {
  const overview = new Overview();
  let deliver;
  overview._hass = {connected:true, connection:{},
    callWS: () => new Promise(resolve => {deliver = resolve;})};
  overview._renderOverview = overview._refreshRemoteDialog = overview._ensureRemoteTimer = () => {};
  const prior = wall - 1000;
  overview._remoteLastRead = prior;
  overview._remoteGroups = ["keep_closed"];
  const update = overview._fetchRemote();
  wall += age;
  elapsed += duration;
  if (changed) overview._hass.connection = {};
  deliver(["open_now"]);
  await update;
  assert.equal(overview._remoteReadFailed, !accepted);
  assert.equal(overview._remoteLastRead, accepted ? wall : prior);
  assert.equal(overview._remoteGroups[0], accepted ? "open_now" : "keep_closed");
}

for (const sameRoom of [true, false]) {
  const card = new History();
  card._config = {entity:"sensor.room", hours:24};
  card._render = card._refresh = card._scheduleStateRefresh = () => {};
  const state = {state:"keep_closed", attributes:{instance_id:"home", room_id:"bath", room_name:"Bad"}};
  const hass = {connected:true, language:"de", connection:{}, states:{"sensor.room":state}};
  card.hass = hass;
  card._roomId = "bath";
  card._roomName = "Bad";
  card._end = wall;
  card._cursor = wall - 60000;
  state.attributes.room_id = sameRoom ? "bath" : "kitchen";
  state.attributes.room_name = sameRoom ? "Badezimmer" : "Küche";
  state.state = "open_now";
  card.hass = hass;
  assert.equal(card._roomPending, true);
  assert.equal(card._historicalDecision(wall), null);
  assert.equal(card._cursor, sameRoom ? wall - 60000 : null);
  assert.equal(Boolean(card._replaceRoom), !sameRoom);
}
