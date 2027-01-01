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
// Real browser checks for the new settings, drag handles and recorder range.
(async()=>{
  await new Promise(resolve=>server.listen(0,"127.0.0.1",resolve));
  url="http://127.0.0.1:"+server.address().port;
  await launch();
  await load(previous.length);
  const sizes=await page.evaluate(()=>{
    let count=0;
    for(const language of ["de","en","tr"]){
      const a={room_name:"Wohnzimmer mit großem Dachfenster und sehr langem Raumnamen",
        recommendation:"Lüftung empfohlen",room_recommendation_key:"room_need",recommendation_key:"room_need",
        has_co2:true,co2_ppm:1399,outdoor_co2_ppm:440,co2_difference:959,source_outdoor_co2:"cams_air_quality_model",
        temperature_inside:21,temperature_outside:17,humidity_inside:55,humidity_outside:65,window_open:true,
        window_open_count:3,reason:"CO₂",decision_need:"co2_high",co2_high_demand:true,decision_metrics:["co2_in"]};
      const card=make("sensor.room",a,{},language,"room_need");
      card._setExpanded(true);
      card.style.display="block";
      for(const width of [220,280,360,600,980]){
        card.style.width=width+"px";
        for(const layout of ["classic","split"])for(const card_scale of [80,125])for(const font_scale of [85,135])for(const icon_scale of [80,135]){
          card.setConfig({entity:"sensor.room",display_settings:{layout,card_scale,font_scale,icon_scale,show_hint:false,highlight:true,
            frame:true,stripe:10,tint:true,show_window_count:true,reason_detail:"full",value_first:true,extra:["co2_delta","co2_out"]}});
          const root=card.shadowRoot,header=root.querySelector(".header");
          const test=(cond,what)=>{if(!cond)throw Error([language,width,layout,card_scale,font_scale,icon_scale,what].join(" "));};
          test(root.querySelector("ha-card.lb-frame"),"frame");
          test(!root.querySelector(".hint")&&root.querySelector(".lb-emphasis"),"hint or emphasis");
          test(root.querySelector(".window-status").textContent.includes("3"),"window count");
          test(root.querySelector(".lb-source-note[hidden]"),"discreet provenance");
          test(root.textContent.includes("959"),"delta");
          test(getComputedStyle(header).borderLeftWidth==="10px","stripe");
          for(const node of root.querySelectorAll(".head-text,.body,.facts,.fact,.lb-field,.lb-field-copy,.title,.recommendation,.header")){
            test(node.scrollWidth<=node.clientWidth+2,"overflow "+node.className+" "+node.scrollWidth+"/"+node.clientWidth);
          }
          const children=[...header.children].map(c=>c.getBoundingClientRect());
          for(const [i,left] of children.entries())for(const right of children.slice(i+1)){
            test(left.right<=right.left+1||right.right<=left.left+1||left.bottom<=right.top+1||right.bottom<=left.top+1,"overlap");
          }
          count++;
        }
      }
      card.shadowRoot.querySelector(".lb-source").click();
      if(card.shadowRoot.querySelector(".lb-source-note").hidden)throw Error("source did not open");
      card.shadowRoot.querySelector(".window-status").click();
      if(card.shadowRoot.querySelector(".lb-frame"))throw Error("collapsed frame");
      card.remove();
    }
    return count;
  });
  assert.equal(sizes,240);
  await page.evaluate(()=>{
    const room=make("sensor.room",{has_co2:true,co2_ppm:1400,temperature_inside:21,humidity_inside:55});
    const editor=document.createElement("lueftungsberater-card-editor");
    document.querySelector("main").append(editor);
    editor.hass=room._hass;
    editor.setConfig({entity:"sensor.room",display_settings:{extra:["co2_delta"],highlight:true}});
    window.last=null;
    editor.addEventListener("config-changed",e=>window.last=e.detail.config);
    room.remove();
    const select=editor.shadowRoot.querySelector("[data-lb-density]");
    select.value="detailed";
    select.dispatchEvent(new Event("change"));
    if(last?.display_settings?.font_scale!==110||!last.display_settings.highlight)throw Error("profile reset");
    window.last=null;
  });
  const grips=page.locator('[data-lb-fields="inside"] .lb-grip');
  assert.ok(await grips.count()>=2);
  await grips.first().scrollIntoViewIfNeeded();
  const pos=await grips.evaluateAll(list=>list.map(el=>{const b=el.getBoundingClientRect();return {x:b.x+b.width/2,y:b.y+b.height/2};}));
  const cdp=await context.newCDPSession(page);
  const touch=(type,p)=>cdp.send("Input.dispatchTouchEvent",{type,touchPoints:p?[p]:[]});
  await touch("touchStart",pos[0]);
  await page.waitForTimeout(380);
  await touch("touchMove",pos[1]);
  await page.waitForTimeout(45);
  await touch("touchEnd");
  const order=await page.evaluate(()=>window.last?.display_settings?.order?.inside);
  assert.deepEqual(order?.slice(0,2),["humidity_in","temp_in"]);
  await page.evaluate(()=>{
    document.querySelector("main").replaceChildren();
    window.queries=0;
    const cfg={entity:"sensor.room",hours:48,metrics:["co2_in"],display_settings:{show_windows:true,window_opacity:22}};
    const hass={language:"de",connection:{},config:{time_zone:"Europe/Berlin"},user:{is_admin:true},states:{
      "sensor.room":{entity_id:"sensor.room",state:"room_good",attributes:{room_name:"Wohnung",has_co2:true,co2_ppm:880}}},
      callWS:async m=>{
        if(m.type.endsWith("/history_room_info"))return {room:"r",windows:["cover.roof","binary_sensor.side"],enabled:["decision"],helpers:{}};
        if(m.type.endsWith("/history_metrics"))return [{key:"co2_in",source:"sensor.co2",recording:"direct",unit:"ppm",high:1000}];
        if(m.type.endsWith("/history_rooms"))return [{room_name:"Wohnung",entity_id:"sensor.room",instance_id:"1",available:true}];
        if(m.type.endsWith("/history_enable"))throw Error("unexpected helper");
        return {};
      },
      callApi:async(_,q)=>{
        queries++;
        const uri=new URL(q,location.href);
        const end=Date.parse(uri.searchParams.get("end_time"));
        const event=(entity_id,state,seconds,attributes={})=>({entity_id,state,last_updated:new Date(end-seconds*1000).toISOString(),attributes});
        return [[event("sensor.co2","890",520,{unit_of_measurement:"ppm"}),event("sensor.co2","unavailable",180),
          event("sensor.co2","910",120,{unit_of_measurement:"ppm"})],
          [event("cover.roof","open",410),event("cover.roof","closed",300)],
          [event("binary_sensor.side","on",400),event("binary_sensor.side","off",200)]];
      }};
    for(const name of ["lueftungsberater-history-card","lueftungsberater-history-card-editor"]){
      const el=document.createElement(name);
      document.querySelector("main").append(el);
      el.setConfig(cfg);el.hass=hass;
    }
  });
  const chart=page.locator("lueftungsberater-history-card");
  await chart.locator("[data-open-period]").waitFor({state:"attached"});
  assert.equal(await chart.locator("[data-open-period]").count(),1);
  assert.equal(await chart.locator("[data-open-period]").getAttribute("opacity"),"0.22");
  assert.equal(await chart.locator("[data-export]").count(),0);
  await chart.locator("[data-day]").fill("2025-03-30");
  await chart.locator("[data-back-live]").waitFor();
  assert.ok(await chart.locator("[data-range]").isDisabled());
  const q=await page.evaluate(()=>queries);
  const download=page.waitForEvent("download",{timeout:3500});
  await page.locator("[data-export]").click();
  const csv=fs.readFileSync(await (await download).path(),"utf8");
  assert.equal(csv.trim().split("\r\n").length,4);
  assert.ok(csv.includes("2025-03-30")&&csv.includes("[co2_in]"));
  assert.equal(await page.evaluate(()=>queries),q);
  await chart.locator("[data-back-live]").click();
  await chart.locator("[data-back-live]").waitFor({state:"detached"});
  assert.equal(await chart.locator("[data-range]").inputValue(),"48");
  assert.deepEqual(errors,[]);
  console.log("PASS 0.13.0",sizes,"size combinations, profile, touch drag, date, windows, CSV");
})().catch(err=>{console.error(err);process.exitCode=1;}).finally(async()=>{
  await context?.close();
  server.close();
  fs.rmSync(profile,{force:true,recursive:true});
});

