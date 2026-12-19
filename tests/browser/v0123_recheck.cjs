// Real Chromium layout, keyboard, touch, styling and persistent-profile tests.
// Optional LB_PREVIOUS_CARDS contains project roots separated by path.delimiter.
// Optional LB_CHECKS_FILE records the individual computed-style observations.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");
const { chromium } = require("playwright");
const root = path.resolve(__dirname, "../../custom_components/lueftungsberater");
const previous = (process.env.LB_PREVIOUS_CARDS || "").split(path.delimiter).filter(Boolean);
const packs = {};
for (const language of ["de", "en", "tr"]) {
  const {common} = JSON.parse(fs.readFileSync(path.join(root, "translations", language + ".json")));
  packs[language] = Object.fromEntries(Object.entries(common)
    .filter(([key]) => /^(ui_|rec_)/.test(key))
    .map(([key, text]) => [key.startsWith("ui_") ? key.slice(3) : "recommendation_" + key.slice(4), text]));
}
const files = new Map();
for (const [index, dir] of [...previous.map(d => path.resolve(d, "custom_components/lueftungsberater")), root].entries()) {
  for (const name of ["lueftungsberater-card.js", "english.js"]) {
    files.set("/" + index + "/" + name, fs.readFileSync(path.join(dir, "frontend", name)));
  }
}
const server = http.createServer((req, res) => {
  const file = files.get(new URL(req.url, "http://localhost").pathname);
  res.setHeader("Content-Type", file ? "text/javascript" : "text/html");
  res.setHeader("Cache-Control", "no-store");
  res.end(file || `<!doctype html><meta charset="utf-8"><style>
    body{margin:0;font:14px Arial,sans-serif;--secondary-text-color:#888;--divider-color:#ccc}
    ha-card{display:block;background:var(--ha-card-background);color:var(--primary-text-color)}
    ha-icon{display:inline-block;width:var(--mdc-icon-size,24px);height:var(--mdc-icon-size,24px)}
  </style><main></main><script type=module src="./lueftungsberater-card.js"></script>`);
});
const profile = fs.mkdtempSync(path.join(os.tmpdir(), "lb-card-profile-"));
const errors = [];
let context, page, url;
const prefix = "lueftungsberater-card:expanded:";
async function launch() {
  context = await chromium.launchPersistentContext(profile, {
    headless: true, hasTouch: true, viewport: {width: 1024, height: 900},
    ...(process.env.CHROMIUM_PATH ? {executablePath: process.env.CHROMIUM_PATH} : {}),
  });
  page = context.pages()[0] || await context.newPage();
  page.on("pageerror", e => errors.push(e.message));
}
async function load(index) {
  await page.goto(url + "/" + index + "/");
  await page.evaluate(async ({packs, prefix}) => {
    await customElements.whenDefined("lueftungsberater-card");
    customElements.define("ha-icon",class extends HTMLElement {constructor(){super();this.attachShadow({mode:"open"}).innerHTML="<style>:host {display:inline-block;width:var(--mdc-icon-size,24px);height:var(--mdc-icon-size,24px)}</style>";}});
    customElements.define("ha-card",class extends HTMLElement {constructor(){super();this.attachShadow({mode:"open"}).innerHTML="<style>:host {display:block;background:var(--ha-card-background);color:var(--primary-text-color)}</style><slot></slot>";}});
    window.packs = packs;
    window.prefix = prefix;
    window.eventsSeen = [];
    document.addEventListener("hass-action", e => eventsSeen.push(e.detail.config.tap_action.action));
    window.make = (entity, a = {}, config = {}, language = "de", state = "keep_closed") => {
      const room = {entity_id:entity, state, last_updated:"1", attributes:{
        room_name:"Raum", status:"red", display_mode:"room_air", recommendation:"Test",
        has_window_contacts:true, window_data_status:"current", window_open:false, ...a,
      }};
      const card = document.createElement("lueftungsberater-card");
      const opts = config.remote_snapshot ? {storage_key:entity, ...config, remote_snapshot:room}
        : {entity, ...config};
      card.setConfig(opts);
      document.querySelector("main").append(card);
      card.hass = {language, locale:{language}, config:{time_zone:"Europe/Berlin"},
        states:{[entity]:room}, callService:()=>{throw Error("unexpected service");}};
      return card;
    };
    // Load the shipped translations via the normal profile channel. Subsequent
    // fixtures have no localization endpoint and retain the exact test texts.
    for (const language of ["de", "tr"]) {
      const card = make("sensor.warm", {}, {}, language);
      card.hass = {...card._hass,connection:{},callWS:async m => m.type.endsWith("/language_pack")
        ? {messages:packs[language]} : {}};
      await new Promise(requestAnimationFrame);
      card.remove();
    }
  }, {packs, prefix});
}
// Extended viewport-independent measurements for both cards.
const widths = [180,200,220,240,260,280,320,375,600];
(async () => {
  await new Promise(resolve=>server.listen(0,"127.0.0.1",resolve));
  url = "http://127.0.0.1:"+server.address().port;
  await launch();
  await load(previous.length);
  const totals = await page.evaluate(async widths => {
    const overlap = (a,b) => a.right > b.left && a.left < b.right && a.bottom > b.top && a.top < b.bottom;
    let count = 0, narrowest = Infinity, scenario = "";
    const check = (v,m) => {if (!v) throw Error(scenario+" "+m);};
    function measure(container, text, others) {
      const row = container.getBoundingClientRect();
      const column = text.getBoundingClientRect();
      narrowest = Math.min(narrowest,column.width);
      check(column.width >= 70, "text width "+column.width);
      check(container.scrollWidth <= container.clientWidth, "row overflow");
      for (const other of others) {
        const box = other.getBoundingClientRect();
        check(!overlap(column,box), "overlap "+other.className);
        check(box.left>=row.left && box.right<=row.right, "symbol clipped");
      }
      const range = document.createRange();
      range.selectNodeContents(text);
      for(const r of range.getClientRects()) {
        check(r.left>=row.left && r.right<=row.right && r.bottom<=row.bottom, "text clipped");
        check(others.every(e=>!overlap(r,e.getBoundingClientRect())), "ink overlap");
      }
      count++;
    }
    for (const language of Object.keys(packs)) for (const dark of [false,true]) {
      document.body.style.cssText = dark ? "--primary-text-color:white;--ha-card-background:black" :
        "--primary-text-color:black;--ha-card-background:white";
      for (const width of widths) for (const status of ["open","closed","unknown"]) {
        scenario = [language,dark,width,status].join("/");
        const attributes = {
          mode:"test",room_name:"WohnzimmerSchiebetürDachgeschoss".repeat(3),remote_access_active:true,
          window_open:status==="open",window_data_status:status==="unknown"?"unavailable":"current",
          recommendation:"Die gemessenen Außenbedingungen sind ungünstig.",reason:"Test",
          rain_local:false, rain_now:true, rain_now_source:"dwd_radar", rain_minutes_until:30,
          source_rain_local:"binary_sensor.local",source_rain_outside:"sensor.actual",
          source_rain_forecast:"sensor.forecast",rain_forecast_source:"dwd_radar"
        };
        const card=make("sensor.tight",attributes,{display_settings:{layout:"split",extra:["rain"]}},language);
        card.style.width=width+"px";
        const states={...card._hass.states};
        for (const id of ["binary_sensor.local","sensor.actual","sensor.forecast"])
          states[id]={entity_id:id,state:"on"};
        card.hass={...card._hass,states};
        for (const expanded of [false,true]) {
          card._setExpanded(expanded);
          card._render();
          const root=card.shadowRoot, btn=root.querySelector("button.window-status");
          check(btn?.dataset.status===status && btn.getAttribute("aria-expanded")===String(expanded), "status");
          measure(root.querySelector(".header"),root.querySelector(".head-text"),
            [...root.querySelectorAll(".icon-wrap,.remote-access-icon,.window-status")]);
          check(root.querySelector("ha-card").scrollWidth<=width, "card overflow");
          if (expanded) {
            const link = id => root.querySelector('[data-entity="'+id+'"]')?.innerText;
            check(link("binary_sensor.local")===packs[language].metric_dry, "local rain link");
            check(link("sensor.actual")===packs[language].metric_wet,"current rain link");
            check(link("sensor.forecast")?.includes("min"),"rain forecast link");
          }
        }
        const overview=document.createElement("lueftungsberater-overview-card");
        document.querySelector("main").append(overview);
        overview.style.width=width+"px";
        overview.setConfig({});
        overview.hass={...card._hass,connected:true};
        const row=overview.shadowRoot.querySelector(".room-row");
        measure(row,row.querySelector(".room-line"),[...row.querySelectorAll(".status-icon,.room-badges,.chevron")]);
        overview.remove();
        card.remove();
      }
    }
    return {count,narrowest};
  },widths);
  for (const width of widths) {
    await page.evaluate(width=>{
      window.card=make("sensor.width"+width,{remote_access_active:true,window_open:true});
      card.style.width=width+"px";
    },width);
    const button = page.locator("button.window-status");
    await button.tap();
    assert.equal(await button.getAttribute("aria-expanded"),"true");
    await button.click();
    assert.equal(await button.getAttribute("aria-expanded"),"false");
    assert.deepEqual(await page.evaluate(()=>{card.remove();return eventsSeen}),[]);
  }
  await page.evaluate(async ()=>{
    const ov=document.createElement("lueftungsberater-overview-card");
    document.querySelector("main").append(ov);
    ov.setConfig({});
    const room={name:"Bad",id:"one",state:"open_now",attributes:{
      status:"green",room_name:"Bad",has_window_contacts:true,window_open:true,
      window_data_status:"current",recommendation:"Jetzt lüften",reason:"Test"}};
    const group={id:"remote:x:up",name:"Remote",available:true,rooms:[room]};
    let result=[group];
    ov.hass={language:"de",connected:true,states:{},callWS:async()=>result};
    await new Promise(requestAnimationFrame);
    ov._showInstanceRooms(group.id);
    result=[{...group,available:false,rooms:[]}];
    await ov._fetchRemote();
    const hint=ov._dialog?.querySelector(".lb-technical");
    if (!hint || getComputedStyle(hint).textDecorationStyle!=="dotted" ||
        getComputedStyle(hint).color!=="rgb(249, 199, 79)" || hint.textContent!==packs.de.overview_not_reachable)
      throw Error("offline instance");
    result=[{...group,id:"remote:x"}];
    await ov._fetchRemote();
    if (ov._dialog || ov.shadowRoot.querySelector("dialog")) throw Error("orphaned instance");
    ov.remove();
  });
  assert.deepEqual(errors,[]);
  console.log("PASS",totals,"tap/click pairs",widths.length,"remote identity and unavailable message");
})().catch(err=>{console.error(err);process.exitCode=1;}).finally(async()=>{
  await context?.close();server.close();fs.rmSync(profile,{recursive:true,force:true});
});
