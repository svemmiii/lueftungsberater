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
async function storageAndInput() {
  await launch();
  for (let i=0; i<Math.max(1,previous.length); i++) {
    await load(previous.length ? i : 0);
    await page.evaluate(i => {
      const first=make("sensor.first"+i), second=make("sensor.second"+i);
      first._setExpanded(true);
      second._setExpanded(true);
      second._setExpanded(false);
    }, i);
  }
  await context.close();
  await launch();
  await load(previous.length);
  for (let i=0; i<Math.max(1,previous.length); i++) {
    assert.deepEqual(await page.evaluate(i => {
      const a=make("sensor.first"+i), b=make("sensor.second"+i);
      const result=[a._isExpanded(), b._isExpanded(),
        localStorage.getItem(prefix+"sensor.first"+i),localStorage.getItem(prefix+"sensor.second"+i)];
      a.remove(); b.remove();
      return result;
    }, i), [true,false,"1","0"]);
  }
  await page.evaluate(()=>{window.card=make("sensor.room");});
  const toggle=page.locator("button.window-status");
  const expanded=()=>toggle.getAttribute("aria-expanded");
  assert.equal(await expanded(),"false");
  await toggle.focus();
  await page.keyboard.press("Enter");
  assert.equal(await expanded(),"true");
  assert(await toggle.evaluate(b=>b.getRootNode().activeElement===b));
  await page.keyboard.press("Space");
  assert.equal(await expanded(),"false");
  await toggle.tap();
  assert.equal(await expanded(),"true");
  assert.deepEqual(await page.evaluate(()=>eventsSeen),[]);
  await page.locator(".head-text").click();
  assert.equal(await expanded(),"false");
  await page.evaluate(()=>{
    card._hass.states["sensor.room"].attributes.display_mode="ventilation";
    card._render();
  });
  await page.locator(".header").click();
  assert.deepEqual(await page.evaluate(()=>eventsSeen),["more-info"]);
  await page.evaluate(()=>card.setConfig({entity:"sensor.room",tap_action:{action:"navigate",navigation_path:"/room"}}));
  await toggle.click();
  assert.equal(await expanded(),"true");
  await page.locator(".title").click();
  assert.deepEqual(await page.evaluate(()=>eventsSeen),["more-info","navigate"]);
  await page.evaluate(()=>{
    const room=card._hass.states["sensor.room"];
    card.hass={...card._hass,language:"tr",locale:{language:"tr"},states:{"sensor.room":{
      ...room,last_updated:"2",attributes:{...room.attributes,window_open:true,safety_lock:true,co2_ppm:1300}}}};
  });
  assert.equal(await expanded(),"true");
  assert.equal(await toggle.getAttribute("data-status"),"open");
  await page.evaluate(()=>{
    card.remove();
    window.card=make("sensor.room",{window_open:false},{force_expanded:true});
  });
  assert.equal(await toggle.count(),0);
  await page.locator("span.window-status").click();
  assert.deepEqual(await page.evaluate(()=>[card._isExpanded(),eventsSeen,localStorage.getItem(prefix+"sensor.room")]),
    [true,["more-info","navigate"],"1"]);
  await page.evaluate(()=>{
    card.remove();
    window.card=make("peer:one",{window_open:true},{remote_snapshot:true});
  });
  await toggle.click();
  assert.equal(await expanded(),"true");
  await page.evaluate(()=>card.setConfig({...card._config,remote_stale:true}));
  assert.equal(await toggle.getAttribute("data-status"),"unknown");
  assert.equal(await expanded(),"true");
  await page.evaluate(()=>card.setConfig({...card._config,remote_stale:false,
    remote_snapshot:{state:"keep_closed", attributes:{has_window_contacts:true,window_open:false,window_data_status:"current"}}}));
  assert.equal(await toggle.getAttribute("data-status"),"closed");
  assert.equal(await expanded(),"true");
  await page.reload();
  await load(previous.length);
  await page.evaluate(()=>{window.card=make("sensor.room",{has_window_contacts:false});});
  assert.equal(await expanded(),"true");
  assert.equal(await toggle.getAttribute("data-status"),"none");
  await toggle.click();
  assert.equal(await expanded(),"false");
  await page.evaluate(()=>{
    card.remove();
    const normal=make("sensor.room");
    if (normal._isExpanded()) throw Error("restored collapsed as expanded");
    normal.remove();
    const popup=make("sensor.room",{},{force_expanded:true});
    if(!popup._isExpanded()||localStorage.getItem(prefix+"sensor.room")!=="0")throw Error("popup changed state");
    popup.remove();
    Object.defineProperty(window,"localStorage",{configurable:true,get(){throw new DOMException("blocked","SecurityError");}});
    window.card=make("blocked",{},{remote_snapshot:true});
  });
  await toggle.click();
  await page.evaluate(()=>card.setConfig({...card._config,remote_stale:true}));
  assert.equal(await expanded(),"true");
  await toggle.click();
  assert.equal(await expanded(),"false");
}
async function matrix() {
  await load(previous.length);
  return page.evaluate(() => {
    const assert=(test,why)=>{if(!test)throw Error(why);};
    let boxes=0, styles=0, scenario="", trace=[];
    let color, language, layout, theme;
    function marked(el,key,view=layout) {
      assert(el && el.getClientRects().length, scenario+" invisible "+key);
      const s=getComputedStyle(el);
      assert(s.color===color && s.textDecorationLine==="underline" &&
        s.textDecorationStyle==="dashed" && s.textDecorationColor===color,
        [scenario,key,s.color,s.textDecoration,el.outerHTML.slice(0,160)].join(" "));
      styles++;
      trace.push([language,theme,view,key,el.textContent.trim().slice(0,230),s.color,s.textDecorationStyle]);
    }
    const views=["standard","classic","split"];
    const extras=["co2_out","surface_temp","surface_humidity","mold_risk","wind","gust","rain"];
    for (language of ["de","en","tr"]) for (theme of ["light","dark"]) {
      const dark=theme==="dark";
      color=dark?"rgb(255, 215, 0)":"rgb(249, 199, 79)";
      document.body.style.cssText="--primary-text-color:"+(dark?"white":"black")+
        ";--ha-card-background:"+(dark?"black":"white")+(dark?";--warning-color:#ffd700":"");
      const t=packs[language];
      for (layout of views) {
        const options=layout==="standard"?{}:{display_settings:{layout,extra:extras}};
        for (const width of [224,300,480,860]) for(const display_mode of ["room_air","ventilation"])
          for(const variant of ["plain","access","remote","popup"]) {
          const opts={...options, ...(variant==="remote"?{remote_snapshot:true}:{}),
            force_expanded:variant==="popup"};
          const a={display_mode,room_name:"WohnzimmerDachgeschoss".repeat(4),
            recommendation:"Kontrolliere die Raumtemperatur und die Luftfeuchtigkeit. ".repeat(2),
            safety_lock:variant==="access",remote_access_active:variant==="access"};
          let pos;
          for (const [window_open,window_data_status,status] of [
            [true,"current","open"],[false,"current","closed"],[true,"grace","unknown"],
            [false,"unavailable","unknown"],[null,"current","unknown"],[null,"not_configured","none"]
          ]) {
            scenario=[language,theme,layout,width,display_mode,variant,window_data_status].join(" ");
            const card=make("sensor.size",{...a,window_open,window_data_status,has_window_contacts:status!=="none"},opts,language);
            card.style.width=width+"px";
            const root=card.shadowRoot, q=s=>root.querySelector(s);
            const box=s=>q(s).getBoundingClientRect();
            const btn=q(".window-status"), b=box(".window-status"), header=box(".header");
            const tip=t["window_status_"+status]+(opts.force_expanded?"":" – "+t.details_show);
            assert(btn.title===tip && btn.getAttribute("aria-label")===tip,scenario+" label "+btn.title+" / "+tip);
            assert(btn.dataset.status===status && !!q("button.window-status")!==opts.force_expanded,scenario+" role");
            assert(q(".window-status ha-icon").getAttribute("icon")===(["open","closed"].includes(status)
              ? "mdi:window-"+status+"-variant":"mdi:help-circle-outline"),scenario+" icon");
            assert((getComputedStyle(btn).color===color)===(status==="unknown"),scenario+" color");
            assert(!q(".info-toggle") && root.querySelectorAll(".window-status").length===1,scenario+" duplicate");
            assert(b.width===34 && b.height===34 && b.right<=header.right && b.top>=header.top &&
              b.bottom<=header.bottom && header.width===width && q(".header").scrollWidth<=width,scenario+" box");
            const left=box(".icon-wrap").right, right=q(".remote-access-icon")?box(".remote-access-icon").left:b.left;
            if(q(".remote-access-icon"))assert(box(".remote-access-icon").right<b.left,scenario+" access");
            for (const name of [".title",".recommendation"]) {
              const range=document.createRange(); range.selectNodeContents(q(name));
              for (const rect of range.getClientRects())
                assert(rect.left>left && rect.right<right && rect.top>=header.top && rect.bottom<=header.bottom,
                  scenario+" overflow "+rect.right+" "+right);
            }
            const now=[b.x,b.y,header.height].join();
            if(pos)assert(pos===now,scenario+" layout shift "+pos+" "+now);
            pos=now; boxes++;
            card.remove();
          }
        }
        // A feed error can be the only indication of an unlocatable warning.
        for (const remote of [false,true]) {
          scenario=[language,theme,layout,"unresolved area",remote].join(" ");
          const warning_notices=[{provider:"meteoalarm_auto",area_verified:false,
            safety_impact:"uncertain",hard_lock:false}];
          const card=make("sensor.area",{warning_notices},{...options,remote_snapshot:remote},language);
          const root=card.shadowRoot;
          const lines=[...root.querySelectorAll(".official-warning .lb-technical")];
          for (const name of ["area_unknown","impact_uncertain","impact_uncertain_detail"]) {
            marked(lines.find(line=>line.textContent.includes(t["warning_"+name])), "geocode "+name);
          }
          assert(!root.querySelector(".official-warning").textContent.includes(String.fromCodePoint(0x1f512)),scenario+" lock");
          card.remove();
        }
        const note = {relevant:true, safety_impact:"uncertain",phase:"start_unknown",
          area_verified:false,using_cached_data:true, gust_conflict:true, gust_value_conflict:true,
          gust_polarity_conflict:true,gust_time_conflict:true,gust_time_uncertain:true,gust_scope_uncertain:true,
          headline:"Amtliche Warnung",description:"Original <img src=x onerror=alert(1)>",
          official_instruction:"Behördliche Anweisung"};
        for (const key of ["co2_measurement_timeout","co2_measurement_unknown_close",
                           "window_state_unknown","incomplete_data"]) {
          const card=make("sensor.why",{
            reason_key:key,reason:"Sensorhinweis",duration_key:"incomplete_data",duration:t.duration_incomplete_data,
            recommendation_key:"room_need",warning_notices:[note,{...note,phase:"time_uncertain",hard_lock:true}],
          },{...options,force_expanded:true},language);
          scenario=[language,theme,layout,key].join(" ");
          const root=card.shadowRoot;
          marked(root.querySelector(".reason"),key);
          marked(root.querySelector(".duration span:last-child"),"duration_key=incomplete_data");
          const [first,second]=root.querySelectorAll(".official-warning");
          assert(getComputedStyle(first).textDecorationLine==="none" && !first.querySelector("img") &&
            first.textContent.includes(note.description) && second.textContent.includes(t.warning_impact_active),
            scenario+" official text");
          assert(![...second.querySelectorAll(".lb-technical")].some(n=>n.textContent.includes(t.warning_impact_active)),
            scenario+" lock styled");
          for (const [name,trigger] of Object.entries({
            impact_uncertain:"safety_impact=uncertain",impact_uncertain_detail:"uncertain_detail",
            start_unknown:"phase=start_unknown",time_uncertain:"phase=time_uncertain",
            area_unknown:"area_verified=false",cached:"using_cached_data",gust_conflict:"gust_value_conflict",
            gust_polarity_conflict:"gust_polarity_conflict",gust_time_conflict:"gust_time_conflict",
            gust_scope_unknown:"gust_scope_uncertain",gust_time_unknown:"gust_time_uncertain"})) {
            const matches=[...root.querySelectorAll(".official-warning span")];
            marked(matches.find(n=>n.textContent.includes(t["warning_"+name])),trigger);
          }
          card.remove();
        }
        for(const flag of ["gust_conflict","gust_value_conflict","gust_polarity_conflict","gust_time_conflict"]){
          const card=make("sensor.wind",{warning_notices:[{safety_impact:"active",[flag]:true}]},options,language);
          marked(card.shadowRoot.querySelector(".official-warning .lb-technical"),flag+" alone");
          card.remove();
        }
        const sources={
          temperature_inside:"temp_in",temperature_outside:"temp_out",humidity_inside:"humidity_in",
          humidity_outside:"humidity_out",absolute_humidity_inside:"absolute_in",absolute_humidity_outside:"absolute_out",
          absolute_humidity_difference:"humidity_delta",target_temperature:"target",pm25_inside:"pm25_in",
          pm25_outside:"pm25_out",pm10_inside:"pm10_in",pm10_outside:"pm10_out",voc_inside:"voc_in",
          voc_outside:"voc_out",no2_inside:"no2_in",no2_outside:"no2_out",o3_outside:"o3_out",
          formaldehyde_inside:"formaldehyde_in",outdoor_co2:"co2_out",surface_temperature:"surface_temp",
          wind_outside:"wind",gust_outside:"gust",rain_outside:"rain"};
        for(const [source,field] of Object.entries(sources)) {
          if(layout==="standard"&&extras.includes(field))continue;
          for(const remote of [false,true]) {
            const configured_metrics=field==="surface_temp"?[field,"surface_humidity","mold_risk"]:[field];
            const attrs=remote?{configured_metrics}:{["source_"+source]:"sensor.value"};
            const card=make("sensor.metrics",attrs,{...options,remote_snapshot:remote,force_expanded:true},language);
            const root=card.shadowRoot;
            scenario=[language,theme,layout,source,remote].join(" ");
            const missing=[...root.querySelectorAll(".lb-missing")];
            assert(missing.length===configured_metrics.length,scenario+" expected missing "+missing.length);
            missing.forEach((n,i)=>marked(n,configured_metrics[i]+" missing",layout+(remote?" remote":" local")));
            assert(!remote||!root.querySelector("[data-entity]"),scenario+" remote link");
            card.remove();
          }
        }
        for(const [attrs,expected] of [
          [{},0],[{configured_metrics:["pm25_in","voc_in","o3_out"]},3],
          [{configured_metrics:["pm25_in","voc_in","o3_out"],indoor_air_quality_values:{voc_index:0,pm2_5:0},air_quality_values:{o3_parts:4}},0],
          [{indoor_air_quality_values:{voc:0}},0]
        ]) {
          const card=make("old-peer",attrs,{...options,remote_snapshot:true,force_expanded:true},language);
          assert(card.shadowRoot.querySelectorAll(".lb-missing").length===expected,"optional fields "+layout);
          card.remove();
        }
        for(const state of ["grace","unavailable"]) for(const hidden of [false,true]) {
          const card=make("sensor.test",{has_co2:true,co2_ppm:state==="grace"?792:null,co2_status:"good",
            source_co2:"sensor.value",source_temperature_inside:"sensor.value",co2_data_status:state,
            window_data_status:state,window_open:true,forecast_data_status:state==="grace"?"stale":"unavailable",
            forecast_using_cached_data:state==="grace",warning_notice_kind:"all_clear",warning_notice_text:"OK"},
            {...options,force_expanded:true,...(hidden?{display_settings:{layout:layout==="standard"?"classic":layout,hidden:["window_state","co2_in"]}}:{})},language);
          card._hass.states["sensor.value"]={state:"unavailable"};
          card._render();
          const root=card.shadowRoot;
          scenario=[language,theme,layout,state,hidden].join(" ");
          for(const name of ["window_contact_unavailable",state==="grace"?"co2_grace":"co2_unavailable",
              state==="grace"?"forecast_cached":"forecast_unavailable"]) {
            const candidates=[...root.querySelectorAll(".lb-missing,.lb-technical,.data-warning > span")];
            marked(candidates.find(n=>n.textContent.includes(t[name])),name+(hidden?" hidden":""));
          }
          const links=[...root.querySelectorAll(".lb-missing .metric-link,.data-warning .metric-link")];
          for(const link of links)marked(link,"link "+state);
          if(layout==="standard"&&!hidden)assert(links.length>0,scenario+" no link");
          assert(getComputedStyle(root.querySelector(".warning-notice")).textDecorationLine==="none",scenario+" all clear");
          card.remove();
        }
        for (const stale of [false,true]) {
          const card=make("peer",{window_open:true,forecast_data_status:"stale"},
            {...options,force_expanded:true,remote_snapshot:true,remote_stale:stale},language);
          const root=card.shadowRoot;
          marked(root.querySelector(".fact.data-warning:last-child > span"),"forecast_stale");
          if(stale){
            marked(root.querySelector(".recommendation"),"remote.offline");
            marked(root.querySelector(".warning-notice"),"remote.stale_notice");
            assert(!root.querySelector(".fact.window-open"),"stale open");
          }
          card.remove();
        }
      }
      const overview=document.createElement("lueftungsberater-overview-card");
      document.querySelector("main").append(overview);
      overview.setConfig({});
      const room={entity_id:"sensor.room",state:"keep_closed",attributes:{status:"red",display_mode:"room_air",
        room_name:"Test",mode:"test",recommendation:"Test",reason:"Test",has_window_contacts:true,
        window_open:true,window_data_status:"current"}};
      overview.hass={language,locale:{language},config:{time_zone:"Europe/Berlin"},states:{"sensor.room":room}};
      const badge=()=>!!overview.shadowRoot.querySelector(".badge [icon='mdi:window-open-variant']");
      assert(badge(),"local open badge");
      for(const window_data_status of ["grace","stale","unavailable","unknown"]){
        room.attributes.window_data_status=window_data_status;
        overview._renderOverview();
        assert(!badge(),"uncertain local badge "+window_data_status);
      }
      room.attributes.window_data_status="current";
      room.state="unavailable";
      overview._renderOverview();
      assert(!badge(),"unavailable room badge");
      marked(overview.shadowRoot.querySelector(".room-line .lb-technical"),"room_unavailable","overview");
      overview._hass.states={};
      room.state="keep_closed";
      const group={id:"remote:x",name:"Remote",available:true,rooms:[{...room,id:"one"}]};
      overview._remoteGroups=[group];
      overview._renderOverview();
      assert(badge(),"remote open badge");
      overview.shadowRoot.querySelector(".room-row").click();
      const popup=()=>overview._popupCard.shadowRoot;
      assert(popup().querySelector("span.window-status").dataset.status==="open" &&
        !popup().querySelector("button.window-status"),"popup controls");
      group.cached=true;
      overview._renderOverview();
      overview._refreshRemoteDialog();
      assert(!badge() && popup().querySelector(".window-status").dataset.status==="unknown","cached remote badge");
      marked(popup().querySelector(".data-warning > span"),"cached=true","remote popup");
      group.available=false;
      overview._renderOverview();
      overview._refreshRemoteDialog();
      marked(overview.shadowRoot.querySelector(".group-copy small"),"unreachable","overview");
      marked(popup().querySelector(".recommendation"),"offline","remote popup");
      group.cached=false;
      group.available=true;
      overview._renderOverview();
      overview._refreshRemoteDialog();
      assert(badge() && popup().querySelector(".window-status").dataset.status==="open","reconnect");
      overview._closeDialog();
      overview.remove();
      const absent=make("sensor.absent",{}, {}, language);
      absent.hass={...absent._hass,states:{}};
      marked(absent.shadowRoot.querySelector(".error"),"entity_missing","room");
      absent.remove();
      const unknown=make("sensor.co2",{has_co2:true,co2_ppm:730,co2_status:"unknown"},
        {force_expanded:true},language);
      marked(unknown.shadowRoot.querySelector(".facts .lb-technical"),"co2_unknown","standard");
      unknown.remove();
      for(const window_open of [true,false]){
        const absolute=make("sensor.abs",{window_open},{force_expanded:true,display_settings:{layout:"split"}},language);
        const text=t[window_open?"window_value_open":"window_value_closed"];
        assert([...absolute.shadowRoot.querySelectorAll(".lb-field-value")].some(n=>n.textContent===text),"absolute status "+text);
        absolute.remove();
      }
      const history=document.createElement("lueftungsberater-history-card");
      document.querySelector("main").append(history);
      history.setConfig({entity:"sensor.room",hours:6,metrics:["co2_in"]});
      history._hass={language,locale:{language},states:{},config:{time_zone:"Europe/Berlin"}};
      history._start=Date.now()-3600000;
      history._end=Date.now();
      history._cursor=history._end;
      history._metrics=[{key:"co2_in",unit:"ppm",high:1000,low:null}];
      history._series.set("co2_in",[]);
      history._historyInvalidUnits=true;
      history._recorderExcluded=["sensor.fixture"];
      history._render();
      const h=history.shadowRoot;
      marked(h.querySelector(".status-label"),"history_unknown","history");
      marked(h.querySelector(".reading strong"),"missing_value","history");
      marked(h.querySelector("[data-recorder-excluded]"),"recorder_excluded","history");
      marked(h.querySelector("[data-unsupported-units]"),"unsupported_units","history");
      history._decisionEvents=[{t:history._start,key:"room_good",kind:"decision",attrs:{}}];
      history._render();
      marked(h.querySelector(".detail .hint"),"history_no_color","history");
      for(const key of Object.keys(t).filter(k=>/^history_(history_preferences|history_entity_registration|history_helper_registration|decision_history|recording_could|failurecount|history_loading_failed)/.test(k))) {
        history._notice=t[key].replace("{failureCount}","2");history._render();
        marked(h.querySelector(".hint .lb-technical"),key,"history");
      }
      history.remove();
    }
    return {boxes, styles, trace};
  });
}
(async()=>{
  await new Promise(resolve=>server.listen(0,"127.0.0.1",resolve));
  url="http://127.0.0.1:"+server.address().port;
  await storageAndInput();
  const result=await matrix();
  assert.deepEqual(errors,[]);
  if(process.env.LB_CHECKS_FILE)fs.writeFileSync(process.env.LB_CHECKS_FILE,JSON.stringify(result.trace));
  console.log("Chromium",context.browser()?.version(),"layout cases",result.boxes,"styles",result.styles,
    "upgrade sources",previous.length,"keyboard, touch, restart and isolation passed");
})().catch(err=>{console.error(err);process.exitCode=1;}).finally(async()=>{
  await context?.close();server.close();fs.rmSync(profile,{recursive:true,force:true});
});
