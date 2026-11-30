import assert from "node:assert/strict";
import vm from "node:vm";
import {source} from "./card_source.mjs";

const ctx = {
  HTMLElement: class { attachShadow() { return {}; } },
  window: {customCards: []}, customElements: {define() {}, get() {}},
  navigator: {language: "en"}, document: {documentElement: {lang: "en"}, createElement() {
    return {set textContent(value) { this.value = String(value); }, get innerHTML() { return this.value; }};
  }},
};
vm.createContext(ctx);
vm.runInContext(source + "\nglobalThis.Card = LueftungsberaterCard;", ctx);
const card = new ctx.Card();
for (const [language, model, sensor] of [
  ["en", "CAMS model", "local sensor"],
  ["de", "CAMS-Modell", "eigener Sensor"],
  ["tr", "CAMS modeli", "yerel sensör"],
]) {
  card._hass = {language, locale: {language}, config: {}, states: {"sensor.outdoor": {state: "460"}}};
  const value = (source, ppm) => card._metricItems({source_outdoor_co2: source, outdoor_co2_ppm: ppm}, "°C").co2_out;
  assert(value("cams_air_quality_model", 466).includes(model));
  assert(value("sensor.outdoor", 460).includes(sensor));
  assert(value("sensor.outdoor", 460).includes('data-entity="sensor.outdoor"'));
  assert(!value("cams_air_quality_model", null).includes(model));
  assert(!value(undefined, 466).includes(sensor));
}
console.log("PASS: outdoor CO₂ value and selected source in three profile languages");
