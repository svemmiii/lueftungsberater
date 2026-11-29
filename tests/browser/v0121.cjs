// Run with Playwright and Chromium installed. No running HA or external API required.
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const http = require("node:http");
const fs = require("node:fs");
const path = require("node:path");
const root = path.resolve(__dirname, "../../custom_components/lueftungsberater");
const files = new Map(["lueftungsberater-card.js", "english.js"].map(name =>
  ["/" + name, fs.readFileSync(path.join(root, "frontend", name))]));
const packs = {};
for (const code of ["de", "tr"]) {
  const {common} = JSON.parse(fs.readFileSync(path.join(root, "translations", code + ".json"), "utf8"));
  packs[code] = Object.fromEntries(Object.entries(common).filter(([k]) => k.startsWith("ui_")).map(([k,v]) => [k.slice(3),v]));
}
packs.fr = {history_title:"Historique", window_contact_unavailable:"État inconnu", setup_title:"<em>Configuration</em>"};
const server = http.createServer((req, res) => {
  const file = files.get(new URL(req.url, "http://localhost").pathname);
  res.setHeader("Content-Type", file ? "text/javascript" : "text/html");
  res.end(file || '<!doctype html><meta charset=utf-8><style>body{width:800px}ha-card{display:block;background:var(--ha-card-background,var(--card-background-color,white))}</style><main></main><script type=module src="/lueftungsberater-card.js"></script>');
});
let browser;
(async () => {
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  browser = await chromium.launch({headless:true, ...(process.env.CHROMIUM_PATH ? {executablePath:process.env.CHROMIUM_PATH} : {})});
  const page = await browser.newPage();
  const errors = [];
  page.on("pageerror", err => errors.push(err.message));
  const url = "http://127.0.0.1:" + server.address().port;
  async function mount() {
    await page.goto(url);
    await page.evaluate(async packs => {
      await customElements.whenDefined("lueftungsberater-history-card");
      window.calls = {api:0, packs:[], periods:[]};
      window.hass = {
        language:"de", locale:{language:"de",time_format:"24"}, config:{time_zone:"Europe/Berlin"},
        user:{is_admin:false},states:{"sensor.room":{entity_id:"sensor.room",state:"open_now",attributes:{
          room_name:"Wohnung",status:"yellow",mode:"co2_lueften",recommendation:"Lüften",reason:"CO₂",
          has_co2:true,co2_ppm:1050,source_co2:"sensor.co2",display_mode:"room_air"
        }},"sensor.co2":{entity_id:"sensor.co2",state:"1050",attributes:{unit_of_measurement:"ppm"}}},
        callWS: async msg => {
          if (msg.type.endsWith("/language_pack")) { calls.packs.push(msg.language);return {messages:packs[msg.language]}; }
          if (msg.type.endsWith("/history_room_info")) return {room:"r",enabled:[],helpers:{}};
          if (msg.type.endsWith("/history_metrics")) return [{key:"co2_in",source:"sensor.co2",low:null,high:1000,unit:"ppm"}];
          return {};
        },
        callApi: async (_method, query) => {
          calls.api++;
          const uri = new URL(query, location.href);
          const from = Date.parse(decodeURIComponent(uri.pathname.split("/").at(-1)));
          const end = Date.parse(uri.searchParams.get("end_time"));
          calls.periods.push((end-from)/3600000);
          return [[{entity_id:"sensor.co2",state:"1050",last_updated:new Date(from+60000).toISOString(),attributes:{unit_of_measurement:"ppm"}}]];
        }
      };
      window.cards = Array.from({length:2}, () => {
        const card=document.createElement("lueftungsberater-history-card");
        card.setConfig({entity:"sensor.room",hours:6,metrics:["co2_in"]});
        document.querySelector("main").append(card);
        card.hass=hass;
        return card;
      });
    }, packs);
    await page.waitForFunction(()=>window.cards.every(c=>c.shadowRoot.querySelector("[data-hit]")&&!c._loading));
  }
  await mount();
  const first = page.locator("lueftungsberater-history-card").first();
  const readings = first.locator("[data-cursor-detail]");
  const line = first.locator("[data-cursor-line]");
  const hit = first.locator("[data-hit]");
  assert.equal(await line.getAttribute("visibility"),"hidden");
  await first.locator("[data-details-toggle]").click();
  assert.equal(await readings.isVisible(),false);
  assert.equal(await page.locator("lueftungsberater-history-card").last().locator("[data-cursor-detail]").isVisible(),true);
  await mount();
  assert.equal(await readings.isVisible(),false);
  const box = await hit.boundingBox();
  await page.mouse.move(box.x+box.width/2,box.y+8);
  await page.waitForFunction(()=>cards[0]._cursor!==null);
  assert.equal(await readings.isVisible(),true);
  assert.equal(await line.getAttribute("visibility"),"visible");
  const writes = await page.evaluate(()=>JSON.stringify(localStorage));
  const graph = await hit.boundingBox();
  assert(Math.abs(graph.y-box.y)<1 && Math.abs(graph.width-box.width)<1);
  const burst=await page.evaluate(async()=>{
    const card=cards[0], hit=card.shadowRoot.querySelector("[data-hit]"), r=hit.getBoundingClientRect();
    const old=card._cursorDetail.bind(card);let renders=0;
    card._cursorDetail=(...args)=>{renders++;return old(...args);};
    const api=calls.api;
    for(let i=0;i<500;i++)hit.dispatchEvent(new PointerEvent("pointermove",{pointerType:"mouse",clientX:r.left+4+i%200}));
    await new Promise(requestAnimationFrame);
    card._cursorDetail=old;
    return {renders,queries:calls.api-api};
  });
  assert(burst.renders<=1 && burst.queries===0);
  await page.mouse.move(box.x+box.width-.4,box.y+8);
  await page.waitForFunction(()=>cards[0]._cursor===null);
  assert.equal(await readings.isVisible(),false);
  await hit.dispatchEvent("pointerdown",{pointerType:"touch",pointerId:8,clientX:box.x+15});
  await hit.dispatchEvent("pointerup",{pointerType:"touch",pointerId:8,clientX:box.x+15});
  assert.equal(await readings.isVisible(),true);
  // Advance just the inactivity timeout; keep HA's independent periodic refresh separate.
  await page.clock.install();
  await hit.dispatchEvent("click",{clientX:box.x+30});
  // Native range selector remains mounted and focused during the idle reset.
  await first.locator("select[data-range]").focus();
  await page.evaluate(()=>window.savedRange=cards[0].shadowRoot.querySelector("[data-range]"));
  await page.clock.fastForward(300010);
  assert(await page.evaluate(()=>cards[0].shadowRoot.activeElement===savedRange && cards[0].shadowRoot.querySelector("[data-range]")===savedRange));
  assert.equal(await line.getAttribute("visibility"),"hidden");
  assert.equal(await readings.isVisible(),false);
  assert.equal(await page.evaluate(()=>JSON.stringify(localStorage)),writes);
  // Expanded live details stay expanded, but must show the live time again.
  await first.locator("[data-details-toggle]").click();
  await hit.dispatchEvent("click",{clientX:box.x+30});
  await first.locator("select[data-range]").focus();
  await page.clock.fastForward(300010);
  assert.equal(await line.getAttribute("visibility"),"hidden");
  assert.equal(await readings.isVisible(),true);
  assert.equal(await first.locator("[data-details-toggle]").getAttribute("aria-expanded"),"true");
  assert(await page.evaluate(()=>cards[0]._cursor===null));
  for(const hours of [24,168,720]){
    await first.locator("select[data-range]").focus();
    await first.locator("select[data-range]").selectOption(String(hours));
    await page.waitForFunction(h=>!cards[0]._loading && Math.round((cards[0]._end-cards[0]._start)/3600000)===h,hours);
    assert.equal(await first.locator("select[data-range]").inputValue(),String(hours));
    assert.equal(await hit.count(),1);
  }
  await page.evaluate(()=>{
    const select=cards[0].shadowRoot.querySelector("[data-range]");
    for(const h of [6,720,24]){select.value=String(h);select.dispatchEvent(new Event("change"));}
  });
  await page.waitForFunction(()=>!cards[0]._loading && (cards[0]._end-cards[0]._start)/3600000===24);
  await page.evaluate(()=>{cards[0].hass={...hass,locale:{language:"fr",time_format:"12"}};
    cards[1].hass={...hass,locale:{language:"tr",time_format:"24"}};});
  await page.waitForFunction(()=>cards[0].shadowRoot.querySelector("h3").textContent.includes("Historique") && !cards[1]._loading);
  assert(!(await page.locator("lueftungsberater-history-card").last().locator("h3").textContent()).includes("Historique"));
  const style=await page.evaluate(async()=>{
    const card=document.createElement("lueftungsberater-card"), editor=document.createElement("lueftungsberater-card-editor");
    document.body.append(card,editor);
    const settings={entity:"sensor.room",background_opacity:100};
    card.setConfig(settings);card.hass=hass;editor.setConfig(settings);editor.hass=hass;
    editor.addEventListener("config-changed",e=>{card.setConfig(e.detail.config);editor.setConfig(e.detail.config);});
    await new Promise(requestAnimationFrame);
    await new Promise(requestAnimationFrame);
    const surface=card.shadowRoot.querySelector(".lb-surface"), root=card.shadowRoot.querySelector("ha-card");
    const slider=editor.shadowRoot.querySelector("#background_opacity");
    const result=[];
    card.style.setProperty("--primary-background-color","rgb(255, 0, 255)");
    for(const theme of ["#fff","#121212","transparent","rgba(20,30,40,.4)","linear-gradient(red,blue)"]){
      card.style.setProperty("--ha-card-background",theme);
      const expected=document.createElement("div");expected.style.background=theme;document.body.append(expected);
      const target=getComputedStyle(expected);
      const color=target.backgroundColor,image=target.backgroundImage;expected.remove();
      for(const v of [0,37,100]){
        slider.value=String(v);slider.dispatchEvent(new Event("input"));
        await new Promise(requestAnimationFrame);
        result.push([v,getComputedStyle(surface).opacity,getComputedStyle(root).opacity,slider===editor.shadowRoot.querySelector("#background_opacity"),surface===card.shadowRoot.querySelector(".lb-surface"),getComputedStyle(surface).backgroundColor===color,getComputedStyle(surface).backgroundImage===image]);
      }
    }
    const setup=document.createElement("lueftungsberater-card");document.body.append(setup);
    setup.setConfig({});setup.hass={...hass,locale:{language:"fr"}};
    return {result, escaping:!setup.shadowRoot.querySelector("em") && setup.shadowRoot.textContent.includes("<em>Configuration</em>")};
  });
  for(const [value,alpha,textAlpha,sameSlider,sameSurface,sameColor,sameImage] of style.result){
    assert.equal(Number(alpha),value/100);assert.equal(textAlpha,"1");assert(sameSlider&&sameSurface&&sameColor&&sameImage);
  }
  assert(style.escaping);
  const cleanup=await page.evaluate(()=>{const c=cards[0];c.remove();return [c._cursorIdleTimer,c._pointerFrame,c._stateRefreshTimer,c._helperRefreshTimers.size];});
  assert.deepEqual(cleanup,[null,null,null,0]);
  assert.deepEqual(errors,[]);
  console.log("Chromium " + browser.version() + ": history ranges, hover/click/touch, reload, 5-minute timeout, independent cards, profile change, escaping and 15 theme/opacity combinations passed.",JSON.stringify(burst));
})().catch(e=>{console.error(e);process.exitCode=1;}).finally(async()=>{await browser?.close();server.close();});
