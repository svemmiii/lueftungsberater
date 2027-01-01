import assert from "node:assert/strict";
import vm from "node:vm";
import {source} from "./card_source.mjs";

let now = 100000;
let next = 0;
const timers = new Map();
const context = vm.createContext({
  console, HTMLElement: class { attachShadow() { this.shadowRoot = {}; } },
  Date: class extends Date { static now() { return now; } },
  setTimeout(fn, delay) { timers.set(++next, {fn, delay}); return next; },
  clearTimeout(id) { timers.delete(id); },
  customElements: { get() {}, define() {} },
  window: {customCards: [], location:{pathname:"/"}, localStorage:{getItem(){return null;}}},
  document: {documentElement:{lang:"de"}}, navigator:{language:"de"}
});
const {owned, Overview} = vm.runInContext(source +
  "\n({owned:lbOwnedHelperRows, Overview:LueftungsberaterOverviewCard})", context);

for (const key of ["decision","absolute_delta"]) {
  const helper = (room, state) => ({entity_id:"sensor.helper",state,
    attributes:{history_metric:key,history_room:room}});
  const removed = {entity_id:"sensor.helper",state:"",attributes:{}};
  const source = [{entity_id:"sensor.source",attributes:{room_id:"kitchen"}}];
  const rows = [helper("bath","7"),removed,helper("kitchen","2")];
  assert.deepEqual(owned(rows,"kitchen",key,source),rows.slice(2));
  assert.equal(owned(rows,"kitchen",key,[]),rows);
  assert.equal(owned(rows,"kitchen",key,[rows[0]]),rows);
  source[0].attributes.room_id = "bath";
  assert.equal(owned(rows,"kitchen",key,source),rows);
  source[0].attributes.room_id = "kitchen";
  rows.splice(2,0,helper("kitchen","unavailable"));
  assert.equal(owned(rows,"kitchen",key,source)[0].state,"unavailable");
}

const card = new Overview();
card.isConnected = true;
card._remoteLastRead = now;
card._remoteGroups = [{snapshot_age:29},{snapshot_age:15},{snapshot_age:88,cached:true}];
let lists = 0, dialogs = 0;
card._renderOverview = () => lists++;
card._refreshRemoteDialog = () => dialogs++;
card._fetchRemote = () => assert.fail("Unexpected remote request");
function advance(delay) {
  assert.equal(timers.size,1);
  const [id,timer] = [...timers][0];
  assert.equal(timer.delay,delay);
  now += delay;
  timers.delete(id);
  timer.fn();
}
card._scheduleRemoteExpiry();
card._scheduleRemoteExpiry();
advance(61000);
advance(14000);
assert.deepEqual([lists,dialogs,timers.size],[2,2,0]);
card._remoteLastRead = now;
card._scheduleRemoteExpiry();
assert.equal(timers.size,1);
card._invalidateRemoteRead();
assert.equal(timers.size,0);
