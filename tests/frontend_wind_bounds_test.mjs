import assert from "node:assert/strict";
import vm from "node:vm";
import { source } from "./card_source.mjs";

const context = vm.createContext({
  HTMLElement: class {},
  customElements: { get() {}, define() {} },
  window: { customCards: [], addEventListener() {} },
  document: { documentElement: { lang: "de" } },
});
vm.runInContext(source, context);
for (const language of ["de", "en", "tr"]) {
  const hass = { language, locale: { language } };
  for (const phase of ["active", "prelock"]) {
    const notice = {
      relevant: true, phase, wind: true, hard_lock: true, level: "lock",
      gust_min_kmh: 120, gust_max_kmh: null, gust_original_text: ">120 [km/h]",
      description: "Orkanböen",
    };
    const html = context.lbOfficialWarningHtml(hass, notice);
    assert.match(html, /&gt;120 km\/h/);
    assert.match(html, /Orkanböen/);
    assert.doesNotMatch(html, /(?:null|undefined|NaN|: 120 km\/h)/);
    const unknown = context.lbOfficialWarningHtml(hass, { ...notice, gust_min_kmh: null });
    assert.doesNotMatch(unknown, /120 km\/h/);
  }
}
