import assert from "node:assert/strict";
import vm from "node:vm";
import {source} from "./card_source.mjs";

const timers = new Map();
let seq = 0;
const schedule = (fn, delay) => {
  timers.set(++seq, {fn, delay});
  return seq;
};
const clear = id => timers.delete(id);
const ctx = {
  HTMLElement: class { attachShadow() {return {};} },
  customElements: { get() {}, define() {} },
  window: {customCards: [], location: {pathname: "/"}, addEventListener() {}, removeEventListener() {}},
  document: {documentElement: {lang: "en"}},
  navigator: {language: "en"},
  setTimeout: schedule, clearTimeout: clear, setInterval: schedule, clearInterval: clear,
  console
};
vm.createContext(ctx);
vm.runInContext(source + "\nglobalThis.Card = LueftungsberaterOverviewCard;", ctx);
const card = new ctx.Card();
card.isConnected = true;
card._renderOverview = () => {};
card._refreshRemoteDialog = () => {};
card._config = {};
const room = {state: "open_now", id: "x", attributes: {
  has_window_contacts: false, recommendation:"Ventilate now", room_name:"Test",
}};
const group = {id:"remote:x", available:true, rooms:[room]};
const failing = async () => {throw Error("temporary");};
card._hass = {language:"en", connected:true, callWS:failing};
await card._fetchRemote();
for (const delay of [5000,15000,30000]) {
  assert.equal(timers.size, 1);
  const retry = timers.get(card._remoteRetry);
  assert.equal(retry.delay,delay);
  await retry.fn();
}
assert.equal(timers.size,0);
for (const response of [async () => {throw {code:"unauthorized"};}, async () => []]) {
  card._remoteFailures = 0;
  card._hass.callWS = response;
  await card._fetchRemote();
  assert.equal(timers.size,0);
}
card._hass.callWS = async () => [group];
await card._fetchRemote();
assert.equal(timers.size,1);
assert.equal(card._normalizedRemoteGroups()[0].rooms[0].stale,false);
card._remoteLastRead -= 91000;
const expired = card._normalizedRemoteGroups()[0].rooms[0];
assert.ok(expired.stale);
assert.notEqual(expired.recommendation,room.attributes.recommendation);
await card._fetchRemote();
assert.equal(card._normalizedRemoteGroups()[0].rooms[0].stale,false);
card._hass.callWS = failing;
await card._fetchRemote();
assert.ok(card._normalizedRemoteGroups()[0].rooms[0].stale);
card._hass.callWS = async () => [];
await card._fetchRemote();
assert.equal(timers.size,0);
console.log("PASS remote retry budget, privileges, empty server, expiry and recovery");
