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
  const source = [{entity_id:"sensor.own",attributes:{room_id:"kitchen"}}];
  const mine = helper("kitchen","2");
  const history = [helper("bath","8"),removed,helper("bath","8"),removed,
    helper("bedroom","7"),removed,mine];
  assert.deepEqual(owned(history,"kitchen",key,source),[mine]);
  assert.equal(owned(history,"kitchen",key,[]),history);
  assert.equal(owned(history,"kitchen",key,[history[0]]),history);
  for (const state of ["unavailable","unknown","6"]) {
    const mixed = history.slice();
    mixed.splice(2,0,{entity_id:"sensor.helper",state,attributes:{}});
    assert.equal(owned(mixed,"kitchen",key,source),mixed);
  }
  history.push(helper("kitchen","unavailable"));
  assert.deepEqual(owned(history,"kitchen",key,source),history.slice(-2));
}

const card = new Overview();
card.isConnected = true;
card._remoteLastRead = now;
card._remoteGroups = [{snapshot_age:70},{snapshot_age:40}];
card._fetchRemote = () => assert.fail("Unexpected remote request");
card._renderOverview = () => {};
card._refreshRemoteDialog = () => {};
card._scheduleRemoteExpiry();
const remaining = () => {
  assert.equal(timers.size,1);
  return [...timers.values()][0].delay;
};
assert.equal(remaining(),20000);
now += 17000;
card._handleResume();
assert.equal(remaining(),3000);
now += 3010;
card._handleResume();
assert.equal(remaining(),29990);
assert.equal(card._remoteExpired(70),true);
assert.equal(card._remoteExpired(40),false);
card._invalidateRemoteRead();
assert.equal(timers.size,0);
