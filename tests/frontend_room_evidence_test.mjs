import assert from "node:assert/strict";
import vm from "node:vm";
import {source} from "./card_source.mjs";

let now = 100000;
const context = vm.createContext({
  console, setTimeout, clearTimeout,
  Date: class extends Date { static now() { return now; } },
  HTMLElement: class { attachShadow() { this.shadowRoot = {}; } },
  customElements: { get() {}, define() {} },
  window: {customCards: [], location:{pathname:"/"}, localStorage:{getItem(){return null;}}},
  document: {documentElement:{lang:"de"}}, navigator:{language:"de"}
});
const {History, Overview, csv} = vm.runInContext(source +
  "\n({History:LueftungsberaterHistoryCard, Overview:LueftungsberaterOverviewCard, csv:lbCsv})",
  context);

const card = new History();
card._roomId = "kitchen";
card._hass = {language:"de"};
card._start = 0;
card._end = 5000;
const metric = {key:"absolute_delta", unit:"g/m³"};
card._metrics = [metric];
const rows = [
  ["4", {}],
  ["7", {history_room:"bath", history_metric:metric.key}],
  ["9", {history_room:"kitchen", history_metric:"other"}],
  ["2", {history_room:"kitchen", history_metric:metric.key}],
].map(([state, attributes], i) => ({state, attributes:{unit_of_measurement:metric.unit,...attributes}, last_updated:new Date(i*1000).toISOString()}));
const points = card._parseHistorySamples(rows, 0, 5000, metric, true);
assert.deepEqual(Array.from(points, p => p.v), [4, null, null, 2]);
card._series = new Map([[metric.key,points]]);
const output = csv(card, [metric.key]).trim().split(/\r?\n/).slice(1);
assert.deepEqual(output.map(line => line.split(";")[2]), ['"4"','"2"']);
const clipped = card._parseHistorySamples(rows, 2500, 5000, metric, true);
assert.equal(clipped[0].v, null);
assert.equal(clipped.outageContext, undefined);

const overview = new Overview();
overview._hass = {connected:true, language:"de"};
overview._remoteLastRead = now;
overview._remoteGroups = [
  {id:"rv", name:"RV", snapshot_age:80, rooms:[]},
  {id:"home", name:"Home", snapshot_age:0, rooms:[]},
];
let list = 0, detail = 0;
overview._renderOverview = () => list++;
overview._refreshRemoteDialog = () => detail++;
now += 9999;
overview._expireRemoteView();
assert.deepEqual([list, detail], [0, 0]);
now++;
overview._expireRemoteView();
assert.deepEqual([list, detail], [1, 1]);
assert.deepEqual(Array.from(overview._normalizedRemoteGroups(), g => !!g.cached), [true, false]);
