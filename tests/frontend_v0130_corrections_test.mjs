// Real HA carries a start state on a new period. A delta needs no such row.
import assert from "node:assert/strict";
import vm from "node:vm";
import {source} from "./card_source.mjs";

let download;
let blob;
const scope = vm.createContext({
  console, Blob, setTimeout, clearTimeout,
  window: {customCards: []},
  navigator: {language: "de-DE"},
  document: {
    documentElement: {lang: "de"},
    createElement() { return {click() { download = this.download; }}; },
  },
  customElements: {get() {}, define() {}},
  URL: {createObjectURL(b) { blob = b; return "blob:test"; }, revokeObjectURL() {}},
  HTMLElement: class { attachShadow() { this.shadowRoot = {}; } },
});
const {Card, lbPeriods, lbCsv, lbViewKey, lbTrackView, lbExport} = vm.runInContext(
  source + "\n({Card:LueftungsberaterHistoryCard,lbPeriods,lbCsv,lbViewKey,lbTrackView,lbExport})",
  scope,
);
const start = Date.parse("2026-04-03T22:00:00Z");
const minute = 60000;
const id = "sensor.frozen_value";
const metric = {key: "co2_in", source: id, unit: "ppm", recording: "direct"};
let requests = 0;
const row = (time, state = "1250") => ({
  entity_id: id, last_updated: new Date(time).toISOString(), state,
  attributes: {unit_of_measurement: "ppm"},
});
const hass = {
  locale: {language: "de", number_format: "decimal_comma"},
  config: {time_zone: "Europe/Berlin"}, connection: {}, states: {},
  async callApi(_, url) {
    const {pathname, searchParams} = new URL(url, "https://example.invalid/");
    const from = Date.parse(decodeURIComponent(pathname.split("/").at(-1)));
    if (requests++ === 0) {
      assert.equal(from, start - 1);
      assert.equal(searchParams.has("skip_initial_state"), false);
      return [[row(from, "811"), row(start)]];
    }
    assert.equal(searchParams.get("skip_initial_state"), "1");
    return requests === 8 ? [[row(start + 16 * minute + 1)]] : [];
  },
};
function makeCard() {
  const c = new Card();
  c._config = {entity: "sensor.room", metrics: [metric.key], hours: 24};
  c._viewKey = lbViewKey(c._config);
  c._hass = hass;
  c._metrics = [metric];
  c.isConnected = true;
  return c;
}
const a = makeCard();
for (let i = 0; i < 8; ++i) {
  const end = start + (10 + i) * minute;
  const [rows] = await a._getHistory(
    [id], new Date(start), new Date(end), new Set([id]), new Map([[id, metric]]),
  );
  assert.equal(a._historyFetchFailed.size, 0);
  a._series.set(metric.key, a._parseHistorySamples(rows, start, end, metric));
  a._updateGrowingWindow(start, end, [metric.key]);
  const csv = lbCsv(a, [metric.key]);
  assert.ok(!csv.includes("811"));
  assert.equal(csv.trim().split("\r\n").length - 1, i === 7 ? 2 : 1);
  assert.ok(csv.includes(new Date(start).toISOString()));
}
assert.equal(requests, 8);
const roof = "cover.roof";
for (const state of ["opening", "closing"]) {
  const rows = [
    {last_updated: new Date(10).toISOString(), state: "open", attributes: {current_position: 50}},
    {last_updated: new Date(30).toISOString(), state, attributes: {}},
    {last_updated: new Date(70).toISOString(), state: "closed", attributes: {current_position: 0}},
  ];
  const spans = () => Array.from(lbPeriods([roof], new Map([[roof, rows]]), 0, 100), r => [...r]);
  assert.deepEqual(spans(), [[10, 70]]);
  rows.coveredUntil = 50;
  assert.deepEqual(spans(), [[10, 50]]);
}

// Same settings, separate cards. Never guess based on which one loaded last.
const b = makeCard();
a._exportReady = b._exportReady = true;
b._start = start + 30 * 86400000;
b._end = b._start + minute;
b._series.set(metric.key, [{t: b._start, v: 900.5}]);
lbTrackView(a);
lbTrackView(b);
const exportCard = config => lbExport({_hass: hass, _config: config});
assert.equal(exportCard(structuredClone(a._config)), false);
a._loading = true;
assert.equal(exportCard(a._config), false);
a._loading = false;
assert.equal(exportCard(a._config), true);
assert.equal(download, "lueftungsassistent-2026-04-04.csv");
assert.ok((await blob.text()).includes("1250"));
assert.equal(exportCard(b._config), true);
assert.equal(download, "lueftungsassistent-2026-05-04.csv");
assert.ok((await blob.text()).includes("900,5"));
// Even old YAML normalizes to the same scope. Prefer original object
// identity, then fail closed when two candidates remain indistinguishable.
a._inputConfig = {...a._config,perspective:"room_air"};
b._inputConfig = {...b._config};
a._viewKey = lbViewKey(a._inputConfig);
assert.equal(a._viewKey, b._viewKey);
const editor={_hass:hass,_config:{...a._config},_inputConfig:a._inputConfig};
assert.equal(lbExport(editor),true);
assert.equal(download, "lueftungsassistent-2026-04-04.csv");
assert.equal(lbExport({...editor,_inputConfig:{...a._inputConfig}}),false);
assert.equal(lbExport({...editor,_inputConfig:b._inputConfig}),true);
assert.equal(download, "lueftungsassistent-2026-05-04.csv");
a._loading=true;
assert.equal(lbExport(editor),false);
a._loading=false;
a._day="2099-12-31";
assert.equal(lbExport(editor),false);
a._day=null;
const range={first:Infinity};
const closedRows=[{last_updated:new Date(start).toISOString(),state:"closed",attributes:{current_position:0}}];
const noSpans=lbPeriods([roof],new Map([[roof,closedRows]]),start-10000,start+60000,range);
assert.equal(noSpans.length,0);
assert.equal(range.first,start);
lbTrackView(a, true);
lbTrackView(b, true);
console.log("PASS history boundary, repeated values, roof position, coverage and export ownership");

// The main weather sentence already contains its numeric speed. Additional
// measurements must survive, even when both wind and gusts drove the result.
const detail = vm.runInContext("lbDetails", scope);
for (const language of ["de", "en", "tr"]) {
  const profile = {...hass, locale: {...hass.locale, language}};
  const wind = {
    display_reason_key: "weather_wind_danger", reason_args: {speed_kmh: 75},
    decision_metrics: ["wind", "co2_in"], wind_speed_kmh: 75, co2_ppm: 950,
  };
  const extra = detail(profile, wind);
  assert.doesNotMatch(extra, /75\s*km/);
  assert.match(extra, /950/);
  const both = {...wind, decision_metrics: ["wind", "gust"], wind_gust_kmh: 92,
    reason_args: {speed_kmh: 92}};
  assert.match(detail(profile, both), /75\s*km/);
  assert.match(detail(profile, {...both, reason_args:{}}), /92\s*km/);
  assert.doesNotMatch(detail(profile, {...both, decision_metrics:["gust"]}), /92\s*km/);
  assert.match(detail(profile, {...wind, display_reason_key:"co2_tradeoff"}), /75\s*km/);
}

// A refreshed row can have the same timestamp and state but a different unit.
// Check both the reused prefix and a changed overlap against a cold parse.
const c = makeCard();
let read = 0;
c._hass = {...hass, connection: {}, async callApi() {
  const overlap = row(start + 9 * minute);
  if (read++ === 0) return [[row(start), overlap, row(start + 8 * minute)]];
  overlap.attributes.unit_of_measurement = "ppb";
  return [[overlap, row(start + 10 * minute, "unavailable"), row(start + 8 * minute)]];
}};
for (let i = 0; i < 3; i++) {
  const end = start + (10 + i) * minute;
  const active = i === 2 ? {...metric, unit: "ppb"} : metric;
  const [values] = await c._getHistory([id], new Date(start), new Date(end));
  const measured = c._parseHistorySamples(values, start, end, active);
  const reference = makeCard()._parseHistorySamples(structuredClone(values), start, end, active);
  assert.deepEqual(structuredClone(measured), structuredClone(reference));
  assert.equal(measured.length, i === 0 ? 3 : 4);
  if (i === 1) {
    assert.equal(measured[0], c._series.get(metric.key)[0]);
    assert.equal(measured[2].v, 1.25);
    assert.equal(measured[3].v, null);
  }
  if (i === 2) assert.equal(measured[0].v, 1250000);
  c._series.set(metric.key, measured);
}
console.log("PASS overlap corrections, unchanged prefix, outages and unit changes");
