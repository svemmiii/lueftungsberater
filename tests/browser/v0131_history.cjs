// Real downloads from the history editor, with the HA dashboard and dialog mounted together.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");

const root = path.resolve(__dirname, "../../custom_components/lueftungsberater");
const packs = Object.fromEntries(["de", "en", "tr"].map(language => {
  const { common } = JSON.parse(fs.readFileSync(path.join(root, "translations", language + ".json")));
  return [language, Object.fromEntries(Object.entries(common)
    .filter(([id]) => id.startsWith("ui_")).map(([id, value]) => [id.slice(3), value]))];
}));

// Berlin has a 25-hour day on 25 October. Include both occurrences of 02:15,
// the last second of that day and the first instant of the next day.
const stamps = [
  "2026-10-24T05:34:12.000Z", "2026-10-24T22:00:00.333Z",
  "2026-10-25T00:15:00.000Z", "2026-10-25T01:15:00.000Z",
  "2026-10-25T05:31:00.000Z", "2026-10-25T22:59:59.444Z",
  "2026-10-25T23:00:00.000Z", "2026-10-25T23:31:00.000Z",
  "2026-10-26T05:28:00.000Z",
];
const rows = stamps.flatMap((stamp, i) => [
  [stamp, "temp_out", String(i + 1.5), "°C"],
  [new Date(Date.parse(stamp) + 5).toISOString(), "humidity_out", String(i + 65), "%"],
]);
const periods = {
  day: ["2026-10-25", 1, 6],
  previous: ["2026-10-24", 0, 1],
  local: ["2026-10-24", 1, 5],
  recent: ["2026-10-26", 7, 9],
  normal: ["2026-10-25", 4, 9],
  long: ["2026-10-24", 0, 9],
};

async function install({ rows, packs }) {
  const tag = "lueftungsberater-history-card";
  await customElements.whenDefined(tag + "-editor");
  const config = () => Object.freeze({
    type: "custom:" + tag, entity: "sensor.room", hours: 24, metrics: ["temp_out", "humidity_out"],
  });
  const metrics = config().metrics.map(key => ({
    key, source: "sensor." + key, recording: "direct", unit: key === "temp_out" ? "°C" : "%",
  }));
  function host(parent, tag) {
    const element = document.createElement(tag);
    element.style.display = "block";
    parent.append(element);
    return element.attachShadow({ mode: "open" });
  }
  window.setup = ({ mode = "normal", language = "de", local = false, flat = false, sibling = false } = {}) => {
    document.body.replaceChildren();
    window.queries = 0;
    window.recorderMode = value => { mode = value; };
    window.previewCard = window.siblingCard = window.editor = window.dashboard = null;
    const pending = new Promise(resolve => { window.complete = resolve; });
    const room = { room_name: "Wohnung", room_id: "r", instance_id: "home", instance_name: "Home" };
    const hass = {
      language, connection: {}, config: { time_zone: "Europe/Berlin" },
      locale: { language, time_zone: local ? "local" : "server" }, user: { is_admin: true },
      states: { "sensor.room": { entity_id: "sensor.room", state: "keep_closed",
        attributes: { ...room, temperature_outside: 9.5, humidity_outside: 73 } } },
      callWS: async message => {
        switch (message.type.split("/").at(-1)) {
          case "language_pack": return { messages: packs[language] };
          case "history_room_info": return { room: room.room_id, room_name: room.room_name, helpers: {} };
          case "history_rooms": return [{ ...room, entity: "sensor.room", available: true }];
          case "history_metrics": return metrics;
          case "history_enable": throw Error("Preview must not enable Recorder helpers");
          default: return {};
        }
      },
      callApi: async (_, request) => {
        window.queries++;
        if (mode === "loading") await pending;
        if (mode === "failed") throw Error("Recorder unavailable");
        if (mode === "empty") return [];
        const uri = new URL(request, location.href);
        const start = Date.parse(decodeURIComponent(uri.pathname.split("/").at(-1)));
        const end = Date.parse(uri.searchParams.get("end_time"));
        const ids = uri.searchParams.get("filter_entity_id").split(",");
        return metrics.filter(m => ids.includes(m.source)).map(m => rows
          .filter(([t, key]) => key === m.key && Date.parse(t) >= start && Date.parse(t) <= end)
          .map(([last_updated, , state, unit]) => ({ entity_id: m.source, state, last_updated,
            attributes: { unit_of_measurement: unit } })));
      },
    };
    function card(parent, cfg, id, preview = false) {
      const element = document.createElement(tag);
      element.id = id;
      element.setConfig(cfg);
      if (preview || flat) element.preview = true;
      parent.append(element);
      element.hass = hass;
      return element;
    }
    const original = config();
    if (mode !== "missing") dashboard = card(document.body, original, "dashboard");
    if (sibling) siblingCard = card(document.body, sibling === "shared" ? original : config(), "sibling");
    window.edit = ({ cloned = false, preview = true, isNew = false } = {}) => {
      const cfg = cloned ? config() : original;
      const panel = flat ? document.body : host(document.body, "hui-dialog-edit-card");
      const form = flat ? panel : host(panel, "hui-card-element-editor");
      const view = flat ? panel : host(panel, "hui-card");
      if (!flat) {
        panel.host._params = { cardConfig: cfg, isNew };
        panel.host._cardConfig = cfg;
        view.host.setAttribute("preview", "");
      }
      window.replacePreview = next => {
        previewCard?.remove();
        if (!flat) panel.host._cardConfig = next;
        previewCard = card(view, next, "preview", true);
      };
      if (preview) replacePreview(cfg);
      editor = document.createElement(tag + "-editor");
      editor.setConfig(cfg);
      form.append(editor);
      editor.hass = hass;
      editor.addEventListener("config-changed", event => {
        const updated = Object.freeze(event.detail.config);
        editor.setConfig(updated);
        replacePreview(updated);
      });
    };
  };
}

async function test(page) {
  const downloads = [];
  page.on("download", file => downloads.push(file));
  let successes = 0, rejections = 0;
  const button = page.locator("[data-export]");
  const status = page.locator("[data-export-status]");
  const range = page.locator("[data-export-range]");
  const setup = opts => page.evaluate(opts => setup(opts), opts);
  const edit = opts => page.evaluate(opts => edit(opts), opts);
  const loaded = () => page.waitForFunction(() =>
    [dashboard, siblingCard, previewCard].filter(Boolean).every(c => c._exportReady && !c._loading));
  const select = async (id, value) => {
    if (typeof value === "number") await page.locator(id + " [data-range]").selectOption(String(value));
    else await page.locator(id + " [data-day]").fill(value);
    await loaded();
  };
  async function check(period, source, selection, metric, zone = "Europe/Berlin") {
    const [day, first, last] = periods[period];
    const expected = rows.slice(first * 2, last * 2).filter(([, key]) => !metric || key === metric);
    const before = await page.evaluate(() => queries);
    const label = await range.textContent();
    assert.match(label, source);
    assert.ok(label.includes(String(selection)) && label.includes(zone), label);
    const [file] = await Promise.all([page.waitForEvent("download"), button.click()]);
    assert.equal(file.suggestedFilename(), "lueftungsassistent-" + day + ".csv", period);
    const content = fs.readFileSync(await file.path(), "utf8").replace(/^\uFEFF/, "").trimEnd();
    const csv = content.split("\r\n").map(line => line.slice(1, -1).split('";"'));
    assert.deepEqual(csv.shift(), ["Zeitpunkt (UTC)", "Messgröße", "Messwert", "Einheit"]);
    assert.deepEqual(csv, expected.map(([stamp, key, value, unit]) =>
      [stamp, packs.de["history_metric_" + key] + " [" + key + "]", value.replace(".", ","), unit]), period);
    assert.equal(await page.evaluate(() => queries), before);
    assert.equal(await status.textContent(), "");
    assert.equal(downloads.length, ++successes);
  }
  async function blocked(reason, language = "de") {
    const text = packs[language]["editor_export_" + reason];
    assert.ok(text, language + ": " + reason);
    if (await button.isEnabled()) await button.click();
    assert.equal(await status.textContent(), text, reason);
    assert.equal(downloads.length, successes);
    rejections++;
  }

  await setup({ flat: true });
  await edit();
  await loaded();
  await check("normal", /Karte|Vorschau/, 24);

  // An unrelated preview outside a dialog must not replace the edited card.
  await setup({ flat: true });
  await loaded();
  await page.evaluate(() => { dashboard.preview = false; });
  await select("#dashboard", "2026-10-25");
  await edit({ preview: false });
  await page.evaluate(() => replacePreview({ ...dashboard._inputConfig }));
  await loaded();
  await select("#preview", "2026-10-24");
  await check("day", /Karte/, "2026-10-25");
  await page.evaluate(() => dashboard.remove());
  await blocked("missing");

  await setup();
  await loaded();
  await select("#dashboard", "2026-10-25");
  await edit();
  await loaded();
  await check("day", /Karte/, "2026-10-25");
  await select("#preview", "2026-10-24");
  await check("previous", /Vorschau/, "2026-10-24");

  // HA replaces the preview after a configuration edit. Export only the new visible period.
  await page.locator("[data-color]").first().evaluate(input => {
    input.value = "#cc00aa";
    input.dispatchEvent(new Event("change", { bubbles: true }));
  });
  await loaded();
  await check("normal", /Vorschau/, 24);
  await page.locator('[data-metric="humidity_out"]').uncheck();
  await loaded();
  await check("normal", /Vorschau/, 24, "temp_out");

  await setup({ sibling: true });
  await loaded();
  await select("#sibling", 48);
  await select("#dashboard", 6);
  await edit();
  await loaded();
  await check("recent", /Karte/, 6);
  await select("#preview", 48);
  await check("long", /Vorschau/, 48);

  await setup({ sibling: true });
  await loaded();
  await select("#sibling", 48);
  await edit({ cloned: true });
  await loaded();
  await blocked("ambiguous");

  await setup({ sibling: true });
  await loaded();
  await select("#sibling", 48);
  await edit({ preview: false });
  await check("normal", /Karte/, 24);
  await page.evaluate(() => dashboard.remove());
  await blocked("missing");

  await setup({ sibling: "shared" });
  await loaded();
  await select("#dashboard", 6);
  await edit();
  await loaded();
  await blocked("ambiguous");

  await setup({ sibling: true });
  await loaded();
  await select("#dashboard", "2026-10-25");
  await edit();
  await loaded();
  await page.evaluate(() => { dashboard.hass = { ...dashboard._hass, connected: false }; });
  await blocked("failed");
  await page.evaluate(() => { dashboard.hass = { ...dashboard._hass, connected: true }; });
  await loaded();
  await check("day", /Karte/, "2026-10-25");
  // While HA changes settings, neither the old preview nor an unrelated matching card is valid.
  await page.evaluate(() => {
    const changed = { ...dashboard._inputConfig, hours: 48 };
    siblingCard.setConfig({ ...changed });
    editor.setConfig(changed);
  });
  await loaded();
  await blocked("missing");
  await page.evaluate(() => editor.setConfig(dashboard._inputConfig));
  await check("day", /Karte/, "2026-10-25");

  // A new card may receive the exact settings object of a card being duplicated.
  await setup();
  await loaded();
  await select("#dashboard", 6);
  await edit({ isNew: true });
  await loaded();
  await check("normal", /Vorschau/, 24);

  await setup();
  await loaded();
  await select("#dashboard", "2026-10-25");
  await edit();
  await loaded();
  await select("#preview", 6);
  await page.evaluate(() => previewCard.remove());
  await blocked("missing");
  await page.evaluate(() => replacePreview(dashboard._inputConfig));
  await loaded();
  await select("#preview", 48);
  await check("long", /Vorschau/, 48);

  // The saved card remains ready while the user changes the preview's day.
  await setup();
  await loaded();
  await edit();
  await loaded();
  await page.evaluate(() => recorderMode("loading"));
  await page.locator("#preview [data-day]").fill("2026-10-25");
  await blocked("loading");
  await page.evaluate(() => complete());
  await loaded();
  await check("day", /Vorschau/, "2026-10-25");
  await page.evaluate(() => recorderMode("failed"));
  await page.locator("#preview [data-day]").fill("2026-10-24");
  await page.waitForFunction(() => !previewCard._loading);
  await blocked("failed");

  await setup({ local: true });
  await loaded();
  await select("#dashboard", "2026-10-24");
  await edit();
  await loaded();
  await check("local", /Karte/, "2026-10-24", null, "America/Los_Angeles");

  for (const language of ["de", "en", "tr"]) {
    for (const mode of ["missing", "loading", "failed", "empty"]) {
      await setup({ mode, language });
      await edit({ preview: false });
      await page.waitForFunction(label =>
        editor.shadowRoot.querySelector("[data-export]")?.textContent === label, packs[language].editor_export);
      if (mode === "failed" || mode === "empty") await page.waitForFunction(() => !dashboard._loading);
      await blocked(mode, language);
      if (mode === "loading") {
        await page.evaluate(() => complete());
        await loaded();
        if (language === "de") await check("normal", /Karte/, 24);
      }
    }
  }
  assert.equal(downloads.length, successes);
  console.log("CSV", successes, "verified downloads,", rejections, "explained blocks");
}

(async () => {
  const browser = await chromium.launch(process.env.CHROMIUM_PATH ? { executablePath: process.env.CHROMIUM_PATH } : {});
  try {
    const page = await browser.newPage({ timezoneId: "America/Los_Angeles", viewport: { width: 1024, height: 4200 } });
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    await page.route("http://127.0.0.1/**", route => {
      const file = new URL(route.request().url()).pathname;
      if (file === "/") return route.fulfill({ contentType: "text/html",
        body: '<!doctype html><meta charset="utf-8"><script type="module" src="/lueftungsberater-card.js"></script>' });
      if (file !== "/english.js" && file !== "/lueftungsberater-card.js") return route.abort();
      return route.fulfill({ path: path.join(root, "frontend", file), contentType: "text/javascript" });
    });
    await page.clock.setFixedTime(new Date("2026-10-26T05:30:00Z"));
    await page.goto("http://127.0.0.1/");
    await page.evaluate(install, { rows, packs });
    await test(page);
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
