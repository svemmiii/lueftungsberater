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
  const result = await page.evaluate(async () => {
    let count=0, checks=0;
    for(const language of ["de","en","tr"]) for(const dark of [false,true]) {
      const expected=dark?"rgb(255, 215, 0)":"rgb(249, 199, 79)";
      document.body.style.cssText="--primary-text-color:"+(dark?"white":"black")+
        ";--ha-card-background:"+(dark?"black":"white")+(dark?";--warning-color:#ffd700":"");
      const check=(node,where)=>{
        if (!node || !node.getClientRects().length) throw Error("not visible: "+where);
        const s=getComputedStyle(node);
        if(s.color!==expected || s.textDecorationLine!=="underline" ||
           s.textDecorationColor!==expected || s.textDecorationStyle!=="dotted")
          throw Error([where,s.color,s.textDecoration,node.outerHTML.slice(0,200)].join(" "));
        checks++;
      };
      for(const layout of ["standard","classic","split"]) for(const scenario of ["missing","cached","failed","remote"]) {
        const card=document.createElement("lueftungsberater-card");
        const room={state:scenario==="failed"?"unavailable":"keep_closed", attributes:{
          room_name:"Wohnung",display_mode:"room_air",status:"green",mode:"normal",
          has_co2:true,source_co2:"sensor.co2",co2_ppm:scenario==="cached"?850:null,
          co2_data_status:scenario==="cached"?"grace":"unavailable",has_window_contacts:true,
          window_data_status:"unavailable",source_temperature_inside:"sensor.temp",
          temperature_inside:null,temperature_outside:13.6,source_temperature_outside:"sensor.out",
          forecast_data_status:scenario==="cached"?"stale":"unavailable",forecast_using_cached_data:true,
          warning_notice_kind:"info",warning_notice_text:"Official information",
          reason:scenario==="failed"?"Data unavailable":"OK", recommendation:"Test"
        }};
        const config={entity:"sensor.room",force_expanded:true};
        if(layout!=="standard")config.display_settings={layout,hidden:["humidity_out"]};
        if(scenario==="remote"){config.remote_snapshot=room;config.remote_stale=true;}
        card.setConfig(config);
        document.body.append(card);
        card.hass={...hass,language, locale:{language},states:{"sensor.room":room},config:{...hass.config,unit_system:{temperature:"°C"}}};
        await new Promise(requestAnimationFrame);
        const root=card.shadowRoot;
        const targets=[...root.querySelectorAll(".lb-technical,.lb-missing,.lb-missing .metric-link,.fact.data-warning > span")];
        if(targets.length<3)throw Error(layout+" "+scenario+" missing warning rows "+targets.length);
        for(const node of targets)check(node,layout+" "+scenario);
        if(scenario==="remote")check(root.querySelector(".warning-notice"),"remote");
        if(scenario==="failed")check(root.querySelector(".recommendation"),"failed");
        if(scenario!=="remote"){
          const normal=root.querySelector(".warning-notice");
          if(!normal || getComputedStyle(normal).textDecorationLine!=="none")throw Error("official");
          const valid=[...root.querySelectorAll(".fact span,.lb-field-value,button")].find(v=>/13[.,]6/.test(v.textContent));
          if(!valid || getComputedStyle(valid).color===expected)throw Error("valid");
        }
        card.remove();count++;
      }
      const history=cards[0];
      history._hass={...hass,language,locale:{language}};
      history._notice="History source unavailable";
      history._series.set("co2_in",[]);
      history._render();
      check(history.shadowRoot.querySelector(".hint .lb-technical"),"history notice");
      check(history.shadowRoot.querySelector(".reading strong"),"history value");
      count++;
    }
    return {count,checks};
  });
  const streaming = await page.evaluate(async () => {
    let dispatch, streams=0, stopped=0;
    const entity="sensor.room", updated="2026-01-02T03:04:05.321+00:00";
    const current={...hass.states[entity],last_updated:updated,attributes:{
      ...hass.states[entity].attributes,reason:"CO₂",reason_category:"inside_co2",
      display_reason_key:"hourly_reason",display_reason_args:{category:"inside_co2",variant:"active"}
    }};
    const connection={subscribeMessage: async (cb,msg)=>{
      if(msg.type!=="lueftungsberater/subscribe_reason" || msg.entity!==entity)throw Error("unexpected channel");
      streams++;dispatch=cb;return ()=>{stopped++;};
    }};
    const model={...hass,states:{[entity]:current},connection};
    const card=document.createElement("lueftungsberater-card");
    card.setConfig({entity,force_expanded:true});
    document.body.append(card);
    for(let i=0;i<50;i++)card.hass=model;
    await new Promise(requestAnimationFrame);
    const reason=()=>card.shadowRoot.querySelector(".reason")?.textContent;
    const attrs={reason:"Feuchtigkeit",display_reason_key:"hourly_reason",
      reason_category:"humidity",display_reason_args:{category:"humidity",variant:"active"}};
    dispatch({updated,attributes:attrs});
    await new Promise(requestAnimationFrame);
    if(reason()!=="Feuchtigkeit")throw Error("live reason "+reason());
    dispatch({updated:"2020-01-01T00:00:00Z",attributes:{reason:"obsolete"}});
    if(reason()!=="Feuchtigkeit")throw Error("late update");
    const lock={...current,last_updated:"2026-01-02T03:14:00Z",attributes:{
      ...current.attributes, status:"locked",safety_lock:true,reason:"Warnung",reason_category:"warning"
    }};
    card.hass={...model,states:{[entity]:lock}};
    dispatch({updated:lock.last_updated,attributes:attrs});
    if(reason()!=="Warnung")throw Error("lock "+reason());
    card.remove();
    const peer=document.createElement("lueftungsberater-card");
    peer.setConfig({remote_snapshot:{...current,attributes:{...current.attributes,...attrs}},force_expanded:true});
    document.body.append(peer);
    peer.hass=model;
    await new Promise(requestAnimationFrame);
    if(peer.shadowRoot.querySelector(".reason")?.textContent!=="Feuchtigkeit")throw Error("remote");
    peer.remove();
    return {streams,stopped};
  });
  assert.deepEqual(streaming,{streams:1,stopped:1});
  console.log("Live and remote, delayed events, lock and disconnect", streaming);
  assert.deepEqual(errors,[]);
  console.log("Rendered warning styles",result);
})().catch(err=>{console.error(err);process.exitCode=1;})
  .finally(async()=>{if(browser)await browser.close();server.close();});
