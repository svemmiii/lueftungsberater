import assert from "node:assert/strict";
import vm from "node:vm";
import {source} from "./card_source.mjs";

const ctx = {
  HTMLElement: class {
    attachShadow() {
      this.shadowRoot = {querySelector() {}, querySelectorAll() { return []; }};
    }
  },
  document: {documentElement: {lang: "de"}},
  window: {customCards: []}, customElements: {get() {}, define() {}},
  navigator: {language: "de"}, console, setTimeout, clearTimeout
};
vm.createContext(ctx);
vm.runInContext(source + `
globalThis.cards = {LueftungsberaterCard, LueftungsberaterOverviewCard, lbT};`, ctx);

for (const language of ["de", "en", "tr"]) {
  const entity = "sensor.room";
  const attributes = {room_name: "Test", recommendation_key: "keep_closed"};
  const hass = {language, states: {[entity]: {state: "keep_closed", attributes}}};
  const text = ctx.cards.lbT(hass, "warning.impact_uncertain_detail");
  assert.ok(text.length > 30);
  const card = new ctx.cards.LueftungsberaterCard();
  const overview = new ctx.cards.LueftungsberaterOverviewCard();
  card._hass = overview._hass = hass;
  card._config = {entity, display_settings: {show_reason: false}};
  overview._config = {};
  const room = {name: "Test", key: entity, state: "keep_closed", attributes};
  for (const uncertain of [false, true, false]) {
    attributes.warning_notices = [{id: "mow.test", interpretation_uncertain: uncertain}];
    card._render();
    const row = overview._roomRow(room, "group");
    for (const html of [card.shadowRoot.innerHTML, row]) {
      assert.equal(html.includes(text), uncertain);
      if (uncertain) assert.ok(html.includes('lb-technical">' + text));
    }
  }
}
