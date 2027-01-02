import LB_ENGLISH from "./english.js?v=0.13.1";
// Match the existing missing-value style, including linked values in
// independent shadow roots. Keep headings, valid measurements and alerts intact.
const LB_TECHNICAL_STYLE = `
  .lb-technical, .lb-technical .metric-link, .fact.data-warning > span,
  .fact.data-warning > span .metric-link, .group-row.unavailable .group-copy small,
  .hint.lb-technical, .lb-missing .metric-link {
    color: var(--warning-color, #f9c74f); text-decoration-line: underline;
    text-decoration-style: dashed; text-decoration-color: currentColor;
    text-underline-offset: 2px;
  }`;
const LB_NNBSP = "\u202F";

// View configuration is local to a Lovelace card. It never enters the advisor engine.
const LB_FIELD_INFO = [
  ["last_airing", "general", "mdi:history", false],
  ["target", "general", "mdi:thermostat", false],
  ["humidity_delta", "general", "mdi:water-minus", false],
  ["co2_delta", "general", "mdi:molecule-co2", true],
  ["window_state", "general", "mdi:window-open", false],
  ["temp_in", "inside", "mdi:thermometer", false],
  ["humidity_in", "inside", "mdi:water-percent", false],
  ["absolute_in", "inside", "mdi:water", false],
  ["co2_in", "inside", "mdi:molecule-co2", false],
  ["pm25_in", "inside", "mdi:air-filter", false],
  ["pm10_in", "inside", "mdi:air-filter", false],
  ["voc_in", "inside", "mdi:air-filter", false],
  ["no2_in", "inside", "mdi:air-filter", false],
  ["formaldehyde_in", "inside", "mdi:air-filter", false],
  ["surface_temp", "inside", "mdi:thermometer", true],
  ["surface_humidity", "inside", "mdi:water-percent", true],
  ["mold_risk", "inside", "mdi:alert-circle-outline", true],
  ["temp_out", "outside", "mdi:thermometer", false],
  ["humidity_out", "outside", "mdi:water-percent", false],
  ["absolute_out", "outside", "mdi:water", false],
  ["co2_out", "outside", "mdi:molecule-co2", true],
  ["pm25_out", "outside", "mdi:air-filter", false],
  ["pm10_out", "outside", "mdi:air-filter", false],
  ["voc_out", "outside", "mdi:air-filter", false],
  ["no2_out", "outside", "mdi:air-filter", false],
  ["o3_out", "outside", "mdi:air-filter", false],
  ["wind", "outside", "mdi:weather-windy", true],
  ["gust", "outside", "mdi:weather-windy", true],
  ["rain", "outside", "mdi:weather-rainy", true],
];
// Shared by the room, its details and both overview sources. Older peers
// may supply a boolean without a data status. Never interpret null as closed.
function lbStaleRoomState(state, attrs) {
  return state === "unavailable" || (state === "unknown" && attrs.recommendation_key
    && attrs.recommendation_key !== "unknown" && attrs.reason_key !== "incomplete_data"
    && !attrs.safety_lock);
}

function lbInvalidRemoteAdvice(state, attrs) {
  if (["unknown", "unavailable"].includes(state) ||
      ["loading", "unavailable", "stale"].includes(attrs.availability)) return true;
  if (lbPerspectiveStatus(attrs) !== "locked") return false;
  const key = attrs.recommendation_key || state;
  return !["keep_closed", "close_now"].includes(key);
}

function lbWindowStatus(a, stale = false) {
  if (a.has_window_contacts === false || a.window_data_status === "not_configured") return "none";
  if (stale || ["loading", "unavailable", "stale"].includes(a.availability)) return "unknown";
  if (a.has_window_contacts !== true && typeof a.window_open !== "boolean") return "none";
  if (a.window_data_status != null && a.window_data_status !== "current") return "unknown";
  return a.window_open === true ? "open" : a.window_open === false ? "closed" : "unknown";
}

function lbWindowMarkup(hass, status, expanded, interactive, count="") {
  const [icon, key] = {
    open: ["mdi:window-open-variant", "window.status_open"],
    closed: ["mdi:window-closed-variant", "window.status_closed"],
    unknown: ["mdi:help-circle-outline", "window.status_unknown"],
    none: ["mdi:help-circle-outline", "window.status_none"],
  }[status];
  const action = interactive ? " – " + lbT(hass, expanded ? "details.hide" : "details.show") : "";
  const label = lbEscape(lbT(hass, key) + (count ? " · "+count : "") + action);
  const props = `class="window-status" data-status="${status}" title="${label}" aria-label="${label}"`;
  const image = `<ha-icon aria-hidden="true" icon="${icon}"></ha-icon>${count?`<span>${lbEscape(count)}</span>`:""}`;
  return interactive
    ? `<button type="button" ${props} aria-expanded="${expanded}">${image}</button>`
    : `<span role="img" ${props}>${image}</span>`;
}

function lbHasValue(value) {
  return value !== null && value !== undefined && value !== "" && value !== "unknown" && value !== "unavailable";
}
function lbOutdoorChoices(a, choices) {
  const preferred = a.air_quality_variants?.[choices[0][0]];
  if (!preferred || preferred === choices[0][0]) return choices;
  const selected = choices.find(([key]) => key === preferred);
  return selected ? [selected, ...choices.filter(item => item !== selected)] : choices;
}
function lbAirValue(a, side, choices) {
  if (side === "outside") choices = lbOutdoorChoices(a, choices);
  const obj = side === "inside" ? a.indoor_air_quality_values : a.air_quality_values;
  for (const [key, unit, index] of choices) {
    if (lbHasValue(obj?.[key])) return { value: obj[key], unit, index };
  }
  return null;
}
function lbConfiguredFields(a = {}) {
  // A configured source is still present when its current measurement is offline.
  const present = (attribute, source, extra = false) => lbHasValue(a[attribute]) || Boolean(a[source]) || extra;
  const air = (side, choices, source) => !!a[source] || !!lbAirValue(a, side, choices);
  const enabled = {
    last_airing: a.has_window_contacts === true || !!a.source_last_airing || lbHasValue(a.last_confirmed_airing),
    target: present("target_temperature", "source_target_temperature"),
    humidity_delta: present("absolute_humidity_difference", "source_absolute_humidity_difference"),
    co2_delta: a.has_co2===true || present("co2_ppm","source_co2"),
    window_state: a.has_window_contacts === true,
    temp_in: present("temperature_inside", "source_temperature_inside"),
    humidity_in: present("humidity_inside", "source_humidity_inside"),
    absolute_in: present("absolute_humidity_inside", "source_absolute_humidity_inside"),
    co2_in: a.has_co2 === true || present("co2_ppm", "source_co2"),
    temp_out: present("temperature_outside", "source_temperature_outside", !!a.weather_provider),
    humidity_out: present("humidity_outside", "source_humidity_outside", !!a.weather_provider),
    absolute_out: present("absolute_humidity_outside", "source_absolute_humidity_outside"),
    co2_out: present("outdoor_co2_ppm", "source_outdoor_co2"),
    surface_temp: present("surface_temperature", "source_surface_temperature"),
    surface_humidity: lbHasValue(a.surface_relative_humidity) || !!a.source_surface_temperature,
    mold_risk: !!a.source_surface_temperature || a.mold_risk === true || a.mold_persistent === true,
    wind: present("wind_speed_kmh", "source_wind_outside"),
    gust: present("wind_gust_kmh", "source_gust_outside"),
    rain: present("rain_minutes_until", "source_rain_outside", typeof a.rain_now === "boolean" || "rain_local" in a),
  };
  const flex = {
    voc: [["voc","µg/m³",false],["voc_parts","ppb",false],["voc_index","",true]],
    no2: [["no2","µg/m³",false],["no2_parts","ppb",false],["no2_index","",true]],
    o3: [["o3","µg/m³",false],["o3_parts","ppb",false]],
    pm25: [["pm2_5","µg/m³",false]],
    pm10: [["pm10","µg/m³",false]],
    formaldehyde: [["formaldehyde","mg/m³",false]],
  };
  for (const [key, choices] of Object.entries(flex)) {
    enabled[`${key}_in`] = air("inside", choices, `source_${key}_inside`);
    enabled[`${key}_out`] = air("outside", choices, `source_${key}_outside`);
  }
  // The peer supplies only display field names. Ignore unknown extensions
  // and never turn metadata into an entity, link, or command.
  const configured = new Set(Array.isArray(a.configured_metrics) ? a.configured_metrics : []);
  return LB_FIELD_INFO.filter(([key]) => enabled[key] || configured.has(key));
}
function lbFieldsInOrder(fields, group, settings) {
  const candidates = fields.filter((f) => f[1] === group);
  const order = settings?.order?.[group] || [];
  return [...candidates].sort((a, b) => {
    const ai = order.indexOf(a[0]), bi = order.indexOf(b[0]);
    return (ai < 0 ? 999 : ai) - (bi < 0 ? 999 : bi);
  });
}
function lbFieldVisible(field, settings) {
  return !settings?.hidden?.includes(field[0]) && (!field[3] || settings?.extra?.includes(field[0]));
}
function lbOpacityOnly(before, after) {
  if (!before || !after || before.background_opacity === after.background_opacity) return false;
  const strip = config => Object.fromEntries(Object.entries(config).filter(([key]) => key !== "background_opacity"));
  return JSON.stringify(strip(before)) === JSON.stringify(strip(after));
}

function lbSetOpacity(card, value) {
  if (!card) return;
  const manual = value != null && Number.isFinite(Number(value));
  card.toggleAttribute("data-lb-opacity", manual);
  if (manual) card.style.setProperty("--lb-opacity", String(Math.max(0, Math.min(100, Number(value))) / 100));
  else card.style.removeProperty("--lb-opacity");
}

function lbDisplaySettings(config) {
  return config?.display_settings && typeof config.display_settings === "object" ? config.display_settings : {};
}


function lbFieldLabel(hass, id) {
  const names = {
    last_airing: "metric.last_airing", target: "metric.target_temperature", humidity_delta: "metric.humidity_delta", window_state: "metric.window_state", co2_delta: "metric.co2_delta",
    temp_in: "metric.temperature", temp_out: "metric.temperature",
    humidity_in: "metric.relative_humidity", humidity_out: "metric.relative_humidity",
    absolute_in: "metric.absolute_humidity", absolute_out: "metric.absolute_humidity",
    co2_in: "metric.co2", co2_out: "metric.co2", pm25_in: "metric.pm25", pm25_out: "metric.pm25",
    pm10_in: "metric.pm10", pm10_out: "metric.pm10", voc_in: "metric.voc", voc_out: "metric.voc",
    no2_in: "metric.no2", no2_out: "metric.no2", o3_out: "metric.o3", formaldehyde_in: "metric.formaldehyde",
    surface_temp: "metric.surface_temp", surface_humidity: "metric.surface_humidity", mold_risk: "metric.mold_risk",
    wind: "metric.wind", gust: "metric.gust", rain: "metric.rain",
  };
  return lbT(hass, names[id] || id);
}


// Stored in the card config, never in the coordinator or recorder.
const LB_PROFILE = {compact:[90,92,90],normal:[100,100,100],detailed:[112,110,115]};
function lbLimit(value, low, high, fallback) {
  return typeof value === "number" && Number.isFinite(value)
    ? Math.max(low, Math.min(high, Math.round(value))) : fallback;
}
function lbSizeStyle(settings) {
  const size=lbLimit(settings.card_scale,80,125,100)/100;
  const font=lbLimit(settings.font_scale,85,135,100)/100;
  const icon=lbLimit(settings.icon_scale,80,135,100)/100;
  return `--lb-space:${size*Math.max(1,font**0.5)};--lb-font:${font};--lb-icon:${icon};--lb-stripe:${lbLimit(settings.stripe,1,10,6)}px;`;
}
function lbSwitch(hass,s,key,fallback=false) {
  return `<label class="lb-option"><input type="checkbox" data-lb-set="${key}" ${(s[key]??fallback)?"checked":""}/>${lbEscape(lbT(hass,"editor."+key))}</label>`;
}
function lbRange(hass,s,key,low,high,fallback,unit="%"){
  const n=lbLimit(s[key],low,high,fallback);
  return `<label class="lb-range">${lbEscape(lbT(hass,"editor."+key))}<output>${n}${unit}</output>
    <input type="range" min="${low}" max="${high}" value="${n}" data-lb-unit="${unit}" data-lb-set="${key}"></label>`;
}
function lbSizing(hass,s,history=false) {
  return `<style>
    .lb-options {display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,180px),1fr));gap:8px 14px;min-width:0}
    label.lb-range{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:4px;align-items:center;overflow-wrap:anywhere;min-width:0}
    .lb-range input[type=range]{grid-column:1/-1;width:100%;margin:0;min-height:32px;accent-color:var(--primary-color)}
    label.lb-option{display:flex;align-items:center;gap:8px;min-height:40px;overflow-wrap:anywhere}
    .lb-option input[type=checkbox]{width:18px;height:18px;flex-shrink:0}
    .lb-grip{display:inline-grid;place-items:center;touch-action:none;cursor:grab;user-select:none;-webkit-touch-callout:none;min-width:32px;min-height:40px;font-size:22px}
    .lb-moving{opacity:.6;background:var(--secondary-background-color)}
    .lb-drop{outline:2px solid var(--primary-color);outline-offset:-2px}
    .editor,.lb-editor-display{min-width:0;overflow-wrap:anywhere}
    .editor input,.editor select,.lb-editor-display input,.lb-editor-display select{min-width:0;max-width:100%;box-sizing:border-box;font:inherit;scroll-margin-block:50px}
  </style>${history?`<label>${lbEscape(lbT(hass,"editor.density"))}<select data-lb-density>${Object.keys(LB_PROFILE).map(k=>`<option value="${k}" ${k===(s.density||"normal")?"selected":""}>${lbEscape(lbT(hass,"editor."+k))}</option>`).join("")}</select></label>`:""}
    <div class="lb-options">${lbRange(hass,s,"card_scale",80,125,100)}
    ${lbRange(hass,s,"font_scale",85,135,100)}${lbRange(hass,s,"icon_scale",80,135,100)}
    ${history?lbSwitch(hass,s,"show_windows")+(s.show_windows?lbRange(hass,s,"window_opacity",3,40,18):""):
      lbRange(hass,s,"stripe",1,10,6," px")+["frame","tint","value_first","highlight","show_hint"].map(k=>lbSwitch(hass,s,k,k==="show_hint")).join("")}</div>`;
}
function lbBindOptions(root,change){
  root.querySelector("[data-lb-density]")?.addEventListener("change",e=>change(o=>{
    o.density=e.target.value;
    [o.card_scale,o.font_scale,o.icon_scale]=LB_PROFILE[o.density]||LB_PROFILE.normal;
  }));
  root.querySelectorAll("[data-lb-set]").forEach(el=>{
    if(el.type==="range")el.addEventListener("input",()=>{
      el.parentElement.querySelector("output").textContent=el.value+el.dataset.lbUnit;
    });
    el.addEventListener("change",()=>change(o=>{
      o[el.dataset.lbSet]=el.type==="range"?Number(el.value):el.type==="checkbox"?el.checked:el.value;
    }));
  });
}

// Let native HTML drag handle a mouse. Touch capture is limited to the grip.
function lbDragGrip(root,item,selector,move) {
  const grip=item.querySelector?.(".lb-grip");
  if(!grip)return;
  grip.addEventListener("contextmenu",e=>e.preventDefault());
  grip.addEventListener("pointerdown",e=>{
    if(e.pointerType==="mouse"||e.isPrimary===false)return;
    e.preventDefault();e.stopPropagation();
    const id=e.pointerId;
    grip.setPointerCapture(id);
    let active=false,over=null;
    const start=setTimeout(()=>{active=true;item.classList.add("lb-moving");},320);
    let frame=null,x,y;
    const containers=[];
    for(let node=item.parentElement||root.host;node;node=node.parentElement||node.getRootNode()?.host){
      if(node.scrollHeight>node.clientHeight&&/auto|scroll/.test(getComputedStyle(node).overflowY))containers.push(node);
    }
    const page=document.scrollingElement;
    if(page&&!containers.includes(page))containers.push(page);
    const hit=()=>{
      over?.classList.remove("lb-drop");
      over=root.elementFromPoint(x,y)?.closest(selector);
      if(over!==item)over?.classList.add("lb-drop");
    };
    const scroll=()=>{
      frame=null;
      if(!active||!grip.isConnected)return;
      for(const node of containers){
        const rect=node===page?{top:0,bottom:innerHeight}:node.getBoundingClientRect();
        const top=Math.max(0,rect.top),bottom=Math.min(innerHeight,rect.bottom);
        if(bottom<=top)continue;
        const edge=Math.min(64,(bottom-top)/4);
        const delta=y>bottom-edge?y-bottom+edge:y<top+edge?y-top-edge:0;
        if(!delta)continue;
        const old=node.scrollTop;
        node.scrollTop+=Math.sign(delta)*Math.min(18,Math.ceil(Math.abs(delta)*.35));
        if(node.scrollTop!==old){hit();frame=requestAnimationFrame(scroll);break;}
      }
    };
    const hover=ev=>{
      if(ev.pointerId!==id||!active)return;
      x=ev.clientX;y=ev.clientY;
      hit();
      if(frame===null)frame=requestAnimationFrame(scroll);
    };
    const stop=ev=>{
      if(ev.pointerId!==id)return;
      if(frame!==null)cancelAnimationFrame(frame);
      clearTimeout(start);
      grip.removeEventListener("pointermove",hover);
      for(const type of ["pointerup","pointercancel","lostpointercapture"])grip.removeEventListener(type,stop);
      item.classList.remove("lb-moving");
      over?.classList.remove("lb-drop");
      if(active&&over&&over!==item&&ev.type==="pointerup")move(item,over);
    };
    grip.addEventListener("pointermove",hover);
    for(const type of ["pointerup","pointercancel","lostpointercapture"])grip.addEventListener(type,stop);
  });
}
function lbMove(ids,source,target) {
  const from=ids.indexOf(source),to=ids.indexOf(target);
  if(from>=0&&to>=0)ids.splice(to,0,ids.splice(from,1)[0]);
  return ids;
}
function lbSource(value,label) {
  const hint=lbEscape(label);
  return value+` <button type="button" class="lb-source" aria-label="${hint}" title="${hint}" aria-expanded="false">ⓘ</button><span class="lb-source-note" hidden>${hint}</span>`;
}
function lbDetails(hass,a){
  const t=k=>lbT(hass,"explain."+k);
  if(a.safety_lock)return t("lock");
  const factors=Array.isArray(a.decision_metrics)?a.decision_metrics.filter(id=>LB_FIELD_INFO.some(f=>f[0]===id)):[];
  if(a.reason_key==="humidity_stalled"||a.reason_key==="humidity_exhausted")return t("stalled");
  const lines=[];
  if(a.decision_need==="co2_high"&&a.co2_high_demand===true&&!factors.some(id=>["wind","gust","rain"].includes(id))){
    const fmt=lbNumberOptions(hass,0);
    lines.push(lbT(hass,"explain.co2",{high:fmt.format(1400),low:fmt.format(1350)}));
  }
  if(a.decision_tradeoff==="cold")lines.push(t("brief"));
  if(a.decision_tradeoff==="dry")lines.push(t("moisture"));
  if(a.decision_tradeoff==="cool"||a.decision_tradeoff==="warm")lines.push(t(a.decision_tradeoff));
  if(factors.length){
    const values={
      wind:[a.wind_speed_kmh,"km/h"],gust:[a.wind_gust_kmh,"km/h"],
      co2_delta:[a.co2_difference,"ppm"],
      co2_in:[a.co2_ppm,"ppm"],co2_out:[a.outdoor_co2_ppm,"ppm"],
      humidity_in:[a.humidity_inside,"%"],humidity_out:[a.humidity_outside,"%"],
      humidity_delta:[a.absolute_humidity_difference,"g/m³"],
    };
    const fmt=lbNumberOptions(hass,1);
    const names=ids=>ids.map(id=>{
      const side=id.endsWith("_in")?"editor.inside":id.endsWith("_out")?"editor.outside":null;
      const [value,unit]=values[id]||[];
      const reading=Number.isFinite(value)&&!(id==="co2_in"&&a.co2_data_status==="grace")
        ?" "+fmt.format(value)+" "+unit:"";
      return lbFieldLabel(hass,id)+(side?" ("+lbT(hass,side)+")":"")+reading;
    });
    const reasonKey=a.display_reason_key||a.reason_key;
    let alreadyShown = reasonKey==="confirming" ? ({
      wind_speed_kmh:"wind",wind_gust_kmh:"gust",co2:"co2_in",outdoor_co2:"co2_out",
      indoor_humidity:"humidity_in",outdoor_humidity:"humidity_out",indoor_temp:"temp_in",outdoor_temp:"temp_out"
    })[a.reason_args?.field] : null;
    // The primary wind sentence already gives one whole-number speed. Keep
    // the precise detail for fractional readings and any other active cause.
    const windReason=["weather_wind_caution","weather_wind_danger"].includes(reasonKey);
    if(windReason&&Number.isInteger(a.reason_args?.speed_kmh)){
      alreadyShown=["gust","wind"].find(k=>factors.includes(k)&&values[k][0]===a.reason_args.speed_kmh);
    }
    const weatherExplained=windReason||a.reason_args?.caution==="weather";
    const limiting=factors.filter(k=>k!==alreadyShown&&(k==="rain"||
      (!weatherExplained&&["wind","gust"].includes(k))));
    const other=factors.filter(k=>k!==alreadyShown&&!limiting.includes(k));
    if(limiting.length)lines.push(lbT(hass,"explain.limit",{factors:names(limiting).join(", ")}));
    if(other.length)lines.push(lbT(hass,"explain.factors",{factors:names(other).join(", ")}));
  }
  return lines.join(" ");
}
function lbConfirmationField(a,field) {
  if(field==="air_quality_value" || field==="indoor_air_quality_value"){
    const inside=field==="indoor_air_quality_value";
    const name=inside ? a.indoor_air_quality_pollutant : a.air_quality_pollutant;
    const base=String(name||"").replace(/_(parts|index)$/,"").replace("pm2_5","pm25");
    return base+(inside?"_in":"_out");
  }
  return {indoor_humidity:"humidity_in",outdoor_humidity:"humidity_out",indoor_temp:"temp_in",
    outdoor_temp:"temp_out",outdoor_co2:"co2_out",wind_speed_kmh:"wind",wind_gust_kmh:"gust"}[field];
}

function lbRank(room){
  const a=room.attributes||{};
  if(room.stale||room.state==="unavailable"||room.state==="unknown")return 0;
  if(a.safety_lock||room.status==="locked")return room.windowOpen?7:6;
  const key=(room.remote&&lbLegacyVentilationRecommendation(a))||a.recommendation_key||(a.display_mode==="ventilation"
    ?a.ventilation_recommendation_key:a.room_recommendation_key)||room.state;
  if(["room_urgent","close_now"].includes(key)||room.windowOpen&&["keep_closed","caution_keep_closed","better_close"].includes(key))return 5;
  if(["room_need","open_now","room_keep_brief","keep_open","can_close","better_close"].includes(key)
      ||key==="short_observation"&&a.room_status!=="green")return 4;
  if(["room_watch","short_observation","optional","wait"].includes(key))return 3;
  return ["room_good","keep_closed","caution_keep_closed","no_need","not_needed"].includes(key)?1:0;
}
function lbArea(hass,room) {
  const entry=hass?.entities?.[room.entityId];
  const area=entry?.area_id||hass?.devices?.[entry?.device_id]?.area_id;
  const icon=area&&hass?.areas?.[area]?.icon;
  return typeof icon==="string"&&/^mdi:[a-z0-9-]+$/.test(icon)?`<ha-icon class="lb-area" aria-hidden="true" icon="${icon}"></ha-icon> `:"";
}


// Shared editor controls: individual cards and the overview's popup rooms.
function lbViewEditorHtml(hass, config, available, esc) {
  const settings = lbDisplaySettings(config);
  const layout = settings.layout === "split" ? "split" : "classic";
  const density = ["compact","normal","detailed"].includes(settings.density) ? settings.density : "normal";
  const sideOrder = settings.sides?.join(",") === "outside,inside" ? ["outside","inside"] : ["inside","outside"];
  const orderedGroups = ["general", ...sideOrder];
  const options = (group) => lbFieldsInOrder(available, group, settings);
  const item = (field) => {
    const [id, , icon, extra] = field;
    const shown = lbFieldVisible(field, settings);
    const safe = esc(id);
    return `<div class="lb-editor-item" draggable="true" data-lb-drag-metric="${safe}">
      <span class="lb-grip" title="${esc(lbT(hass,"editor.drag"))}" aria-hidden="true">⠿</span>
      <label class="lb-item-visible"><input type="checkbox" data-lb-visible="${safe}" ${shown ? "checked" : ""} />${esc(lbFieldLabel(hass,id))}</label>
      ${id==="window_state"&&shown?lbSwitch(hass,settings,"show_window_count"):""}
      <div class="lb-item-options">
        <input type="text" data-lb-label="${safe}" placeholder="${esc(lbT(hass,"editor.labels"))}" aria-label="${esc(lbT(hass,"editor.labels"))}" value="${esc(settings.labels?.[id] || "")}" />
        <input type="text" data-lb-icon="${safe}" placeholder="mdi:${esc(icon.slice(4))}" aria-label="${esc(lbT(hass,"editor.icon"))}" value="${esc(settings.icons?.[id] || "")}" />
      </div>
    </div>`;
  };
  return `<section class="lb-editor-display">
    <h3>${lbEscape(lbT(hass,"editor.fields"))}</h3>
    <label>${lbEscape(lbT(hass,"editor.layout"))}<select data-lb-layout>
      <option value="classic" ${layout==="classic"?"selected":""}>${lbEscape(lbT(hass,"editor.classic"))}</option>
      <option value="split" ${layout==="split"?"selected":""}>${lbEscape(lbT(hass,"editor.split"))}</option>
    </select></label>
    <label>${lbEscape(lbT(hass,"editor.density"))}<select data-lb-density>
      ${["compact","normal","detailed"].map(v=>`<option value="${v}" ${density===v?"selected":""}>${lbEscape(lbT(hass,"editor."+v))}</option>`).join("")}
    </select></label>
    ${lbSizing(hass,settings)}
    <label class="lb-show-reason"><input type="checkbox" data-lb-reason ${settings.show_reason===false?"":"checked"} />${lbEscape(lbT(hass,"editor.reason"))}</label>
    ${settings.show_reason===false?"":`<label>${esc(lbT(hass,"editor.reason_detail"))}<select data-lb-set="reason_detail">
      ${["compact","full"].map(k=>`<option value="${k}" ${k===settings.reason_detail?"selected":""}>${esc(k==="compact"?lbT(hass,"editor.reason_compact"):lbT(hass,"editor.full"))}</option>`).join("")}</select></label>`}
    ${orderedGroups.map(group=>`<div class="lb-editor-group" data-lb-group="${group}" ${group!=="general"?'draggable="true"':""}>
      <h4>${group==="general"?"":'<span class="lb-grip" aria-hidden="true">⠿</span>'}${lbEscape(lbT(hass,"editor."+group))}</h4>
      <div class="lb-editor-fields" data-lb-fields="${group}">${options(group).map(item).join("") || `<span class="lb-editor-empty">${lbEscape(lbT(hass,"editor.empty_fields"))}</span>`}</div>
    </div>`).join("")}
    <button type="button" class="lb-reset" data-lb-reset>${lbEscape(lbT(hass,"editor.reset"))}</button>
  </section>`;
}
function lbBindViewEditor(root, hass, config, available, update) {
  if (!root) return;
  let draft=lbDisplaySettings(config);
  const get = () => JSON.parse(JSON.stringify(draft));
  const change = (modify,render=true) => { const next = get(); modify(next); draft=next; update(next,render); };
  root.querySelector("[data-lb-layout]")?.addEventListener("change",e=>change(o=>{o.layout=e.target.value;}));
  lbBindOptions(root,change);
  root.querySelector("[data-lb-reason]")?.addEventListener("change",e=>change(o=>{o.show_reason=e.target.checked;}));
  root.querySelectorAll("[data-lb-visible]").forEach(el=>el.addEventListener("change",()=>{
    const id=el.dataset.lbVisible;
    change(o=>{
      const f=LB_FIELD_INFO.find(x=>x[0]===id);
      o.hidden=Array.isArray(o.hidden)?o.hidden.filter(x=>x!==id):[];
      o.extra=Array.isArray(o.extra)?o.extra.filter(x=>x!==id):[];
      if(el.checked && f?.[3]) o.extra.push(id);
      if(!el.checked && !f?.[3]) o.hidden.push(id);
    });
  }));
  root.querySelectorAll("[data-lb-label]").forEach(el=>el.addEventListener("change",()=>change(o=>{
    o.labels={...(o.labels||{})}; const value=el.value.trim().slice(0,50);
    if(value) o.labels[el.dataset.lbLabel]=value; else delete o.labels[el.dataset.lbLabel];
  },false)));
  root.querySelectorAll("[data-lb-icon]").forEach(el=>el.addEventListener("change",()=>change(o=>{
    o.icons={...(o.icons||{})};const value=el.value.trim();
    if(/^mdi:[a-z0-9-]+$/.test(value)) o.icons[el.dataset.lbIcon]=value;
    else delete o.icons[el.dataset.lbIcon];
  },false)));
  root.querySelectorAll("[data-lb-drag-metric]").forEach(row=>lbDragGrip(root,row,"[data-lb-drag-metric]",(from,to)=>{
    const group=from.closest("[data-lb-fields]");
    if(group!==to.closest("[data-lb-fields]"))return;
    const key=group.dataset.lbFields;
    change(o=>{o.order={...(o.order||{}),[key]:lbMove(lbFieldsInOrder(available,key,o).map(f=>f[0]),from.dataset.lbDragMetric,to.dataset.lbDragMetric)};});
  }));
  const sides='[data-lb-group="inside"],[data-lb-group="outside"]';
  root.querySelectorAll(sides).forEach(row=>lbDragGrip(root,row,sides,()=>change(o=>{
    o.sides=o.sides?.[0]==="outside"?["inside","outside"]:["outside","inside"];
  })));
  let drag=null;
  root.querySelectorAll("[data-lb-drag-metric]").forEach(el=>{
    el.addEventListener("dragstart", e=>{drag={type:"field",id:el.dataset.lbDragMetric};e.dataTransfer.effectAllowed="move";});
    el.addEventListener("dragover", e=>{if(drag?.type==="field")e.preventDefault();});
    el.addEventListener("drop",e=>{
      if(!drag || drag.type!=="field")return;
      const target=el.dataset.lbDragMetric;
      const source=drag.id;
      const gf=LB_FIELD_INFO.find(f=>f[0]===source), gt=LB_FIELD_INFO.find(f=>f[0]===target);
      if(!gf||!gt||gf[1]!==gt[1]||source===target)return;
      e.preventDefault();
      change(o=>{
        o.order={...(o.order||{})};
        const order=lbMove(lbFieldsInOrder(available,gf[1],o).map(f=>f[0]),source,target);
        o.order[gf[1]]=order;
      });
      drag=null;
    });
  });
  root.querySelectorAll('[data-lb-group="inside"],[data-lb-group="outside"]').forEach(el=>{
    el.addEventListener("dragstart",e=>{
      if(e.target.closest?.("[data-lb-drag-metric]"))return;
      drag={type:"group",id:el.dataset.lbGroup};e.dataTransfer.effectAllowed="move";
    });
    el.addEventListener("dragover",e=>{if(drag?.type==="group")e.preventDefault();});
    el.addEventListener("drop",e=>{
      if(drag?.type!=="group"||drag.id===el.dataset.lbGroup)return;
      e.preventDefault();change(o=>{o.sides=o.sides?.[0]==="outside"?["inside","outside"]:["outside","inside"];});drag=null;
    });
  });
  root.querySelector("[data-lb-reset]")?.addEventListener("click",()=>{
    if(window.confirm(lbT(hass,"editor.reset_confirm"))) update(null);
  });
}

const LB_PACKS = new Map([["en", LB_ENGLISH]]);
const LB_PACK_REQUESTS = new Map();

function lbLanguage(hass) {
  const language = hass?.locale?.language || hass?.language || document.documentElement?.lang || navigator.language || "en";
  return String(language).replaceAll("_", "-").toLowerCase();
}

function lbLocale(hass) {
  try { return Intl.getCanonicalLocales(lbLanguage(hass))[0]; }
  catch { return "en"; }
}

function lbNumberOptions(hass, digits, minimum = 0) {
  const format = hass?.locale?.number_format;
  const locale = {comma_decimal:"en-US", decimal_comma:"de-DE", space_comma:"sv-SE", quote_decimal:"de-CH", none:"en-US", system:navigator.language}[format] || lbLocale(hass);
  return new Intl.NumberFormat(locale, {useGrouping:format !== "none", minimumFractionDigits:minimum, maximumFractionDigits:digits});
}

function lbDisplayTimeZone(hass) {
  return hass?.locale?.time_zone === "local"
    ? Intl.DateTimeFormat().resolvedOptions().timeZone : hass?.config?.time_zone;
}

function lbProfileSignature(hass) {
  const locale = hass?.locale || {};
  return [lbLanguage(hass), locale.number_format, locale.time_format, locale.date_format,
    locale.time_zone, lbDisplayTimeZone(hass)].join("|");
}

function lbDateTime(hass, date, options) {
  const locale = lbLocale(hass);
  const prefs = hass?.locale || {};
  const opts = lbDateOptions(hass, options);
  if (!opts.day || !opts.month) return new Intl.DateTimeFormat(locale, opts).format(date);
  const order = prefs.date_format;
  if (!["YMD", "DMY", "MDY", "system"].includes(order))
    return new Intl.DateTimeFormat(locale, opts).format(date);
  const dateOptions = {day:opts.day, month:opts.month, year:opts.year, timeZone:opts.timeZone};
  // Keep translated month names in the profile language, even with a custom field order.
  const layoutLocale = {YMD:"sv-SE", DMY:"en-GB", MDY:"en-US",system:navigator.language}[order];
  const layout = new Intl.DateTimeFormat(layoutLocale, dateOptions).formatToParts(date);
  const fields = new Map(new Intl.DateTimeFormat(locale, dateOptions).formatToParts(date).map(p => [p.type, p.value]));
  const day = layout.map(p => p.type === "literal" ? p.value : fields.get(p.type)).join("");
  if (!opts.hour) return day;
  const {day:_day, month:_month, year:_year, ...clock} = opts;
  return day + ", " + new Intl.DateTimeFormat(locale, clock).format(date);
}

function lbDateOptions(hass, options) {
  const format = hass?.locale?.time_format;
  const timeZone = lbDisplayTimeZone(hass);
  if (options.hour && format === "system") {
    return {...options, timeZone, hourCycle:new Intl.DateTimeFormat(navigator.language, {hour:"numeric"}).resolvedOptions().hourCycle};
  }
  return {...options, timeZone, ...(options.hour && (format === "12" || format === "24")
    ? {hourCycle:format === "12" ? "h12" : "h23"} : {})};
}

function lbTextFormats(hass) {
  const parts = lbNumberOptions(hass, 1).formatToParts(12345.6);
  const group = parts.find(p => p.type === "group")?.value || "";
  const decimal = parts.find(p => p.type === "decimal")?.value || ".";
  const cycle = new Intl.DateTimeFormat(lbLocale(hass), lbDateOptions(hass, {hour:"numeric"})).resolvedOptions().hourCycle;
  return {group_separator:group, decimal_separator:decimal, time_format:["h11","h12"].includes(cycle) ? "12" : "24",
    ...(lbDisplayTimeZone(hass) ? {display_time_zone:lbDisplayTimeZone(hass)} : {})};
}

function lbValue(hass, key) {
  const code = lbLanguage(hass);
  const id = key.replaceAll(".", "_").replace(/[A-Z]/g, c => "_" + c.toLowerCase());
  return LB_PACKS.get(code)?.[id] ?? LB_PACKS.get(code.split("-")[0])?.[id] ?? LB_ENGLISH[id];
}

function lbT(hass, key, values = {}) {
  const template = lbValue(hass, key) ?? key;
  return template.replace(/\{(\w+)\}/g, (match, name) => Object.hasOwn(values, name) ? String(values[name]) : match);
}

function lbEscape(value) {
  return String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
}

function lbPrepareLanguage(hass) {
  const code = lbLanguage(hass);
  if (LB_PACKS.has(code) || typeof hass?.callWS !== "function") return null;
  if (LB_PACK_REQUESTS.has(code)) return LB_PACK_REQUESTS.get(code);
  const request = hass.callWS({type:"lueftungsberater/language_pack", language:code})
    .then(result => {
      if (!result?.messages || typeof result.messages !== "object") return false;
      if (LB_PACKS.size >= 24) LB_PACKS.delete([...LB_PACKS.keys()].find(key => key !== "en"));
      LB_PACKS.set(code, result.messages);
      return true;
    }).catch(() => false).finally(() => LB_PACK_REQUESTS.delete(code));
  LB_PACK_REQUESTS.set(code, request);
  return request;
}

function lbWatchLanguage(card, hass) {
  const language = lbLanguage(hass);
  if (language === card._requestedLanguage && card._languageConnection === hass?.connection
      && (LB_PACKS.has(language) || Date.now() < (card._languageRetryAfter || 0))) return;
  card._languageRetryAfter = Date.now() + 30000;
  card._requestedLanguage = language;
  card._languageConnection = hass?.connection;
  lbPrepareLanguage(hass)?.then(ready => {
    if (!ready || !card.isConnected || lbLanguage(card._hass) !== language) return;
    if (card._renderOverview) {
      card._renderOverview();
      card._refreshRemoteDialog();
    } else if (card._requestRender) card._requestRender();
    else card._render?.();
  });
}

function lbPicker(key) {
  const hass = document.querySelector?.("home-assistant")?.hass;
  // The card picker may open before any card has been placed.
  lbPrepareLanguage(hass);
  const native = hass?.localize?.("component.lueftungsberater.common.ui_" + key.replaceAll(".", "_"));
  return native || lbT(hass, key);
}

const LB_TEXT_CACHE_MAX_ENTRIES = 256;
const LB_TEXT_CACHE = new Map();
const LB_TEXT_PENDING = new Map();
const LB_TEXT_RETRY = new Map();
const LB_TEXT_RETRY_MAX_ATTEMPTS = 6;

function lbWarningUncertain(attributes) {
  return Array.isArray(attributes?.warning_notices) && attributes.warning_notices.some(
    notice => notice?.safety_impact === "uncertain" || (notice?.interpretation_uncertain === true && !notice?.explicit_close)
  );
}

function lbOfficialWarningHtml(hass, notice) {
  if (!notice || typeof notice !== "object" || (notice.relevant !== true && !notice.safety_impact)) return "";
  const t = (key) => lbT(hass, `warning.${key}`);
  const text = (value) => typeof value === "string" ? value.trim() : "";
  const date = (value) => {
    if (typeof value !== "string" || !/(Z|[+-]\d{2}:\d{2})$/.test(value)) return "";
    const d = new Date(value);
    if (!Number.isFinite(d.getTime())) return "";
    try {
      return lbDateTime(hass, d, {
        day: "2-digit", month: "2-digit",
        hour: "2-digit", minute: "2-digit", timeZoneName: "short",
      });
    } catch (_) { return ""; }
  };
  const provider = {nina_auto_dwd: "DWD / NINA", nws_auto: "NWS", meteoalarm_auto: "MeteoAlarm",
    dwd_weather_warnings: "DWD", nina_auto_mowas: "MoWaS / NINA", alertswiss_auto: "Alertswiss",
    at_alert_auto: "AT-Alert", be_alert_auto: "BE-Alert"}[notice.provider] || text(notice.provider);
  const lines = [[t("official"), provider, text(notice.headline)].filter(Boolean).join(" · ")];
  const technical = new Set();
  const note = (...messages) => {
    for (const value of messages) {
      technical.add(lines.length);
      lines.push(value);
    }
  };
  // Older peers may lack the new display status. A confirmed active lock is
  // conclusive; all other legacy messages retain their original details.
  const impact = notice.hard_lock === true ? "active" : notice.safety_impact || "uncertain";
  const impactIcons = {information:"information-outline", relevant:"lock-open-outline",
    upcoming:"clock-outline", active:"lock", uncertain:"help-circle-outline"};
  const impactLine=lines.length;
  if (Object.hasOwn(impactIcons, impact)) {
    const explanation = [t("impact_" + impact), t("impact_" + impact + "_detail")];
    if (impact === "uncertain") note(...explanation);
    else lines.push(...explanation);
    if (impact === "upcoming" && notice.safety_impact_from && notice.safety_impact_from !== notice.lock_from) {
      const from = date(notice.safety_impact_from);
      if (from) lines.push(`${t("lock_from")}: ${from}`);
    }
  }
  if (["start_unknown", "time_uncertain"].includes(notice.phase)) note(t(notice.phase));
  else if (["announced", "prelock", "active"].includes(notice.phase)) lines.push(t(notice.phase));
  const max = notice.gust_max_kmh;
  const min = notice.gust_min_kmh;
  const original = text(notice.gust_original_text).replaceAll("[", "").replaceAll("]", "");
  if (max == null && Number.isFinite(min) && min >= 0 && min <= 500 && original) {
    lines.push(`${t("gusts")}: ${original}`);
  } else if (typeof max === "number" && Number.isFinite(max) && max >= 0 && max <= 500) {
    const fmt = (value) => lbNumberOptions(hass, 1).format(value);
    const range = typeof min === "number" && Number.isFinite(min) && min >= 0 && min < max
      ? `${fmt(min)}–${fmt(max)}` : fmt(max);
    // Preserve verbal bounds too: rounding "less than 90" to "90" changes
    // the official meaning. Unit conversion remains in the numeric metadata.
    const speed = original || `${range} km/h`;
    lines.push(`${t("gusts")}: ${speed}`);
  } else if (text(notice.description)) lines.push(text(notice.description));
  if (notice.gust_conflict === true || notice.gust_value_conflict === true ||
      notice.gust_polarity_conflict === true || notice.gust_time_conflict === true) {
    const evidence = Array.isArray(notice.gust_evidence) ? notice.gust_evidence : [];
    const valueConflict = notice.gust_value_conflict === true || evidence.some((item) => item?.value_conflict === true);
    if (valueConflict || (notice.gust_polarity_conflict !== true && notice.gust_time_conflict !== true)) note(t("gust_conflict"));
    if (notice.gust_polarity_conflict === true) note(t("gust_polarity_conflict"));
    if (notice.gust_time_conflict === true) note(t("gust_time_conflict"));
    const seen = new Set();
    for (const item of evidence) {
      if (!item || !["description", "parameter", "headline", "event"].includes(item.source)) continue;
      const claim = text(item.statement);
      const line = `${t(`source_${item.source}`)}: ${claim}`;
      if (claim && !seen.has(line)) { lines.push(line); seen.add(line); }
    }
  }
  if (notice.gust_scope_uncertain === true) note(t("gust_scope_unknown"));
  if (notice.gust_time_uncertain === true) note(t("gust_time_unknown"));
  if ((notice.gust_scope_uncertain === true || notice.gust_time_uncertain === true)
      && typeof max === "number" && text(notice.description)) lines.push(text(notice.description));
  for (const key of ["gust_onset", "gust_ends"]) {
    if (notice[key] && notice[key] !== notice[key === "gust_onset" ? "onset" : "ends"]) {
      const formatted = date(notice[key]);
      if (formatted) lines.push(`${t(key)}: ${formatted}`);
    }
  }
  for (const key of ["onset", "ends", "lock_from"]) {
    const formatted = date(notice[key]);
    if (formatted) lines.push(`${t(key)}: ${formatted}`);
  }
  if (text(notice.description) && !lines.includes(text(notice.description))) lines.push(text(notice.description));
  if (text(notice.official_instruction)) lines.push(`${t("instruction")}: ${text(notice.official_instruction)}`);
  if (notice.hard_lock === true) lines.push(`${t("advice")}: ${t("close")}`);
  else if (notice.wind === true && notice.phase !== "announced") lines.push(`${t("advice")}: ${t(notice.level === "strong" ? "strong" : "caution")}`);
  if (notice.area_verified === false) note(t("area_unknown"));
  if (notice.using_cached_data === true) note(t("cached"));
  return lines.map((line, index) => {
    const icon=index===impactLine && Object.hasOwn(impactIcons,impact)
      ? `<ha-icon icon="mdi:${impactIcons[impact]}" aria-hidden="true"></ha-icon> ` : "";
    const value=technical.has(index) ? `<span class="lb-technical">${lbEscape(line)}</span>` : lbEscape(line);
    return icon+value;
  }).join("\n");
}

function lbTextCacheGet(key) {
  const value = LB_TEXT_CACHE.get(key);
  if (value === undefined) return null;
  // Refresh insertion order so the bounded Map behaves as a small LRU cache.
  LB_TEXT_CACHE.delete(key);
  LB_TEXT_CACHE.set(key, value);
  return value;
}

function lbTextCacheSet(key, value) {
  if (LB_TEXT_CACHE.has(key)) LB_TEXT_CACHE.delete(key);
  LB_TEXT_CACHE.set(key, value);
  while (LB_TEXT_CACHE.size > LB_TEXT_CACHE_MAX_ENTRIES) {
    const oldestKey = LB_TEXT_CACHE.keys().next().value;
    if (oldestKey === undefined) break;
    LB_TEXT_CACHE.delete(oldestKey);
  }
}

function lbScheduleTextRetry(key, callbacks) {
  let retry = LB_TEXT_RETRY.get(key);
  if (!retry) {
    retry = { attempts: 0, callbacks: new Set(), timer: null };
    LB_TEXT_RETRY.set(key, retry);
  }
  for (const callback of callbacks || []) {
    if (typeof callback === "function") retry.callbacks.add(callback);
  }
  if (retry.timer) return;
  if (retry.attempts >= LB_TEXT_RETRY_MAX_ATTEMPTS) {
    // Keep the backend fallback text after a bounded retry sequence. Any later
    // normal card render may start a fresh request, but a disconnected/static
    // card cannot keep itself alive forever through retry timers.
    LB_TEXT_RETRY.delete(key);
    return;
  }

  retry.attempts += 1;
  const delay = Math.min(30000, 1000 * (2 ** Math.min(retry.attempts - 1, 5)));
  retry.timer = setTimeout(() => {
    retry.timer = null;
    const waiting = [...retry.callbacks];
    retry.callbacks.clear();
    for (const callback of waiting) {
      try { callback(); } catch (_err) { /* one card must not block peers */ }
    }
  }, delay);
}

function lbTextCacheKey(hass, attributes) {
  return JSON.stringify([
    lbProfileSignature(hass),
    attributes?.temperature_display_unit || "°C",
    attributes?.recommendation_key || "unknown",
    attributes?.display_reason_key || attributes?.reason_key || "incomplete_data",
    attributes?.display_reason_args || attributes?.reason_args || {},
    attributes?.duration_key || "incomplete_data",
    attributes?.night_ventilation_key || null,
    attributes?.night_ventilation_args || {},
  ]);
}

function lbLocalizedEntityTexts(hass, attributes, onReady) {
  if (!hass || !attributes) return null;
  const key = lbTextCacheKey(hass, attributes);
  const cached = lbTextCacheGet(key);
  if (cached) return cached;

  const retry = LB_TEXT_RETRY.get(key);
  if (retry?.timer) {
    if (typeof onReady === "function") retry.callbacks.add(onReady);
    return null;
  }

  const existing = LB_TEXT_PENDING.get(key);
  if (existing) {
    if (typeof onReady === "function") existing.callbacks.add(onReady);
    return null;
  }

  if (typeof hass.callWS !== "function") return null;

  const callbacks = new Set();
  if (typeof onReady === "function") callbacks.add(onReady);
  const pending = { promise: null, callbacks };
  const request = hass.callWS({
    type: "lueftungsberater/localize",
    language: lbLanguage(hass),
    ...lbTextFormats(hass),
    temperature_unit: attributes.temperature_display_unit || "°C",
    recommendation_key: attributes.recommendation_key || "unknown",
    reason_key: attributes.display_reason_key || attributes.reason_key || "incomplete_data",
    reason_args: attributes.display_reason_args || attributes.reason_args || {},
    duration_key: attributes.duration_key || "incomplete_data",
    night_ventilation_key: attributes.night_ventilation_key || null,
    night_ventilation_args: attributes.night_ventilation_args || {},
  })
    .then((bundle) => {
      if (bundle && typeof bundle === "object") lbTextCacheSet(key, bundle);
      const retryState = LB_TEXT_RETRY.get(key);
      if (retryState?.timer) clearTimeout(retryState.timer);
      LB_TEXT_RETRY.delete(key);
      const finished = LB_TEXT_PENDING.get(key);
      LB_TEXT_PENDING.delete(key);
      for (const callback of finished?.callbacks || []) {
        try { callback(); } catch (_err) { /* one card must not block peers */ }
      }
    })
    .catch(() => {
      const failed = LB_TEXT_PENDING.get(key);
      LB_TEXT_PENDING.delete(key);
      lbScheduleTextRetry(key, failed?.callbacks || []);
    });
  pending.promise = request;
  LB_TEXT_PENDING.set(key, pending);
  return null;
}


// Room air describes the window action. Ventilation rates outdoor conditions.
function lbPerspectiveStatus(attrs = {}) {
  if (attrs.safety_lock === true || attrs.status === "locked") return "locked";
  const mode = attrs.display_mode === "room_air" ? "room_air" : "ventilation";
  if (mode === "room_air") return attrs.room_status || attrs.status || "yellow";
  // Schema 1 stored both perspectives in the room field.
  if (attrs.action_semantics_version === 1 && attrs.ventilation_suitability_status)
    return attrs.ventilation_suitability_status;
  return attrs.ventilation_status || attrs.ventilation_suitability_status || attrs.status || "yellow";
}

// Recover ventilation advice only for the affected remote schema.
function lbLegacyVentilationRecommendation(attrs = {}) {
  if (attrs.action_semantics_version !== 1 || attrs.display_mode !== "ventilation"
      || lbPerspectiveStatus(attrs) === "locked") return null;
  const key = attrs.native_ventilation_recommendation_key;
  return typeof key === "string" && /^[a-z_]+$/.test(key) ? key : null;
}

class LueftungsberaterCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._renderSignature = null;
    this._expandedStorageKey = null;
    this._expandedState = null;
  }

  setConfig(config) {
    const next = {tap_action: {action:"more-info"}, ...config};
    if (lbOpacityOnly(this._config, next) && this.shadowRoot?.querySelector("ha-card")) {
      this._config = next;
      lbSetOpacity(this.shadowRoot.querySelector("ha-card"), config.background_opacity);
      return;
    }
    // Distinguish an explicit user action from the old default More-Info tap.
    // The latter shows the automation/action state (open_now), which can differ
    // from the green room-air recommendation shown in the card itself.
    this._explicitTapAction = Object.prototype.hasOwnProperty.call(config || {}, "tap_action");
    this._config = {
      tap_action: { action: "more-info" },
      ...config,
    };
    // _isExpanded reloads storage only when the identity changes. Keep
    // in-memory expansion across reconnects even when storage is blocked.
    this._renderSignature = null;
    this._watchReason();
    this._render();
  }

  connectedCallback() {
    this._watchReason();
  }

  disconnectedCallback() {
    this._clearReasonWatch();
  }

  _clearReasonWatch() {
    const current = this._reasonWatch;
    this._reasonWatch = null;
    this._liveReason = null;
    if (typeof current?.stop === "function") current.stop();
  }

  _watchReason() {
    const entity = this._config?.entity;
    const connection = this._hass?.connection;
    const state = this._hass?.states?.[entity];
    if (!this.isConnected || this._isRemoteSnapshot() || !state?.attributes?.reason_category ||
        typeof connection?.subscribeMessage !== "function") {
      if (this._reasonWatch) this._clearReasonWatch();
      return;
    }
    if (this._reasonWatch?.entity === entity && this._reasonWatch.connection === connection) return;
    this._clearReasonWatch();
    const watch = this._reasonWatch = {entity, connection};
    Promise.resolve().then(() => connection.subscribeMessage((event) => {
      if (this._reasonWatch !== watch || !this.isConnected) return;
      const current = this._hass?.states?.[entity];
      if (!current || current.attributes?.safety_lock ||
          Date.parse(event?.updated) !== Date.parse(current.last_updated)) return;
      this._liveReason = {stamp: current.last_updated, attributes: event.attributes};
      this._render();
    }, {type: "lueftungsberater/subscribe_reason", entity})).then((stop) => {
      if (this._reasonWatch === watch) watch.stop = stop;
      else if (typeof stop === "function") stop();
    }).catch(() => {
      // The last normal entity update remains available on older servers.
      if (this._reasonWatch === watch) this._liveReason = null;
    });
  }

  _signature(hass) {
    if (!hass || !this._config) return "none";
    if (this._isRemoteSnapshot()) {
      const snap = this._config.remote_snapshot || {};
      return `${lbProfileSignature(hass)}|${hass.connected}|remote|${JSON.stringify([snap.state, snap.attributes || {}])}`;
    }
    const stateObj = this._config.entity ? hass.states?.[this._config.entity] : null;
    return `${lbProfileSignature(hass)}|${hass.connected}|${hass.config?.unit_system?.temperature || ""}|${this._config.entity || ""}|${stateObj?.state || ""}|${stateObj?.last_updated || ""}`;
  }

  set hass(hass) {
    lbWatchLanguage(this, hass);
    const signature = this._signature(hass);
    this._hass = hass;
    this._watchReason();
    if (signature !== this._renderSignature) {
      this._renderSignature = signature;
      this._render();
    }
  }

  getCardSize() {
    if (this._isExpanded()) return 4;
    const stateObj = this._stateObject();
    const attrs = stateObj?.attributes || {};
    const hardLock = attrs.safety_lock === true || attrs.status === "locked";
    const showNight = Boolean(attrs.night_ventilation)
      && attrs.night_ventilation_status
      && attrs.night_ventilation_status !== "unavailable";
    return hardLock || showNight ? 2 : 1;
  }

  _persistenceKey() {
    if (this._config?.force_expanded) return null;
    const identity = this._config?.entity || this._config?.storage_key || null;
    return identity ? `lueftungsberater-card:expanded:${identity}` : null;
  }

  _isExpanded() {
    if (this._config?.force_expanded) return true;
    const key = this._persistenceKey();
    if (key !== this._expandedStorageKey) {
      this._expandedStorageKey = key;
      this._expandedState = false;
      if (key) {
        try {
          this._expandedState = window.localStorage.getItem(key) === "1";
        } catch (_err) {
          this._expandedState = false;
        }
      }
    }
    return this._expandedState === true;
  }

  _setExpanded(expanded) {
    if (this._config?.force_expanded) return;
    const key = this._persistenceKey();
    this._expandedStorageKey = key;
    this._expandedState = Boolean(expanded);
    if (key) {
      try {
        window.localStorage.setItem(key, this._expandedState ? "1" : "0");
      } catch (_err) {
        // Browser storage can be disabled; the current session still works.
      }
    }
    this._renderSignature = null;
    this._render();
  }

  static getConfigElement() {
    return document.createElement("lueftungsberater-card-editor");
  }

  static getStubConfig() {
    return {};
  }

  _isRemoteSnapshot() {
    return Boolean(this._config?.remote_snapshot);
  }

  _stateObject() {
    if (this._isRemoteSnapshot()) {
      const snap = this._config.remote_snapshot || {};
      return {
        state: snap.state,
        attributes: snap.attributes || {},
      };
    }
    const state = this._config?.entity ? this._hass?.states?.[this._config.entity] : null;
    if (state && this._liveReason && this._liveReason.stamp === state.last_updated &&
        !state.attributes?.safety_lock && !["unknown", "unavailable"].includes(state.state)) {
      return {...state, attributes: {...state.attributes, ...this._liveReason.attributes}};
    }
    return state;
  }

  _localizeState(state) {
    return lbT(this._hass, `recommendation.${state}`);
  }

  _co2Label(status) {
    return lbValue(this._hass, `co2.${status}`) || lbT(this._hass, "co2.unknown");
  }

  _statusMeta(status, displayMode = "ventilation") {
    if (status === "locked") return { cls: "locked", icon: "mdi:lock" };
    if (status === "unknown") return { cls: "yellow", icon: "mdi:help-circle-outline" };
    if (displayMode === "room_air") {
      if (status === "green") return { cls: "green", icon: "mdi:check-circle-outline" };
      if (status === "red") return { cls: "red", icon: "mdi:alert-circle-outline" };
      if (status === "orange") return { cls: "orange", icon: "mdi:alert-outline" };
      return { cls: "yellow", icon: "mdi:information-outline" };
    }
    if (status === "green") return { cls: "green", icon: "mdi:window-open-variant" };
    if (status === "red") return { cls: "red", icon: "mdi:window-closed-variant" };
    if (status === "orange") return { cls: "orange", icon: "mdi:window-closed-variant" };
    return { cls: "yellow", icon: "mdi:window-open" };
  }

  _fmt(value, digits = 1) {
    if (value === null || value === undefined || value === "") return null;
    const n = Number(value);
    return Number.isFinite(n)
      ? lbNumberOptions(this._hass, digits === "ppm" ? 3 : digits, digits === "ppm" ? 0 : digits).format(n)
      : null;
  }

  _temperatureUnit() {
    return this._hass?.config?.unit_system?.temperature || "°C";
  }

  _displayTemperature(value, unit = this._temperatureUnit()) {
    if (value === null || value === undefined || value === "") return null;
    const n = Number(value);
    if (!Number.isFinite(n)) return null;
    return unit === "°F" ? (n * 9) / 5 + 32 : n;
  }

  _fallbackSuffix(sourceKind) {
    if (sourceKind !== "weather_fallback") return "";
    return ` · ${lbT(this._hass, "source.backup")} (${lbT(this._hass, "weather_service")})`;
  }

  _entityExists(entityId) {
    if (this._isRemoteSnapshot()) return false;
    return Boolean(entityId && this._hass?.states?.[entityId]);
  }

  _valueUnit(value, unit) {
    return `${value}${LB_NNBSP}${unit}`;
  }

  _openDuration(value) {
    const number = Number(value);
    if (!Number.isFinite(number)) return null;
    const minutes = Math.max(0, Math.round(number));
    if (minutes <= 60) {
      return `${minutes} ${lbT(this._hass, minutes === 1 ? "window.minute" : "window.minutes")}`;
    }

    const hours = Math.floor(minutes / 60);
    const remainder = minutes % 60;
    const hourPart = `${hours} ${lbT(this._hass, hours === 1 ? "window.hour" : "window.hours")}`;
    if (!remainder) return hourPart;
    return `${hourPart} ${lbT(this._hass, "window.and")} ${remainder} ${lbT(this._hass, remainder === 1 ? "window.minute" : "window.minutes")}`;
  }

  _metric(text, entityId, title = null) {
    title = title || lbT(this._hass, "history_open");
    const escaped = this._escape(text);
    if (!this._entityExists(entityId)) return `<span>${escaped}</span>`;
    return `
      <button
        type="button"
        class="metric-link"
        data-entity="${this._escape(entityId)}"
        title="${this._escape(title)}"
      >${escaped}</button>`;
  }

  _dispatchMoreInfo(entityId) {
    if (!this._entityExists(entityId)) return;
    const event = new Event("hass-action", { bubbles: true, composed: true });
    event.detail = {
      config: { entity: entityId, tap_action: { action: "more-info" } },
      action: "tap",
    };
    this.dispatchEvent(event);
  }

  _handleMainTap() {
    if (this._isRemoteSnapshot() || !this._config?.entity) return;
    const attributes = this._stateObject()?.attributes || {};
    // Default taps show the displayed room action. Explicit tap actions take precedence.
    if (attributes.display_mode === "room_air" && !this._explicitTapAction) {
      if (!this._config.force_expanded) this._setExpanded(!this._isExpanded());
      return;
    }
    const event = new Event("hass-action", { bubbles: true, composed: true });
    event.detail = {
      config: {
        entity: this._config.entity,
        tap_action: this._config.tap_action || { action: "more-info" },
      },
      action: "tap",
    };
    this.dispatchEvent(event);
  }

  _render() {
    if (!this.shadowRoot) return;
    if (!this._hass || !this._config) {
      this.shadowRoot.innerHTML = "";
      return;
    }

    if (!this._config.entity && !this._isRemoteSnapshot()) {
      this.shadowRoot.innerHTML = `
        <style>
          ha-card { padding: 18px; }
          .setup { display: grid; gap: 6px; }
          .setup strong { font-size: 16px; }
          .setup span { color: var(--secondary-text-color); line-height: 1.4; }
        </style>
        <ha-card><div class="setup">
          <strong>${lbEscape(lbT(this._hass, "setup.title"))}</strong>
          <span>${lbEscape(lbT(this._hass, "setup.description"))}</span>
        </div></ha-card>`;
      return;
    }

    const st = this._stateObject();
    if (!st) {
      const entity = this._config.entity || "remote";
      this.shadowRoot.innerHTML = `<style>${LB_TECHNICAL_STYLE}</style><ha-card><div class="error lb-technical">${this._escape(lbT(this._hass, "entity_missing", { entity }))}</div></ha-card>`;
      return;
    }

    const remote = this._isRemoteSnapshot();
    const attrs = st.attributes || {};
    const staleContact = Boolean(this._hass.connected === false || lbStaleRoomState(st.state, attrs)
      || (this._config.remote_stale && st.state !== "unknown"));
    const stale = staleContact || this._config.remote_stale || (remote && lbInvalidRemoteAdvice(st.state, attrs));
    const localLastKnown = stale && !remote && !this._config.remote_stale;
    const windowStatus = lbWindowStatus(attrs, staleContact);
    const a = windowStatus === "unknown" && attrs.has_window_contacts === true
      ? {...attrs, window_data_status: "unavailable"} : attrs;
    const status = lbPerspectiveStatus(a);
    const meta = this._statusMeta(stale ? "yellow" : status, a.display_mode || "ventilation");
    const incompleteData = ["unknown", "unavailable", "none", ""].includes(String(st.state ?? "").toLowerCase());
    const failed = stale || (status !== "locked" && !a.safety_lock &&
      (incompleteData || a.reason_key === "incomplete_data"));
    const legacyVentilationKey = remote && lbLegacyVentilationRecommendation(a);
    const localizedTexts = stale ? null : lbLocalizedEntityTexts(this._hass,
      legacyVentilationKey ? { ...a, recommendation_key: legacyVentilationKey } : a, () => {
        this._renderSignature = null;
        this._render();
      });
    const recommendation = stale ? lbT(this._hass,st.state==="unknown"?"recommendation.unknown":st.state==="unavailable"?"overview.not_reachable":"remote.offline")
      : legacyVentilationKey
        // Do not display the legacy room-air closing text beside a green
        // ventilation-suitability lamp while the async translation is loading.
        ? (lbValue(this._hass, `recommendation.${legacyVentilationKey}`)
          || lbT(this._hass, "recommendation.unknown"))
        : (localizedTexts?.recommendation || a.recommendation
          || (incompleteData ? lbT(this._hass, "recommendation.unknown") : this._localizeState(st.state)));
    // Schema 1 can recover the advice, but its reason belongs to a different view.
    const untrustedLegacyReason = remote && a.action_semantics_version === 1
      && a.display_mode === "ventilation"
      && a.safety_lock !== true && status !== "locked";
    const reason = (stale && !(localLastKnown && a.safety_lock)) || untrustedLegacyReason ? "" : (localizedTexts?.reason
      || a.reason
      || (incompleteData ? lbT(this._hass, "reason.incomplete_data") : ""));
    const durationText = stale ? "" : (localizedTexts?.duration
      || a.duration
      || (incompleteData ? lbT(this._hass, "duration.incomplete_data") : ""));
    const nightText = stale ? "" : (localizedTexts?.night || a.night_ventilation || "");
    const noticeType = a.warning_notice_kind;
    // A disconnected local card may still identify the last official
    // notice. A cached all-clear can never authorize opening a window.
    const warningNotice = ((!stale && noticeType === "all_clear") || (noticeType === "info" && (!stale || localLastKnown)))
      ? [lbT(this._hass, noticeType === "all_clear" ? "warning.all_clear" : "warning.info"), a.warning_notice_text].filter(Boolean).join(": ")
      : "";
    const displayedNotices = (!stale || (localLastKnown && noticeType !== "all_clear")) && Array.isArray(a.warning_notices)
      ? a.warning_notices.map(notice => ({notice, html:lbOfficialWarningHtml(this._hass, notice)})).filter(item => item.html) : [];
    const officialNotices = displayedNotices.map(item => item.html);
    const issues = [];
    const showsUncertainty=displayedNotices.some(({notice})=>!notice.hard_lock
      && (!notice.safety_impact || notice.safety_impact==="uncertain"));
    if (!stale && !showsUncertainty && lbWarningUncertain(a)) {
      issues.push(lbT(this._hass, "warning.impact_uncertain_detail"));
    }
    if (!stale && ["partial", "unavailable", "country", "unsupported"].includes(a.warning_source_status)) {
      issues.push(lbT(this._hass, "warning.source_" + a.warning_source_status));
    }
    if (!stale && a.target_temperature_fallback === true) {
      issues.push(lbT(this._hass, "metric.thermostat_fallback"));
    }
    const title = this._config.name || a.room_name || a.friendly_name || lbT(this._hass, "assistant_name");
    const expanded = this._isExpanded();
    const hardLock = a.safety_lock === true || status === "locked";
    const showToggle = this._config.force_expanded !== true;
    // Already-expanded overview dialogs have nothing further to expand.
    // Avoid presenting their green header as a clickable control when the
    // default HA More-Info state would disagree with the visible room advice.
    const mainTapEnabled = !remote && !(this._config.force_expanded === true
      && a.display_mode === "room_air" && !this._explicitTapAction);
    const remoteAccess = !remote && a.remote_access_active === true;
    const remoteClients = Array.isArray(a.remote_access_clients) ? a.remote_access_clients.filter(Boolean) : [];
    const remoteAccessTitle = remoteClients.length
      ? lbT(this._hass, "remote.active_by", { clients: remoteClients.join(", ") })
      : lbT(this._hass, "remote.active");

    const tempUnit = a.temperature_display_unit || this._temperatureUnit();
    const ti = this._fmt(this._displayTemperature(a.temperature_inside, tempUnit));
    const ta = this._fmt(this._displayTemperature(a.temperature_outside, tempUnit));
    const target = this._fmt(this._displayTemperature(a.target_temperature, tempUnit));
    const hi = this._fmt(a.humidity_inside);
    const ho = this._fmt(a.humidity_outside);
    const ahi = this._fmt(a.absolute_humidity_inside);
    const aho = this._fmt(a.absolute_humidity_outside);
    const diff = this._fmt(a.absolute_humidity_difference);
    const co2ppm = this._fmt(a.co2_ppm,"ppm");
    const hours = this._fmt(a.hours_since_last_airing);
    const openDuration = this._openDuration(a.open_minutes);

    const hasWindows = a.has_window_contacts === true;
    const windowOpen = windowStatus === "open";
    const windowContactMissing = hasWindows && windowStatus === "unknown";
    const windowSources = Array.isArray(a.source_window_entities) ? a.source_window_entities : [];
    const airingSource =
      a.source_airing ||
      a.source_last_airing ||
      windowSources.find((entityId) => this._entityExists(entityId)) ||
      null;

    // Keep the unchanged/default card's familiar grouped rows, but evaluate
    // missing measurements by the same configured-source rules as the editor.
    // Never label an unconfigured sensor as unavailable.
    const configuredFields = new Set(lbConfiguredFields(a).map(([key]) => key));
    const missingMetric = (label, source, historyLabel) =>
      `<span class="lb-missing">${this._metric(
        lbT(this._hass, label, { value: lbT(this._hass, "metric.unavailable") }),
        source, historyLabel
      )}</span>`;
    const missingAirMetric = (label, source) => missingMetric(label, source, lbT(this._hass, "history_open"));

    const rows = [];
    if (hasWindows) {
      if (windowContactMissing) {
        // Do not show a last airing as if the currently configured contact
        // had reliably reported that the window was closed.
        rows.push({
          icon: "mdi:alert-circle-outline", cls: "data-warning",
          html: this._escape(lbT(this._hass, "window_contact_unavailable")),
        });
      } else if (windowOpen) {
        const label = openDuration
          ? lbT(this._hass, "window.open_since", { duration: openDuration })
          : lbT(this._hass, "window.open");
        rows.push({
          icon: "mdi:window-open-variant",
          cls: "window-open",
          html: this._metric(label, airingSource, lbT(this._hass, "airing.open")),
        });
      } else if (hours !== null) {
        rows.push({
          icon: "mdi:history",
          html: this._metric(
            this._airingDateLabel(a.last_confirmed_airing,a.hours_since_last_airing) || lbT(this._hass, "airing.last", { hours }),
            a.source_last_airing || airingSource,
            lbT(this._hass, "airing.history")
          ),
        });
      } else {
        rows.push({
          icon: "mdi:history",
          html: this._metric(lbT(this._hass, "airing.none"), airingSource, lbT(this._hass, "airing.open")),
        });
      }
    }

    if (ti !== null || ta !== null || target !== null || configuredFields.has("temp_in") || configuredFields.has("temp_out") || configuredFields.has("target")) {
      const parts = [
        ...(ti !== null ? [this._metric(
          lbT(this._hass, "metric.inside", { value: this._valueUnit(ti, tempUnit) }),
          a.source_temperature_inside,
          lbT(this._hass, "metric.indoor_temperature_open")
        )] : configuredFields.has("temp_in") ? [missingMetric(
          "metric.inside", a.source_temperature_inside, lbT(this._hass, "metric.indoor_temperature_open")
        )] : []),
        ...(ta !== null ? [this._metric(
          `${lbT(this._hass, "metric.outside", { value: this._valueUnit(ta, tempUnit) })}${this._fallbackSuffix(a.outdoor_temperature_source)}`,
          a.source_temperature_outside,
          lbT(this._hass, "metric.outdoor_temperature_open")
        )+this._outsideFallback(a,"temp_out")] : configuredFields.has("temp_out") ? [missingMetric(
          "metric.outside", a.source_temperature_outside, lbT(this._hass, "metric.outdoor_temperature_open")
        )] : []),
      ];
      if (target !== null) {
        parts.push(a.target_temperature_fallback === true
          ? `<span class="lb-technical">${lbEscape(lbT(this._hass, "metric.target", { value: this._valueUnit(target, tempUnit) }))}</span>`
          : this._metric(
          lbT(this._hass, "metric.target", { value: this._valueUnit(target, tempUnit) }),
          a.source_target_temperature,
          lbT(this._hass, "metric.thermostat_open")
        ));
      }
      if (target === null && configuredFields.has("target")) {
        parts.push(missingMetric(
          "metric.target", a.source_target_temperature, lbT(this._hass, "metric.thermostat_open")
        ));
      }
      rows.push({ icon: "mdi:thermometer", html: `${lbEscape(lbT(this._hass, "metric.temperature"))}: ${parts.join(" · ")}` });
    }

    if (hi !== null || ho !== null || configuredFields.has("humidity_in") || configuredFields.has("humidity_out")
        || configuredFields.has("absolute_in") || configuredFields.has("absolute_out") || configuredFields.has("humidity_delta")) {
      const rh = [
        ...(hi !== null ? [this._metric(
          lbT(this._hass, "metric.inside", { value: this._valueUnit(hi, "%") }),
          a.source_humidity_inside,
          lbT(this._hass, "metric.indoor_humidity_open")
        )] : configuredFields.has("humidity_in") ? [missingMetric(
          "metric.inside", a.source_humidity_inside, lbT(this._hass, "metric.indoor_humidity_open")
        )] : []),
        ...(ho !== null ? [this._metric(
          `${lbT(this._hass, "metric.outside", { value: this._valueUnit(ho, "%") })}${this._fallbackSuffix(a.outdoor_humidity_source)}`,
          a.source_humidity_outside,
          lbT(this._hass, "metric.outdoor_humidity_open")
        )+this._outsideFallback(a,"humidity_out")] : configuredFields.has("humidity_out") ? [missingMetric(
          "metric.outside", a.source_humidity_outside, lbT(this._hass, "metric.outdoor_humidity_open")
        )] : []),
      ];
      let html = `${lbEscape(lbT(this._hass, "metric.humidity"))}: ${rh.join(" · ")}`;
      if (ahi !== null || aho !== null || configuredFields.has("absolute_in") || configuredFields.has("absolute_out")) {
        const absoluteParts = [];
        if (ahi !== null) absoluteParts.push(this._metric(
          lbT(this._hass, "metric.inside", { value: this._valueUnit(ahi, "g/m³") }),
          a.source_absolute_humidity_inside,
          lbT(this._hass, "metric.absolute_humidity_open")
        ));
        else if (configuredFields.has("absolute_in")) absoluteParts.push(missingMetric(
          "metric.inside", a.source_absolute_humidity_inside, lbT(this._hass, "metric.absolute_humidity_open")
        ));
        if (aho !== null) absoluteParts.push(this._metric(
          lbT(this._hass, "metric.outside", { value: this._valueUnit(aho, "g/m³") }),
          a.source_absolute_humidity_outside,
          lbT(this._hass, "metric.absolute_humidity_outdoor_open")
        ));
        else if (configuredFields.has("absolute_out")) absoluteParts.push(missingMetric(
          "metric.outside", a.source_absolute_humidity_outside, lbT(this._hass, "metric.absolute_humidity_outdoor_open")
        ));
        html += `${rh.length ? " · " : ""}${absoluteParts.join(" · ")}`;
      }
      if (diff !== null) html += `${rh.length || ahi !== null || aho !== null || configuredFields.has("absolute_in") || configuredFields.has("absolute_out") ? " · " : ""}${this._metric(
        `Δ ${this._valueUnit(diff, "g/m³")}`,
        a.source_absolute_humidity_difference,
        lbT(this._hass, "metric.absolute_humidity_difference_open")
      )}`;
      else if (configuredFields.has("humidity_delta")) html += `${rh.length || ahi !== null || aho !== null || configuredFields.has("absolute_in") || configuredFields.has("absolute_out") ? " · " : ""}<span class="lb-missing">${this._metric(
        `Δ ${lbT(this._hass,"metric.unavailable")}`,
        a.source_absolute_humidity_difference, lbT(this._hass,"metric.absolute_humidity_difference_open")
      )}</span>`;
      rows.push({ icon: "mdi:water-percent", html });
    }

    const co2DataStatus = a.co2_data_status || "current";
    if (a.has_co2 === true) {
      if (co2ppm !== null) {
        const label = this._co2Label(a.co2_status);
        const assessment = this._metric(label, a.source_co2_status, lbT(this._hass, "co2.status_history"));
        const statusText = label === lbT(this._hass, "co2.unknown")
          ? `<span class="lb-technical">${assessment}</span>` : assessment;
        let co2Text = `CO₂: ${this._metric(this._valueUnit(co2ppm, "ppm"), a.source_co2, lbT(this._hass, "co2.history"))} · ${statusText}`;
        if (co2DataStatus === "grace") co2Text += ` · ${lbT(this._hass, "co2.grace")}`;
        rows.push({ icon: "mdi:molecule-co2", cls: co2DataStatus === "grace" ? "data-warning" : "", html: co2Text });
      } else {
        rows.push({
          icon: "mdi:molecule-co2-off",
          cls: "data-warning",
          html: `<span class="lb-missing">${this._metric(lbT(this._hass, "co2.unavailable"), a.source_co2, lbT(this._hass, "co2.open"))}</span>`,
        });
      }
    }

    const indoorAir = a.indoor_air_quality_values || {};
    const outdoorAir = a.air_quality_values || {};
    const airParts = [];
    const airOrigin=(text,source)=>{
      if(source==="cams_air_quality_model")return lbSource(text,lbT(this._hass,"co2.source_model"));
      if(source?.startsWith?.("uba_station:"))return lbSource(text,["UBA",...source.split(":").slice(1)].join(" · "));
      return text;
    };
    const addAirMetric = (key, labelKey, unit, sourceIn, sourceOut = null) => {
      const insideValue = this._fmt(indoorAir[key]);
      const outsideValue = this._fmt(outdoorAir[key]);
      const metric = key === "pm2_5" ? "pm25" : key;
      const hasIn = configuredFields.has(metric + "_in");
      const hasOut = configuredFields.has(metric + "_out");
      if (insideValue === null && outsideValue === null && !hasIn && !hasOut) return;
      const parts = [];
      if (insideValue !== null) parts.push(this._metric(
        lbT(this._hass, "metric.inside", { value: this._valueUnit(insideValue, unit) }),
        sourceIn,
        lbT(this._hass, "history_open")
      ));
      else if (hasIn) parts.push(missingAirMetric("metric.inside", sourceIn));
      if (outsideValue !== null) parts.push(airOrigin(this._metric(
        lbT(this._hass, "metric.outside", { value: this._valueUnit(outsideValue, unit) }),
        sourceOut,
        lbT(this._hass, "history_open")
      ),sourceOut) + this._additionalAirReading(a, [[key, unit]]));
      else if (hasOut) parts.push(missingAirMetric("metric.outside", sourceOut));
      airParts.push(`${lbEscape(lbT(this._hass, labelKey))}: ${parts.join(" · ")}`);
    };
    addAirMetric("pm2_5", "metric.pm25", "µg/m³", a.source_pm25_inside, a.source_pm25_outside);
    addAirMetric("pm10", "metric.pm10", "µg/m³", a.source_pm10_inside, a.source_pm10_outside);
    const addFlexibleAirMetric = (choices, labelKey, sourceIn, sourceOut = null) => {
      const firstValue = (values, ordered = choices) => {
        for (const [key, unit, kind] of ordered) {
          const value = this._fmt(values[key]);
          if (value !== null) return { value, unit, kind };
        }
        return null;
      };
      const inside = firstValue(indoorAir);
      const outside = firstValue(outdoorAir, lbOutdoorChoices(a, choices));
      const metric = choices[0][0];
      const hasIn = configuredFields.has(metric + "_in");
      const hasOut = configuredFields.has(metric + "_out");
      if (!inside && !outside && !hasIn && !hasOut) return;
      const display = (item) => item.kind === "index"
        ? lbT(this._hass, "metric.index_value", { value: item.value })
        : this._valueUnit(item.value, item.unit);
      const parts = [];
      if (inside) parts.push(this._metric(
        lbT(this._hass, "metric.inside", { value: display(inside) }),
        sourceIn,
        lbT(this._hass, "history_open")
      ));
      else if (hasIn) parts.push(missingAirMetric("metric.inside", sourceIn));
      if (outside) parts.push(airOrigin(this._metric(
        lbT(this._hass, "metric.outside", { value: display(outside) }),
        sourceOut,
        lbT(this._hass, "history_open")
      ),sourceOut) + this._additionalAirReading(a, choices));
      else if (hasOut) parts.push(missingAirMetric("metric.outside", sourceOut));
      airParts.push(`${lbEscape(lbT(this._hass, labelKey))}: ${parts.join(" · ")}`);
    };
    addFlexibleAirMetric(
      [["voc", "µg/m³", "mass"], ["voc_parts", "ppb", "parts"], ["voc_index", "", "index"]],
      "metric.voc",
      a.source_voc_inside,
      a.source_voc_outside
    );
    addFlexibleAirMetric(
      [["no2", "µg/m³", "mass"], ["no2_parts", "ppb", "parts"], ["no2_index", "", "index"]],
      "metric.no2",
      a.source_no2_inside,
      a.source_no2_outside
    );
    addFlexibleAirMetric(
      [["o3", "µg/m³", "mass"], ["o3_parts", "ppb", "parts"]],
      "metric.o3",
      null,
      a.source_o3_outside
    );
    addAirMetric("formaldehyde", "metric.formaldehyde", "mg/m³", a.source_formaldehyde_inside);
    if (airParts.length) rows.push({ icon: "mdi:air-filter", html: `${lbEscape(lbT(this._hass, "metric.air_quality"))}: ${airParts.join(" · ")}` });

    const forecastStatus = a.forecast_data_status || null;
    if (forecastStatus === "stale" || forecastStatus === "unavailable") {
      rows.push({
        icon: forecastStatus === "stale" ? "mdi:weather-clock" : "mdi:weather-cloudy-alert",
        cls: "data-warning",
        html: lbT(this._hass, forecastStatus === "stale"
          ? (a.forecast_using_cached_data === true ? "forecast.cached" : "forecast.stale")
          : "forecast.unavailable"),
      });
    }

    const showNight = Boolean(nightText) && a.night_ventilation_status && a.night_ventilation_status !== "unavailable";
    const nightHtml = showNight ? this._escape(nightText) : "";
    // Old/remote snapshots can still expose the ventilation-action duration.
    // In room-air mode only *visible* open/continue-ventilating instructions
    // warrant an unconditional "recommended duration" label. Watching,
    // closing and no-action recommendations must not inherit that duration.
    const roomAirVentilationAction = [
      "open_now", "room_need", "room_urgent", "keep_open", "room_keep_brief",
    ].includes(a.recommendation_key);
    const showDuration = Boolean(durationText) && a.duration_key !== "not_needed"
      && (a.display_mode !== "room_air" || roomAirVentilationAction);
    let reasonHtml = reason ? this._escape(reason) : "";
    const technicalReason = failed || ["incomplete_data", "co2_measurement_timeout",
      "co2_measurement_unknown_close", "window_state_unknown"].includes(a.display_reason_key || a.reason_key);
    const technicalDuration = a.duration_key === "incomplete_data" || (!a.duration_key && incompleteData);
    const settings = lbDisplaySettings(this._config);
    const showReason = Boolean(reason) && (expanded || hardLock) && (settings.show_reason !== false || hardLock);
    const reasonKey=a.display_reason_key||a.reason_key;
    const confirming=reasonKey==="confirming"?a.reason_args?.field:null;
    // Keep the factual cause in the same position while CO₂ remains high.
    // Avoid replacing other rotated causes, official alerts or fault texts.
    const stableCO2=!technicalReason&&!hardLock&&a.decision_need==="co2_high"&&
      a.co2_high_demand===true&&a.co2_data_status!=="grace"&&a.mode==="co2_lueften_mit_nachteil"&&
      Number.isFinite(a.co2_ppm)&&a.co2_ppm>=1400&&a.co2_ppm<=2000&&
      (confirming==="co2"||(reasonKey==="hourly_reason"&&a.display_reason_args?.category==="inside_co2"&&
        a.display_reason_args?.variant==="active"));
    if(stableCO2){
      reasonHtml=lbEscape(lbT(this._hass,"explain.co2_active"));
    }else if(showReason&&!technicalReason&&["air_quality_value","indoor_air_quality_value"].includes(confirming)){
      const indoor=confirming==="indoor_air_quality_value";
      const pollutant=indoor?a.indoor_air_quality_pollutant:a.air_quality_pollutant;
      const base=String(pollutant||"").replace(/_(parts|index)$/,"").replace("pm2_5","pm25");
      const field=base+(indoor?"_in":"_out");
      if(LB_FIELD_INFO.some(f=>f[0]===field)){
        const side=lbT(this._hass,indoor?"editor.inside":"editor.outside");
        reasonHtml=lbEscape(lbFieldLabel(this._hass,field)+" ("+side+") · ")+reasonHtml;
      }
    }
    const previous=this._reasonLayout;
    const scope=showReason && !hardLock && !technicalReason && !stale
      ? JSON.stringify([this._config.entity,a.instance_id,a.room_name,a.display_mode,a.recommendation_key,
          a.status,settings.font_scale,settings.reason_detail,lbLanguage(this._hass),this.clientWidth]) : null;
    const same=scope && previous?.scope===scope;
    const reserve=same && (confirming || previous.reserve || settings.reason_detail==="full");
    const oldReason=reserve ? this.shadowRoot.querySelector(".reason") : null;
    const height=oldReason && typeof getComputedStyle==="function"
      ? Math.round(parseFloat(getComputedStyle(oldReason).height)*64)/64 : oldReason?.offsetHeight;
    this._reasonLayout=scope ? {scope,reserve:!!(confirming || reserve)} : null;
    const field=confirming ? lbConfirmationField(a,confirming) : null;
    if(scope && !stableCO2 && field && settings.reason_detail!=="full" && LB_FIELD_INFO.some(f=>f[0]===field)){
      const side=field.endsWith("_in")?"editor.inside":"editor.outside";
      const factor=lbFieldLabel(this._hass,field)+" ("+lbT(this._hass,side)+")";
      reasonHtml=lbEscape(lbT(this._hass,"explain.factor",{factor}));
    }
    const factAttrs=stableCO2 ? {...a,decision_metrics:
      [...new Set([...(a.decision_metrics||[]),"co2_in","temp_in","temp_out"])]} : a;
    if(showReason && settings.reason_detail==="full"&&!technicalReason){
      let detail;
      if(stableCO2){
        detail=lbDetails(this._hass,{...factAttrs,display_reason_key:"hourly_reason"})
          +" "+lbT(this._hass,"explain.co2_confirmation");
      }else detail=lbDetails(this._hass,a);
      if(detail)reasonHtml+=" "+this._escape(detail);
    }
    const showCount=settings.show_window_count&&!settings.hidden?.includes("window_state")&&
      ["closed","open"].includes(windowStatus)&&Number.isInteger(a.window_open_count)&&a.window_open_count>=0;
    const showWarningNotice = Boolean(warningNotice) && (expanded || noticeType === "info")
      && !(noticeType === "all_clear" && (hardLock || displayedNotices.some(({notice}) =>
        notice.hard_lock === true || notice.relevant === true || notice.safety_impact !== "information")))
      && !(noticeType === "info" && displayedNotices.some(({notice}) =>
        typeof notice.headline === "string" && notice.headline.trim() === String(a.warning_notice_text ?? "").trim()));
    const showOfficialWarnings = officialNotices.length > 0;
    const showDetails = expanded;
    const showBody = issues.length > 0 || showReason || showWarningNotice || showOfficialWarnings || showNight || showDetails;
    // A visibility-only change to the explanation must not replace the old
    // grouped temperature/humidity rows while "Klassisch" is selected.
    const customizedMeasurements = settings.value_first || settings.highlight || settings.layout === "split" ||
      (Array.isArray(settings.extra) && settings.extra.length > 0) ||
      (Array.isArray(settings.hidden) && settings.hidden.length > 0) ||
      (settings.order && Object.keys(settings.order).length > 0) ||
      (settings.labels && Object.keys(settings.labels).length > 0) ||
      (settings.icons && Object.keys(settings.icons).length > 0) ||
      (settings.density && settings.density !== "normal") ||
      (Array.isArray(settings.sides) && settings.sides.join(",") !== "inside,outside");
    const customFacts = this._config.display_settings && showDetails && customizedMeasurements
      ? (settings.layout === "split"
          ? this._customFacts(factAttrs,tempUnit,settings)
          : this._classicFacts(factAttrs,tempUnit,settings)) : null;
    // Hiding the CO2 *measurement* must never hide a sensor outage/grace warning.
    // When the measurement is visible, its own field already contains the warning.
    const hiddenCo2Warning = customFacts !== null && settings.hidden?.includes("co2_in") && a.has_co2 === true
      && (co2ppm === null || a.co2_data_status === "grace")
      ? `<div class="fact data-warning"><ha-icon icon="mdi:molecule-co2-off"></ha-icon><span>${this._metric(
          lbT(this._hass, co2ppm === null ? "co2.unavailable" : "co2.grace"),
          a.source_co2,
          lbT(this._hass, "co2.open")
        )}</span></div>` : "";
    if (a.window_partial_outage === true && !windowContactMissing) {
      rows.push({icon:"mdi:alert-circle-outline", cls:"data-warning", partial:true,
        html:this._escape(lbT(this._hass,"window_partial_outage"))});
    }
    const hiddenWindowWarning = customFacts !== null && windowContactMissing
      && settings.hidden?.includes("window_state")
      ? `<div class="fact data-warning"><ha-icon icon="mdi:alert-circle-outline"></ha-icon><span>${this._escape(lbT(this._hass, "window_contact_unavailable"))}</span></div>` : "";
    const restoreWindowFocus = this.shadowRoot.activeElement?.matches?.("button.window-status");

    // Opacity belongs to this room card only. Keep theme defaults entirely
    // untouched unless the user explicitly selects a manual percentage.
    this.shadowRoot.innerHTML = `
      <style>
        :host { --lb-green: var(--success-color, #43a047); --lb-yellow: #f9c74f; --lb-orange: #f57c00; --lb-red: var(--error-color, #db4437); --lb-lock: #111; display: block; }
        ha-card { overflow: hidden; padding: 0; user-select: none; -webkit-tap-highlight-color: transparent; }
        .header { display: flex; align-items: center; gap: calc(14px * var(--lb-space,1)); padding: calc(16px * var(--lb-space,1)); color: var(--primary-text-color); border-left: 6px solid var(--lb-accent); background: color-mix(in srgb, var(--lb-accent) 14%, var(--lb-card-background, var(--ha-card-background, var(--card-background-color)))); }
        .lb-surface { display:none; }
        ha-card[data-lb-opacity] { position:relative; isolation:isolate; background:transparent; }
        ha-card[data-lb-opacity] .lb-surface { display:block; pointer-events:none; position:absolute; inset:0; z-index:-1; border-radius:inherit; opacity:var(--lb-opacity); background:var(--ha-card-background,var(--card-background-color,white)); }
        ha-card[data-lb-opacity] .header:not(.locked) { background:transparent; position:relative; isolation:isolate; }
        ha-card[data-lb-opacity] .header:not(.locked)::before { content:""; position:absolute; inset:0; z-index:-1; pointer-events:none; opacity:var(--lb-opacity); background:color-mix(in srgb,var(--lb-accent) 14%,transparent); }
        .header.main-tap { cursor: pointer; }
        .header.main-tap:focus-visible { outline: 2px solid var(--primary-color); outline-offset: -2px; }
        .header.green { --lb-accent: var(--lb-green); } .header.yellow { --lb-accent: var(--lb-yellow); } .header.orange { --lb-accent: var(--lb-orange); } .header.red { --lb-accent: var(--lb-red); } .header.locked { --lb-accent: var(--lb-lock); background: #fff; color: #111; }
        .header.locked .title { color: #424242; }
        .header.locked .icon-wrap { background: #f2f2f2; }
        .icon-wrap { width: 48px; height: 48px; border-radius: 50%; display: grid; place-items: center; flex: 0 0 auto; background: color-mix(in srgb, var(--lb-accent) 20%, transparent); color: var(--lb-accent); }
        .main-icon { --mdc-icon-size: calc(31px * var(--lb-icon,1)); color: var(--lb-accent); }
        .head-text { min-width: 0; flex: 1 1 0; overflow-wrap: anywhere; }
        .body { overflow-wrap: anywhere; }
        :host { container-type: inline-size; }
        @container (max-width: 320px) {
          .header { gap: calc(8px * var(--lb-space,1)); padding-inline: calc(10px * var(--lb-space,1)); }
          .header .icon-wrap { width: 36px; height: 36px; }
          .header .main-icon { --mdc-icon-size: calc(25px * var(--lb-icon,1)); }
        }
        @container (max-width: 280px) {
          .header { gap: calc(5px * var(--lb-space,1)); padding-inline: calc(6px * var(--lb-space,1)); }
          .header .icon-wrap { width: 30px; height: 30px; }
          .header .remote-access-icon { width: 25px; height: 25px; }
          .head-text { hyphens: auto; }
        }
        @container (max-width: 220px) {
          .header { flex-wrap: wrap; row-gap: calc(9px * var(--lb-space,1)); }
          .head-text { order: 1; flex-basis: 100%; }
          .header .icon-wrap { margin-inline-end: auto; }
          .body { padding-inline: calc(9px * var(--lb-space,1)); }
        }
        .remote-access-icon { width: 30px; height: 30px; border-radius: 50%; display: grid; place-items: center; flex: 0 0 auto; color: var(--info-color, #039be5); background: color-mix(in srgb, var(--info-color, #039be5) 12%, transparent); }
        .remote-access-icon ha-icon { --mdc-icon-size: calc(19px * var(--lb-icon,1)); }
        .window-status { box-sizing: border-box; appearance: none; border: 0; width: 34px; height: 34px; border-radius: 50%; display: grid; place-items: center; flex: 0 0 auto; cursor: pointer; color: inherit; background: color-mix(in srgb, currentColor 8%, transparent); padding: 0; }
        .window-status[data-status="unknown"] { color: var(--warning-color, #f9c74f); }
        span.window-status { cursor: default; }
        button.window-status:hover, button.window-status:focus-visible { background: color-mix(in srgb, currentColor 15%, transparent); outline: 2px solid color-mix(in srgb, currentColor 45%, transparent); outline-offset: 1px; }
        .window-status ha-icon { --mdc-icon-size: calc(22px * var(--lb-icon,1)); }
        .title { font-size: calc(14px * var(--lb-font,1)); color: var(--secondary-text-color); margin-bottom: calc(3px * var(--lb-space,1)); }
        .recommendation { font-size: calc(20px * var(--lb-font,1)); font-weight: 600; line-height: 1.15; overflow-wrap: anywhere; }
        .body { padding: calc(14px * var(--lb-space,1)) calc(16px * var(--lb-space,1)) calc(16px * var(--lb-space,1)); }
        .why { font-size: calc(15px * var(--lb-font,1)); font-weight: 700; color: var(--primary-text-color); margin-bottom: calc(6px * var(--lb-space,1)); }
        .reason,.duration,.night-text,.window-status span { font-size:calc(14px * var(--lb-font,1)) }
        .body:not(:has(> :not(.facts))):has(> .facts > .lb-custom:only-child:empty){display:none}
        .reason { line-height: 1.45; overflow-wrap: anywhere; }
        .night-advice { display: grid; grid-template-columns: calc(26px * var(--lb-icon,1)) minmax(0,1fr); gap: calc(9px * var(--lb-space,1)); align-items: start; margin-top: calc(13px * var(--lb-space,1)); padding: calc(11px * var(--lb-space,1)) calc(12px * var(--lb-space,1)); border-radius: 10px; background: color-mix(in srgb, var(--primary-color) 8%, transparent); line-height: 1.4; }
        .night-advice ha-icon { --mdc-icon-size: calc(21px * var(--lb-icon,1)); color: var(--primary-color); margin-top: calc(1px * var(--lb-space,1)); }
        .night-copy { display: grid; gap: calc(2px * var(--lb-space,1)); min-width: 0; }
        .night-title { font-size: calc(13px * var(--lb-font,1)); font-weight: 700; color: var(--primary-text-color); }
        .night-text { overflow-wrap: anywhere; }
        .duration { display: grid; gap: calc(2px * var(--lb-space,1)); margin-top: calc(12px * var(--lb-space,1)); line-height: 1.4; }
        .duration-label { font-weight: 700; }
        .facts { display: grid; gap: calc(8px * var(--lb-space,1)); padding-top: calc(13px * var(--lb-space,1)); margin-top: calc(13px * var(--lb-space,1)); border-top: 1px solid var(--divider-color); color: var(--secondary-text-color); font-size: calc(12.5px * var(--lb-font,1)); }
        .fact { display: grid; grid-template-columns: calc(22px * var(--lb-icon,1)) minmax(0, 1fr); gap: calc(7px * var(--lb-space,1)); align-items: start; line-height: 1.35; }
        .fact ha-icon { --mdc-icon-size: calc(18px * var(--lb-icon,1)); color: var(--secondary-text-color); }
        .fact.window-open { color: var(--primary-text-color); font-weight: 600; }
        .fact.window-open ha-icon { color: var(--primary-color); }
        .fact.data-warning { color: var(--warning-color); font-weight: 600; }
        .fact.data-warning ha-icon { color: var(--warning-color); }
        .lb-classic { display: grid; gap: calc(8px * var(--lb-space,1)); }
        .lb-classic.lb-compact { gap: calc(4px * var(--lb-space,1)); font-size: calc(12px * var(--lb-font,1)); }
        .lb-classic.lb-compact .fact { line-height: 1.2; }
        .lb-classic.lb-detailed { gap: calc(12px * var(--lb-space,1)); font-size: calc(14px * var(--lb-font,1)); }
        .lb-classic.lb-detailed .fact { line-height: 1.55; }
        .lb-custom { display: grid; gap: calc(10px * var(--lb-space,1)); font-size: calc(13px * var(--lb-font,1)); }
        .lb-general { display: grid; gap: calc(7px * var(--lb-space,1)); padding-bottom: calc(10px * var(--lb-space,1)); border-bottom: 1px solid var(--divider-color); }
        .lb-sides { display: grid; gap: calc(10px * var(--lb-space,1)); }
        .lb-split .lb-sides { grid-template-columns: minmax(0,1fr) minmax(0,1fr); }
        @container (max-width: 310px) {
          .lb-split .lb-sides { grid-template-columns: 1fr; }
          .lb-split .lb-side + .lb-side { border-left: 0; border-top: 1px solid var(--divider-color); padding-left: 0; padding-top: calc(10px * var(--lb-space,1)); }
        }
        .lb-split .lb-side + .lb-side { border-left: 1px solid var(--divider-color); padding-left: calc(12px * var(--lb-space,1)); }
        .lb-side h4 { font-size: calc(13px * var(--lb-font,1)); margin: 0 0 calc(9px * var(--lb-space,1)); color: var(--primary-text-color); }
        .lb-field { display:flex; align-items:start; gap: calc(7px * var(--lb-space,1)); margin-bottom: calc(9px * var(--lb-space,1)); min-width: 0; }
        .lb-field ha-icon { --mdc-icon-size: calc(16px * var(--lb-icon,1)); color: var(--secondary-text-color); margin-top: calc(1px * var(--lb-space,1)); flex-shrink: 0; }
        .lb-field-copy { display:grid; gap: calc(2px * var(--lb-space,1)); min-width: 0; overflow-wrap:anywhere; }
        .lb-field-label { font-size: calc(11px * var(--lb-font,1)); color: var(--secondary-text-color); }
        .lb-field-value { color: var(--primary-text-color); font-weight: 600; }
        .lb-missing, .lb-missing .metric-link { color: var(--warning-color, #f9c74f); font-weight: 650; text-decoration: underline; text-decoration-style: dashed; text-underline-offset: 2px; }
        .lb-compact .lb-field { margin-bottom: calc(3px * var(--lb-space,1)); }
        .lb-compact .lb-field-copy { display: block; }
        .lb-compact .lb-field-label { display: inline; }
        .lb-compact .lb-field-label::after { content: ": "; }
        .lb-detailed .lb-field { margin-bottom: calc(13px * var(--lb-space,1)); }
        @media (max-width: 310px) { .lb-split .lb-sides { grid-template-columns: 1fr; } .lb-split .lb-side + .lb-side { border-left: 0; border-top: 1px solid var(--divider-color); padding-left: 0; padding-top: calc(10px * var(--lb-space,1)); } }
        .metric-link { appearance: none; background: none; border: 0; padding: 0; margin: 0; color: inherit; font: inherit; line-height: inherit; cursor: pointer; text-decoration-line: underline; text-decoration-style: dashed; text-decoration-thickness: 1px; text-underline-offset: 2px; text-decoration-color: color-mix(in srgb, currentColor 45%, transparent); text-align: inherit; }
        .metric-link:hover, .metric-link:focus-visible { color: var(--primary-color); text-decoration-style: solid; outline: none; }
        .official-warning { white-space: pre-line; }
        .warning-notice { margin: calc(10px * var(--lb-space,1)) 0; padding: calc(9px * var(--lb-space,1)) calc(10px * var(--lb-space,1)); border-radius: 8px; background: color-mix(in srgb, var(--info-color, #039be5) 10%, transparent); border-left: 3px solid var(--info-color, #039be5); line-height: 1.35; font-size: calc(12px * var(--lb-font,1)); }
        .hint { margin-top: calc(12px * var(--lb-space,1)); color: var(--secondary-text-color); font-size: calc(11px * var(--lb-font,1)); opacity: 0.8; }
        ha-card {position:relative;--lb-accent:var(--lb-${meta.cls==="locked"?"lock":meta.cls});font-family:inherit}
        .header{border-left-width:var(--lb-stripe);flex-wrap:wrap}
        .head-text{min-width:min(6em,100%)}
        .lb-frame::after{content:"";position:absolute;inset:0;border-radius:inherit;pointer-events:none;box-shadow:inset 0 0 0 var(--lb-stripe) var(--lb-accent)}
        .lb-frame .header{border-left-color:transparent}
        .lb-tint .header:not(.locked){background:color-mix(in srgb,var(--lb-accent) 7%,transparent);box-shadow:inset 0 -1px var(--divider-color)}
        ha-card.lb-tint[data-lb-opacity] .header:not(.locked)::before{background:color-mix(in srgb,var(--lb-accent) 7%,transparent)}
        .facts:first-child,.duration:first-child,.night-advice:first-child{margin-top:0;padding-top:0;border-top:0}
        .facts:empty,.facts:has(> .lb-classic:only-child:empty),.facts:has(> .lb-custom:only-child:empty),.body:not(:has(> :not(.facts))):has(> .facts > .lb-classic:only-child:empty){display:none}
        .lb-general:only-child{padding-bottom:0;border-bottom:0;margin-bottom:0}
        .fact {grid-template-columns: max-content minmax(0,1fr)}
        .window-status{width:auto;min-width:34px;min-height:34px;height:auto;display:inline-flex;justify-content:center;align-items:center;gap:calc(3px * var(--lb-space,1));padding:calc(5px * var(--lb-space,1));border-radius:24px;font:inherit}
        .lb-emphasis,.lb-emphasis .lb-field-value,.lb-emphasis .lb-field-label,.lb-emphasis .metric-link{font-weight:750}
        .lb-source{display:inline;padding:0 calc(4px * var(--lb-space,1));color:var(--secondary-text-color);font:inherit;cursor:pointer;border:none;background:none;min-height:24px}
        .lb-source-note{font-size:.92em;color:var(--secondary-text-color)}
        .lb-compact .lb-reverse .lb-field-label::after{content:""}
        .lb-compact .lb-reverse .lb-field-label::before{content:": "}
        @container(max-width:370px){.lb-split .lb-sides{grid-template-columns:1fr}.lb-split .lb-side + .lb-side{border-left:0;padding-left:0}}
        ${LB_TECHNICAL_STYLE}
      </style>
      <ha-card aria-label="${this._escape(title)}" style="${lbSizeStyle(settings)}" class="${settings.frame&&expanded?"lb-frame":""} ${settings.tint?"lb-tint":""}"><div class="lb-surface" aria-hidden="true"></div>
        <div class="header ${meta.cls}${mainTapEnabled ? " main-tap" : ""}" ${mainTapEnabled ? 'tabindex="0" role="button"' : ""}>
          <div class="icon-wrap"><ha-icon class="main-icon" icon="${meta.icon}"></ha-icon></div>
          <div class="head-text"><div class="title">${this._escape(title)}</div><div class="recommendation${failed || a.recommendation_key === "window_state_unknown" ? " lb-technical" : ""}">${this._escape(recommendation)}</div></div>
          ${remoteAccess ? `<span class="remote-access-icon" title="${this._escape(remoteAccessTitle)}" aria-label="${this._escape(remoteAccessTitle)}"><ha-icon icon="mdi:lan-connect"></ha-icon></span>` : ""}
          ${lbWindowMarkup(this._hass, windowStatus, expanded, showToggle, showCount?(a.window_partial_outage?"≥":"")+lbNumberOptions(this._hass,0).format(a.window_open_count):"")}
        </div>
        ${showBody ? `<div class="body">
          ${stale ? `<div class="${remote?"warning-notice":"hint"} lb-technical">${lbEscape(lbT(this._hass, "remote.stale_notice"))}</div>` : ""}
          ${showReason ? `<div class="why">${lbEscape(lbT(this._hass, "why"))}</div><div class="reason${technicalReason ? " lb-technical" : ""}">${reasonHtml}</div>` : ""}
          ${issues.map(issue => `<div class="hint lb-technical">${lbEscape(issue)}</div>`).join("")}
          ${showOfficialWarnings ? officialNotices.map((notice) => `<div class="warning-notice official-warning">${notice}</div>`).join("") : ""}
          ${showWarningNotice ? `<div class="warning-notice">${this._escape(warningNotice)}</div>` : ""}
          ${showNight ? `<div class="night-advice"><ha-icon icon="mdi:weather-night"></ha-icon><div class="night-copy"><span class="night-title">${lbEscape(lbT(this._hass, "night.title"))}</span><span class="night-text">${nightHtml}</span></div></div>` : ""}
          ${showDetails && showDuration ? `<div class="duration"><span class="duration-label">${lbEscape(lbT(this._hass, "duration"))}</span><span${technicalDuration ? ' class="lb-technical"' : ""}>${this._escape(durationText)}</span></div>` : ""}
          ${showDetails && customFacts !== null ? `<div class="facts">${customFacts}${hiddenCo2Warning}${hiddenWindowWarning}${rows.filter((row) => row.cls === "data-warning" && (row.partial || row.icon === "mdi:weather-clock" || row.icon === "mdi:weather-cloudy-alert")).map((row) => `<div class="fact data-warning"><ha-icon icon="${row.icon}"></ha-icon><span>${row.html}</span></div>`).join("")}</div>` : (showDetails && rows.length ? `<div class="facts">${rows.map((row) => `<div class="fact ${row.cls || ""}"><ha-icon icon="${row.icon}"></ha-icon><span>${row.html}</span></div>`).join("")}</div>` : "")}
          ${showDetails && !remote && settings.show_hint!==false ? `<div class="hint">${lbEscape(lbT(this._hass, "hint"))}</div>` : ""}
        </div>` : ""}
      </ha-card>`;
    if(height>0){
      const reasonNode=this.shadowRoot.querySelector(".reason");
      if(reasonNode?.style){
        reasonNode.style.setProperty("--lb-reason-height", height+"px");
        reasonNode.style.minHeight="var(--lb-reason-height)";
      }
    }
    lbSetOpacity(this.shadowRoot.querySelector("ha-card"), this._config.background_opacity);

    this.shadowRoot.querySelectorAll(".lb-source").forEach(button=>button.addEventListener("click",event=>{
      event.stopPropagation();
      button.nextElementSibling.hidden=!button.nextElementSibling.hidden;
      button.setAttribute("aria-expanded",String(!button.nextElementSibling.hidden));
    }));
    const windowStatusElement = this.shadowRoot.querySelector(".window-status");
    windowStatusElement?.addEventListener("click", (event) => {
      event.stopPropagation();
      if (showToggle) this._setExpanded(!expanded);
    });
    windowStatusElement?.addEventListener("keydown", (event) => event.stopPropagation());
    if (restoreWindowFocus && showToggle) windowStatusElement?.focus({preventScroll:true});

    if (!remote) {
      const mainTap = this.shadowRoot.querySelector(".header.main-tap");
      mainTap?.addEventListener("click", (event) => {
        if (event.target?.closest?.(".window-status")) return;
        this._handleMainTap();
      });
      mainTap?.addEventListener("keydown", (event) => {
        if (event.target !== mainTap) return;
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          this._handleMainTap();
        }
      });
      this.shadowRoot.querySelectorAll("[data-entity]").forEach((element) => {
        element.addEventListener("click", (event) => {
          event.stopPropagation();
          this._dispatchMoreInfo(element.dataset.entity);
        });
      });
    }
  }


  _airingDateLabel(iso,hours) {
    const date = new Date(iso);
    if (!iso||!Number.isFinite(date.getTime())) return Number.isFinite(hours)&&hours>=0
      ?lbT(this._hass,"airing.last",{hours:lbNumberOptions(this._hass,2).format(hours)})
      :lbT(this._hass, "airing.none");
    const loc = lbLocale(this._hass);
    const dayParts = (d) => new Intl.DateTimeFormat("en-CA", { timeZone: lbDateOptions(this._hass, {}).timeZone, year: "numeric", month: "2-digit", day: "2-digit" }).format(d);
    // Use calendar dates in HA's configured time zone, not elapsed 24-hour blocks.
    const today = new Date();
    const dateKey = dayParts(date);
    const todayKey = dayParts(today);
    // Calendar dates (not UTC intervals) survive 23/25-hour DST days.
    const [year, month, localDay] = todayKey.split(/\D+/).map(Number);
    const calendarBack = (days) => {
      const d = new Date(Date.UTC(year, month - 1, localDay - days, 12));
      return new Intl.DateTimeFormat("en-CA", {timeZone: "UTC", year: "numeric", month: "2-digit", day: "2-digit"}).format(d);
    };
    const clock = new Intl.DateTimeFormat(loc, lbDateOptions(this._hass,{hour:"2-digit",minute:"2-digit"})).format(date);
    if (dateKey === todayKey) return lbT(this._hass, "airing.today", { time: clock });
    if (dateKey === calendarBack(1)) return lbT(this._hass, "airing.yesterday", { time: clock });
    if (dateKey === calendarBack(2)) return lbT(this._hass, "airing.day_before", { time: clock });
    const day = lbDateTime(this._hass, date, {year:"numeric",month:"2-digit",day:"2-digit"});
    return `${day}, ${clock}`;
  }

  _metricItems(a, tempUnit) {
    const unavailable = () => `<span class="lb-missing">${lbEscape(lbT(this._hass,"metric.unavailable"))}</span>`;
    // A configured but unresponsive contact is not proof of an open/closed
    // window. In particular, "open_minutes" may describe the LAST known
    // opening, not an opening which is still continuing right now.
    const windowContactMissing = lbWindowStatus(a, this._config?.remote_stale) === "unknown";

    const locValue = (value, unit = "", source = null) => {
      const n = this._fmt(value);
      return n === null ? unavailable() : this._metric(this._valueUnit(n, unit), source, lbT(this._hass, "history_open"));
    };
    const air = (side, choices, source) => {
      const found = lbAirValue(a, side, choices);
      if (!found) return unavailable();
      const text = found.index ? lbT(this._hass, "metric.index_value", {value: this._fmt(found.value)}) : this._valueUnit(this._fmt(found.value), found.unit);
      const origin = a[source];
      const result = this._metric(text, origin, lbT(this._hass, "history_open"))
        + (side === "outside" ? this._additionalAirReading(a, choices) : "");
      if (origin === "cams_air_quality_model") return lbSource(result, lbT(this._hass,"co2.source_model"));
      if (typeof origin === "string" && origin.startsWith("uba_station:")) {
        const [,code,name] = origin.split(":");
        return lbSource(result, ["UBA",code,name].filter(Boolean).join(" · "));
      }
      return result;
    };
    const rain = () => {
      const parts = [];
      const reading = (wet, source) => this._metric(lbT(this._hass, wet ? "metric.wet" : "metric.dry"),
        source, lbT(this._hass, "history_open"));
      const label = kind => ({
        local: lbT(this._hass, "metric.rain_sensor"), weather: lbT(this._hass, "weather_service"),
        dwd_radar: lbT(this._hass, "metric.radar"), dwd_station: "DWD",
        dwd_icon: "DWD ICON", open_meteo: "Open-Meteo",
      })[kind];
      const tagged = (value, kind) => label(kind)
        ? lbSource(value,label(kind)) : value;
      if ("rain_local" in a && a.rain_now_source !== "local") {
        parts.push(typeof a.rain_local === "boolean"
          ? tagged(reading(a.rain_local, a.source_rain_local), "local")
          : `<span class="lb-missing">${lbEscape(lbT(this._hass, "metric.rain_missing"))}</span>`);
      }
      if (typeof a.rain_now === "boolean") {
        parts.push(tagged(reading(a.rain_now, a.source_rain_outside), a.rain_now_source));
      }
      if (lbHasValue(a.rain_minutes_until)) {
        parts.push(tagged(locValue(a.rain_minutes_until, "min", a.source_rain_forecast), a.rain_forecast_source));
      }
      return parts.join(" · ") || unavailable();
    };
    const outdoorCo2 = () => {
      const source = a.source_outdoor_co2;
      const value = locValue(a.outdoor_co2_ppm, "ppm", source);
      if (this._fmt(a.outdoor_co2_ppm) === null) return value;
      let label;
      if (["cams_air_quality_model","cams_greenhouse_gas_model"].includes(source)) label = lbT(this._hass, "co2.source_model");
      else if (typeof source === "string" && /^(?:sensor|number|input_number)\./.test(source)) {
        label = lbT(this._hass, "co2.source_local");
      }
      return label ? lbSource(value,label) : value;
    };
    const values = {
      // Historical close time is not the current airing. Do not display
      // "yesterday" while the contact is still open, even after 48 hours.
      last_airing: windowContactMissing
        ? `<span class="lb-missing">${lbEscape(lbT(this._hass, "window_contact_unavailable"))}</span>`
        : a.has_window_contacts && a.window_open
        ? this._metric(
            this._openDuration(a.open_minutes)
              ? lbT(this._hass, "window.open_since", {duration: this._openDuration(a.open_minutes)})
              : lbT(this._hass, "window.open"),
            a.source_airing || a.source_last_airing,
            lbT(this._hass, "airing.open")
          )
        : this._metric(this._airingDateLabel(a.last_confirmed_airing,a.hours_since_last_airing), a.source_last_airing, lbT(this._hass, "airing.history")),
      target: a.target_temperature_fallback === true
        ? `<span class="lb-technical">${locValue(this._displayTemperature(a.target_temperature, tempUnit), tempUnit, null)}</span>`
        : locValue(this._displayTemperature(a.target_temperature, tempUnit), tempUnit, a.source_target_temperature),
      co2_delta: (a.co2_data_status&&a.co2_data_status!=="current")
        ||![a.co2_ppm,a.outdoor_co2_ppm,a.co2_difference].every(n=>lbHasValue(n)&&Number.isFinite(Number(n)))
        ? unavailable() : locValue(a.co2_difference,"ppm"),
      humidity_delta: locValue(a.absolute_humidity_difference, "g/m³", a.source_absolute_humidity_difference),
      // A configured contact in grace/unavailable is not a proven closed window.
      window_state: windowContactMissing
        ? `<span class="lb-missing">${lbEscape(lbT(this._hass, "window_contact_unavailable"))}</span>`
        : (a.window_open ? lbT(this._hass,"window.value_open") : lbT(this._hass,"window.value_closed")),
      temp_in: locValue(this._displayTemperature(a.temperature_inside,tempUnit),tempUnit,a.source_temperature_inside),
      temp_out: locValue(this._displayTemperature(a.temperature_outside,tempUnit),tempUnit,a.source_temperature_outside)+(a.outdoor_temperature_source==="weather_fallback"?lbSource("",this._fallbackSuffix("weather_fallback")):""),
      humidity_in: locValue(a.humidity_inside,"%",a.source_humidity_inside),
      humidity_out: locValue(a.humidity_outside,"%",a.source_humidity_outside)+(a.outdoor_humidity_source==="weather_fallback"?lbSource("",this._fallbackSuffix("weather_fallback")):""),
      absolute_in: locValue(a.absolute_humidity_inside,"g/m³",a.source_absolute_humidity_inside),
      absolute_out: locValue(a.absolute_humidity_outside,"g/m³",a.source_absolute_humidity_outside),
      co2_in: (a.has_co2 === true && this._fmt(a.co2_ppm,"ppm") === null)
        ? `<span class="lb-missing">${this._metric(lbT(this._hass,"co2.unavailable"),a.source_co2,lbT(this._hass,"co2.open"))}</span>`
        : this._fmt(a.co2_ppm,"ppm") === null ? unavailable()
        : this._metric(this._valueUnit(this._fmt(a.co2_ppm,"ppm"),"ppm"),
          a.source_co2,lbT(this._hass,"co2.history"))
          + (a.co2_status ? " · "+this._metric(this._co2Label(a.co2_status),a.source_co2_status,lbT(this._hass,"co2.status_history")) : "")
          + (a.co2_data_status === "grace" ? ` · <span class="lb-technical">${lbEscape(lbT(this._hass,"co2.grace"))}</span>` : ""),
      co2_out: outdoorCo2(),
      surface_temp: locValue(this._displayTemperature(a.surface_temperature,tempUnit),tempUnit,a.source_surface_temperature),
      surface_humidity: locValue(a.surface_relative_humidity,"%",a.source_surface_temperature),
      mold_risk: !lbHasValue(a.surface_temperature) || !lbHasValue(a.surface_relative_humidity)
        ? `<span class="lb-missing">${lbEscape(lbT(this._hass, "metric.not_assessable"))}</span>`
        : lbT(this._hass, a.mold_risk || a.mold_persistent ? "metric.yes" : "metric.no"),
      wind: locValue(a.wind_speed_kmh,"km/h",a.source_wind_outside),
      gust: locValue(a.wind_gust_kmh,"km/h",a.source_gust_outside),
      rain: rain(),
    };
    const airKeys = {
      pm25: [["pm2_5","µg/m³",false]], pm10: [["pm10","µg/m³",false]],
      voc: [["voc","µg/m³",false],["voc_parts","ppb",false],["voc_index","",true]],
      no2: [["no2","µg/m³",false],["no2_parts","ppb",false],["no2_index","",true]],
      o3: [["o3","µg/m³",false],["o3_parts","ppb",false]],
      formaldehyde: [["formaldehyde","mg/m³",false]],
    };
    for (const [key, choices] of Object.entries(airKeys)) {
      for (const [suffix, side] of [["in","inside"],["out","outside"]]) {
        values[`${key}_${suffix}`] = air(side, choices, `source_${key}_${side}`);
      }
    }
    for(const key of ["temp_out","humidity_out","co2_out","wind","gust"]){
      if(values[key])values[key]+=this._outsideFallback(a,key);
    }
    return values;
  }

  _outsideFallback(a,key){
    if(!a.outside_fallback?.includes(key))return "";
    const text=lbT(this._hass,"co2.source_local")+" · "+lbT(this._hass,"metric.unavailable");
    return ` · <span class="lb-technical">${lbEscape(text)}</span>`;
  }

  _additionalAirReading(a, choices) {
    // When the regional reading independently drives a warning, show both
    // real units. Only the local value links to the local history.
    const [base, unit] = choices[0];
    const replacement=a.air_quality_fallback?.[base==="pm2_5"?"pm25":base];
    if(replacement==="uba" || replacement==="cams"){
      const provider=replacement==="uba" ? "UBA" : lbT(this._hass,"co2.source_model");
      const missing=lbT(this._hass,"co2.source_local")+" · "+lbT(this._hass,"metric.unavailable");
      return ` · ${lbEscape(provider)} · <span class="lb-technical">${lbEscape(missing)}</span>`;
    }
    const extra = a.air_quality_background?.[base];
    if (!extra || a.air_quality_pollutant !== base || ["good","very_good","unknown"].includes(a.air_quality)) return "";
    const value = this._fmt(a.air_quality_values?.[base]);
    if (value === null) return "";
    const label = extra === "uba" ? "UBA" : lbT(this._hass, "co2.source_model");
    return " · " + lbEscape(label) + " " + this._valueUnit(value, unit);
  }

  _classicFacts(a, tempUnit, settings) {
    // Preserve the familiar grouped, single-column fact rows while allowing
    // visibility, icons, names and per-section ordering to be customized.
    // Only the explicit split layout may create separate inside/outside panels.
    const available = lbConfiguredFields(a);
    const values = this._metricItems(a,tempUnit);
    if (a.has_window_contacts && lbWindowStatus(a, this._config?.remote_stale) === "unknown") {
      values.last_airing = "—";
    }
    if (a.window_open&&this._openDuration(a.open_minutes)&&lbWindowStatus(a,this._config?.remote_stale)==="open"&&!settings.hidden?.includes("last_airing")) values.window_state=values.last_airing;
    const ordered = ["general", "inside", "outside"].flatMap(group =>
      lbFieldsInOrder(available, group, settings).filter(field => lbFieldVisible(field, settings)));
    const groups = [
      ["temperature", ["temp_in", "temp_out", "target"], "metric.temperature", "mdi:thermometer"],
      ["humidity", ["humidity_in", "humidity_out", "absolute_in", "absolute_out", "humidity_delta"], "metric.humidity", "mdi:water-percent"],
      ["co2", ["co2_in", "co2_out"], "metric.co2", "mdi:molecule-co2"],
      ["air", ["pm25_in", "pm25_out", "pm10_in", "pm10_out", "voc_in", "voc_out", "no2_in", "no2_out", "o3_out", "formaldehyde_in"], "metric.air_quality", "mdi:air-filter"],
    ];
    const emitted = new Set();
    const renderRow = (fields, heading = "", defaultIcon = null) => {
      if (!fields.length) return "";
      const icon = settings.icons?.[fields[0][0]] || defaultIcon || fields[0][2];
      const safeIcon = /^mdi:[a-z0-9-]+$/.test(icon) ? icon : fields[0][2];
      const pieces = fields.map(field => {
        const id = field[0];
        emitted.add(id);
        const name = settings.labels?.[id] || (field[1] === "general"
          ? lbFieldLabel(this._hass,id)
          : `${lbT(this._hass, "editor."+field[1])} ${lbFieldLabel(this._hass,id)}`);
        const measurement=values[id] ?? `<span class="lb-missing">${lbEscape(lbT(this._hass,"metric.unavailable"))}</span>`;
        const text=settings.value_first?measurement+" : "+this._escape(name):this._escape(name)+": "+measurement;
        return settings.highlight&&a.decision_metrics?.includes(id)?`<strong class="lb-emphasis">${text}</strong>`:text;
      });
      return `<div class="fact"><ha-icon icon="${safeIcon}"></ha-icon><span>${heading ? this._escape(heading)+": " : ""}${pieces.join(" · ")}</span></div>`;
    };
    const output = [];
    // Preserve the old groups when no order has been customized. Once a user
    // reorders a section, never let a fixed metric family silently override
    // that section's explicit order (including the general facts).
    const customOrder = group => Array.isArray(settings.order?.[group]) && settings.order[group].length > 0;
    const customGeneral = customOrder("general");
    if(a.window_open&&ordered.some(field=>field[0]==="window_state"))emitted.add("last_airing");
    const generalFields = ordered.filter(field => field[1] === "general"&&!emitted.has(field[0]));
    for (const field of generalFields.filter(field => customGeneral || !["target","humidity_delta"].includes(field[0]))) {
      output.push(renderRow([field]));
    }
    const sides = settings.sides?.join(",") === "outside,inside" ? ["outside", "inside"] : ["inside", "outside"];
    const sidesReordered = sides[0] !== "inside";
    if (!sidesReordered && !sides.some(customOrder)) {
      // No side order has changed: preserve the familiar grouped classic rows,
      // including when only the general facts are reordered.
      for (const [,ids,title,icon] of groups) {
        const fields = ordered.filter(field => ids.includes(field[0]) && !emitted.has(field[0]));
        if (fields.length) output.push(renderRow(fields, lbT(this._hass,title), icon));
      }
    } else {
      // The user's side order ALWAYS wins. Inside each side, follow its own
      // saved field order independently. Merge adjacent fields of one metric
      // family only within that side, never across a side boundary.
      const sideFields = sides.flatMap(side => lbFieldsInOrder(available, side, settings)
        .filter(field => lbFieldVisible(field, settings)));
      const groupFor = field => groups.find(([,ids]) => ids.includes(field[0]));
      let run = [], currentGroup = null;
      const flush = () => {
        if (!run.length) return;
        const group = currentGroup;
        // When General itself has not been reordered, keep target and delta
        // with the first matching metric row, as in the original classic card.
        if (group && !customGeneral) {
          const extraId = group[0] === "temperature" ? "target" : group[0] === "humidity" ? "humidity_delta" : null;
          const extra = extraId && generalFields.find(field => field[0] === extraId && !emitted.has(extraId));
          if (extra) run.push(extra);
        }
        output.push(renderRow(run, group ? lbT(this._hass,group[2]) : "", group?.[3]));
        run = [];
      };
      for (const field of sideFields) {
        const group = groupFor(field);
        // Standalone measurements must never get joined into an unrelated row.
        if (run.length && (field[1] !== run[0][1] || !group || !currentGroup || group[0] !== currentGroup[0])) flush();
        run.push(field);
        currentGroup = group || null;
      }
      flush();
    }
    for (const field of ordered) {
      if (!emitted.has(field[0])) output.push(renderRow([field]));
    }
    const density = ["compact","normal","detailed"].includes(settings.density) ? settings.density : "normal";
    return `<div class="lb-classic lb-${density}">${output.join("")}</div>`;
  }

  _customFacts(a, tempUnit, settings) {
    const available = lbConfiguredFields(a);
    const values = this._metricItems(a,tempUnit);
    if (a.has_window_contacts && lbWindowStatus(a, this._config?.remote_stale) === "unknown") {
      values.last_airing = "—";
    }
    const sideOrder = settings.sides?.join(",") === "outside,inside" ? ["outside","inside"] : ["inside","outside"];
    const density = ["compact","normal","detailed"].includes(settings.density) ? settings.density : "normal";
    const renderField = (field) => {
      const [key, , defaultIcon] = field;
      const label = String(settings.labels?.[key] || lbFieldLabel(this._hass, key));
      const icon = String(settings.icons?.[key] || defaultIcon);
      // Only trusted MDI names are allowed to become element attributes.
      const safeIcon = /^mdi:[a-z0-9-]+$/.test(icon) ? icon : defaultIcon;
      const visibleLabel = this._escape(label);
      const title=`<span class="lb-field-label">${visibleLabel}</span>`;
      const reading=`<span class="lb-field-value">${values[key] ?? `<span class="lb-missing">${lbEscape(lbT(this._hass, "metric.unavailable"))}</span>`}</span>`;
      const important=settings.highlight&&a.decision_metrics?.includes(key);
      return `<div class="lb-field"><ha-icon icon="${safeIcon}"></ha-icon><span class="lb-field-copy${important?" lb-emphasis":""}${settings.value_first?" lb-reverse":""}">${settings.value_first?reading+title:title+reading}</span></div>`;
    };
    const fields = (group) => lbFieldsInOrder(available, group, settings).filter((f) => lbFieldVisible(f, settings));
    if (a.window_open&&this._openDuration(a.open_minutes)&&lbWindowStatus(a,this._config?.remote_stale)==="open"&&!settings.hidden?.includes("last_airing")) values.window_state=values.last_airing;
    const generic = fields("general");
    if(a.window_open&&generic.some(field=>field[0]==="window_state")){
      const duplicate=generic.findIndex(field=>field[0]==="last_airing");
      if(duplicate>=0)generic.splice(duplicate,1);
    }
    const general = generic.length ? `<div class="lb-general">${generic.map(renderField).join("")}</div>` : "";
    const panels = sideOrder.map((side) => {
      const items = fields(side);
      return items.length ? `<section class="lb-side"><h4>${lbEscape(lbT(this._hass, "editor."+side))}</h4>${items.map(renderField).join("")}</section>` : "";
    }).filter(Boolean);
    const split = settings.layout === "split" && panels.length > 1;
    return `<div class="lb-custom ${split ? "lb-split" : ""} lb-${density}">${general}${panels.length ? `<div class="lb-sides">${panels.join("")}</div>` : ""}</div>`;
  }

  _escape(value) {
    return lbEscape(value);
  }
}

if (!customElements.get("lueftungsberater-card")) {
  customElements.define("lueftungsberater-card", LueftungsberaterCard);
}

window.customCards = window.customCards || [];
if (!window.customCards.some((card) => card.type === "lueftungsberater-card")) {
  window.customCards.push({
    type: "lueftungsberater-card",
    get name() { return lbPicker("picker.room.name"); },
    get description() { return lbPicker("picker.room.description"); },
    preview: false,
    getEntitySuggestion: (hass, entityId) => {
      const stateObj = hass.states[entityId];
      if (!stateObj || stateObj.attributes.status === undefined || stateObj.attributes.reason === undefined) return null;
      return { config: { type: "custom:lueftungsberater-card", entity: entityId } };
    },
  });
}

// Load remote groups once and refresh on entry changes. Local dashboards need no polling.
function lbStopRemoteEntryWatch(card) {
  card._remoteWatchGeneration = (card._remoteWatchGeneration || 0) + 1;
  if (typeof card._remoteUnsubscribe === "function") card._remoteUnsubscribe();
  card._remoteUnsubscribe = null;
  card._remoteWatchPending = false;
  card._remoteWatchConnection = null;
}

function lbEnsureRemoteEntryWatch(card) {
  if (!card.isConnected) return;
  const connection = card._hass?.connection;
  if (card._remoteWatchConnection !== connection) {
    lbStopRemoteEntryWatch(card);
    card._remoteWatchConnection = connection;
  }
  if (card._remoteUnsubscribe || card._remoteWatchPending ||
      typeof connection?.subscribeMessage !== "function") return;
  const generation = card._remoteWatchGeneration;
  card._remoteWatchPending = true;
  Promise.resolve().then(() => connection.subscribeMessage((changes) => {
    if (!card.isConnected || !Array.isArray(changes)) return;
    if (changes.some(({ type, entry } = {}) => type != null && entry?.domain === "lueftungsberater")) {
      card._fetchRemote();
    }
  }, { type: "config_entries/subscribe" })).then((unsubscribe) => {
    if (generation !== card._remoteWatchGeneration || !card.isConnected) {
      if (typeof unsubscribe === "function") unsubscribe();
      return;
    }
    card._remoteUnsubscribe = unsubscribe;
  }).catch(() => {
    // On older HA versions, ordinary navigation/reconnection still discovers
    // remote peers. Do not replace the failed subscription with local polling.
  }).finally(() => {
    if (generation === card._remoteWatchGeneration) card._remoteWatchPending = false;
  });
}

class LueftungsberaterOverviewCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._remoteGroups = [];
    this._remoteFetchBusy = false;
    this._remoteRefreshPending = false;
    this._remoteNeedsDiscovery = true;
    this._remoteTimer = null;
    this._remoteWatchConnection = null;
    this._remoteWatchGeneration = 0;
    this._remoteWatchPending = false;
    this._remoteUnsubscribe = null;
    this._dialog = null;
    this._dialogMode = null;
    this._dialogGroupId = null;
    this._openRoomRef = null;
    this._popupCard = null;
    this._dialogLocation = null;
    this._localRenderSignature = null;
    this._localAdvisorIds = null;
    this._advisorDiscoveryTimer = null;
    this._advisorDiscoveryDue = 0;
    this._localizedRenderScheduled = false;
    this._remoteEpoch = 0;
    this._remoteFailures = 0;
    this._remoteLastRead = null;
    this._remoteExpiryTimer = null;
    this._handleNavigation = () => this._destroyDialog();
    this._handleResume = () => {
      if (document.hidden) return;
      this._expireRemoteView();
      this._scheduleRemoteExpiry();
      const elapsed = globalThis.performance?.now() - this._remoteStarted;
      // Preserve the polling interval on clock jumps. Resume an overdue read immediately.
      if (this.isConnected && this._remoteGroups.length && elapsed >= 30000 &&
          (this._remoteReadFailed || this._remoteFetchBusy)) {
        if (this._remoteFetchBusy) this._invalidateRemoteRead();
        clearInterval(this._remoteTimer);
        this._remoteTimer = null;
        this._ensureRemoteTimer();
        this._fetchRemote();
      }
    };
  }

  connectedCallback() {
    lbEnsureRemoteEntryWatch(this);
    this._ensureRemoteTimer();
    if (this._hass && (this._remoteReadFailed || this._remoteExpired() || this._remoteGroupExpired())) {
      this._renderOverview();
      this._refreshRemoteDialog();
    }
    if (this._hass && this._remoteNeedsDiscovery) this._fetchRemote();
    document.addEventListener?.("visibilitychange", this._handleResume);
    window.addEventListener("pageshow", this._handleResume);
    window.addEventListener("location-changed", this._handleNavigation);
    window.addEventListener("popstate", this._handleNavigation);
  }

  disconnectedCallback() {
    this._remoteNeedsDiscovery = true;
    lbStopRemoteEntryWatch(this);
    if (this._remoteTimer) clearInterval(this._remoteTimer);
    this._remoteTimer = null;
    this._invalidateRemoteRead();
    if (this._advisorDiscoveryTimer) clearTimeout(this._advisorDiscoveryTimer);
    this._advisorDiscoveryTimer = null;
    document.removeEventListener?.("visibilitychange", this._handleResume);
    window.removeEventListener("pageshow", this._handleResume);
    window.removeEventListener("location-changed", this._handleNavigation);
    window.removeEventListener("popstate", this._handleNavigation);
    this._destroyDialog();
  }

  setConfig(config) {
    this._config = { ...config };
    if (this._config.entities !== undefined && !Array.isArray(this._config.entities)) {
      throw new Error(lbT(this._hass, "overview.invalid_entities"));
    }
    this._ensureShell();
    this._renderOverview();
  }

  _discoverLocalAdvisors(hass) {
    const states = hass?.states || {};
    // HA can strip all integration attributes when a state goes unavailable.
    // Retain names only while this exact entity still exists in hass.states.
    const names = new Map();
    for(const obj of Object.values(states)){
      if(!obj)continue;
      const id=obj.entity_id;
      if(this._isAdvisorEntity(obj)){
        const {instance_id,instance_name,room_name,friendly_name}=obj.attributes;
        names.set(id,{instance_id,instance_name,room_name,friendly_name});
      }else if(["unavailable","unknown"].includes(obj.state)&&this._advisorNames?.has(id)){
        // Without confirmed group identity a cold entry must not bypass
        // hidden_rooms/hidden_groups or create an artificial installation.
        names.set(id,this._advisorNames.get(id));
      }
    }
    this._advisorNames=names;
    this._localAdvisorIds=Array.from(names.keys()).sort();
    this._advisorDiscoveryDue = Date.now() + 2000;
  }

  _scheduleAdvisorDiscovery() {
    if (this._advisorDiscoveryTimer || !this._hass || !this._localAdvisorIds) return;
    const delay = Math.max(0, this._advisorDiscoveryDue - Date.now());
    this._advisorDiscoveryTimer = setTimeout(() => {
      this._advisorDiscoveryTimer = null;
      if (!this._hass) return;
      const signature = this._localSignatureFor(this._hass, true);
      if (signature === this._localRenderSignature) return;
      this._localRenderSignature = signature;
      this._renderOverview();
      if (this._dialogMode === "instance") this._refreshRemoteDialog();
    }, delay);
  }

  _localSignatureFor(hass, forceDiscovery = false) {
    if (!hass) return "none";
    const states = hass.states || {};
    const now = Date.now();
    let needsDiscovery = forceDiscovery || !Array.isArray(this._localAdvisorIds) || now >= this._advisorDiscoveryDue;

    if (!needsDiscovery) {
      // Known advisors are cheap to validate on every update. A removed or
      // downgraded advisor triggers an immediate full discovery; discovering a
      // brand-new advisor is bounded to at most two seconds by the timer below.
      needsDiscovery = this._localAdvisorIds.some(id => !this._isAdvisorEntity(states[id])
        && !(["unavailable","unknown"].includes(states[id]?.state) && this._advisorNames?.has(id)))
        || (this._config?.entities||[]).some(id=>!this._advisorNames?.has(id)&&this._isAdvisorEntity(states[id]));
    }

    if (needsDiscovery) this._discoverLocalAdvisors(hass);
    else this._scheduleAdvisorDiscovery();

    const advisors = (this._localAdvisorIds || []).map((entityId) => {
      const stateObj = states[entityId];
      if(this._isAdvisorEntity(stateObj)){
        const {instance_id,instance_name,room_name,friendly_name}=stateObj.attributes;
        this._advisorNames.set(entityId,{instance_id,instance_name,room_name,friendly_name});
      }
      const icon=lbDisplaySettings(this._config).area_icons?lbArea(hass,{entityId}):"";
      return `${entityId}:${stateObj?.state || ""}:${stateObj?.last_updated || ""}:${stateObj?.attributes?.room_name||""}:${stateObj?.attributes?.instance_id||""}:${icon}`;
    });
    const waiting=(this._config?.entities||[]).filter(id=>!this._advisorNames?.has(id))
      .map(id=>[id,states[id]?.state,states[id]?.attributes?.friendly_name]);
    return `${lbProfileSignature(hass)}|${hass.connected}|${advisors.join("|")}|${JSON.stringify(waiting)}`;
  }

  set hass(hass) {
    lbWatchLanguage(this, hass);
    if (this._dialog && this._dialogLocation && window.location.pathname !== this._dialogLocation) {
      this._destroyDialog();
    }
    const first = !this._hass;
    const online = hass.connected !== false;
    const linkChanged = !first && this._remoteOnline !== online;
    const reconnect = linkChanged && online;
    this._remoteOnline = online;
    const connectionChanged = Boolean(this._remoteWatchConnection &&
      this._remoteWatchConnection !== hass.connection);
    if (linkChanged || connectionChanged) {
      this._invalidateRemoteRead();
      this._localRenderSignature = null;
    }
    const signature = this._localSignatureFor(hass);
    this._hass = hass;
    this._ensureShell();
    if (signature !== this._localRenderSignature) {
      this._localRenderSignature = signature;
      this._renderOverview();
      if (this._dialogMode === "instance") this._refreshRemoteDialog();
    }

    if (this._popupCard && this._openRoomRef?.remote && (hass.connected === false || reconnect || connectionChanged)) {
      this._refreshRemoteDialog();
    }
    if (this._popupCard && !this._openRoomRef?.remote) {
      const id=this._openRoomRef?.roomKey;
      const row=hass.states?.[id];
      const known=this._isAdvisorEntity(row);
      const reassigned=row&&!known&&!["unknown","unavailable"].includes(row.state);
      const moved=known&&row.attributes.instance_id&&this._openRoomRef.groupId!==`local:${row.attributes.instance_id}`;
      if(id&&hass.connected!==false&&hass.states&&((!row&&!hass.entities?.[id])||reassigned||moved)){
        this._closeDialog();
      }else{
        if(known&&hass.connected!==false){
          const name=this._roomName(row);
          if(name!==this._openRoomRef.name){
            this._openRoomRef.name=name;
            this._setDialogHeader(name,this._openRoomRef.canBack);
            this._popupCard.setConfig({...this._popupCard._config,name});
          }
        }
        this._popupCard.hass = hass;
      }
    }

    if (first || connectionChanged || reconnect) this._fetchRemote();
    lbEnsureRemoteEntryWatch(this);
    this._ensureRemoteTimer();
  }

  getCardSize() {
    const groups = this._groups();
    if (groups.length > 1) return Math.max(2, groups.length + 1);
    return Math.max(1, groups[0]?.rooms?.length || 1);
  }

  static getConfigElement() {
    return document.createElement("lueftungsberater-overview-card-editor");
  }

  static getStubConfig() {
    return {};
  }

  _ensureRemoteTimer() {
    // Successful empty discovery requires no further polling.
    if (!this.isConnected || !this._remoteGroups.length || this._hass?.connected === false) {
      if (this._remoteTimer) clearInterval(this._remoteTimer);
      this._remoteTimer = null;
      return;
    }
    if (!this._remoteTimer) this._remoteTimer = setInterval(() => {
      this._expireRemoteView();
      return this._fetchRemote();
    }, 30000);
  }

  _scheduleRemoteExpiry() {
    clearTimeout(this._remoteExpiryTimer);
    this._remoteExpiryTimer = null;
    if (!this.isConnected || this._remoteReadFailed || this._remoteLastRead == null) return;
    const elapsed = Date.now() - this._remoteLastRead;
    let delay = Infinity;
    for (const group of this._remoteGroups) {
      if (group.cached || !Number.isFinite(group.snapshot_age) || group.snapshot_age < 0) continue;
      const left = 90000 - elapsed - group.snapshot_age * 1000;
      if (left > 0) delay = Math.min(delay, left);
    }
    if (!Number.isFinite(delay) || elapsed < 0) return;
    this._remoteExpiryTimer = setTimeout(() => {
      this._expireRemoteView();
      this._scheduleRemoteExpiry();
    }, Math.ceil(delay));
  }

  _invalidateRemoteRead() {
    clearTimeout(this._remoteExpiryTimer);
    this._remoteExpiryTimer = null;
    this._remoteEpoch++;
    this._remoteReadFailed = true;
    this._remoteFetchBusy = false;
    this._remoteRefreshPending = false;
    this._remoteFailures = 0;
    clearTimeout(this._remoteRetry);
    this._remoteRetry = null;
  }

  _remoteExpired(age = 0) {
    if (this._remoteLastRead == null) return false;
    const elapsed = Date.now() - this._remoteLastRead;
    return elapsed < 0 || !Number.isFinite(age) || age < 0 || elapsed + age * 1000 >= 90000;
  }

  _remoteGroupExpired() {
    return this._remoteGroups.some(group => !group.cached && this._remoteExpired(group.snapshot_age));
  }

  _expireRemoteView() {
    if (this._remoteReadFailed) return;
    if (this._remoteExpired()) this._remoteReadFailed = true;
    else if (!this._remoteGroupExpired()) return;
    this._renderOverview();
    this._refreshRemoteDialog();
  }

  async _fetchRemote() {
    if (!this._hass || this._hass.connected === false) return;
    this._remoteNeedsDiscovery = false;
    if (this._remoteFetchBusy) {
      this._remoteRefreshPending = true;
      return;
    }
    const epoch = this._remoteEpoch;
    const connection = this._hass.connection;
    const started = Date.now();
    this._remoteStarted = globalThis.performance?.now();
    this._remoteFetchBusy = true;
    clearTimeout(this._remoteRetry);
    this._remoteRetry = null;
    let timeout;
    try {
      const message = { type: "lueftungsberater/remote_overview" };
      const request = typeof this._hass.callWS === "function" ? this._hass.callWS(message)
        : this._hass.connection?.sendMessagePromise?.(message);
      if (!request) return;
      const result = await Promise.race([request, new Promise((_, reject) => {
        timeout = setTimeout(() => reject(new Error("Remote timeout")), 15000);
      })]);
      if (epoch !== this._remoteEpoch) return;
      const age = Date.now() - started;
      if (connection !== this._hass?.connection || this._hass?.connected === false ||
          age < 0 || age >= 15000 || globalThis.performance?.now() - this._remoteStarted >= 15000) {
        throw new Error("Expired remote overview");
      }
      if (!Array.isArray(result)) throw new Error("Invalid remote overview");
      this._remoteLastRead = Date.now();
      this._remoteReadFailed = false;
      this._remoteFailures = 0;
      this._remoteGroups = result.map(group => Number.isFinite(group?.snapshot_age)
        ? {...group, snapshot_age: group.snapshot_age + age / 1000} : group);
      this._ensureRemoteTimer();
      this._scheduleRemoteExpiry();
      this._renderOverview();
      this._refreshRemoteDialog();
    } catch (error) {
      if (epoch !== this._remoteEpoch) return;
      this._remoteReadFailed = true;
      this._scheduleRemoteExpiry();
      const denied = ["unauthorized","forbidden","permission_denied","not_admin","auth_invalid"]
        .includes(error?.code ?? error?.error?.code);
      if (denied) {
        this._remoteGroups = [];
        this._remoteRefreshPending = false;
        this._ensureRemoteTimer();
        if (this._openRoomRef?.remote) this._closeDialog();
      } else if (this.isConnected && !this._remoteGroups.length && this._remoteFailures < 3) {
        const delay = [5000,15000,30000][this._remoteFailures++];
        this._remoteRetry = setTimeout(() => this._fetchRemote(), delay);
      }
      this._renderOverview();
      this._refreshRemoteDialog();
    } finally {
      clearTimeout(timeout);
      if (epoch === this._remoteEpoch) {
        this._remoteFetchBusy = false;
        if (this._remoteRefreshPending) {
          this._remoteRefreshPending = false;
          if (this.isConnected) this._fetchRemote();
        }
      }
    }
  }

  _escape(value) {
    return lbEscape(value);
  }

  _isAdvisorEntity(stateObj) {
    if (!stateObj?.attributes) return false;
    const a = stateObj.attributes;
    return Boolean(
      stateObj.entity_id?.startsWith("sensor.") &&
      typeof a.status === "string" &&
      typeof a.mode === "string" &&
      typeof a.recommendation === "string" &&
      typeof a.reason === "string" &&
      (a.room_name !== undefined || a.absolute_humidity_inside !== undefined)
    );
  }

  _roomName(stateObj) {
    const a = stateObj.attributes || {};
    if (a.room_name) return String(a.room_name);
    const friendly = a.friendly_name || stateObj.entity_id;
    return String(friendly).replace(/^Lüftungsassistent\s*/i, "").replace(/\s*Lüftungsassistent$/i, "").trim() || friendly;
  }

  _statusMeta(status, displayMode = "ventilation") {
    if (status === "locked") return { rank: 5, cls: "locked", icon: "mdi:lock" };
    if (status === "unknown") return { rank: 2, cls: "yellow", icon: "mdi:help-circle-outline" };
    if (displayMode === "room_air") {
      if (status === "red") return { rank: 4, cls: "red", icon: "mdi:alert-circle-outline" };
      if (status === "orange") return { rank: 3, cls: "orange", icon: "mdi:alert-outline" };
      if (status === "yellow") return { rank: 2, cls: "yellow", icon: "mdi:information-outline" };
      return { rank: 1, cls: "green", icon: "mdi:check-circle-outline" };
    }
    if (status === "red") return { rank: 4, cls: "red", icon: "mdi:window-closed-variant" };
    if (status === "orange") return { rank: 3, cls: "orange", icon: "mdi:window-closed-variant" };
    if (status === "yellow") return { rank: 2, cls: "yellow", icon: "mdi:window-open" };
    return { rank: 1, cls: "green", icon: "mdi:window-open-variant" };
  }

  _hiddenGroups() {
    return new Set(Array.isArray(this._config?.hidden_groups) ? this._config.hidden_groups : []);
  }

  _hiddenRooms(groupId) {
    const value = this._config?.hidden_rooms?.[groupId];
    return new Set(Array.isArray(value) ? value : []);
  }

  _ordered(items, order, getId) {
    const ids = Array.isArray(order) ? order : [];
    const position = new Map(ids.map((id, index) => [String(id), index]));
    return [...items].sort((a, b) => {
      const aId = String(getId(a));
      const bId = String(getId(b));
      const ai = position.has(aId) ? position.get(aId) : Number.MAX_SAFE_INTEGER;
      const bi = position.has(bId) ? position.get(bId) : Number.MAX_SAFE_INTEGER;
      if (ai !== bi) return ai - bi;
      return String(a.name || aId).localeCompare(String(b.name || bId), lbLocale(this._hass));
    });
  }

  _localizedTextsReady() {
    // Coalesce room callbacks from the same translation response.
    if (this._localizedRenderScheduled) return;
    this._localizedRenderScheduled = true;
    Promise.resolve().then(() => {
      this._localizedRenderScheduled = false;
      this._localRenderSignature = null;
      this._renderOverview();
      if (this._dialogMode === "instance") this._refreshRemoteDialog();
      if (this._openRoomRef?.remote) this._refreshRemoteDialog();
    });
  }

  _roomFromLocal(stateObj, index) {
    const a = stateObj.attributes || {};
    const stale = this._hass.connected===false || ["unavailable","unknown"].includes(stateObj.state);
    const meta = this._statusMeta(stale?"yellow":lbPerspectiveStatus(a), a.display_mode || "ventilation");
    const state = String(stateObj.state || "unknown");
    return {
      key: stateObj.entity_id,
      entityId: stateObj.entity_id,
      state,
      attributes: a,
      name: this._roomName(stateObj),
      status: stale?"yellow":lbPerspectiveStatus(a),
      cls: meta.cls,
      icon: meta.icon,
      rank: meta.rank,
      stale,
      recommendation: stale ? lbT(this._hass,state==="unknown"?"recommendation.unknown":"remote.offline") : (lbLocalizedEntityTexts(this._hass, a, () => {
        this._localizedTextsReady();
      })?.recommendation) || a.recommendation || lbT(this._hass, `recommendation.${state}`),
      windowOpen: lbWindowStatus(a, this._hass.connected === false || lbStaleRoomState(state, a)) === "open",
      remoteAccess: a.remote_access_active === true,
      remote: false,
      index,
    };
  }

  _localGroups() {
    if (!this._hass) return [];
    const explicit = Array.isArray(this._config?.entities) ? new Set(this._config.entities) : null;
    const groups = new Map();
    let index = 0;
    for (const raw of Object.values(this._hass.states)) {
      const known=["unavailable","unknown"].includes(raw?.state)&&this._advisorNames?.get(raw.entity_id);
      if (!known && !this._isAdvisorEntity(raw)) continue;
      const currentWindow=raw.state==="unknown" && raw.attributes?.window_data_status==="current"
        && typeof raw.attributes.window_open==="boolean" && this._isAdvisorEntity(raw);
      const stateObj=known && !currentWindow ? {...raw,attributes:known} : raw;
      if (explicit && !explicit.has(stateObj.entity_id)) continue;
      const a = stateObj.attributes || {};
      const instanceId = String(a.instance_id || "legacy-local");
      const instanceName = String(a.instance_name || lbT(this._hass, "assistant_name"));
      const groupId = `local:${instanceId}`;
      if (this._hiddenRooms(groupId).has(stateObj.entity_id)) continue;
      if (!groups.has(instanceId)) {
        groups.set(instanceId, {
          id: groupId,
          sourceId: instanceId,
          name: instanceName,
          available: true,
          remote: false,
          rooms: [],
        });
      }
      groups.get(instanceId).rooms.push(this._roomFromLocal(stateObj, index++));
    }
    for (const group of groups.values()) {
      group.rooms = this._ordered(
        group.rooms,
        this._config?.room_order?.[group.id],
        (room) => room.key
      );
      group.remoteAccessCount = group.rooms.filter((room) => room.remoteAccess).length;
    }
    return [...groups.values()];
  }

  _remoteRoomKey(group, room, index) {
    // Current peers export a stable subentry id; use it before the editable
    // room name so hide/order preferences survive renames. Name remains the
    // legacy fallback for old v0.6.10 peers without an id.
    const stable = room?.id ?? room?.name ?? room?.attributes?.room_name ?? index;
    return `${group.id}:room:${String(stable)}`;
  }

  _remoteRoom(group, room, index) {
    const source = room?.attributes && typeof room.attributes === "object" ? room.attributes : {};
    const attrs = (group.cached || room?.stale === true || group.available === false)
        && (source.has_window_contacts || typeof source.window_open === "boolean")
      ? {...source, window_data_status: "stale"} : source;
    const offline = Boolean(group.cached || room?.stale === true || group.available === false);
    const state = offline ? "unavailable" : String(room?.state || "unknown");
    const stale = offline || lbInvalidRemoteAdvice(state, attrs);
    const status = stale ? "yellow" : lbPerspectiveStatus(attrs);
    const meta = this._statusMeta(status, attrs.display_mode || "ventilation");
    const legacyVentilationKey = lbLegacyVentilationRecommendation(attrs);
    const textAttributes = legacyVentilationKey
      ? { ...attrs, recommendation_key: legacyVentilationKey } : attrs;
    const name = String(room?.name || attrs.room_name || attrs.friendly_name || `${lbT(this._hass, "overview.room")} ${index + 1}`);
    return {
      key: this._remoteRoomKey(group, room, index),
      stale, state, offline, unreachable: group.available===false||room?.state==="unavailable"&&!group.cached,
      attributes: attrs,
      name,
      status,
      cls: meta.cls,
      icon: meta.icon,
      rank: meta.rank,
      recommendation: (() => {
        if (stale) return lbT(this._hass,state==="unknown"?"recommendation.unknown":"remote.offline");
        const translated = lbLocalizedEntityTexts(this._hass, textAttributes, () => {
          this._localizedTextsReady();
        })?.recommendation;
        // The former v0.12.0 schema exposed a room closing text in this
        // ventilation overview. Use its separately preserved native key.
        if (legacyVentilationKey) return lbValue(this._hass, `recommendation.${legacyVentilationKey}`)
          || lbT(this._hass, "recommendation.unknown");
        return translated || attrs.recommendation || lbT(this._hass, `recommendation.${state}`);
      })(),
      windowOpen: lbWindowStatus(attrs, lbStaleRoomState(state, attrs)) === "open",
      remoteAccess: false,
      remote: true,
      index,
    };
  }

  _normalizedRemoteGroups() {
    return (this._remoteGroups || []).map((rawGroup) => {
      const group = {
        id: String(rawGroup.id),
        name: String(rawGroup.name || lbT(this._hass, "assistant_name")),
        available: rawGroup.available !== false,
        cached: rawGroup.cached === true || this._remoteReadFailed || this._remoteExpired(rawGroup.snapshot_age) || this._hass.connected === false,
        remote: true,
        rooms: [],
      };
      const hidden = this._hiddenRooms(group.id);
      const rawRooms = Array.isArray(rawGroup.rooms) ? rawGroup.rooms : [];
      group.rooms = rawRooms
        .map((room, index) => this._remoteRoom(group, room, index))
        .filter((room) => !hidden.has(room.key));
      group.rooms = this._ordered(
        group.rooms,
        this._config?.room_order?.[group.id],
        (room) => room.key
      );
      return group;
    });
  }

  _groups() {
    const hidden = this._hiddenGroups();
    const groups = [...this._localGroups(), ...this._normalizedRemoteGroups()]
      .filter((group) => !hidden.has(group.id))
      .filter((group) => !group.available || group.rooms.length > 0);
    if(lbDisplaySettings(this._config).priority){
      for(const group of groups)group.rooms.sort((a,b)=>lbRank(b)-lbRank(a));
    }
    return this._ordered(groups, this._config?.group_order, (group) => group.id);
  }

  _groupClass(group) {
    if (!group.available) return "unavailable";
    if (!group.remote && this._hass?.connected===false) return "yellow";
    if (group.rooms.some((room) => room.status === "locked")) return "locked";
    if (group.rooms.some((room) => room.status === "red")) return "red";
    if (group.rooms.some((room) => room.status === "orange")) return "orange";
    if (group.rooms.some((room) => room.status === "yellow")) return "yellow";
    return "green";
  }

  _summary(group){
    if(!lbDisplaySettings(this._config).summary||!group.available)return "";
    const counts=new Map();
    for(const room of group.rooms){
      const rank=lbRank(room);
      const key=rank>=6?"protect":rank>=4?"act":rank===3?"watch":rank===1?"rest":"uncertain";
      counts.set(key,(counts.get(key)||0)+1);
    }
    return `<span class="lb-summary">${["protect","act","watch","rest","uncertain"].filter(key=>counts.has(key)).map(key=>`<span>${counts.get(key)} · ${lbEscape(lbT(this._hass,"overview."+key))}</span>`).join("")}</span>`;
  }

  _offline(room){
    return room.unreachable===true||(!room.remote&&room.state==="unavailable");
  }

  _roomRow(room, groupId) {
    const badges = [];
    if (room.windowOpen) {
      badges.push(`<span class="badge"><ha-icon icon="mdi:window-open-variant"></ha-icon>${lbEscape(lbT(this._hass, "overview.open"))}</span>`);
    }
    if (room.remoteAccess) {
      badges.push(`<span class="badge remote"><ha-icon icon="mdi:lan-connect"></ha-icon>${lbEscape(lbT(this._hass, "overview.remote_used"))}</span>`);
    }
    const badge = `<span class="room-badges">${badges.join("")}</span>`;
    return `
      <button type="button" class="room-row ${room.cls}" data-room-key="${this._escape(room.key)}" data-group-id="${this._escape(groupId)}" ${this._offline(room)?"disabled":""}>
        <ha-icon class="status-icon" icon="${room.icon}"></ha-icon>
        <span class="room-line"><strong>${lbDisplaySettings(this._config).area_icons?lbArea(this._hass,room):""}${this._escape(room.name)}</strong><span class="separator"> · </span><span${room.stale || (["unknown","unavailable"].includes(room.state) || room.attributes?.reason_key === "incomplete_data" || room.attributes?.recommendation_key === "window_state_unknown") && !room.attributes?.safety_lock ? ' class="lb-technical"' : ""}>${this._escape(this._offline(room)?lbT(this._hass,"overview.not_reachable"):room.recommendation)}</span>${!room.stale && !this._offline(room) && lbWarningUncertain(room.attributes) ? `<br><small class="lb-technical">${lbEscape(lbT(this._hass, "warning.impact_uncertain_detail"))}</small>` : ""}</span>
        ${badge}
        <ha-icon class="chevron" icon="mdi:chevron-right"></ha-icon>
      </button>`;
  }

  _groupRow(group) {
    const cls = this._groupClass(group);
    const count = group.rooms.length;
    let secondary = !group.available
      ? lbT(this._hass, "overview.not_reachable")
      : `${count} ${lbT(this._hass, count === 1 ? "overview.room" : "overview.rooms")}`;
    if (!group.remote && group.remoteAccessCount > 0) {
      secondary += ` · ${lbT(this._hass, "overview.remote_rooms", { count: group.remoteAccessCount })}`;
    }
    const disconnected=!group.remote&&this._hass?.connected===false;
    if(disconnected)secondary=lbT(this._hass,"remote.offline");
    const disabled = !group.available || !count;
    return `
      <button type="button" class="group-row ${cls}" data-group-open="${this._escape(group.id)}" ${disabled ? "disabled" : ""}>
        <ha-icon class="group-icon" icon="${group.remote ? "mdi:lan-connect" : "mdi:home-outline"}"></ha-icon>
        <span class="group-copy"><strong>${this._escape(group.name)}</strong><small${disconnected?' class="lb-technical"':""}>${this._escape(secondary)}</small>${this._summary(group)}</span>
        ${disabled ? "" : '<ha-icon class="chevron" icon="mdi:chevron-right"></ha-icon>'}
      </button>`;
  }

  _ensureShell() {
    if (!this.shadowRoot || this.shadowRoot.querySelector("#overview")) return;
    this.shadowRoot.innerHTML = `
      <style>
        :host { --lb-green: var(--success-color, #43a047); --lb-yellow: #f9c74f; --lb-orange: #f57c00; --lb-red: var(--error-color, #db4437); --lb-lock: #111; display: block; }
        ha-card { overflow: hidden; padding: 0; }
        .lb-summary{display:flex;flex-wrap:wrap;gap:calc(6px * var(--lb-space,1)) calc(12px * var(--lb-space,1));padding:calc(8px * var(--lb-space,1)) 0;font-size:calc(13px * var(--lb-font,1));font-weight:400}
        .overview-content>.lb-summary{padding:calc(10px * var(--lb-space,1)) calc(12px * var(--lb-space,1))}
        .room-row:disabled{cursor:default}
        .room-row:disabled .chevron{visibility:hidden}
        .lb-area{--mdc-icon-size:calc(18px * var(--lb-icon,1));vertical-align:middle}
        #overview, .dialog-body { container-type: inline-size; }
        .overview-title { overflow-wrap: anywhere; padding: calc(12px * var(--lb-space,1)) calc(16px * var(--lb-space,1)) calc(9px * var(--lb-space,1)); color: var(--primary-text-color); font-size: calc(17px * var(--lb-font,1)); font-weight: 700; border-bottom: 1px solid var(--divider-color); }
        .room-row, .group-row { --row-accent: var(--lb-green); appearance: none; width: 100%; min-width: 0; border: 0; border-top: 1px solid var(--divider-color); border-left: 4px solid var(--row-accent); background: transparent; color: var(--primary-text-color); font: inherit; text-align: left; cursor: pointer; -webkit-tap-highlight-color: transparent; }
        .room-row:first-child, .group-row:first-child { border-top: 0; }
        .room-row.yellow, .group-row.yellow { --row-accent: var(--lb-yellow); }
        .room-row.orange, .group-row.orange { --row-accent: var(--lb-orange); }
        .room-row.red, .group-row.red { --row-accent: var(--lb-red); }
        .room-row.locked, .group-row.locked { --row-accent: var(--lb-lock); background: #fff; color: #111; box-shadow: inset 0 0 0 1px #111; }
        .room-row.locked .room-line, .room-row.locked .room-line strong, .group-row.locked .group-copy, .group-row.locked .group-copy strong, .group-row.locked .group-copy small { color: #111; }
        .group-row.unavailable { --row-accent: var(--secondary-text-color); opacity: .75; cursor: default; }
        .room-row { display: grid; grid-template-columns: calc(27px * var(--lb-icon,1)) minmax(0, 1fr) minmax(0, max-content) calc(22px * var(--lb-icon,1)); gap: calc(8px * var(--lb-space,1)); align-items: center; min-height: 48px; padding: calc(9px * var(--lb-space,1)) calc(10px * var(--lb-space,1)) calc(9px * var(--lb-space,1)) calc(12px * var(--lb-space,1)); }
        .group-row { display: grid; grid-template-columns: calc(34px * var(--lb-icon,1)) minmax(0, 1fr) calc(22px * var(--lb-icon,1)); gap: calc(9px * var(--lb-space,1)); align-items: center; min-height: 56px; padding: calc(10px * var(--lb-space,1)) calc(12px * var(--lb-space,1)); }
        .room-row:not(:disabled):hover, .room-row:focus-visible, .group-row:not(:disabled):hover, .group-row:focus-visible { background: color-mix(in srgb, var(--row-accent) 7%, transparent); outline: none; }
        .status-icon { --mdc-icon-size: calc(22px * var(--lb-icon,1)); color: var(--row-accent); }
        .group-icon { --mdc-icon-size: calc(25px * var(--lb-icon,1)); color: var(--row-accent); }
        .room-line { font-size:calc(14px * var(--lb-font,1)); min-width: 0; line-height: 1.3; overflow-wrap: anywhere; }
        .room-line strong { font-weight: 700; }
        .separator { color: var(--secondary-text-color); }
        .room-badges { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: calc(3px * var(--lb-space,1)); min-width: 0; max-width: 9em; }
        .room-row .room-badges .badge { box-sizing: border-box; max-width: 100%; margin: 0; white-space: normal; overflow-wrap: anywhere; }
        .badge { display: inline-flex; align-items: center; gap: calc(3px * var(--lb-space,1)); padding: calc(2px * var(--lb-space,1)) calc(6px * var(--lb-space,1)); margin-left: calc(4px * var(--lb-space,1)); border-radius: 999px; background: color-mix(in srgb, var(--primary-color) 12%, transparent); color: var(--primary-text-color); font-size: calc(10px * var(--lb-font,1)); font-weight: 600; white-space: nowrap; }
        .badge.remote { background: color-mix(in srgb, var(--info-color, #039be5) 12%, transparent); }
        .badge ha-icon { --mdc-icon-size: calc(13px * var(--lb-icon,1)); color: var(--primary-color); }
        .chevron { --mdc-icon-size: calc(21px * var(--lb-icon,1)); color: var(--secondary-text-color); }
        .group-copy { display: grid; min-width: 0; gap: calc(2px * var(--lb-space,1)); }
        .group-copy strong { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: calc(14px * var(--lb-font,1)); }
        .group-copy small { color: var(--secondary-text-color); font-size: calc(11px * var(--lb-font,1)); }
        .remote-note { display:flex; gap:calc(7px * var(--lb-space,1)); align-items:center; padding:calc(8px * var(--lb-space,1)) calc(12px * var(--lb-space,1)); font-size:calc(11px * var(--lb-font,1)); color:var(--secondary-text-color); border-bottom:1px solid var(--divider-color); }
        .remote-note ha-icon { --mdc-icon-size:calc(17px * var(--lb-icon,1)); color:var(--info-color, #039be5); }
        .empty { display: grid; grid-template-columns: calc(30px * var(--lb-icon,1)) minmax(0, 1fr); gap: calc(9px * var(--lb-space,1)); padding: calc(16px * var(--lb-space,1)); color: var(--secondary-text-color); }
        .empty strong { display: block; color: var(--primary-text-color); margin-bottom: calc(3px * var(--lb-space,1)); }
        .empty span { display: block; line-height: 1.4; font-size: calc(12px * var(--lb-font,1)); }
        dialog { box-sizing: border-box; width: min(94vw, 620px); max-height: min(88vh, 850px); margin: auto; padding: 0; border: 0; border-radius: var(--ha-card-border-radius, 12px); background: var(--ha-card-background, var(--card-background-color)); color: var(--primary-text-color); box-shadow: var(--ha-card-box-shadow, 0 8px 35px rgba(0,0,0,.35)); overflow: hidden; }
        dialog::backdrop { background: rgba(0,0,0,.48); }
        .dialog-shell { display: grid; grid-template-rows: auto minmax(0, 1fr); max-height: min(88vh, 850px); }
        .dialog-header { display: grid; grid-template-columns: calc(40px * var(--lb-icon,1)) minmax(0,1fr) calc(40px * var(--lb-icon,1)); align-items: center; min-height: 52px; border-bottom: 1px solid var(--divider-color); }
        .dialog-title { padding: 0 calc(8px * var(--lb-space,1)); text-align: center; font-size: calc(16px * var(--lb-font,1)); font-weight: 700; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
        .dialog-action { appearance: none; width: 40px; height: 40px; margin: calc(6px * var(--lb-space,1)); border: 0; border-radius: 50%; background: transparent; color: var(--primary-text-color); cursor: pointer; display: grid; place-items: center; }
        .dialog-action:hover, .dialog-action:focus-visible { background: color-mix(in srgb, var(--primary-text-color) 8%, transparent); outline: none; }
        ${LB_TECHNICAL_STYLE}
        .dialog-action.hidden { visibility: hidden; }
        .dialog-body { min-height: 0; overflow: auto; padding: 0; }
        .detail-wrap { padding: calc(12px * var(--lb-space,1)); }
        @media (max-width: 520px) { dialog { width: calc(100vw - 16px); max-height: calc(100vh - 32px); } .dialog-shell { max-height: calc(100vh - 32px); } .room-row { grid-template-columns: calc(25px * var(--lb-icon,1)) minmax(0,1fr) minmax(0,max-content) calc(20px * var(--lb-icon,1)); gap: calc(6px * var(--lb-space,1)); } }
        @container (max-width: 320px) {
          .room-row { grid-template-columns: calc(25px * var(--lb-icon,1)) minmax(0, 1fr) calc(20px * var(--lb-icon,1)); gap: calc(6px * var(--lb-space,1)); }
          .room-row .room-line { grid-column: 1 / -1; grid-row: 2; }
          .room-row .room-badges { max-width: 100%; }
          .room-row .badge { flex-wrap: wrap; }
          .room-row .chevron { grid-column: 3; grid-row: 1; }
          .group-copy strong { white-space: normal; overflow-wrap: anywhere; }
        }
      </style>
      <ha-card><div id="overview"></div></ha-card>`;
  }

  _renderOverview() {
    if (!this.shadowRoot || !this._hass || !this._config) return;
    this._ensureShell();
    this.shadowRoot.querySelector("ha-card")?.setAttribute?.("style",lbSizeStyle(lbDisplaySettings(this._config)));
    this._dialog?.setAttribute?.("style",lbSizeStyle(lbDisplaySettings(this._config)));
    const container = this.shadowRoot.querySelector("#overview");
    if (!container) return;
    const groups = this._groups();
    const title = String(this._config.title || "").trim();

    let content;
    if (!groups.length) {
      content = `<div class="empty"><ha-icon icon="mdi:home-search-outline"></ha-icon><div><strong>${lbEscape(lbT(this._hass, "overview.empty_title"))}</strong><span>${lbEscape(lbT(this._hass, "overview.empty_description"))}</span></div></div>`;
    } else if (groups.length === 1 && groups[0].available && groups[0].rooms.length) {
      const group = groups[0];
      const remoteNote = (!group.remote && group.remoteAccessCount > 0)
        ? `<div class="remote-note"><ha-icon icon="mdi:lan-connect"></ha-icon><span>${this._escape(lbT(this._hass, "overview.remote_rooms", { count: group.remoteAccessCount }))}</span></div>`
        : "";
      content = remoteNote + this._summary(group) + group.rooms.map((room) => this._roomRow(room, group.id)).join("");
    } else {
      content = groups.map((group) => this._groupRow(group)).join("");
    }

    const pending=(this._config.entities||[]).map(id=>this._hass.states[id]).filter(s=>
      s?.entity_id?.startsWith("sensor.") && !this._advisorNames?.has(s.entity_id)
      && ["unknown","unavailable"].includes(s.state) && !this._isAdvisorEntity(s));
    if(pending.length){
      const filtered=this._hiddenGroups().size || Object.values(this._config.hidden_rooms||{}).some(ids=>ids?.length);
      const notice=filtered
        ? `<div class="empty lb-technical">${lbEscape(lbT(this._hass,"overview.not_reachable"))}</div>`
        : pending.map(s=>this._roomRow({...this._roomFromLocal({...s,state:"unavailable",attributes:{
            friendly_name:s.attributes?.friendly_name}},0),unreachable:true},"")).join("");
      content=(groups.length ? content : "")+notice;
    }
    container.innerHTML = `${title ? `<div class="overview-title">${this._escape(title)}</div>` : ""}<div class="overview-content">${content}</div>`;
    container.querySelectorAll("[data-room-key]").forEach((element) => {
      element.addEventListener("click", () => this._showRoom(element.dataset.groupId, element.dataset.roomKey, false));
    });
    container.querySelectorAll("[data-group-open]").forEach((element) => {
      element.addEventListener("click", () => this._showInstanceRooms(element.dataset.groupOpen));
    });
  }

  _findGroup(groupId) {
    return this._groups().find((group) => group.id === groupId) || null;
  }

  _ensureDialog() {
    if (this._dialog?.isConnected) return this._dialog;
    const dialog = document.createElement("dialog");
    dialog.setAttribute?.("style",lbSizeStyle(lbDisplaySettings(this._config)));
    dialog.id = "lb-dialog";
    dialog.innerHTML = `
      <div class="dialog-shell">
        <div class="dialog-header">
          <button type="button" id="dialog-back" class="dialog-action hidden" aria-label="${lbEscape(lbT(this._hass, "overview.back"))}"><ha-icon icon="mdi:arrow-left"></ha-icon></button>
          <div id="dialog-title" class="dialog-title"></div>
          <button type="button" id="dialog-close" class="dialog-action" aria-label="${lbEscape(lbT(this._hass, "overview.close"))}"><ha-icon icon="mdi:close"></ha-icon></button>
        </div>
        <div id="dialog-body" class="dialog-body"></div>
      </div>`;
    this.shadowRoot.appendChild(dialog);
    this._dialog = dialog;

    dialog.querySelector("#dialog-close")?.addEventListener("click", () => this._closeDialog());
    dialog.querySelector("#dialog-back")?.addEventListener("click", () => this._showInstanceRooms(this._dialogGroupId));
    dialog.addEventListener("click", (event) => {
      if (event.target === dialog) this._closeDialog();
    });
    dialog.addEventListener("close", () => {
      if (this._dialog !== dialog) return;
      this._dialog = null;
      this._resetDialogState();
      dialog.remove();
    });
    return dialog;
  }

  _openDialog() {
    const dialog = this._ensureDialog();
    if (!dialog.open) {
      this._dialogLocation = window.location.pathname;
      if (typeof dialog.showModal === "function") dialog.showModal();
      else dialog.setAttribute("open", "");
    }
  }

  _closeDialog() {
    this._destroyDialog();
  }

  _destroyDialog() {
    const dialog = this._dialog;
    this._dialog = null;
    this._resetDialogState();
    if (!dialog) return;
    try {
      if (dialog.open && typeof dialog.close === "function") dialog.close();
    } catch (_err) {
      // Removing the freshly-created dialog below is sufficient as fallback.
    }
    dialog.removeAttribute("open");
    dialog.remove();
  }

  _resetDialogState() {
    this._destroyPopupCard();
    this._dialogMode = null;
    this._dialogGroupId = null;
    this._dialogRemote = false;
    this._openRoomRef = null;
    this._dialogLocation = null;
  }

  _destroyPopupCard() {
    if (this._popupCard?.remove) this._popupCard.remove();
    this._popupCard = null;
  }

  _setDialogHeader(title, canBack) {
    const dialog = this._ensureDialog();
    const titleNode = dialog.querySelector("#dialog-title");
    const back = dialog.querySelector("#dialog-back");
    if (titleNode) titleNode.textContent = title || "";
    if (back) {
      back.classList.toggle("hidden", !canBack);
      back.setAttribute("aria-label", lbT(this._hass, "overview.back"));
    }
    const close = dialog.querySelector("#dialog-close");
    if (close) close.setAttribute("aria-label", lbT(this._hass, "overview.close"));
  }

  _renderInstanceDialog(group) {
    const dialog = this._ensureDialog();
    const body = dialog.querySelector("#dialog-body");
    if (!body) return;
    if (!group.available) {
      body.innerHTML = `<div class="remote-note"><span class="lb-technical">${lbEscape(lbT(this._hass, "overview.not_reachable"))}</span></div>`;
      return;
    }
    body.innerHTML = group.rooms.map((room) => this._roomRow(room, group.id)).join("");
    body.querySelectorAll("[data-room-key]").forEach((element) => {
      element.addEventListener("click", () => this._showRoom(element.dataset.groupId, element.dataset.roomKey, true));
    });
  }

  _showInstanceRooms(groupId) {
    const group = this._findGroup(groupId);
    if (!group || !group.available || !group.rooms.length) return;
    this._destroyPopupCard();
    this._dialogMode = "instance";
    this._dialogRemote = Boolean(group.remote);
    this._dialogGroupId = group.id;
    this._openRoomRef = null;
    this._setDialogHeader(group.name, false);
    this._renderInstanceDialog(group);
    this._openDialog();
  }

  _showRoom(groupId, roomKey, canBack) {
    const group = this._findGroup(groupId);
    const room = group?.rooms?.find((candidate) => candidate.key === roomKey);
    if (!group || !room || !group.available || this._offline(room)) return;
    this._destroyPopupCard();
    this._dialogMode = "room";
    this._dialogGroupId = group.id;
    this._openRoomRef = { groupId: group.id, roomKey: room.key, name: room.name, remote: room.remote, canBack };
    this._setDialogHeader(room.name, canBack);
    const dialog = this._ensureDialog();
    const body = dialog.querySelector("#dialog-body");
    if (!body) return;
    body.innerHTML = '<div class="detail-wrap" id="detail-wrap"></div>';
    const wrap = body.querySelector("#detail-wrap");
    const card = document.createElement("lueftungsberater-card");
    const display = this._config.display_settings ? {display_settings: this._config.display_settings} : {};
    if (room.remote) {
      card.setConfig({ ...display, remote_stale: room.offline, remote_snapshot: { state: room.state, attributes: room.attributes }, name: room.name, force_expanded: true, storage_key: room.key });
    } else {
      card.setConfig({ ...display, entity: room.entityId, name: room.name, force_expanded: true });
    }
    card.hass = this._hass;
    wrap.appendChild(card);
    this._popupCard = card;
    this._openDialog();
  }

  _refreshRemoteDialog() {
    if (this._dialogMode === "instance") {
      const matches = this._groups().filter(g => g.id === this._dialogGroupId &&
        Boolean(g.remote) === this._dialogRemote);
      const group = matches.length === 1 ? matches[0] : null;
      if (!group || (group.available && !group.rooms.length)) {
        this._closeDialog();
        return;
      }
      this._setDialogHeader(group.name, false);
      this._renderInstanceDialog(group);
      return;
    }

    if (!this._popupCard || !this._openRoomRef?.remote) return;
    const groups = this._groups().filter(g => g.remote && g.id === this._openRoomRef.groupId);
    const group = groups.length === 1 ? groups[0] : null;
    const matching=group?.rooms?.filter(candidate=>candidate.key===this._openRoomRef.roomKey);
    const room=matching?.length===1 ? matching[0] : null;
    // Only an authoritative inventory can withdraw a room. A connection
    // loss keeps the individual room dialog open, visibly marked stale.
    if (this._remoteLastRead && !this._remoteReadFailed && (!group || (group.available && !room))) {
      this._closeDialog();
      return;
    }
    if (!group?.available || !room) {
      this._popupCard.setConfig({ ...this._popupCard._config, remote_stale: true });
      this._popupCard.hass = this._hass;
      return;
    }
    if(this._remoteLastRead && !this._remoteReadFailed && room.name && this._openRoomRef.name!==room.name){
      this._openRoomRef.name=room.name;
      this._setDialogHeader(room.name,this._openRoomRef.canBack);
    }
    this._popupCard.setConfig({ ...this._popupCard._config, remote_stale: room.offline, remote_snapshot: { state: room.state, attributes: room.attributes }, name: room.name, force_expanded: true, storage_key: room.key });
    this._popupCard.hass = this._hass;
  }
}

if (!customElements.get("lueftungsberater-overview-card")) {
  customElements.define("lueftungsberater-overview-card", LueftungsberaterOverviewCard);
}

window.customCards = window.customCards || [];
if (!window.customCards.some((card) => card.type === "lueftungsberater-overview-card")) {
  window.customCards.push({
    type: "lueftungsberater-overview-card",
    get name() { return lbPicker("picker.overview.name"); },
    get description() { return lbPicker("picker.overview.description"); },
    preview: false,
  });
}

class LueftungsberaterCardEditor extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._hassSignature = null;
  }

  disconnectedCallback() {
    if (this._opacityFrame != null) cancelAnimationFrame(this._opacityFrame);
    this._opacityFrame = null;
  }

  setConfig(config) {
    if (this._config && JSON.stringify(this._config) === JSON.stringify(config)) return;
    if (this._config && lbOpacityOnly(this._config, config) && this.shadowRoot?.activeElement?.id === "background_opacity") {
      this._config = { ...config };
      return;
    }
    this._config = { ...config };
    this._render();
  }

  set hass(hass) {
    lbWatchLanguage(this, hass);
    const signature = this._signature(hass);
    this._hass = hass;
    if (signature !== this._hassSignature) {
      this._hassSignature = signature;
      this._render();
    }
  }

  _advisorEntities(hass = this._hass) {
    if (!hass) return [];
    return Object.values(hass.states)
      .filter((stateObj) => {
        const a = stateObj.attributes || {};
        return stateObj.entity_id.startsWith("sensor.") && typeof a.status === "string" && typeof a.mode === "string" && typeof a.recommendation === "string" && typeof a.reason === "string" && (a.room_name !== undefined || a.absolute_humidity_inside !== undefined);
      })
      .sort((a, b) => this._name(a).localeCompare(this._name(b), lbLocale(hass)));
  }

  _signature(hass) {
    if (!hass) return "none";
    const entities = this._advisorEntities(hass).map((stateObj) => `${stateObj.entity_id}:${this._name(stateObj)}:${lbConfiguredFields(stateObj.attributes).map(f=>f[0]).join(",")}`);
    return `${lbProfileSignature(hass)}|${entities.join("|")}`;
  }

  _name(stateObj) {
    return stateObj.attributes.room_name || stateObj.attributes.friendly_name || stateObj.entity_id;
  }

  _escape(value) {
    return lbEscape(value);
  }

  _changed(patch) {
    const next = { ...this._config, ...patch };
    for (const key of Object.keys(next)) {
      if (next[key] === undefined || next[key] === "") delete next[key];
    }
    this._config = next;
    const event = new Event("config-changed", { bubbles: true, composed: true });
    event.detail = { config: next };
    this.dispatchEvent(event);
  }

  _render() {
    if (!this.shadowRoot || !this._config) return;
    const entities = this._advisorEntities();
    const current = this._config.entity || "";
    if (!current && entities.length === 1 && !this._config.remote_snapshot) {
      this._changed({entity: entities[0].entity_id});
      return;
    }
    this.shadowRoot.innerHTML = `
      <style>
        .editor { display: grid; gap: 14px; padding: 8px 0 16px; }
        label { display: grid; gap: 6px; color: var(--primary-text-color); font-size: 14px; font-weight: 600; }
        select, input { box-sizing: border-box; width: 100%; min-height: 44px; padding: 8px 10px; border: 1px solid var(--divider-color); border-radius: 8px; background: var(--ha-color-form-background, var(--card-background-color)); color: var(--primary-text-color); font: inherit; }
        .lb-editor-display { display:grid; gap:11px; border-top:1px solid var(--divider-color); padding-top:12px; }
        .lb-editor-display h3 { margin:0; font-size:15px; }
        .lb-editor-display label { display:grid; gap:5px; font-size:14px; line-height:1.4; }
        .lb-editor-display input[type="checkbox"] { appearance:auto; box-sizing:border-box; width:18px !important; min-width:18px; max-width:18px; height:18px !important; min-height:18px !important; padding:0; margin:0; flex:0 0 18px; accent-color:var(--primary-color); }
        .lb-show-reason,.lb-item-visible { gap:10px !important; }
        .lb-item-options input { font-size:14px; }
        @media(max-width:600px){.lb-editor-display {gap:9px}.lb-editor-display label {font-size:14px}.lb-editor-item {grid-template-columns:19px minmax(0,1fr);gap:8px}.lb-item-options{flex-wrap:wrap}.lb-item-options input { flex:1 1 120px; }}
        .lb-show-reason { display:flex !important; align-items:center; }
        .lb-editor-group { border-top:1px solid var(--divider-color); padding-top:6px; }
        .lb-editor-group h4 { margin:5px 0; display:flex; gap:6px; font-size:13px; }
        .lb-editor-fields { display:grid; gap:4px; }
        .lb-editor-item>.lb-option{grid-column:2;display:flex;align-items:center;gap:8px;min-width:0}
        .lb-editor-item { display:grid; grid-template-columns:32px minmax(0,1fr); gap:6px; align-items:center; padding:6px 2px; border-bottom:1px solid color-mix(in srgb,var(--divider-color) 65%,transparent); }
        .lb-grip { cursor:grab; color:var(--secondary-text-color); }
        .lb-item-visible { display:flex !important; align-items:center; gap:6px !important; }
        .lb-item-options { grid-column:2; display:flex; gap:5px; }
        .lb-item-options input { min-width:0; flex:1; font-size:12px; min-height:34px; }
        .lb-editor-empty { color:var(--secondary-text-color); font-size:12px; }
        .lb-reset { background:transparent; border:1px solid var(--divider-color); padding:10px; border-radius:8px; color:var(--error-color); cursor:pointer; }
        .hint { color: var(--secondary-text-color); font-size: 12px; line-height: 1.4; }
      </style>
      <div class="editor">
        <label>${lbEscape(lbT(this._hass, "editor.room"))}<select id="entity"><option value="">${lbEscape(lbT(this._hass, "editor.select_room"))}</option>${entities.map((stateObj) => `<option value="${this._escape(stateObj.entity_id)}" ${stateObj.entity_id === current ? "selected" : ""}>${this._escape(this._name(stateObj))}</option>`).join("")}</select></label>
        <label>${lbEscape(lbT(this._hass, "editor.card_name"))}<input id="name" type="text" value="${this._escape(this._config.name || "")}" placeholder="${this._escape(lbT(this._hass, "editor.card_name_placeholder"))}" /></label>
        <div class="hint">${lbEscape(lbT(this._hass, "editor.room_hint"))}</div>
        <label>${lbEscape(lbT(this._hass, "editor.background_opacity"))}
          <select id="background_mode">
            <option value="theme" ${this._config.background_opacity === undefined ? "selected" : ""}>${lbEscape(lbT(this._hass, "editor.background_theme"))}</option>
            <option value="manual" ${this._config.background_opacity !== undefined ? "selected" : ""}>${lbEscape(lbT(this._hass, "editor.background_manual"))}</option>
          </select>
        </label>
        <style>#background_opacity_row[hidden]{display:none}</style>
        <label id="background_opacity_row" ${this._config.background_opacity === undefined ? "hidden" : ""}>
          <input id="background_opacity" ${this._config.background_opacity===undefined?"disabled":""} type="range" min="0" max="100" step="1" value="${Math.min(100,Math.max(0,Number(this._config.background_opacity ?? 100)||0))}" aria-label="${lbEscape(lbT(this._hass, "editor.background_opacity"))}" />
          <output id="background_opacity_value">${Math.min(100,Math.max(0,Number(this._config.background_opacity ?? 100)||0))}%</output>
        </label>
        ${lbViewEditorHtml(this._hass, this._config, lbConfiguredFields(this._hass?.states?.[current]?.attributes || {}), v=>this._escape(v))}
      </div>`;
    this.shadowRoot.querySelector("#entity")?.addEventListener("change", (event) => {this._changed({ entity: event.target.value || undefined });this._render();});
    this.shadowRoot.querySelector("#name")?.addEventListener("change", (event) => this._changed({ name: event.target.value.trim() || undefined }));
    this.shadowRoot.querySelector("#background_mode")?.addEventListener("change", event => {
      if(this._opacityFrame!=null)cancelAnimationFrame(this._opacityFrame);
      this._opacityFrame=null;
      this._changed({background_opacity: event.target.value === "manual" ? 100 : undefined});
      this._render();
    });
    this.shadowRoot.querySelector("#background_opacity")?.addEventListener("input", event => {
      if(event.target.disabled||this._config.background_opacity===undefined)return;
      this.shadowRoot.querySelector("#background_opacity_value").textContent = `${event.target.value}%`;
      this._previewOpacity = Number(event.target.value);
      if (this._opacityFrame == null) this._opacityFrame = requestAnimationFrame(() => {
        this._opacityFrame = null;
        if (this._previewOpacity !== this._config.background_opacity) this._changed({background_opacity:this._previewOpacity});
      });
    });
    this.shadowRoot.querySelector("#background_opacity")?.addEventListener("change", event => {
      if(event.target.disabled||this._config.background_opacity===undefined)return;
      const value = Number(event.target.value);
      if (this._opacityFrame != null) cancelAnimationFrame(this._opacityFrame);
      this._opacityFrame = null;
      if (Number.isFinite(value) && value !== this._config.background_opacity) this._changed({background_opacity: Math.max(0,Math.min(100,Math.round(value)))});
    });
    lbBindViewEditor(this.shadowRoot, this._hass, this._config, lbConfiguredFields(this._hass?.states?.[current]?.attributes || {}), (next,render=true)=>{
      this._changed({display_settings: next || undefined});if(render)this._render();
    });
  }
}

if (!customElements.get("lueftungsberater-card-editor")) {
  customElements.define("lueftungsberater-card-editor", LueftungsberaterCardEditor);
}

class LueftungsberaterOverviewCardEditor extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._hassSignature = null;
    this._remoteSignature = "";
    this._remoteGroups = [];
    this._remoteFetchBusy = false;
    this._remoteRefreshPending = false;
    this._remoteNeedsDiscovery = true;
    this._remoteTimer = null;
    this._remoteWatchConnection = null;
    this._remoteWatchGeneration = 0;
    this._remoteWatchPending = false;
    this._remoteUnsubscribe = null;
    this._pendingRender = false;
  }

  connectedCallback() {
    lbEnsureRemoteEntryWatch(this);
    this._ensureRemoteTimer();
    if (this._hass && this._remoteNeedsDiscovery) this._fetchRemote();
  }

  disconnectedCallback() {
    this._remoteNeedsDiscovery = true;
    lbStopRemoteEntryWatch(this);
    if (this._remoteTimer) clearInterval(this._remoteTimer);
    this._remoteTimer = null;
  }

  setConfig(config) {
    if(this._config&&JSON.stringify(config)===JSON.stringify(this._config))return;
    this._config = { ...config };
    this._requestRender();
  }

  set hass(hass) {
    lbWatchLanguage(this, hass);
    const first = !this._hass;
    const signature = this._localSignature(hass);
    this._hass = hass;
    if (signature !== this._hassSignature) {
      this._hassSignature = signature;
      this._requestRender();
    }
    const connectionChanged = Boolean(this._remoteWatchConnection &&
      this._remoteWatchConnection !== hass.connection);
    if (first || connectionChanged) this._fetchRemote();
    lbEnsureRemoteEntryWatch(this);
    this._ensureRemoteTimer();
  }

  _ensureRemoteTimer() {
    // Empty remote list (including purely local installs): no recurring calls.
    if (!this.isConnected || !this._remoteGroups.length) {
      if (this._remoteTimer) clearInterval(this._remoteTimer);
      this._remoteTimer = null;
      return;
    }
    if (!this._remoteTimer) this._remoteTimer = setInterval(() => this._fetchRemote(), 30000);
  }

  async _fetchRemote() {
    if (!this._hass) return;
    this._remoteNeedsDiscovery = false;
    if (this._remoteFetchBusy) {
      this._remoteRefreshPending = true;
      return;
    }
    this._remoteFetchBusy = true;
    try {
      const message = { type: "lueftungsberater/remote_overview" };
      let result;
      if (typeof this._hass.callWS === "function") {
        result = await this._hass.callWS(message);
      } else if (this._hass.connection?.sendMessagePromise) {
        result = await this._hass.connection.sendMessagePromise(message);
      } else {
        return;
      }
      const incoming = Array.isArray(result) ? result : [];
      const previous = new Map((this._remoteGroups || []).map((group) => [String(group.id), group]));
      this._remoteGroups = incoming.map((group) => {
        const old = previous.get(String(group.id));
        if (group?.available === false && (!Array.isArray(group.rooms) || !group.rooms.length) && Array.isArray(old?.rooms)) {
          return { ...group, rooms: old.rooms };
        }
        return group;
      });
      this._ensureRemoteTimer();
      const signature = this._remoteStructureSignature();
      if (signature !== this._remoteSignature) {
        this._remoteSignature = signature;
        this._requestRender();
      }
    } catch (_err) {
      // Keep the last structural editor snapshot during a short frontend hiccup.
    } finally {
      this._remoteFetchBusy = false;
      if (this._remoteRefreshPending) {
        this._remoteRefreshPending = false;
        if (this.isConnected) this._fetchRemote();
      }
    }
  }

  _requestRender() {
    if (!this.shadowRoot || !this._config) return;
    const active = this.shadowRoot.activeElement;
    if (active && (active.matches?.('input[type="text"]') || active.matches?.("textarea"))) {
      this._pendingRender = true;
      if (!active.dataset.lbRenderAfterBlur) {
        active.dataset.lbRenderAfterBlur = "1";
        active.addEventListener("blur", () => {
          // Let the input's native `change` event finish first, otherwise a
          // deferred structural refresh could destroy the field before its
          // edited value is emitted to Home Assistant.
          setTimeout(() => {
            if (!this._pendingRender) return;
            this._pendingRender = false;
            this._render();
          }, 0);
        }, { once: true });
      }
      return;
    }
    this._pendingRender = false;
    this._render();
  }

  _escape(value) {
    return lbEscape(value);
  }

  _isAdvisorEntity(stateObj) {
    if (!stateObj?.attributes) return false;
    const a = stateObj.attributes;
    return Boolean(
      stateObj.entity_id?.startsWith("sensor.") &&
      typeof a.status === "string" &&
      typeof a.mode === "string" &&
      typeof a.recommendation === "string" &&
      typeof a.reason === "string" &&
      (a.room_name !== undefined || a.absolute_humidity_inside !== undefined)
    );
  }

  _localGroups(hass = this._hass) {
    if (!hass) return [];
    const groups = new Map();
    for (const stateObj of Object.values(hass.states)) {
      if (!this._isAdvisorEntity(stateObj)) continue;
      const a = stateObj.attributes || {};
      const instanceId = String(a.instance_id || "legacy-local");
      const groupId = `local:${instanceId}`;
      if (!groups.has(groupId)) {
        groups.set(groupId, {
          id: groupId,
          name: String(a.instance_name || lbT(this._hass, "assistant_name")),
          remote: false,
          available: true,
          rooms: [],
        });
      }
      groups.get(groupId).rooms.push({
        key: stateObj.entity_id,
        entityId: stateObj.entity_id,
        name: String(a.room_name || a.friendly_name || stateObj.entity_id),
        remote: false,
      });
    }
    return [...groups.values()];
  }

  _remoteRoomKey(group, room, index) {
    // Current peers export a stable subentry id; use it before the editable
    // room name so hide/order preferences survive renames. Name remains the
    // legacy fallback for old v0.6.10 peers without an id.
    const stable = room?.id ?? room?.name ?? room?.attributes?.room_name ?? index;
    return `${group.id}:room:${String(stable)}`;
  }

  _remoteEditorGroups() {
    return (this._remoteGroups || []).map((rawGroup) => {
      const group = {
        id: String(rawGroup.id),
        name: String(rawGroup.name || lbT(this._hass, "assistant_name")),
        remote: true,
        available: rawGroup.available !== false,
        rooms: [],
      };
      const rooms = Array.isArray(rawGroup.rooms) ? rawGroup.rooms : [];
      group.rooms = rooms.map((room, index) => ({
        key: this._remoteRoomKey(group, room, index),
        name: String(room?.name || room?.attributes?.room_name || room?.attributes?.friendly_name || `${lbT(this._hass, "overview.room")} ${index + 1}`),
        remote: true,
        // Feed the editor the peer's actual room capabilities.
        attributes: room?.attributes || {},
      }));
      return group;
    });
  }

  _ordered(items, order, getId) {
    const ids = Array.isArray(order) ? order : [];
    const position = new Map(ids.map((id, index) => [String(id), index]));
    return [...items].sort((a, b) => {
      const aId = String(getId(a));
      const bId = String(getId(b));
      const ai = position.has(aId) ? position.get(aId) : Number.MAX_SAFE_INTEGER;
      const bi = position.has(bId) ? position.get(bId) : Number.MAX_SAFE_INTEGER;
      if (ai !== bi) return ai - bi;
      return String(a.name || aId).localeCompare(String(b.name || bId), lbLocale(this._hass));
    });
  }

  _allGroups() {
    const groups = [...this._localGroups(), ...this._remoteEditorGroups()];
    for (const group of groups) {
      group.rooms = this._ordered(
        group.rooms,
        this._config?.room_order?.[group.id],
        (room) => room.key
      );
    }
    return this._ordered(groups, this._config?.group_order, (group) => group.id);
  }

  _localSignature(hass) {
    if (!hass) return "none";
    const groups = this._localGroups(hass)
      .flatMap((group) => group.rooms.map((room) => `${group.id}:${group.name}:${room.key}:${room.name}:${lbConfiguredFields(hass.states[room.entityId]?.attributes).map(f=>f[0]).join(",")}`));
    return `${lbProfileSignature(hass)}|${groups.join("|")}`;
  }

  _remoteStructureSignature() {
    return this._remoteEditorGroups()
      .flatMap((group) => [
        `${group.id}:${group.name}:${group.available}`,
        ...group.rooms.map((room) => `${room.key}:${room.name}:${lbConfiguredFields(room.attributes).map(f=>f[0]).join(",")}`),
      ])
      .join("|");
  }

  _emit(next, rerender = true) {
    this._config = next;
    const event = new Event("config-changed", { bubbles: true, composed: true });
    event.detail = { config: next };
    this.dispatchEvent(event);
    if (rerender) this._requestRender();
  }

  _setHiddenGroup(groupId, hidden) {
    const set = new Set(Array.isArray(this._config.hidden_groups) ? this._config.hidden_groups : []);
    if (hidden) set.add(groupId); else set.delete(groupId);
    const next = { ...this._config };
    if (set.size) next.hidden_groups = [...set]; else delete next.hidden_groups;
    this._emit(next);
  }

  _setRemoteRoomHidden(groupId, roomKey, hidden) {
    const all = this._config.hidden_rooms && typeof this._config.hidden_rooms === "object"
      ? { ...this._config.hidden_rooms }
      : {};
    const set = new Set(Array.isArray(all[groupId]) ? all[groupId] : []);
    if (hidden) set.add(roomKey); else set.delete(roomKey);
    if (set.size) all[groupId] = [...set]; else delete all[groupId];
    const next = { ...this._config };
    if (Object.keys(all).length) next.hidden_rooms = all; else delete next.hidden_rooms;
    this._emit(next);
  }

  _setLocalRoomSelected(entityId, selected) {
    // Migrate the old `entities:` allow-list to the same exclusion model used
    // by remote rooms. That way newly-created local rooms are visible by
    // default even after the user has hidden a different room before.
    const localGroups = this._localGroups();
    const explicit = Array.isArray(this._config.entities) ? new Set(this._config.entities) : null;
    const hiddenRooms = this._config.hidden_rooms && typeof this._config.hidden_rooms === "object"
      ? { ...this._config.hidden_rooms }
      : {};

    for (const group of localGroups) {
      const currentHidden = new Set(Array.isArray(hiddenRooms[group.id]) ? hiddenRooms[group.id] : []);
      for (const room of group.rooms) {
        const currentlySelected = (!explicit || explicit.has(room.entityId)) && !currentHidden.has(room.entityId);
        const shouldSelect = room.entityId === entityId ? selected : currentlySelected;
        if (shouldSelect) currentHidden.delete(room.entityId);
        else currentHidden.add(room.entityId);
      }
      if (currentHidden.size) hiddenRooms[group.id] = [...currentHidden];
      else delete hiddenRooms[group.id];
    }

    const next = { ...this._config };
    delete next.entities;
    if (Object.keys(hiddenRooms).length) next.hidden_rooms = hiddenRooms;
    else delete next.hidden_rooms;
    this._emit(next);
  }

  _moveGroup(groupId, delta) {
    const ids = this._allGroups().map((group) => group.id);
    const index = ids.indexOf(groupId);
    const target = index + delta;
    if (index < 0 || target < 0 || target >= ids.length) return;
    [ids[index], ids[target]] = [ids[target], ids[index]];
    this._emit({ ...this._config, group_order: ids });
  }

  _moveRoom(groupId, roomKey, delta) {
    const group = this._allGroups().find((item) => item.id === groupId);
    if (!group) return;
    const ids = group.rooms.map((room) => room.key);
    const index = ids.indexOf(roomKey);
    const target = index + delta;
    if (index < 0 || target < 0 || target >= ids.length) return;
    [ids[index], ids[target]] = [ids[target], ids[index]];
    const roomOrder = this._config.room_order && typeof this._config.room_order === "object"
      ? { ...this._config.room_order }
      : {};
    roomOrder[groupId] = ids;
    this._emit({ ...this._config, room_order: roomOrder });
  }

  _render() {
    if (!this.shadowRoot || !this._config) return;
    const groups = this._allGroups();
    const hiddenGroups = new Set(Array.isArray(this._config.hidden_groups) ? this._config.hidden_groups : []);
    const explicitLocal = Array.isArray(this._config.entities) ? new Set(this._config.entities) : null;
    const hiddenRooms = this._config.hidden_rooms && typeof this._config.hidden_rooms === "object" ? this._config.hidden_rooms : {};

    this.shadowRoot.innerHTML = `
      <style>
        .editor { display: grid; gap: 14px; padding: 8px 0 16px; }
        .title { display: grid; gap: 6px; color: var(--primary-text-color); font-size: 14px; font-weight: 600; }
        input[type="text"] { box-sizing: border-box; width: 100%; min-height: 44px; padding: 8px 10px; border: 1px solid var(--divider-color); border-radius: 8px; background: var(--ha-color-form-background, var(--card-background-color)); color: var(--primary-text-color); font: inherit; }
        .groups { display: grid; gap: 10px; }
        .group { border: 1px solid var(--divider-color); border-radius: 10px; overflow: hidden; background: color-mix(in srgb, var(--card-background-color) 96%, var(--primary-text-color) 4%); }
        .group-head { display: grid; grid-template-columns: auto auto minmax(0,1fr) auto; gap: 9px; align-items: center; min-height: 44px; padding: 7px 8px; }
        .group-copy, .room-copy { display: grid; gap: 1px; min-width: 0; }
        .group-copy strong, .room-copy span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
        .group-copy small, .room-copy small { color: var(--secondary-text-color); font-size: 11px; }
        .room-list { border-top: 1px solid var(--divider-color); }
        .room { display: grid; grid-template-columns: auto auto minmax(0,1fr) auto; gap: 9px; align-items: center; min-height: 39px; padding: 5px 8px 5px 28px; border-top: 1px solid color-mix(in srgb, var(--divider-color) 65%, transparent); color: var(--primary-text-color); font-size: 13px; }
        .room:first-child { border-top: 0; }
        .order { display: inline-flex; gap: 2px; }
        .order button { appearance: none; border: 0; border-radius: 6px; width: 31px; height: 31px; display: grid; place-items: center; background: transparent; color: var(--secondary-text-color); cursor: pointer; }
        .order button:not(:disabled):hover, .order button:not(:disabled):focus-visible { background: color-mix(in srgb, var(--primary-text-color) 8%, transparent); color: var(--primary-text-color); outline: none; }
        .order button:disabled { opacity: .25; cursor: default; }
        .order ha-icon { --mdc-icon-size: 19px; }
        .lb-editor-display { display:grid; gap:11px; border-top:1px solid var(--divider-color); padding-top:12px; }
        .lb-editor-display h3 { margin:0; font-size:15px; }
        .lb-editor-display label { display:grid; gap:5px; font-size:14px; line-height:1.4; }
        .lb-editor-display input[type="checkbox"] { appearance:auto; box-sizing:border-box; width:18px !important; min-width:18px; max-width:18px; height:18px !important; min-height:18px !important; padding:0; margin:0; flex:0 0 18px; accent-color:var(--primary-color); }
        .lb-show-reason,.lb-item-visible { gap:10px !important; }
        .lb-item-options input { font-size:14px; }
        @media(max-width:600px){.lb-editor-display {gap:9px}.lb-editor-display label {font-size:14px}.lb-editor-item {grid-template-columns:19px minmax(0,1fr);gap:8px}.lb-item-options{flex-wrap:wrap}.lb-item-options input { flex:1 1 120px; }}
        .lb-show-reason { display:flex !important; align-items:center; }
        .lb-editor-group { border-top:1px solid var(--divider-color); padding-top:6px; }
        .lb-editor-group h4 { margin:5px 0; display:flex; gap:6px; font-size:13px; }
        .lb-editor-fields { display:grid; gap:4px; }
        .lb-editor-item>.lb-option{grid-column:2;display:flex;align-items:center;gap:8px;min-width:0}
        .lb-editor-item { display:grid; grid-template-columns:32px minmax(0,1fr); gap:6px; align-items:center; padding:6px 2px; border-bottom:1px solid color-mix(in srgb,var(--divider-color) 65%,transparent); }
        .lb-grip { cursor:grab; color:var(--secondary-text-color); }
        .lb-item-visible { display:flex !important; align-items:center; gap:6px !important; }
        .lb-item-options { grid-column:2; display:flex; gap:5px; }
        .lb-item-options input { min-width:0; flex:1; font-size:12px; min-height:34px; }
        .lb-editor-empty { color:var(--secondary-text-color); font-size:12px; }
        .lb-reset { background:transparent; border:1px solid var(--divider-color); padding:10px; border-radius:8px; color:var(--error-color); cursor:pointer; }
        .hint { color: var(--secondary-text-color); font-size: 12px; line-height: 1.4; }
      ${LB_TECHNICAL_STYLE}
      </style>
      <div class="editor">
        <label class="title">${lbEscape(lbT(this._hass, "editor.title"))}<input id="title" type="text" value="${this._escape(this._config.title || "")}" /></label>
        <div class="lb-options">${["priority","summary","area_icons"].map(k=>lbSwitch(this._hass,lbDisplaySettings(this._config),k)).join("")}</div>
        <div class="groups">
          <strong>${lbEscape(lbT(this._hass, "editor.installations"))}</strong>
          ${groups.map((group, groupIndex) => {
            const groupChecked = !hiddenGroups.has(group.id);
            const groupType = group.remote ? lbT(this._hass, "editor.remote") : lbT(this._hass, "editor.local");
            const reachability = group.remote && !group.available ? ` · ${lbT(this._hass, "editor.unavailable")}` : "";
            return `<div class="group" data-group-id="${this._escape(group.id)}">
              <div class="group-head"><span class="lb-grip" aria-hidden="true">⠿</span>
                <input type="checkbox" data-group-toggle="${this._escape(group.id)}" ${groupChecked ? "checked" : ""}/>
                <span class="group-copy"><strong>${this._escape(group.name)}</strong><small>${this._escape(groupType)}${reachability ? `<span class="lb-technical">${this._escape(reachability)}</span>` : ""}</small></span>
                <span class="order">
                  <button type="button" data-group-move="${this._escape(group.id)}" data-delta="-1" title="${this._escape(lbT(this._hass, "editor.move_up"))}" ${groupIndex === 0 ? "disabled" : ""}><ha-icon icon="mdi:chevron-up"></ha-icon></button>
                  <button type="button" data-group-move="${this._escape(group.id)}" data-delta="1" title="${this._escape(lbT(this._hass, "editor.move_down"))}" ${groupIndex === groups.length - 1 ? "disabled" : ""}><ha-icon icon="mdi:chevron-down"></ha-icon></button>
                </span>
              </div>
              ${group.rooms.length ? `<div class="room-list">${group.rooms.map((room, roomIndex) => {
                const roomHidden = Array.isArray(hiddenRooms[group.id]) && hiddenRooms[group.id].includes(room.key);
                const checked = room.remote
                  ? !roomHidden
                  : (explicitLocal ? explicitLocal.has(room.entityId) : true) && !roomHidden;
                return `<label class="room" data-room-key="${this._escape(room.key)}" data-room-group="${this._escape(group.id)}">
                  <span class="lb-grip" aria-hidden="true">⠿</span>
                  <input type="checkbox" ${room.remote ? `data-remote-room="${this._escape(room.key)}" data-room-group="${this._escape(group.id)}"` : `data-local-entity="${this._escape(room.entityId)}"`} ${checked ? "checked" : ""}/>
                  <span class="room-copy"><span>${this._escape(room.name)}</span></span>
                  <span class="order">
                    <button type="button" data-room-move="${this._escape(room.key)}" data-room-group="${this._escape(group.id)}" data-delta="-1" title="${this._escape(lbT(this._hass, "editor.move_up"))}" ${roomIndex === 0 ? "disabled" : ""}><ha-icon icon="mdi:chevron-up"></ha-icon></button>
                    <button type="button" data-room-move="${this._escape(room.key)}" data-room-group="${this._escape(group.id)}" data-delta="1" title="${this._escape(lbT(this._hass, "editor.move_down"))}" ${roomIndex === group.rooms.length - 1 ? "disabled" : ""}><ha-icon icon="mdi:chevron-down"></ha-icon></button>
                  </span>
                </label>`;
              }).join("")}</div>` : ""}
            </div>`;
          }).join("") || `<span class="hint">${lbEscape(lbT(this._hass, "overview.empty_title"))}</span>`}
        </div>
        <div class="hint">${lbEscape(lbT(this._hass, "editor.rooms_hint"))}</div>
        ${lbViewEditorHtml(this._hass, this._config, [...new Map(groups.flatMap(g=>g.rooms).flatMap(r=>lbConfiguredFields(r.attributes || this._hass?.states?.[r.entityId]?.attributes || {})).map(f=>[f[0],f])).values()], v=>this._escape(v))}
      </div>`;

    this.shadowRoot.querySelector("#title")?.addEventListener("change", (event) => {
      const next = { ...this._config };
      const value = event.target.value.trim();
      if (value) next.title = value; else delete next.title;
      this._emit(next, false);
    });

    this.shadowRoot.querySelectorAll("[data-group-toggle]").forEach((checkbox) => {
      checkbox.addEventListener("change", () => this._setHiddenGroup(checkbox.dataset.groupToggle, !checkbox.checked));
    });
    this.shadowRoot.querySelectorAll("[data-local-entity]").forEach((checkbox) => {
      checkbox.addEventListener("change", () => this._setLocalRoomSelected(checkbox.dataset.localEntity, checkbox.checked));
    });
    this.shadowRoot.querySelectorAll("[data-remote-room]").forEach((checkbox) => {
      checkbox.addEventListener("change", () => this._setRemoteRoomHidden(checkbox.dataset.roomGroup, checkbox.dataset.remoteRoom, !checkbox.checked));
    });
    this.shadowRoot.querySelectorAll("[data-group-move]").forEach((button) => {
      button.addEventListener("click", () => this._moveGroup(button.dataset.groupMove, Number(button.dataset.delta)));
    });
    this.shadowRoot.querySelectorAll("[data-room-move]").forEach((button) => {
      button.addEventListener("click", () => this._moveRoom(button.dataset.roomGroup, button.dataset.roomMove, Number(button.dataset.delta)));
    });
    const editorFields = [...new Map(groups.flatMap(g=>g.rooms).flatMap(r=>lbConfiguredFields(r.attributes || this._hass?.states?.[r.entityId]?.attributes || {})).map(f=>[f[0],f])).values()];
    lbBindViewEditor(this.shadowRoot,this._hass,this._config,editorFields,(next,render=true)=>{
      const config={...this._config};
      if(next) config.display_settings=next; else delete config.display_settings;
      this._emit(config,render);
    });
    let orderDrag=null;
    const sortable = (selector,key,callback) => {
      this.shadowRoot.querySelectorAll(selector).forEach(el=>{
        lbDragGrip(this.shadowRoot,el,selector,(from,to)=>{
          if(key==="roomKey"&&from.dataset.roomGroup!==to.dataset.roomGroup)return;
          callback(from.dataset[key],to.dataset[key],to.dataset.roomGroup);
        });
        el.draggable=true;
        el.addEventListener("dragstart",e=>{
          // Room drags bubble through the group: do not overwrite them.
          if(key === "groupId" && e.target.closest?.(".room[data-room-key]")) return;
          if(e.target.closest?.("[data-lb-drag-metric]")) return;
          orderDrag={key,id:el.dataset[key],group:el.dataset.roomGroup};e.dataTransfer.effectAllowed="move";
        });
        el.addEventListener("dragover",e=>{if(orderDrag?.key===key)e.preventDefault();});
        el.addEventListener("drop",e=>{
          if(orderDrag?.key!==key||orderDrag.id===el.dataset[key])return;
          if(key==="roomKey"&&orderDrag.group!==el.dataset.roomGroup)return;
          e.preventDefault();callback(orderDrag.id,el.dataset[key],el.dataset.roomGroup);orderDrag=null;
        });
      });
    };
    sortable(".group[data-group-id]", "groupId",(source,target)=>{
      const ids=groups.map(g=>g.id);lbMove(ids,source,target);
      this._emit({...this._config,group_order:ids});
    });
    sortable(".room[data-room-key]","roomKey",(source,target,groupId)=>{
      const group=groups.find(g=>g.id===groupId);if(!group)return;
      const ids=group.rooms.map(r=>r.key);lbMove(ids,source,target);
      this._emit({...this._config,room_order:{...(this._config.room_order||{}),[groupId]:ids}});
    });
  }
}

if (!customElements.get("lueftungsberater-overview-card-editor")) {
  customElements.define("lueftungsberater-overview-card-editor", LueftungsberaterOverviewCardEditor);
}

// History-only UI labels. Actual thresholds remain exclusively Python-owned.
const LB_HISTORY_METRICS = ["co2_in","co2_out","temp_in","temp_out","target_temp","surface_temp","surface_humidity","absolute_delta","humidity_in","humidity_out","absolute_in","absolute_out","pm25_in","pm25_out","pm10_in","pm10_out","no2_in","no2_out","o3_out","voc_in","voc_out","hcho_in","wind_out","gust_out"];
function lbHistoryLabel(hass, key) {
  return lbT(hass, `history.metric.${key}`);
}

const LB_HISTORY_PALETTE = ['#b6ac25', '#2f9cbc', '#7ab01c', '#2a61cb', '#46af2c', '#2f20cb', '#23a942', '#7e31c4', '#1ebe88', '#bc28c3', '#2997a3', '#a8d421', '#2569b6', '#5cbc2f', '#1c20b0', '#2acb3b', '#612caf', '#20cb7d', '#9323a9', '#31c4c1', '#abbe1e', '#2883c3', '#60a329', '#213dd4'];
function lbHistoryColorFamily(key){
  if(key==='target_temp')return 'temp';
  // Paired indoor/outdoor measurements share a default paint, never a limit.
  return key.replace(/_(in|out)$/,'');
}
const LB_HISTORY_COLOR_FAMILIES=[...new Set(LB_HISTORY_METRICS.map(lbHistoryColorFamily))];
const LB_HISTORY_NAMED_COLORS={co2:'#309cdb',temp:'#e4b14b',humidity:'#8ab94e',pm25:'#a178e4',pm10:'#a8c74d',voc:'#23b9a8'};
function lbHistoryDefaultColor(key){
  const index=LB_HISTORY_COLOR_FAMILIES.indexOf(lbHistoryColorFamily(key));
  return LB_HISTORY_NAMED_COLORS[lbHistoryColorFamily(key)] || LB_HISTORY_PALETTE[(index>=0?index:0)%LB_HISTORY_PALETTE.length];
}
function lbHistoryFocusFamily(key){
  const family=lbHistoryColorFamily(key);
  if(family==='temp'||family==='surface_temp')return 'temp';
  if(family==='humidity'||family==='surface_humidity')return 'humidity';
  return family;
}
function lbHistoryFocusLabel(hass, family) {
  return lbT(hass, `history.focus.${family}`);
}

// Share one scale across compatible readings and setpoints of the same quantity.
const LB_HISTORY_AXIS_GROUP = {
  temp_in:'temp',temp_out:'temp',target_temp:'temp',
  humidity_in:'humidity',humidity_out:'humidity',
  co2_in:'co2',co2_out:'co2',
  pm25_in:'pm25',pm25_out:'pm25',pm10_in:'pm10',pm10_out:'pm10',
  absolute_in:'absolute',absolute_out:'absolute',
  wind_out:'wind',gust_out:'wind',
};
function lbHistoryAxisGroup(key,unit){
  // Avoid combining physically incompatible Recorder scales after unit changes.
  return (LB_HISTORY_AXIS_GROUP[key]||key)+':'+(unit||'');
}

const LB_HISTORY_ALERT_RED = '#df1717';  // clearly saturated red, not theme-dependent pink

// Scope shared work to the authenticated HA connection. No completed responses
// or live cards are retained in a process-wide, unbounded cache.
const LB_HISTORY_JOBS=new WeakMap();
function lbHistoryRequest(hass,url){
  const owner=hass.connection||hass;
  let queue=LB_HISTORY_JOBS.get(owner);
  if(!queue){
    queue={running:0,waiting:[],jobs:new Map()};
    LB_HISTORY_JOBS.set(owner,queue);
  }
  if(queue.jobs.has(url))return queue.jobs.get(url);
  const pending=new Promise((resolve,reject)=>{
    const start=()=>{
      queue.running++;
      Promise.resolve().then(()=>hass.callApi("GET",url)).then(resolve,reject).finally(()=>{
        queue.jobs.delete(url);
        queue.running--;
        queue.waiting.shift()?.();
      });
    };
    if(queue.running<3)start();else queue.waiting.push(start);
  });
  queue.jobs.set(url,pending);
  return pending;
}
function lbPeriods(ids,byId,start,end,range=null){
  const events=[];
  for(const id of new Set(ids)){
    const rows=byId.get(id)||[];
    const through=Math.min(end,rows.coveredUntil??end);
    let known=null;
    for(const row of rows){
      const time=Date.parse(row.last_updated||row.last_changed);
      if(!Number.isFinite(time)||time>through)continue;
      let open=row.state==="on";
      if(id.startsWith("cover.")){
        const position=row.attributes?.current_position;
        const valid=Number.isFinite(position)&&position>=0&&position<=100;
        if(["opening","closing"].includes(row.state)) open=valid?position>0:known;
        else if(["open","closed"].includes(row.state)){
          open=row.state==="open";
          if(valid&&open!==(position>0))open=null;
        }else open=null;
        known=open;
      }
      if(range && (id.startsWith("cover.")?open!==null:["on","off"].includes(row.state)))
        range.first=Math.min(range.first,Math.max(start,time));
      events.push({time,id,open});
    }
    if(through<end)events.push({time:through,id,open:false});
  }
  const spans=[],opened=new Set();
  events.sort((a,b)=>a.time-b.time);
  let from=null;
  for(let i=0;i<events.length;){
    const time=events[i].time;
    do{
      const event=events[i++];
      if(event.open)opened.add(event.id);else opened.delete(event.id);
    }while(events[i]?.time===time);
    if(opened.size&&from===null)from=Math.max(start,time);
    if(!opened.size&&from!==null){
      if(time>from)spans.push([from,time]);
      from=null;
    }
  }
  if(from!==null&&end>from)spans.push([from,end]);
  return spans;
}
function lbDayFormatter(hass){
  const fmt=new Intl.DateTimeFormat("sv-SE",{timeZone:lbDisplayTimeZone(hass),year:"numeric",month:"2-digit",day:"2-digit"});
  return stamp=>fmt.format(new Date(stamp));
}
function lbCalendarDay(hass,iso,now=Date.now()){
  const format=lbDayFormatter(hass);
  if(!/^\d{4}-\d{2}-\d{2}$/.test(iso)||iso>format(now))return null;
  const noon=Date.parse(iso+"T12:00Z");
  if(!Number.isFinite(noon))return null;
  // Binary search the actual calendar boundaries, including 23/25 hour days.
  const boundary=after=>{
    let lo=noon-36*3600000,hi=noon+36*3600000;
    while(lo<hi){
      const mid=Math.floor((lo+hi)/2), label=format(mid);
      if(label>iso||(!after&&label===iso))hi=mid;else lo=mid+1;
    }
    return lo;
  };
  const start=boundary(false),end=Math.min(now,boundary(true)-1);
  return start<end&&format(start)===iso?[start,end]:null;
}

const LB_HISTORY_VIEWS=new WeakMap();
const LB_HISTORY_EDITORS=new WeakMap();
function lbNotifyHistoryEditors(card){
  const hass=card._hass;
  if (!hass) return;
  for (const editor of LB_HISTORY_EDITORS.get(hass.connection||hass)||[]) {
    editor._showExportRange();
  }
}
function lbViewKey(config){
  const ordered=value=>Array.isArray(value)?value.map(ordered):value&&typeof value==="object"
    ?Object.fromEntries(Object.keys(value).sort().map(k=>[k,ordered(value[k])])):value;
  // Old YAML can still carry a perspective. It never selects a day.
  const {perspective:legacy,...normalized}=config||{};
  return JSON.stringify(ordered({hours:24,metrics:null,colors:{},...normalized}));
}
function lbTrackView(card,remove=false){
  if(!card._hass||!card.isConnected&&!remove)return;
  const owner=card._hass.connection||card._hass;
  let views=LB_HISTORY_VIEWS.get(owner);
  if(!views){views=new Set();LB_HISTORY_VIEWS.set(owner,views);}
  if(card._lbViews&&card._lbViews!==views)card._lbViews.delete(card);
  card._lbViews=views;
  if (remove ? views.delete(card) : !views.has(card)) {
    if (!remove) views.add(card);
    lbNotifyHistoryEditors(card);
  }
}
function lbHistoryOwner(row,room,key){
  const attrs=row.attributes;
  return (!attrs || !Object.hasOwn(attrs,"history_room") || attrs.history_room===room)
    && (!attrs || !Object.hasOwn(attrs,"history_metric") || attrs.history_metric===key);
}
function lbOwnedHelperRows(rows, room, key, source) {
  if (!rows?.length || !room || !source?.length || lbHistoryOwner(rows[0],room,key)) return rows;
  // Skip only leading foreign segments and their Recorder removal markers.
  let first = 0;
  while (first < rows.length && !lbHistoryOwner(rows[first],room,key)) {
    first++;
    const next = rows[first];
    if (next?.state === "" && next.attributes?.history_room == null &&
        next.attributes?.history_metric == null) first++;
  }
  const attrs = rows[first]?.attributes;
  if (attrs?.history_room !== room || attrs.history_metric !== key) return rows;
  if (rows[0].entity_id === source[0].entity_id || source.some(row =>
    !lbHistoryOwner(row,room,key) || (row.attributes?.room_id != null && row.attributes.room_id !== room)
  )) return rows;
  return rows.slice(first);
}
function lbCsv(card,keys){
  const hass=card._hass,rows=[],selected=new Set(keys||card._selected());
  const fmt=lbNumberOptions(hass,1);
  const comma=fmt.format(1.5).includes(",");
  const escape=value=>{
    let text=String(value??"");
    if(/^\s*[=+\-@\t\r\n]/.test(text)&&!/^[-+]?\d+([.,]\d+)?(e[-+]?\d+)?$/i.test(text))text="'"+text;
    return '"'+text.replaceAll('"','""')+'"';
  };
  const header=["history.time_csv","history.name_csv","history.value_csv","history.unit_csv"].map(k=>lbT(hass,k));
  for(const key of selected){
    const metric=card._metrics.find(m=>m.key===key);
    if(!metric)continue;
    const label=lbHistoryLabel(hass,key)+" ["+key+"]";
    for(const point of card._series.get(key)||[]){
      if(point.foreign||point.carriedFrom!=null||point.t<card._start||point.t>card._end||!Number.isFinite(point.t))continue;
      const number=Number.isFinite(point.v)?String(point.raw??point.v):"";
      rows.push([new Date(point.t).toISOString(),label,comma?number.replace(".",","):number,point.rawUnit||metric.unit||""]);
    }
  }
  if(!rows.length)return "";
  rows.sort((a,b)=>a[0]<b[0]?-1:a[0]>b[0]?1:0);
  return "\uFEFF"+[header,...rows].map(row=>row.map(escape).join(";")).join("\r\n")+"\r\n";
}
function lbEditDialog(node) {
  for (let el=node; el; el=el.parentNode || el.host) {
    if (el.localName==="hui-dialog-edit-card") return el;
  }
  return null;
}

function lbHistoryTarget(editor) {
  const hass=editor._hass;
  const missing={error:"export_missing"}, ambiguous={error:"export_ambiguous"};
  if (!hass || !editor._config?.entity) return missing;
  const key=lbViewKey(editor._config);
  const dialog=lbEditDialog(editor);
  const saved=dialog?._params?.cardConfig;
  const dashboards=[], previews=[];
  for (const card of LB_HISTORY_VIEWS.get(hass.connection||hass)||[]) {
    if (!card.isConnected || card._viewKey!==key || card._hass.user?.id!==hass.user?.id) continue;
    const owner=lbEditDialog(card);
    if (owner && owner!==dialog) continue;
    if (owner || (!dialog && card.preview===true)) previews.push(card);
    else dashboards.push(card);
  }
  const exact=card=>card._config===editor._config ||
    Boolean(editor._inputConfig && card._inputConfig===editor._inputConfig);
  const originals=saved ? dashboards.filter(c=>c._inputConfig===saved) : [];
  const matches=originals.length ? originals : dashboards.filter(exact);
  const cards=matches.length ? matches : dashboards;
  const owned=previews.filter(exact);
  // Outside the HA dialog, only the shared input identifies a preview.
  const candidates=owned.length || (!dialog && editor._inputConfig) ? owned : previews;
  const preview=candidates[0];
  const editing=editor._usePreview || editor._pendingKey || dialog?._params?.isNew ||
    (saved && lbViewKey(saved)!==key);
  if (editing && !preview && (dialog || editor._usePreview)) return missing;
  if (preview && (editing || preview._periodChosenAt || !cards.length)) {
    if (candidates.length===1) return {view:preview,preview:true};
    // Flat hosts can flag both instances as previews. Only the very same
    // input may be paired, and identical ranges still need equal export rows.
    if (dialog || candidates.length!==2 || owned.length!==2 || dashboards.length) return ambiguous;
    const chosen=owned.filter(c=>c._periodChosenAt);
    if (chosen.length===1) return {view:chosen[0],preview:true};
    const [a,b]=owned;
    if (a._day!==b._day || a._config.hours!==b._config.hours ||
        a._roomId!==b._roomId || lbDisplayTimeZone(a._hass)!==lbDisplayTimeZone(b._hass)) return ambiguous;
    return {view:a,other:b,preview:true};
  }
  if (cards.length>1) return ambiguous;
  if (!cards.length) return missing;
  if (!matches.length && !editor._pendingKey && editor._inputConfig && cards[0]._inputConfig) {
    if (preview && (dialog || owned.length===1)) return {view:preview,preview:true};
    return missing;
  }
  return {view:cards[0]};
}

function lbHistoryView(editor) {
  return lbHistoryTarget(editor).view||null;
}

function lbExportIssue(editor, target) {
  const {view,other,preview,error}=target;
  if (error) return error;
  if (editor._pendingKey) {
    const prior=editor._pendingView;
    if (view._viewKey!==editor._pendingKey) return "export_missing";
    const boundPreview=preview && (lbEditDialog(view) || view._inputConfig===editor._inputConfig);
    if (!boundPreview && view!==prior &&
        (prior?.isConnected || !editor._inputConfig || view._inputConfig!==editor._inputConfig)) {
      return "export_missing";
    }
  }
  for (const card of other ? [view,other] : [view]) {
    const attrs=editor._hass.states?.[editor._config.entity]?.attributes;
    if (card._historyGap || (attrs?.room_id && card._roomId && attrs.room_id!==card._roomId) ||
        lbDisplayTimeZone(card._hass)!==lbDisplayTimeZone(editor._hass) ||
        (card._day && !lbCalendarDay(card._hass,card._day))) return "export_missing";
    if (card._hass.connected===false || card._exportFailed) return "export_failed";
    if (card._loading || !card._exportReady) return "export_loading";
    if (card._roomPending) return "export_missing";
    if (card._historyFetchFailed?.size && card._selected().some(key=>
      card._sourceIds?.get(key)?.some(id=>card._historyFetchFailed.has(id)))) return "export_failed";
  }
  return null;
}

function lbExport(editor) {
  const target=lbHistoryTarget(editor);
  const {view,other}=target;
  editor._exportProblem=lbExportIssue(editor,target);
  if (editor._exportProblem) return false;
  const csv=lbCsv(view,editor._config.metrics);
  if (other && lbCsv(other,editor._config.metrics)!==csv) {
    editor._exportProblem="export_ambiguous";
    return false;
  }
  if (!csv) {
    editor._exportProblem="export_empty";
    return false;
  }
  editor._pendingView=null;
  editor._pendingKey=null;
  const link=document.createElement("a");
  link.href=URL.createObjectURL(new Blob([csv],{type:"text/csv;charset=utf-8"}));
  link.download="lueftungsassistent-"+(view._day||lbDayFormatter(view._hass)(view._start))+".csv";
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),1000);
  return true;
}


// Third card: interactive Recorder history. Its sources and good-band limits
// are supplied by the integration; no UI-owned pollution threshold table.
class LueftungsberaterHistoryCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: 'open' });
    this._metrics = [];
    this._helperRefreshTimers = new Set();
    this._series = new Map();
    this._history = [];
    this._plotCache = new Map();
    this._cursor = null;
    this._cursorIdleTimer = null;
    this._loading = false;
    this._lastQuery = '';
    this._enableRequested = new Map();
    this._helperMissingSince = new Map();
    this._chartRegion = null;
    this._historyCache = new Map();
    this._historyCacheScope = null;
    this._stripCache = null;
    this._configRevision = 0;
    this._refreshAgain = false;
    this._chartWidth = 600;
    this._focusFamily = null;
    this._historyFetchFailed = new Set();
    this._recorderExcluded = [];
    this._advisorEvents = null;
    this._emptyHistoryRetryTimer = null;
    this._emptyHistoryRetryCount = 0;
    this._stateRefreshTimer = null;
    this._lastRefreshStart = 0;
    this._axisValueCache = new Map();
    this._labelsCache = null;
    this._labelsLanguage = null;
  }
  _scheduleStateRefresh() {
    // HA passes a new hass object for every state update, sometimes many
    // times per second. Do not rebuild the entire SVG on each notification.
    // The periodic poll still refreshes the rolling window every minute.
    if(this._day||this._offscreen||document.hidden||!this.isConnected || this._stateRefreshTimer!==null)return;
    const elapsed=Date.now()-this._lastRefreshStart;
    const wait=Math.max(0,30000-Math.max(0,elapsed));
    this._stateRefreshTimer=setTimeout(()=>{
      this._stateRefreshTimer=null;
      if(this.isConnected)this._refresh();
    },wait);
  }
  setConfig(config) {
    const roomChanged=this._config?.entity!==config?.entity;
    if(roomChanged){
      this._replaceRoom=Boolean(this._config);
      this._roomPending=this._replaceRoom;
      this._roomId=null;
      this._historyContext=null;
      this._roomName=null;
      this._day=null;
      this._periodChosenAt=0;
      this._enableRequested.clear();
      this._helperMissingSince.clear();
      this._history=[];this._series.clear();this._metrics=[];
      this._decisionEvents=null;this._advisorEvents=null;
    }
    this._inputConfig=config;
    this._viewKey=lbViewKey(config||{});
    this._exportFailed=false;
    this._exportReady=false;
    this._periods=[];
    if(Array.isArray(config?.metrics)){
      for(const key of this._series.keys())if(!config.metrics.includes(key))this._series.delete(key);
      if(!roomChanged&&this._sourceIds){
        const keep=new Set(config.metrics.flatMap(key=>this._sourceIds.get(key)||[]));
        for(const [key,ids] of this._sourceIds)if(!config.metrics.includes(key)){
          for(const id of ids)if(!keep.has(id))this._historyCache.delete(id);
        }
      }
    }
    this._configRevision++;
    clearTimeout(this._cursorIdleTimer);
    this._cursorIdleTimer=null;
    this._cursor=null;
    this._savedCursor=null;
    clearTimeout(this._emptyHistoryRetryTimer);
    this._emptyHistoryRetryTimer = null;
    clearTimeout(this._stateRefreshTimer);
    this._stateRefreshTimer = null;
    this._emptyHistoryRetryCount = 0;
    this._axisValueCache.clear();
    // Older cards may contain a manually chosen perspective. From 0.11.5
    // the configured room perspective is authoritative for both cards.
    const {perspective: _legacyPerspective, ...settings} = config || {};
    this._config = {hours:24, metrics:null, colors:{}, ...settings};
    this._lastQuery = '';
    this._plotCache.clear();
    if (this._historyCacheScope !== `${this._config.entity || ''}`) {
      this._historyCache.clear();
      this._historyCacheScope = null;
    }
    this._stripCache = null;
    this._render();
    this._refresh();
  }
  set hass(hass) {
    lbWatchLanguage(this, hass);
    const priorOwner=this._historyConnection;
    this._historyConnection=hass.connection;
    const previous = this._hass;
    const source=hass.states?.[this._config?.entity];
    const owner=JSON.stringify([hass.user?.id,this._config?.entity]);
    const instance=source?.attributes?.instance_id;
    const room=source?.attributes?.room_id;
    const name=source?.attributes?.room_name;
    const prior=this._historyContext;
    const changedOwner=prior && prior.owner!==owner;
    const changedRoom=prior && ((prior.instance && instance && prior.instance!==instance)
      || (prior.room && room && prior.room!==room));
    const gap=Boolean(prior && !changedOwner && !changedRoom &&
      ((prior.instance && !instance) || (prior.room && !room)));
    const contextChanged=prior && (changedOwner || changedRoom ||
      (!gap && (prior.instance!==instance || prior.room!==room)));
    const gapChanged=gap!==Boolean(this._historyGap);
    const nameChanged=prior && !gap && prior.name!==name && Boolean(this._roomId);
    if(contextChanged){
      this._savedCursor=null;
      this._replaceRoom=Boolean(this._roomId);
      this._roomName=null;
    }
    if(this._roomId && (contextChanged || gapChanged || nameChanged))this._roomPending=true;
    if(gapChanged && gap && Number.isFinite(this._cursor) && this._roomId){
      this._savedCursor={time:this._cursor,room:this._roomId,scope:this._visibleScope};
    }
    this._historyGap=gap;
    if(!gap)this._historyContext={owner,instance,room,name};
    this._hass = hass;
    const online=hass.connected!==false;
    const linkChanged=previous && (this._historyOnline ?? (previous.connected!==false))!==online;
    this._historyOnline=online;
    const reconnected=previous&&(contextChanged || gapChanged || priorOwner!==hass.connection);
    if(linkChanged){
      this._configRevision++;
      this._stripCache=null;
      this._needsConnectionRefresh=true;
      if(online)this._historyCache.clear();
    }
    if(reconnected){
      if(contextChanged || gap){
        this._visibleScope=null;
        this._cursor=null;
        this._periods=[];
      }
      this._history=[];this._decisionEvents=[];this._advisorEvents=null;
      this._decisionTo=this._advisorTo=undefined;
      this._needsConnectionRefresh=true;
      this._plotCache.clear();this._stripCache=null;
      this._historyCache.clear();this._series.clear();this._configRevision++;
      this._exportReady=false;
    }
    lbTrackView(this);
    const current = source;
    const liveKey=JSON.stringify([source?.state,source?.attributes?.recommendation_key,source?.attributes?.safety_lock]);
    const changed=this._historyLiveKey!==undefined && liveKey!==this._historyLiveKey;
    this._historyLiveKey=liveKey;
    if(previous && ((!this._day && (linkChanged || reconnected || changed)) || nameChanged || contextChanged)){
      this._stripCache=null;
      this._render();
    }
    const key = `${this._config?.entity||''}:${current?.last_updated||''}:${current?.attributes?.target_temperature||''}`;
    const zone=lbDisplayTimeZone(hass);
    const zoneChanged=this._day&&zone!==this._historyZone;
    this._historyZone=zone;
    if(zoneChanged){
      this._needsConnectionRefresh=true;
      this._historyCache.clear();this._series.clear();this._cursor=null;this._exportReady=false;
    }
    if (!online) return;
    if (!previous || reconnected || linkChanged || nameChanged || zoneChanged || lbLanguage(previous) !== lbLanguage(hass)) {
      this._configRevision++;
      this._stateKey = key;
      this._refresh();
    } else if (lbProfileSignature(previous) !== lbProfileSignature(hass)) {
      this._plotCache.clear();
      this._stripCache=null;
      this._render();
      if (this._stateKey!==key) this._scheduleStateRefresh();
      this._stateKey=key;
    } else if(this._stateKey!==key){
      this._stateKey=key;
      this._scheduleStateRefresh();
    }
  }
  connectedCallback() {
    this._detached = false;
    lbTrackView(this);
    if(typeof IntersectionObserver!=="undefined"){
      this._intersection=new IntersectionObserver(items=>{
        const hidden=!items.at(-1)?.isIntersecting;
        const resume=this._offscreen&&!hidden;
        this._offscreen=hidden;
        if(resume&&this.isConnected)this._refresh();
      });
      this._intersection.observe(this);
    }
    this._visibleAgain=()=>{
      if(!document.hidden&&!this._offscreen&&this.isConnected&&(!this._day||this._needsConnectionRefresh))this._refresh();
    };
    document.addEventListener?.("visibilitychange",this._visibleAgain);
    this._storagePosition = null;
    if (typeof ResizeObserver !== 'undefined') {
      this._resizeObserver = new ResizeObserver(entries=>{
        const size=entries[0]?.contentRect?.width;
        if(Number.isFinite(size) && size>0 && Math.abs(size-this._chartWidth)>3){
          this._chartWidth=size;
          this._plotCache.clear();
          this._stripCache=null;
          this._render();
        }
      });
      this._resizeObserver.observe(this);
    }
    this._timer = setInterval(() => {
      // The state-triggered refresh may already have run just before this
      // poll. Do not perform a duplicate Recorder fetch and SVG rebuild.
      if(!this._day&&Date.now()-this._lastRefreshStart>=30000)this._refresh();
    },60000);
    if(!this._loading)this._refresh();
  }
  disconnectedCallback() {
    this._detached = true;
    lbTrackView(this,true);
    this._intersection?.disconnect();
    this._offscreen=false;
    document.removeEventListener?.("visibilitychange",this._visibleAgain);
    this._historyCache.clear();this._series.clear();this._plotCache.clear();
    this._history=[];this._periods=[];this._decisionEvents=null;this._advisorEvents=null;
    this._axisValueCache.clear();this._stripCache=null;this._exportReady=false;
    this._configRevision++;
    this._refreshAgain = false;
    this._pointerDragging = false;
    this._updateCursorReadout = null;
    this._returnLive();
    if (this._pointerFrame) cancelAnimationFrame(this._pointerFrame);
    this._pointerFrame = null;
    for (const timer of this._helperRefreshTimers) clearTimeout(timer);
    this._helperRefreshTimers.clear();
    clearInterval(this._timer);
    clearTimeout(this._stateRefreshTimer);
    this._stateRefreshTimer=null;
    clearTimeout(this._cursorIdleTimer);
    this._cursorIdleTimer=null;
    clearTimeout(this._emptyHistoryRetryTimer);
    this._emptyHistoryRetryTimer = null;
    this._resizeObserver?.disconnect();
  }
  getCardSize() {return 6;}
  static getConfigElement() {return document.createElement('lueftungsberater-history-card-editor');}
  static getStubConfig() {return {type:'custom:lueftungsberater-history-card'};}
  _scheduleHelperRefresh(revision) {
    const timer = setTimeout(() => {
      this._helperRefreshTimers.delete(timer);
      if (this.isConnected && revision === this._configRevision) this._refresh();
    }, 2200);
    this._helperRefreshTimers.add(timer);
  }
  _persistenceKey() {
    const entity = this._config?.entity;
    if (!entity) return null;
    if (this._storagePosition == null && this.isConnected) {
      const positions = [];
      // Distinguish repeated cards for one room by their slots in this view.
      for (let element = this; element; ) {
        const parent = element.parentNode;
        if (parent?.children) positions.push(Array.prototype.indexOf.call(parent.children, element));
        element = parent || element.host;
      }
      this._storagePosition = positions.reverse().join(".");
    }
    return `lueftungsberater-history:expanded:${window.location?.pathname || ""}:${entity}:${this._storagePosition || ""}`;
  }
  _isExpanded() {
    const key = this._persistenceKey();
    if (key !== this._expandedKey) {
      this._expandedKey = key;
      this._expanded = true;
      try { if (key) this._expanded = window.localStorage.getItem(key) !== "0"; } catch { /* session only */ }
    }
    return this._expanded !== false;
  }
  _setExpanded(value) {
    this._expanded = value;
    const key = this._persistenceKey();
    try { if (key) window.localStorage.setItem(key, value ? "1" : "0"); } catch { /* session only */ }
    this._render();
  }
  _returnLive() {
    this._savedCursor=null;
    clearTimeout(this._cursorIdleTimer);
    this._cursorIdleTimer = null;
    this._cursor = null;
    this._updateCursorReadout?.();
  }
  _selectCursor(timestamp) {
    if (!Number.isFinite(timestamp)) return;
    if (timestamp >= this._end) {
      this._returnLive();
      return;
    }
    this._savedCursor=null;
    this._cursor = Math.max(this._start, timestamp);
    clearTimeout(this._cursorIdleTimer);
    this._cursorIdleTimer = setTimeout(() => {
      // While the native selector owns focus, the in-place update is enough.
      // A deferred full render on blur would remove the next clicked button.
      this._returnLive();
      if (!this.shadowRoot?.activeElement?.matches?.("[data-range]")) this._render();
    }, 5 * 60 * 1000);
  }
  _source() {return this._hass?.states?.[this._config?.entity];}
  _language() {return lbLanguage(this._hass);}
  _fmt(n, digits=1) {return lbNumberOptions(this._hass, digits).format(n);}
  _esc(s) {return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
  _color(metric, index) {
    const fromUser = this._config?.colors?.[metric];
    if (/^#[\da-f]{6}$/i.test(fromUser || '')) return fromUser;
    return lbHistoryDefaultColor(metric);
  }
  _historyNumber(raw) {
    if (typeof raw !== 'string' && typeof raw !== 'number') return null;
    if (String(raw).trim() === '') return null;
    const number = Number(raw);
    return Number.isFinite(number) ? number : null;
  }
  _historyUnit(unit) {
    // Normalize spelling only. A concentration in ppb is not interchangeable
    // with mass/volume without chemical and environmental context.
    const compact=String(unit??'').trim().toLowerCase()
      .replace(/[µμ]/g,'u').replace(/³/g,'3').replace(/\^3/g,'3').replace(/\s+/g,'');
    const aliases={'°c':'c','℃':'c','celsius':'c','°f':'f','℉':'f','fahrenheit':'f',
      'kelvin':'k','%':'percent','percent':'percent','kmh':'km/h',
      'km/h':'km/h','m/s':'m/s','mph':'mph','kn':'kn','kt':'kn','kts':'kn',
      'ug/m3':'ug/m3','mg/m3':'mg/m3','g/m3':'g/m3',
      'vocindex':'index','voc_index':'index'};
    return aliases[compact]||compact;
  }
  _convertHistoryUnit(value, recordedUnit, displayUnit, metricKey='') {
    if(!Number.isFinite(value))return null;
    const from=this._historyUnit(recordedUnit),to=this._historyUnit(displayUnit);
    // Unitless readings are valid only for a confirmed VOC or NO₂ index.
    if(!from && to==='index' && /^(voc|no2)_(in|out)$/.test(String(metricKey||'')))
      return value;
    if(!from||!to||['unknown','unavailable','none','n/a','?'].includes(from)||['unknown','unavailable','none','n/a','?'].includes(to))
      return null;  // Unknown scales are not comparable, even to each other.
    if(from===to)return value;
    const isTemp=x=>x==='c'||x==='f'||x==='k';
    if(isTemp(from)&&isTemp(to)){
      const c=from==='c'?value:from==='f'?(value-32)*5/9:value-273.15;
      return to==='c'?c:to==='f'?c*9/5+32:c+273.15;
    }
    // Factors are expressed relative to milligrams per cubic metre.
    const mass={'ug/m3':.001,'mg/m3':1,'g/m3':1000};
    if(Object.hasOwn(mass,from)&&Object.hasOwn(mass,to))return value*mass[from]/mass[to];
    // Factors are expressed relative to metres per second.
    const speed={'m/s':1,'km/h':1/3.6,'mph':0.44704,'kn':1852/3600};
    if(Object.hasOwn(speed,from)&&Object.hasOwn(speed,to))return value*speed[from]/speed[to];
    const parts={'ppb':1,'ppm':1000};
    if(Object.hasOwn(parts,from)&&Object.hasOwn(parts,to))return value*parts[from]/parts[to];
    // Incompatible/unknown scales are data gaps, never guessed values.
    return null;
  }
  _parseHistorySamples(rows, start, end, metric=null, keepOutageAtStart=false) {
    // Only reuse normalized values from this card's own immutable Recorder
    // rows. A refreshed object (even with the same time and value), a new
    // unit, a mixed series or a historical context must be checked afresh.
    const raw=this._rowViews?.get(rows);
    const previous=raw && metric && this._series.get(metric.key);
    const prior=previous && this._rowViews.get(previous);
    const owner=keepOutageAtStart?this._roomId:null;
    const first=prior && prior.owner===owner && prior.unit===metric.unit && prior.key===metric.key
      ?prior.rows.indexOf(rows[0]):-1;
    const parsed=(rows||[]).map((row,i) => {
      if(first>=0 && prior.rows[first+i]===row){
        const point=previous[first+i-prior.offset];
        if(point && point.carriedFrom==null)return point;
      }
      if(owner && !lbHistoryOwner(row,owner,metric?.key)){
        return {t:Date.parse(row.last_updated||row.last_changed),v:null,foreign:true};
      }
      const number=this._historyNumber(row.state);
      const converted=number!==null && metric
        ?this._convertHistoryUnit(number,row.attributes?.unit_of_measurement,metric.unit,metric.key)
        :number;
      const point={t:Date.parse(row.last_updated||row.last_changed),v:converted,
        // Keep the Recorder's original value alongside its plotting value.
        raw:number!==null?String(row.state).trim():null,
        rawUnit:number!==null?String(row.attributes?.unit_of_measurement??''):null,
        invalidUnit:number!==null && metric!==null && converted===null};
      const attrs=row.attributes;
      if(owner && metric?.key?.endsWith("_out") && attrs?.history_room===owner && attrs.history_metric===metric.key
          && !attrs.source_entity_id && !attrs.source){
        if(!attrs.history_source)point.mirrorCandidate=true;
        if(row.state==="unknown" && (!attrs.history_source || attrs.history_source==="room_helper"))point.helperUnknown=true;
      }
      return point;
    }).filter(point=>Number.isFinite(point.t)&&point.t<=end)
      .sort((a,b)=>a.t-b.t);
    const visible=parsed.filter(point=>point.t>=start);
    // Preserve the *recorded* last-good/outage pair separately from normal
    // measurements. It can precede the visible range by many hours. Never
    // publish it as a current sample or use it for cursor/limit evaluation.
    let priorGood=null,priorOutage=null;
    for(const point of parsed){
      if(point.t>=start)break;
      if(point.foreign){priorGood=priorOutage=null;}
      else if(Number.isFinite(point.v)){priorGood=point;priorOutage=null;}
      else if(priorGood && !priorOutage){
        priorOutage={from:priorGood.t,start:point.t,value:priorGood.v};
      }
    }
    if(priorOutage)visible.outageContext=priorOutage;
    else if(priorGood && visible.length && !visible[0].foreign && !Number.isFinite(visible[0].v)){
      // First outage starts *inside* this window; preceding genuine data is
      // needed only by the orange overlay, never by the value list.
      visible.outageContext={from:priorGood.t,start:visible[0].t,value:priorGood.v};
    }
    // Recorder reports the most recent state preceding the time window.
    // It is a known state at the boundary, not a new sensor observation.
    // Crucially, a last state of unknown/unavailable or an incompatible unit
    // cannot be replaced by an earlier good reading across a real outage.
    const preceding=parsed.filter(point=>point.t<start).at(-1);
    // Once a room helper has recorded an unavailable state, that state is
    // authoritative even when it predates the visible window. Ordinary raw
    // sources retain their historical behavior (no synthetic outage rows).
    if(preceding && (Number.isFinite(preceding.v) || keepOutageAtStart)
        && !visible.some(point=>point.t===start)){
      const carry={...preceding,t:start,carriedFrom:preceding.t};
      const initial=this._historyCache?.get(rows[0]?.entity_id)?.initialAt;
      if(preceding.t===(initial??start-1))carry.initialState=true;
      visible.unshift(carry);
    }
    if(raw && metric && parsed.length===rows.length && visible.length){
      this._rowViews.set(visible,{rows:raw.rows,key:metric.key,unit:metric.unit,owner,
        offset:raw.offset+rows.length-visible.length});
    }
    return visible;
  }
  _historyAxisLabel(timestamp, otherTimestamp, hours) {
    const date=new Date(timestamp),other=new Date(otherTimestamp);
    const locale=lbLocale(this._hass);
    const sameDay=date.toLocaleDateString(locale,lbDateOptions(this._hass,{}))===other.toLocaleDateString(locale,lbDateOptions(this._hass,{}));
    const options=Number(hours)<=6&&sameDay
      ?{hour:'2-digit',minute:'2-digit'}
      :{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit',
        ...(date.getFullYear()!==other.getFullYear()?{year:'numeric'}:{})};
    return lbDateTime(this._hass,date,options);
  }
  _selected() {
    const all = new Set(this._metrics.map(x=>x.key));
    const selected = (Array.isArray(this._config?.metrics) ? this._config.metrics : []).filter(x=>all.has(x));
    if (Array.isArray(this._config?.metrics)) return selected;
    const preferred = this._metrics.find(m=>m.key==='co2_in') || this._metrics[0];
    if (!preferred) return [];
    return this._metrics.filter(m=>m.key.split('_')[0]===preferred.key.split('_')[0]).map(m=>m.key);
  }
  async _refresh() {
    if (this._historyGap || this._detached || this._offscreen || document.hidden || this._hass?.connected===false) return;
    if (this._loading) {this._refreshAgain=true;return;}
    if (!this._hass || !this._config?.entity || !this._hass.callWS) return;
    clearTimeout(this._stateRefreshTimer);
    this._stateRefreshTimer=null;
    this._lastRefreshStart=Date.now();
    const revision=this._configRevision;
    // Keep a valid time window even if the FIRST websocket call fails.
    const hours=Math.max(1,Math.min(720,Number(this._config.hours)||24));
    const day=this._day&&lbCalendarDay(this._hass,this._day);
    if(this._day&&!day){
      this._day=null;
      this._periodChosenAt=0;
      this._cursor=null;
    }
    const end=new Date(day?day[1]:Math.floor(Date.now()/1000)*1000);
    const start=new Date(day?day[0]:end.getTime()-hours*3600000);
    const scope=`${this._config.entity}:${this._config.hours}${this._day?":"+this._day:""}`;
    this._exportReady=false;
    this._periods=[];
    if(this._visibleScope!==scope){
      this._visibleScope=scope;
      this._series=new Map();this._history=[];this._decisionEvents=[];this._advisorEvents=null;
      this._decisionTo=this._advisorTo=undefined;
      this._plotCache.clear();this._stripCache=null;
      this._cursor=null;
    }
    this._start=start.getTime();this._end=end.getTime();
    if (this._cursor !== null && (this._cursor<this._start || this._cursor>this._end)) this._returnLive();
    const checkRevision=()=>{if(revision!==this._configRevision){const error=new Error('stale history request');error.stale=true;throw error;}};
    this._loading = true;
    this._exportFailed=false;
    lbNotifyHistoryEditors(this);
    this._notice = null;
    if(this._needsConnectionRefresh){
      this._needsConnectionRefresh=false;
      this._render();
    }
    try {
      // Ignore late results after a range change.
      const lang=this._language();
      // Localized recommendation names rarely change. Avoid querying their
      // large lookup on every sensor tick, but invalidate on language change.
      const labelsCached=this._labelsLanguage===lang && this._labelsCache;
      const [metrics,labels,roomInfo] = await Promise.all([
        this._hass.callWS({type:'lueftungsberater/history_metrics',entity:this._config.entity}),
        labelsCached?Promise.resolve(this._labelsCache):this._hass.callWS({type:'lueftungsberater/history_recommendations',language:lang}),
        this._hass.callWS({type:'lueftungsberater/history_room_info',entity:this._config.entity,
          ...(lbDisplaySettings(this._config).show_windows?{include_windows:true}:{})}),
      ]);
      checkRevision();
      this._metrics=Array.isArray(metrics)?metrics:[];
      this._recommendationLabels=labels;
      this._labelsLanguage=lang;
      this._labelsCache=labels;
      const source=this._source()?.attributes;
      if(!roomInfo.room || (source?.room_id && source.room_id!==roomInfo.room)
          || (source?.room_name && roomInfo.room_name && source.room_name!==roomInfo.room_name)){
        this._roomPending=true;
        throw new Error("Unconfirmed history room");
      }
      if(this._roomId && this._roomId!==roomInfo.room){
        this._replaceRoom=true;
        this._cursor=this._savedCursor=null;
        this._history=[];
        this._decisionEvents=this._advisorEvents=null;
        this._decisionTo=this._advisorTo=undefined;
        this._axisValueCache.clear();
        this._enableRequested.clear();
        this._helperMissingSince.clear();
        this._series.clear();
        this._historyCache.clear();
        this._plotCache.clear();
        this._stripCache=null;
      }
      this._roomPending=false;
      this._roomId = roomInfo.room;
      this._recorderExcluded = Array.isArray(roomInfo.recorder_excluded) ? roomInfo.recorder_excluded : [];
      this._roomName = roomInfo.room_name || this._source()?.attributes?.room_name || this._roomName;
      const enabled = new Set(roomInfo.enabled||[]);
      const disabledHelpers = new Set(roomInfo.disabled||[]);
      const failedHelpers = new Set(roomInfo.failed||[]);
      this._historyStoreReadonly = roomInfo.history_store_readonly === true;
      this._failedHistoryMetrics = [...failedHelpers];
      if (this._historyStoreReadonly) {
        this._notice = lbT(this._hass, 'history.history_preferences_are_damaged_or_unreadable');
      } else if (failedHelpers.size) {
        const labels = [...failedHelpers].join(', ');
        const unavailable = roomInfo.failure_reason === 'registry_unavailable';
        this._notice = (unavailable
          ? (lbT(this._hass, 'history.history_entity_registration_could_not_be'))
          : (lbT(this._hass, 'history.history_helper_registration_failed_after_repeated'))) + ` (${labels}).`;
      }
      const knownHelpers = new Map(Object.entries(roomInfo.helpers||{}));
      const selected = this._selected();
      const advisor = this._source();
      const room = advisor?.attributes?.room_name;
      const lookupMirrors = () => {
        const list = Object.values(this._hass.states||{}).filter(s=>s.attributes?.history_room && s.attributes?.history_metric);
        const found = new Map();
        for (const s of list) {
          if (s.attributes.history_room && s.attributes.history_room === this._roomId) {
            if(s.attributes.history_metric==='surface_humidity' && s.attributes.history_revision!==2)continue;
            found.set(s.attributes.history_metric,s.entity_id);
          }
        }
        return found;
      };
      const toRead = new Map();
      for (const key of selected) {
        const metric = this._metrics.find(x=>x.key===key);
        if (!metric) continue;
        if(metric.recording==="excluded"){
          this._recorderExcluded.push(metric.source);
          continue;
        }
        const source=[metric.source,metric.history_source].find(id=>
          typeof id==="string" && /^(sensor|number|input_number)\.\w+$/.test(id));
        if(source)toRead.set(key,source);
      }
      // Keep a historical recommendation even before this card was installed.
      toRead.set('__advisor',this._config.entity);
      // Persistent opt-in comes exclusively from saved dashboard configurations.
      // Fetch already-known helper timelines in the SAME Recorder request as
      // raw sources, instead of a second round trip for every range switch.
      const initialHelpers=lookupMirrors();
      for(const [key,id] of knownHelpers)initialHelpers.set(key,id);
      const windows=lbDisplaySettings(this._config).show_windows&&Array.isArray(roomInfo.windows)
        ?roomInfo.windows.filter(id=>/^(cover|binary_sensor)\.[a-z0-9_]+$/.test(id)):[];
      // Recording is planned for the longest saved period. Read the original
      // absolute humidity in its own time window, even with a longer sibling.
      const rawStart=m=>m?.raw_retention_days>0 ? Date.now()-m.raw_retention_days*86400000 : Infinity;
      const dualSource=key=>/^(o3|no2|pm25|pm10|co2|temp|humidity|wind|gust)_out$/.test(key);
      const direct=new Set(this._metrics.filter(m=>!dualSource(m.key) && (m.recording==="excluded" ||
        (m.raw_retention_days>0 ? start.getTime()>=rawStart(m) : m.recording==="direct"))).map(m=>m.key));
      for(const key of direct)initialHelpers.delete(key);
      this._sourceIds=new Map(selected.map(key=>[key,[toRead.get(key),initialHelpers.get(key)].filter(Boolean)]));
      const wanted=[...windows,...toRead.values(),...selected.map(key=>initialHelpers.get(key)),initialHelpers.get('decision')].filter(Boolean);
      const retained=new Set(wanted);
      for(const id of this._historyCache.keys())if(!retained.has(id))this._historyCache.delete(id);
      const recoverIds=new Set(selected.flatMap(key=>[toRead.get(key),initialHelpers.get(key)]).filter(Boolean));
      // Both Recorder sources of a metric use the same strict unit validator
      // as the displayed curve. A numeric state with an incompatible unit
      // must NOT become a valid last-known-value anchor.
      const historyMetricsById=new Map();
      for(const key of selected){
        const metric=this._metrics.find(item=>item.key===key);
        if(!metric)continue;
        for(const id of [toRead.get(key),initialHelpers.get(key)])
          if(id)historyMetricsById.set(id,metric);
      }
      let historical = await this._getHistory([...new Set(wanted)],start,end,recoverIds,historyMetricsById);
      const initialFetchFailures=new Set(this._historyFetchFailed);
      checkRevision();
      const byId = new Map(historical.map(a=>[a[0]?.entity_id,a]));
      // A numeric Recorder state alone is not a usable history point. The
      // original unit must be convertible into the selected metric's scale.
      const sourceIds=new Map(toRead);
      // Backend watches saved cards and repairs existing helpers. A preview
      // reads existing history without changing any recording preferences.
      const mirrorMap = lookupMirrors();
      for (const [key,id] of knownHelpers) mirrorMap.set(key,id);
      // An existing helper is the durable room-specific timeline, even if an
      // original source happens to have one older, valid Recorder sample.
      for(const key of direct)mirrorMap.delete(key);
      for (const key of selected) if (mirrorMap.get(key)) toRead.set(key,mirrorMap.get(key));
      if (mirrorMap.get('decision')) toRead.set('__decision',mirrorMap.get('decision'));
      const changedIds = [...new Set(toRead.values())].filter(id=>!retained.has(id)&&!byId.has(id));
      if (changedIds.length) {
        historical = historical.concat(await this._getHistory(changedIds,start,end,recoverIds,historyMetricsById));
        for(const id of initialFetchFailures)this._historyFetchFailed.add(id);
        checkRevision();
        for (const series of historical) if(series[0]?.entity_id) byId.set(series[0].entity_id, series);
      }
      // An offline helper may only have a recorded unit.
      for (const key of selected) {
        const metric = this._metrics.find(m=>m.key===key);
        if (!metric || metric.unit || !/^(voc|no2|o3)_/.test(key)) continue;
        const rows = byId.get(toRead.get(key)) || [];
        const last = [...rows].reverse().find(row =>
          (!mirrorMap.has(key) || lbHistoryOwner(row,this._roomId,key)) &&
          this._historyNumber(row.state)!==null &&
          ['index','ppb','ppm','ug/m3','mg/m3'].includes(this._historyUnit(row.attributes?.unit_of_measurement)));
        if (last) {
          metric.unit = String(last.attributes.unit_of_measurement);
          // An offline unit recovery is not evidence of current limit bands.
          metric.low = null;
          metric.high = null;
        }
      }
      const starts=[];
      const series=new Map(selected.map(key=>{
        const metric=this._metrics.find(m=>m.key===key);
        const helperId=mirrorMap.get(key);
        const sourceId=sourceIds.get(key);
        let rows=sourceId?byId.get(sourceId):null;
        const helper=this._parseHistorySamples(
          helperId?lbOwnedHelperRows(byId.get(helperId),this._roomId,key,rows):null,
          start.getTime(),end.getTime(),metric,true);
        if (helperId && helperId===sourceId) return [key,helper];
        const assigned=metric?.history_from;
        if(rows && assigned)rows=rows.filter((row,index)=>{
          const t=Date.parse(row.last_updated||row.last_changed);
          if(t>=assigned || t===metric.history_initial)return true;
          // HA may date the initial state at the query boundary.
          return index===0 && metric.history_initial<t && Math.abs(start.getTime()-t)<=1;
        });
        const from=Math.max(start.getTime(),assigned||0);
        const source=from>end.getTime()?[]:this._parseHistorySamples(rows,from,end.getTime(),metric);
        if (!helper.length) return [key,source];
        if (dualSource(key) && (source.length || source.outageContext)) {
          const directRecorded=metric.recording==="direct" || metric.history_source===sourceId;
          const directActive=metric.recording==="direct" && !metric.helper_required
            && !this._historyFetchFailed.has(sourceId) && !this._historyFetchFailed.has(helperId)
            && (!assigned || assigned<start.getTime());
          const a=source[0], b=helper[0];
          if(a?.initialState && b?.initialState && a.t===b.t && a.v!==b.v
              && Number.isFinite(a.v) && Number.isFinite(b.v) && directRecorded
              && !this._historyFetchFailed.has(sourceId) && !this._historyFetchFailed.has(helperId)){
            starts.push({key,source,helper,sourceId,helperId,assigned,directActive});
            return [key,[]];
          }
          return [key,this._mergeOutdoorHistory(source,helper,directRecorded,directActive)];
        }
        if (metric?.raw_retention_days>0 && source.length && !this._historyFetchFailed.has(sourceId)) {
          // Respect unavailable, unknown and invalid-unit events from the
          // authoritative raw timeline. Never interpolate gaps between sources.
          const recent=source.filter(point=>point.t>=rawStart(metric));
          if(recent.length){
            const older=helper.filter(point=>point.t<recent[0].t);
            if(older.length)recent[0]={...recent[0],sourceBoundary:true};
            const merged=[...older,...recent];
            if(source.outageContext)merged.outageContext=source.outageContext;
            return [key,merged];
          }
        }
        // A recorded 'unavailable'/invalid unit is still a real helper
        // state, not an empty series. Never replace it with an old raw
        // measurement and then carry that measurement through the outage.
        // The helper is authoritative from its first recorded event onwards.
        const first=helper[0].t;
        const last=helper[helper.length-1].t;
        const prefix=source.filter(point=>point.t<first);
        // Raw recording can resume after a *valid* helper state, with a
        // visible source boundary. It must not override a known outage.
        const suffix=Number.isFinite(helper[helper.length-1].v)
          ? source.filter(point=>point.t>last) : [];
        const helperPeriod=helper.map((point,i)=>(i===0 && prefix.length)
          ? {...point,sourceBoundary:true} : point);
        if(suffix.length) suffix[0]={...suffix[0],sourceBoundary:true};
        const merged=[...prefix,...helperPeriod,...suffix].sort((a,b)=>a.t-b.t);
        // Array metadata is deliberately *not* a sample. An old good value
        // may only anchor the orange stale overlay, never a cursor reading.
        if(helper.outageContext || source.outageContext)
          merged.outageContext=helper.outageContext||source.outageContext;
        return [key,merged];
      }));
      if(starts.length){
        await this._resolveOutdoorStarts(starts,byId,start.getTime());
        checkRevision();
        for(const {key,source,helper,directActive} of starts)
          series.set(key,this._mergeOutdoorHistory(source,helper,true,directActive));
      }
      this._series=series;
      if(this._historyFetchFailed.size){
        if(this._day)this._needsConnectionRefresh=true;
        const failureCount=this._historyFetchFailed.size;
        this._notice=(lbT(this._hass, 'history.failurecount_history_source_s_unavailable_other', {failureCount}));
      }
      this._historyInvalidUnits=selected.some(key=>(this._series.get(key)||[]).some(point=>point.invalidUnit));
      // Display range starts at the oldest genuine measurement while a fresh
      // recording grows. Never let a new sensor reset the shared time origin.
      // Recorder's synthetic preceding state at the query boundary is not a
      // measurement, so it must not make an hour-old history look 30 days old.
      const windowRange={first:Infinity};
      this._periods=lbPeriods(windows,byId,start.getTime(),end.getTime(),windowRange);
      this._updateGrowingWindow(start.getTime(),end.getTime(),selected);
      this._plotCache.clear();
      const parseStatus = (row,kind) => {
        const t=Date.parse(row.last_updated||row.last_changed);
        if(kind==='decision' && !lbHistoryOwner(row,this._roomId,kind))
          return {t,kind,key:'unknown',attrs:{}};
        return {t,kind,key:row.state,attrs:kind==='decision'?row.attributes||{}:{}};
      };
      const advisorRows = byId.get(this._config.entity)||[];
      const decisions = lbOwnedHelperRows(byId.get(toRead.get('__decision')),this._roomId,'decision',advisorRows);
      this._history = [...advisorRows.map(x=>parseStatus(x,'advisor')),
          ...(decisions||[]).map(x=>parseStatus(x,'decision'))]
        .filter(x=>Number.isFinite(x.t)).sort((a,b)=>a.t-b.t);
      if(!selected.length && windows.length){
        // A confirmed closed contact is a real observation too. Retain the
        // accompanying status trace without inventing an open interval.
        const firstStatus=this._history.find(row=>!["unknown","unavailable",""].includes(row.key));
        this._start=Math.max(start.getTime(),Math.min(this._start,windowRange.first,firstStatus?.t??Infinity));
      }
      this._decisionTo=this._historyCache.get(toRead.get('__decision'))?.to;
      this._advisorTo=this._historyCache.get(this._config.entity)?.to;
      this._decisionEvents=this._history.filter(x=>x.kind==='decision');
      this._advisorEvents=this._history.filter(x=>x.kind==='advisor');
      this._stripCache=null;
      // A just-enabled helper can register later than the first 2.2-second
      // requery. Give empty helper timelines a handful of prompt followups,
      // without spinning forever when Recorder is unavailable or filtered.
      const awaitingFirstSamples=[...new Set([...selected,'decision'])].some(key=>{
        const id=mirrorMap.get(key);
        return id && !disabledHelpers.has(key) &&
          !this._recorderExcluded.includes(id) && !this._historyFetchFailed.has(id) &&
          !(byId.get(id)||[]).length;
      });
      if(this.isConnected && awaitingFirstSamples && this._emptyHistoryRetryCount<4
          && !this._emptyHistoryRetryTimer){
        this._emptyHistoryRetryCount++;
        this._emptyHistoryRetryTimer=setTimeout(()=>{
          this._emptyHistoryRetryTimer=null;
          if(this.isConnected && revision===this._configRevision)this._refresh();
        },3500);
      } else if(!awaitingFirstSamples){
        clearTimeout(this._emptyHistoryRetryTimer);
        this._emptyHistoryRetryTimer=null;
      }
      // Follow the moving right edge only when the cursor was actually there.
      // A manually selected historical timestamp must survive refreshes.
      this._exportReady=true;
      lbTrackView(this);
      this._end=end.getTime();
      const saved=this._savedCursor;
      if(saved && roomInfo.room){
        this._savedCursor=null;
        if(saved.room===roomInfo.room && saved.scope===scope
            && saved.time>=this._start && saved.time<this._end)this._cursor=saved.time;
      }
      if (this._cursor !== null && (this._cursor>this._end || this._cursor<this._start)) this._returnLive();
    } catch (error) {
      if (!error?.stale && revision === this._configRevision) {
        if (this._day) {
          this._needsConnectionRefresh=true;
          this._exportReady=false;
        }
        this._exportFailed=true;
        console.warn('[Lüftungsassistent] History refresh failed',error);
        this._notice = lbT(this._hass, 'history.history_loading_failed_check_the_ha');
      }
    } finally {
      this._loading=false;
      if(revision===this._configRevision){
        this._render();
        lbNotifyHistoryEditors(this);
      }
      if(!this._detached && (this._refreshAgain || revision!==this._configRevision)){
        this._refreshAgain=false;
        Promise.resolve().then(()=>this._refresh());
      }
    }
  }
  async _resolveOutdoorStarts(pairs,byId,start) {
    // Recorder can give both preceding states the same synthetic start time.
    // Ask once for their order, never for a new measurement.
    const cache=this._boundaryOrder??=new WeakMap();
    const groups=new Map();
    const select=({source,helper},order)=>{
      if(order!=="local")source.shift();
      if(order!=="helper")helper.shift();
    };
    for(const pair of pairs){
      const raw=byId.get(pair.sourceId)[0], mirror=byId.get(pair.helperId)[0];
      const saved=cache.get(mirror);
      if(saved?.raw===raw && saved.assigned===pair.assigned){
        select(pair,saved.order);
        continue;
      }
      const from=Math.max(start-24*3600000,pair.assigned||0);
      if(!groups.has(from))groups.set(from,[]);
      groups.get(from).push({pair,raw,mirror});
    }
    await Promise.all([...groups].map(async ([from,pending])=>{
      const ids=new Set(pending.flatMap(({pair})=>[pair.sourceId,pair.helperId]));
      const prior=new Map();
      if(from<start){
        const url=`history/period/${encodeURIComponent(new Date(from).toISOString())}?filter_entity_id=${encodeURIComponent([...ids].join(','))}&end_time=${encodeURIComponent(new Date(start).toISOString())}&significant_changes_only=0`;
        try{
          for(const rows of await lbHistoryRequest(this._hass,url)){
            if(rows?.length)prior.set(rows[0].entity_id,rows.at(-1));
          }
        }catch{
          // A missing history segment cannot establish which value was current.
          prior.clear();
        }
      }
      const timestamp=(id,row)=>{
        const previous=prior.get(id);
        if(!previous || previous.entity_id!==id || row.entity_id!==id || previous.state!==row.state
            || previous.attributes?.unit_of_measurement!==row.attributes?.unit_of_measurement)return null;
        const t=Date.parse(previous.last_updated||previous.last_changed);
        return t>=from && t<start?t:null;
      };
      for(const {pair,raw,mirror} of pending){
        const a=timestamp(pair.sourceId,raw), b=timestamp(pair.helperId,mirror);
        const owned=attrs=>attrs?.history_room===this._roomId && attrs.history_metric===pair.key;
        let order=null;
        if(a!==null && b!==null && (a!==b || a>from)
            && owned(mirror.attributes) && owned(prior.get(pair.helperId)?.attributes))
          order=b>a?"helper":"local";
        cache.set(mirror,{raw,assigned:pair.assigned,order});
        select(pair,order);
      }
    }));
  }
  _mergeOutdoorHistory(local,model,directRecorded=false,directActive=false) {
    const merged=[];
    // Older room helpers mirrored direct measurements without a source ID.
    // Require two ordered pairs at separate times, with no intervening
    // events. A single matching value or a short delay is inconclusive.
    const maxMirrorLagMs=5000;
    const paired=(i,j)=>{
      const raw=local[i], helper=model[j];
      return helper?.mirrorCandidate && Number.isFinite(raw?.v) && raw.v===helper.v
        && raw.carriedFrom==null && helper.carriedFrom==null
        && raw.rawUnit && helper.rawUnit && raw.t<=helper.t && helper.t-raw.t<=maxMirrorLagMs
        && helper.t<(local[i+1]?.t??Infinity) && (model[j-1]?.t??-Infinity)<raw.t;
    };
    const pairedBeforeStart=()=>{
      const raw=local[0],helper=model[0];
      if(raw.carriedFrom==null || helper.carriedFrom==null || raw.t!==helper.t
          || !helper.mirrorCandidate || !Number.isFinite(raw.v) || raw.v!==helper.v
          || !raw.rawUnit || !helper.rawUnit)return false;
      if(!raw.initialState && !helper.initialState){
        const lag=helper.carriedFrom-raw.carriedFrom;
        return lag>=0 && lag<=maxMirrorLagMs;
      }
      // HA replaces both earlier timestamps with the query boundary. Only
      // trust the same change in both streams followed by helper deactivation.
      return directActive && raw.initialState && helper.initialState
        && raw.carriedFrom===helper.carriedFrom && raw.v!==local[1].v
        && model[2]?.helperUnknown && model[2].t<=(local[2]?.t??Infinity);
    };
    let i=0, j=0, active=null;
    while(i<local.length || j<model.length){
      const time=Math.min(local[i]?.t??Infinity,model[j]?.t??Infinity);
      const raw=local[i]?.t===time ? local[i++] : null;
      const fallback=model[j]?.t===time ? model[j++] : null;
      let point=raw || fallback;
      let next=null;
      if(raw?.carriedFrom!=null && fallback?.carriedFrom!=null
          && Number.isFinite(fallback.v) && fallback.v!==raw.v && fallback.carriedFrom>raw.carriedFrom){
        point=fallback;
        next="model";
      }else if(Number.isFinite(raw?.v)){
        next="local";
      }else if(Number.isFinite(fallback?.v)){
        if(directRecorded && !raw && active==="local" && paired(i-1,j-1)
            && (paired(i-2,j-2) || paired(i,j) || (i===2 && j===2 && pairedBeforeStart())))continue;
        point=fallback;
        next="model";
      }else if((!raw && active==="local") || (!fallback && active==="model")){
        // A failure in the inactive source cannot end the current reading.
        continue;
      }
      merged.push(active && active!==next ? {...point,sourceBoundary:true} : point);
      active=next;
    }
    const context=[local.outageContext,model.outageContext].filter(Boolean).sort((a,b)=>b.from-a.from)[0];
    if(context && !merged.some(point=>point.t<=context.start && Number.isFinite(point.v)))
      merged.outageContext=context;
    return merged;
  }
  async _getHistory(ids,start,end,recoverIds=new Set(),metricById=new Map()) {
    if (!ids.length) return [];
    const requestRevision=this._configRevision;
    const startMs=start.getTime(), endMs=end.getTime();
    // Pure renderer callers may omit the optional source map. The runtime
    // supplies an explicit metric for every source/helper; tests with one
    // selected metric may safely infer that metric too.
    const metricFor=id=>metricById.get(id)
      ||this._metrics?.find(m=>m.source===id || m.helper_entity_id===id)
      ||(recoverIds.size===1 && this._metrics?.length===1 ? this._metrics[0] : null);
    const usable=(row,id)=>{
      const number=this._historyNumber(row?.state);
      if(number===null)return false;
      const metric=metricFor(id);
      return !metric || this._convertHistoryUnit(number,row?.attributes?.unit_of_measurement,metric.unit,metric.key)!==null;
    };
    // A different room/range must not reuse the previous history. Moving
    // 30-day windows keep their unchanged raw rows and fetch only new data.
    const scope=`${this._config.entity||''}`;
    if(this._historyCacheScope!==scope){
      this._historyCache.clear();this._historyCacheScope=scope;
    }
    const rowTime=row=>Date.parse(row.last_updated||row.last_changed);
    const lowerBound=(rows,time)=>{
      let lo=0,hi=rows.length;
      while(lo<hi){
        const mid=(lo+hi)>>1;
        if(rowTime(rows[mid])<time)lo=mid+1;else hi=mid;
      }
      return lo;
    };
    const cached=[],missing=[];
    for(const id of new Set(ids)){
      const entry=this._historyCache.get(id);
      if(!entry || entry.from>startMs)missing.push(id);
      else cached.push(id);
    }
    const fetch=async(queryIds, from)=>{
      if(!queryIds.length)return;
      // Query one millisecond before the first visible instant so HA's
      // carried boundary row stays context and a real boundary row survives.
      // During overlap the cache already contains that context.
      const delta=queryIds.every(id=>{
        const prior=this._historyCache.get(id);
        return prior&&prior.from<from&&prior.to>=from;
      });
      const queryStart=delta?from:from-1;
      const url=`history/period/${encodeURIComponent(new Date(queryStart).toISOString())}?filter_entity_id=${encodeURIComponent(queryIds.join(','))}&end_time=${encodeURIComponent(end.toISOString())}&significant_changes_only=0${delta?"&skip_initial_state=1":""}`;
      const response=await lbHistoryRequest(this._hass,url);
      if(requestRevision!==this._configRevision||this._detached)return;
      const groups=new Map((Array.isArray(response)?response:[]).filter(group=>group?.length).map(group=>[group[0].entity_id,group]));
      for(const id of queryIds){
        const previous=this._historyCache.get(id);
        const merge=previous && from>previous.from && previous.to>=from ? previous.rows : [];
        // The retained prefix was sorted and deduplicated on the previous
        // read. Reconcile only the actual overlap, including late arrivals.
        const incoming=(groups.get(id)||[]).filter(row=>Number.isFinite(rowTime(row)));
        let boundary=from;
        if(merge.length)for(const row of incoming)boundary=Math.min(boundary,rowTime(row));
        const cut=lowerBound(merge,boundary);
        const combined=new Map();
        for(const row of [...merge.slice(cut),...incoming]){
          // The overlap is intentional: updates to recent HA states replace
          // older cached copies rather than duplicating cursor samples.
          combined.set(`${row.last_updated||row.last_changed}:${row.state}`,row);
        }
        const tail=[...combined.values()].sort((a,b)=>rowTime(a)-rowTime(b));
        const ordered=cut?merge.slice(0,cut).concat(tail):tail;
        // Keep enough Recorder rows to revisit other time ranges, but cap
        // the cache to the supported 30-day horizon plus one left-edge state.
        const base=previous && from>previous.from && previous.to>=from ? previous.from : startMs;
        const floor=Math.max(base,endMs-720*3600000);
        const left=lowerBound(ordered,floor);
        const leading=left?ordered[left-1]:null;
        const retained=ordered.slice(Math.max(0,left-1),lowerBound(ordered,endMs+1));
        // When a later disconnect passes the cache boundary, retain its
        // newest real good/outage pair before discarding historical rows.
        // Otherwise an older, already recovered outage could anchor a newer
        // failure at the wrong stale value after weeks of running.
        let lastGood=null,firstBad=null;
        for(const row of ordered){
          const timestamp=Date.parse(row.last_updated||row.last_changed);
          if(timestamp>=floor)break;
          if(usable(row,id)){lastGood=row;firstBad=null;}
          else if(lastGood && !firstBad)firstBad=row;
        }
        const rolloverSeed=leading && !usable(leading,id) && lastGood && firstBad
          ?{good:lastGood,outage:firstBad}:null;
        this._historyCache.set(id,{from:floor,to:endMs,rows:retained,
          initialAt:delta?previous.initialAt:queryStart,
          outageSeed:rolloverSeed||(merge.length?previous.outageSeed:null),
          outageProbeBefore:merge.length?previous.outageProbeBefore:null});
      }
    };
    this._historyFetchFailed=new Set();
    const safeFetch=async(ids,from)=>{
      if(!ids.length)return;
      try {await fetch(ids,from);} catch(error) {
        console.warn('[Lüftungsassistent] History REST request failed',error);
        // A broken source must not prevent other configured curves loading.
        // On a partial failure, independent retries run concurrently rather
        // than seven successive full REST round trips.
        await Promise.all(ids.map(async id=>{
          try {await fetch([id],from);} catch(sourceError){
            this._historyFetchFailed.add(id);
            console.warn('[Lüftungsassistent] History source unavailable',id,sourceError);
          }
        }));
      }
    };
    await safeFetch(missing,startMs);
    // Freshly activated helpers are often empty on their first Recorder read.
    // Recheck an empty result promptly, without polling nonempty histories.
    const due=cached.filter(id=>{
      const entry=this._historyCache.get(id);
      return endMs-entry.to >= (entry.rows.length ? 55000 : 1500);
    });
    if(due.length){
      const from=Math.max(startMs,Math.min(...due.map(id=>this._historyCache.get(id).to))-5*60000);
      await safeFetch(due,from);
    }
    // An unavailable first row hides the last reading before an outage.
    // Search only selected numerical sources and cache misses as well as hits.
    const intervals=[6,48,7*24,31*24].map(hours=>hours*3600000);
    const findSeed=(rows,id)=>{
      let good=null,outage=null;
      for(const row of rows){
        if(usable(row,id)){good=row;outage=null;}
        else if(good && !outage)outage=row;
      }
      return good&&outage&&!usable(rows.at(-1),id)?{good,outage}:null;
    };
    await Promise.all([...new Set(ids)].filter(id=>recoverIds.has(id)).map(async id=>{
      const entry=this._historyCache.get(id);
      if(!entry||this._historyFetchFailed.has(id))return;
      const before=entry.rows.slice(0,lowerBound(entry.rows,startMs+1));
      const first=before.at(-1)||entry.rows.find(row=>rowTime(row)>=startMs);
      if(!first)return;
      // Re-evaluate on EACH requested left edge. A recovered real value
      // followed by another outage supersedes an earlier persisted seed,
      // even before the 30-day Recorder cache is trimmed.
      const prior=entry.outageSeed && usable(entry.outageSeed.good,id)
        && !usable(entry.outageSeed.outage,id) ? entry.outageSeed : null;
      const combinedBefore=prior?[prior.good,prior.outage,...before]
        .filter(row=>rowTime(row)<=startMs).sort((a,b)=>rowTime(a)-rowTime(b)) : before;
      const existing=findSeed(combinedBefore,id);
      if(existing){
        entry.outageSeed=existing;
        return;
      }
      // A good value at the boundary is not an outage. A recovery also
      // invalidates an old seed when a later failure has no usable context.
      if(usable(first,id)){
        if(prior && before.some(row=>rowTime(row)>rowTime(prior.outage) && usable(row,id)))
          entry.outageSeed=null;
        return;
      }
      entry.outageSeed=null;
      // A failed lookup must not cause four more REST requests every minute.
      // On a later, wider period selection the cache can still be searched.
      let queried=entry.outageProbeBefore??startMs;
      for(const interval of intervals){
        const from=startMs-interval;
        if(from>=queried)continue;
        try{
          const url=`history/period/${encodeURIComponent(new Date(from).toISOString())}?filter_entity_id=${encodeURIComponent(id)}&end_time=${encodeURIComponent(new Date(startMs).toISOString())}&significant_changes_only=0`;
          const result=await lbHistoryRequest(this._hass,url);
          const historic=(Array.isArray(result)?result:[]).flat().filter(row=>row?.state!==undefined && Number.isFinite(rowTime(row)) && rowTime(row)<=startMs);
          const combined=[...historic,...before].sort((a,b)=>rowTime(a)-rowTime(b));
          const seed=findSeed(combined,id);
          entry.outageProbeBefore=from;
          if(seed){entry.outageSeed=seed;break;}
        }catch(error){
          console.warn('[Lüftungsassistent] Older outage context unavailable',id,error);
          break; // Never claim to have searched a failed time range.
        }
        queried=from;
      }
    }));
    return [...new Set(ids)].map(id=>{
      const entry=this._historyCache.get(id);
      const rows=entry?.rows||[];
      const offset=Math.max(0,lowerBound(rows,startMs)-1);
      const slice=rows.slice(offset,lowerBound(rows,endMs+1));
      // Outage seed rows predate the visible window, and are not new
      // measurements. The parser strips them from the normal series while
      // retaining their provenance for the orange stale overlay.
      const seed=entry?.outageSeed;
      // Seeds describe the outage *active at this left edge*, never a
      // replacement measurement or a future outage from another period.
      const atBoundary=rows[lowerBound(rows,startMs+1)-1];
      const relevantSeed=seed && rowTime(seed.outage)<=startMs
        && (!atBoundary || !usable(atBoundary,id)) ?seed:null;
      if(!relevantSeed && slice.every(row=>row.entity_id)){
        // Cache metadata weakly, so detaching or deselecting a series
        // releases it. No extra copy of the original samples is retained.
        (this._rowViews??=new WeakMap()).set(slice,{rows,offset});
        if(entry&&this._historyFetchFailed.has(id))slice.coveredUntil=entry.to;
        return slice;
      }
      const actual=relevantSeed?[relevantSeed.good,relevantSeed.outage,...slice]:slice;
      const unique=new Map(actual.map(row=>[`${row.last_updated||row.last_changed}:${row.state}`,row]));
      const result=[...unique.values()].sort((a,b)=>rowTime(a)-rowTime(b))
        .map(row=>row.entity_id?row:{...row,entity_id:id});
      if(entry&&this._historyFetchFailed.has(id))result.coveredUntil=entry.to;
      return result;
    });
  }
  _historicalDecision(at) {
    if(!Number.isFinite(at) || this._roomPending || this._historyGap)return null;
    // A room decision has its own, authoritative Recorder timeline. Later
    // technical advisor updates never replace its perspective or color.
    const decisions=this._decisionEvents || this._history.filter(x=>x.kind==='decision');
    const recorded=this._atOrBefore(decisions,at);
    const fallback=this._atOrBefore(this._advisorEvents || this._history.filter(x=>x.kind==='advisor'),at);
    const decision=recorded || fallback;
    const through=recorded ? this._decisionTo : this._advisorTo;
    if(!this._day && at===this._end && this._cursor==null){
      const live=this._source();
      if(this._hass?.connected===false)return null;
      if(live?.state && !['unknown','unavailable'].includes(live.state)){
        const attrs=live.attributes||{};
        const key=attrs.recommendation_key||live.state;
        if(attrs.safety_lock)return {key:key==='close_now'?'close_now':'keep_closed',color:'locked'};
        if(at>through||key!==decision?.key||decision?.attrs?.safety_lock)
          return {key,color:attrs.display_mode==='room_air'?attrs.room_status:attrs.ventilation_status};
      }else if(live||Number.isFinite(through))return null;
    }
    if(at>through)return null;
    if(!decision || ['unknown','unavailable'].includes(decision.key))return null;
    const attrs=decision.attrs||{};
    const perspective=attrs.display_mode || this._source()?.attributes?.display_mode || 'room_air';
    let color=null;
    if (decision.kind==='decision') {
      if (attrs.safety_lock) color='locked';
      else if (perspective==='room_air') color=attrs.room_status || null;
      else if (attrs.action_semantics_version===1 && attrs.ventilation_suitability_status)
        color=attrs.ventilation_suitability_status;
      else color=attrs.ventilation_status || null;
    }
    // Recorder history must show the exact recommendation that was stored
    // then; don't silently replace it based on today's display mode.
    const key=decision.key || (perspective==='room_air'
      ? attrs.room_recommendation_key : attrs.ventilation_recommendation_key);
    return key ? {key,color:color||null} : null;
  }
  _statusPaint(status) {
    return ({green:'var(--success-color,#43a047)',yellow:'#f9c74f',orange:'#f57c00',red:'var(--error-color,#db4437)',locked:'#ffffff'})[status]||'var(--secondary-text-color,#999)';
  }
  _atOrBefore(data, at) {
    let lo=0,hi=data.length;
    while(lo<hi){const mid=(lo+hi)>>1;if(data[mid].t<=at)lo=mid+1;else hi=mid;}
    return lo?data[lo-1]:null;
  }
  _updateGrowingWindow(requestedStart, end, selected=this._selected()) {
    // There is only ONE clock for all selected curves. A later-added CO2
    // trace joins at its real time instead of restarting at the left edge.
    let first=lbDisplaySettings(this._config).show_windows?this._periods?.[0]?.[0]??Infinity:Infinity;
    let hasPreWindowState=false;
    for(const key of selected){
      // Every series is chronological. Only its first genuine reading is
      // needed, so thousands of Recorder samples do not slow every update.
      const series=this._series.get(key)||[];
      const context=series.outageContext;
      if(context && context.start<=requestedStart && Number.isFinite(context.value))
        hasPreWindowState=true;
      for(const point of series){
        if(!Number.isFinite(point.t)||point.t>end)break;
        if(!Number.isFinite(point.v)){
          if(point.carriedFrom!==undefined)hasPreWindowState=true;
          continue;
        }
        if(point.carriedFrom!==undefined){
          hasPreWindowState=true;
          continue;
        }
        if(point.t>=requestedStart && point.t<first)first=point.t;
        break;
      }
    }
    // With zero samples the time axis begins *now*, not with a fictitious
    // 30-day recording. An actual pre-window HA state is an exception: its
    // still-active value belongs at the normal left window boundary.
    this._start=hasPreWindowState?requestedStart
      :Number.isFinite(first)?Math.max(requestedStart,Math.min(first,end)):end;
    this._end=end;
    return this._start;
  }
  _outageRuns(data, start, end) {
    // Unknown/unavailable/invalid-unit states are interruptions. Draw the
    // previous observed value as a *visually stale* orange hold, without
    // publishing that old number as a valid cursor reading during the outage.
    const runs=[];
    const context=data?.outageContext;
    let lastGood=context&&Number.isFinite(context.value)
      ?{t:context.from,v:context.value}:null;
    let outage=lastGood&&Number.isFinite(context.start)
      ?{start:context.start,from:context.from,value:context.value}:null;
    for(const point of data||[]){
      if(!Number.isFinite(point.t)||point.t>end)continue;
      if(point.foreign){
        if(outage && point.t>outage.start)runs.push({...outage,end:point.t,recovered:false});
        lastGood=outage=null;
        continue;
      }
      if(Number.isFinite(point.v)){
        if(outage){
          if(point.t>outage.start)runs.push({...outage,end:point.t,recovered:true});
          outage=null;
        }
        lastGood=point;
      }else if(lastGood && !outage && point.t>=lastGood.t){
        // A recorded failure (rather than just an old timestamp) begins the
        // orange zone at the first failure event. Subsequent failures do not
        // move that beginning or extend a genuine measured segment.
        outage={start:point.t,from:lastGood.t,value:lastGood.v};
      }
    }
    if(outage && end>outage.start)runs.push({...outage,end,recovered:false});
    return runs.filter(run=>run.end>start&&run.start<end);
  }
  _outagePaths(data, metric, axis, x, py, normalColor, start, end) {
    let runs=this._outageRuns(data,start,end);
    if(!runs.length)return '';
    // Frequent disconnect/reconnect flapping can create many more outages
    // than available screen pixels. Keep the longest representative hold in
    // each horizontal pixel; otherwise a 30-day graph can produce megabytes
    // of near-identical, subpixel SVG paths and freeze the browser.
    const pixels=Math.max(1,Math.round(Math.abs(x(end)-x(start))));
    if(runs.length>Math.max(100,pixels)){
      const buckets=new Map(),origin=x(start);
      for(const run of runs){
        const mid=Math.max(start,Math.min(end,(run.start+run.end)/2));
        const bucket=Math.max(0,Math.min(pixels-1,Math.floor(x(mid)-origin)));
        const previous=buckets.get(bucket);
        if(!previous || run.end-run.start>previous.end-previous.start)
          buckets.set(bucket,run);
      }
      runs=[...buckets.values()].sort((a,b)=>a.start-b.start);
      this._outageCondensed=true;
    }
    const outside=metric.key.endsWith('_out') || metric.key==='wind_out'||metric.key==='gust_out';
    const dash=outside?' stroke-dasharray="6 4"':' stroke-dasharray="5 4"';
    return runs.map(run=>{
      const sx=x(Math.max(run.start,start)),ex=x(Math.min(run.end,end));
      if(ex<=sx)return '';
      const y=py(axis.y(run.value));
      // The last recorded state is held through to the first failure, but
      // never misrepresented as a newly measured point or an active alert.
      const bridge=run.from>=start && run.start>run.from
        ? `<path data-outage-lead="${this._esc(metric.key)}" d="M${x(run.from).toFixed(1)} ${y.toFixed(1)} L${sx.toFixed(1)} ${y.toFixed(1)}" stroke="${normalColor}" stroke-opacity=".45" stroke-width="1.8" fill="none" stroke-dasharray="3 5"/>`:'';
      const path=`M${sx.toFixed(1)} ${y.toFixed(1)} L${ex.toFixed(1)} ${y.toFixed(1)}`;
      const label=lbT(this._hass, 'history.sensor_unavailable_last_known_value');
      return `${bridge}<g data-history-outage="${this._esc(metric.key)}"><title>${this._esc(label)}</title>
        <path d="${path}" fill="none" stroke="#ff9500" stroke-opacity=".27" stroke-width="12" stroke-linecap="round"/>
        <path d="${path}" fill="none" stroke="#ff9d13" stroke-width="2.6"${dash} stroke-linecap="round"/></g>`;
    }).join('');
  }
  _plotSamples(data, start, end, budget=1200, isStep=false) {
    // Mark gaps on the *original* series. Rendering buckets can skip hours
    // even when the original observations were continuous.
    let segment=0,last=null,interrupted=false;
    const valid=[];
    for(const point of data){
      if(!Number.isFinite(point.t))continue;
      if(!Number.isFinite(point.v)) {
        // Recorder state 'unknown', 'unavailable' or an empty/non-numeric
        // reading is a real disconnection, even for a five-minute interval.
        // For a state-valued setpoint, the previous value lasted until this
        // precise outage, and must not terminate early or extend past it.
        if(isStep && !interrupted && last!==null && point.t>last)
          valid.push({...valid[valid.length-1],t:point.t,carriedToOutage:true});
        if(last!==null)interrupted=true;
        continue;
      }
      if(last!==null && (interrupted || point.sourceBoundary))segment++;
      valid.push({...point,segment});
      last=point.t;
      interrupted=false;
    }
    // The last valid Recorder state is still in force at the chart's right
    // edge if no subsequent unavailable/unknown event intervened. This is
    // a graphical state-duration anchor, not a fabricated measurement.
    if(valid.length && !interrupted && last<end){
      valid.push({...valid[valid.length-1],t:end,carriedToEnd:true});
    }
    if(isStep){
      // A state change is semantically significant even without an extremum.
      // Preserve every transition and each segment end; discarding a middle
      // change would turn a genuine step into a misleading long plateau.
      const transitions=[];
      for(let i=0;i<valid.length;i++){
        const point=valid[i];
        const previous=transitions[transitions.length-1];
        if(previous && previous.segment===point.segment && previous.v===point.v
            && !previous.sourceBoundary && !point.sourceBoundary){
          // Consecutive equal reports only extend the duration of a state.
          // Keep their latest timestamp as the terminal duration anchor.
          if(i+1<valid.length && valid[i+1].segment===point.segment
              && valid[i+1].v===point.v)continue;
        }
        transitions.push(point);
      }
      return transitions;
    }
    if(valid.length<=budget)return valid;
    const n=Math.max(1,Math.floor(budget/4));
    const span=Math.max(1,end-start);
    const buckets=new Map();
    for(const point of valid){
      const index=Math.min(n-1,Math.max(0,Math.floor((point.t-start)/span*n)));
      // Keep the first/last and extrema of each actual continuous segment
      // inside a bucket, not just of the whole bucket.
      const key=`${index}:${point.segment}`;
      let bucket=buckets.get(key);
      if(!bucket){bucket={first:point,last:point,min:point,max:point};buckets.set(key,bucket);}
      else{
        bucket.last=point;
        if(point.v<bucket.min.v)bucket.min=point;
        if(point.v>bucket.max.v)bucket.max=point;
      }
    }
    const result=[];
    for(const bucket of buckets.values()){
      const uniq=new Map();
      for(const point of [bucket.first,bucket.min,bucket.max,bucket.last])uniq.set(point.t,point);
      result.push(...[...uniq.values()].sort((a,b)=>a.t-b.t));
    }
    result.sort((a,b)=>a.t-b.t);
    if(result.length<=budget)return result;
    // Keep global and local peaks before filling the sample budget.
    // Segment IDs preserve gaps even when entire segments are omitted.
    const cap=Math.max(1,Math.floor(budget));
    const selected=new Set();
    let minIndex=0,maxIndex=0;
    for(let i=1;i<result.length;i++){
      if(result[i].v<result[minIndex].v)minIndex=i;
      if(result[i].v>result[maxIndex].v)maxIndex=i;
    }
    selected.add(maxIndex);
    if(selected.size<cap)selected.add(minIndex);
    if(selected.size<cap)selected.add(0);
    if(selected.size<cap)selected.add(result.length-1);
    // Reserve at least one third of the budget for temporal coverage. Every
    // time window may retain both its lowest and its highest reading.
    const windows=Math.max(1,Math.floor((cap-selected.size)/3));
    const extremes=new Array(windows);
    const duration=Math.max(1,end-start);
    for(let i=0;i<result.length;i++){
      const point=result[i];
      const index=Math.min(windows-1,Math.max(0,Math.floor((point.t-start)/duration*windows)));
      const win=extremes[index];
      if(!win){extremes[index]={min:i,max:i};continue;}
      if(point.v<result[win.min].v)win.min=i;
      if(point.v>result[win.max].v)win.max=i;
    }
    for(const win of extremes){
      if(!win)continue;
      if(selected.size<cap)selected.add(win.max);
      if(selected.size<cap)selected.add(win.min);
    }
    if(selected.size<cap){
      const remaining=[];
      for(let i=0;i<result.length;i++)if(!selected.has(i))remaining.push(i);
      const count=Math.min(cap-selected.size,remaining.length);
      for(let i=0;i<count;i++)selected.add(remaining[Math.floor((i+.5)*remaining.length/count)]);
    }
    const reduced=[...selected].sort((a,b)=>a-b).map(index=>result[index]);
    reduced.condensedSegments=segment+1;
    return reduced;
  }
  _curvePaths(group, metric, axis, x, py, normalColor) {
    const thresholds=[metric.low,metric.high].filter(Number.isFinite).sort((a,b)=>a-b);
    const alertAt=value=>(Number.isFinite(metric.low)&&value<metric.low) ||
      (Number.isFinite(metric.high)&&value>metric.high);
    if(group.length===1){
      const point=group[0];
      return `<circle data-curve="${metric.key}" cx="${x(point.t).toFixed(1)}" cy="${py(axis.y(point.v)).toFixed(1)}" r="3.5" fill="${alertAt(point.v)?LB_HISTORY_ALERT_RED:normalColor}" data-history-point/>`;
    }
    // A setpoint holds until the next report, then jumps; measurements use
    // linear interpolation. Threshold crossings split at their exact value.
    const points=[{t:group[0].t,v:group[0].v}];
    for(let i=1;i<group.length;i++){
      const prev=group[i-1],next=group[i];
      if(metric.key==='target_temp')points.push({t:next.t,v:prev.v});
      points.push({t:next.t,v:next.v});
    }
    const segments=[];
    for(let i=1;i<points.length;i++){
      const a=points[i-1],b=points[i];
      const crossing=thresholds.filter(limit=> (a.v<limit&&b.v>limit)||(a.v>limit&&b.v<limit))
        .map(limit=>({t:a.t+(b.t-a.t)*(limit-a.v)/(b.v-a.v),v:limit}))
        .sort((left,right)=>a.v<b.v?left.v-right.v:right.v-left.v);
      const parts=[a,...crossing,b];
      for(let j=1;j<parts.length;j++){
        const from=parts[j-1],to=parts[j];
        if(from.t===to.t&&from.v===to.v)continue;
        segments.push({from,to,color:alertAt((from.v+to.v)/2)?LB_HISTORY_ALERT_RED:normalColor});
      }
    }
    // Collect adjacent runs of the same color to keep DOM sizes bounded.
    let markup='',path='',paint=null;
    const outside=metric.key.endsWith('_out')||metric.key==='wind_out'||metric.key==='gust_out';
    const dash=metric.key==='target_temp'?' stroke-dasharray="2 4"':outside?' stroke-dasharray="6 4"':'';
    const flush=()=>{if(path)markup+=`<path d="${path}" fill="none" stroke="${paint}" data-curve="${metric.key}" stroke-width="${metric.key==='target_temp'?1.8:outside?2.1:2.7}"${dash} stroke-linecap="round" stroke-linejoin="round"/>`;};
    for(const segment of segments){
      const {from,to,color}=segment;
      const xy=point=>`${x(point.t).toFixed(1)},${py(axis.y(point.v)).toFixed(1)}`;
      if(paint!==color){flush();paint=color;path=`M${xy(from)}`;}
      path+=` L${xy(to)}`;
    }
    flush();
    return markup;
  }
  _axis(metric, values, lowerZoneVisible=false) {
    // Fixed horizontal 'good' boundaries. Each metric has its own piecewise
    // *raw-value* axis, automatically expanded to contain every sample.
    const low=Number.isFinite(metric.low)?metric.low:null, high=Number.isFinite(metric.high)?metric.high:null;
    const observed=values.filter(x=>Number.isFinite(x));
    // Never spread Recorder arrays into function arguments: large 30-day
    // histories can exceed the JS engine's maximum argument count.
    let minObs=Infinity, maxObs=-Infinity;
    for(const sample of observed){
      if(sample<minObs)minObs=sample;
      if(sample>maxObs)maxObs=sample;
    }
    if(!observed.length){minObs=0;maxObs=Math.max(1,high??1);}
    const min=low!==null?Math.min(minObs,low-(high-low)*0.2):Math.min(0,minObs);
    const max=high!==null?Math.max(maxObs, high + Math.max(1,high-(low??0))*0.2):Math.max(1,maxObs);
    const range=(a,b,x,y,v)=> x+(v-a)/Math.max(0.0001,b-a)*(y-x);
    return {
      y:(v)=> {
        if (high===null && low===null) return 0.95-0.9*(v-min)/Math.max(0.0001,max-min);
        if (high===null) return v<low?range(min,low,.95,.72,v):range(low,max,.72,.04,v);
        if (low===null) return v>high?range(high,max,0.40,0.04,v):range(min,high,lowerZoneVisible?0.70:0.95,0.40,v);
        if (v<low) return range(min,low,0.95,0.72,v);
        if (v>high) return range(high,max,0.38,0.04,v);
        return range(low,high,0.72,0.38,v);
      },
      ticks: low!==null && high===null?[{v:min,p:.95},{v:low,p:.72},{v:max,p:.04}]:low!==null?[{v:min,p:.95},{v:low,p:.72},{v:high,p:.38},{v:max,p:.04}]:high!==null?[{v:min,p:lowerZoneVisible?.70:.95},{v:high,p:.40},{v:max,p:.04}]:[{v:min,p:.95},{v:max,p:.04}],
    };
  }
  _axisTickLabels(ticks) {
    // Distinct physical tick values must not be rounded to the same displayed
    // label (e.g. 24 °C and 24.4 °C). Keep integers if they are sufficient.
    const unique=[];
    for(const tick of ticks){
      if(!Number.isFinite(tick.v)||!Number.isFinite(tick.p))continue;
      if(unique.some(previous=>previous.v===tick.v))continue;
      unique.push(tick);
    }
    let digits=0;
    while(digits<6 && new Set(unique.map(tick=>this._fmt(tick.v,digits))).size<unique.length)digits++;
    return unique.map(tick=>({...tick,label:this._fmt(tick.v,digits)}));
  }
  _statusStrips(plotLeft,plotRight) {
    const perspective=this._source()?.attributes?.display_mode||'room_air';
    const cached=this._stripCache;
    if(cached&&cached.history===this._history&&cached.start===this._start&&cached.end===this._end&&cached.perspective===perspective&&cached.left===plotLeft&&cached.right===plotRight)return cached.svg;
    const begin=this._start||0,end=this._end||begin+1;
    const width=Math.max(1,Math.ceil(plotRight-plotLeft));
    const palette={green:1,yellow:2,orange:3,red:4,locked:5};
    const colors=new Array(width).fill(null);
    // Work in chronological order, once per data refresh. Multiple status
    // transitions within one pixel retain the strongest *recorded* color.
    const breaks=[this._decisionTo,this._advisorTo].filter(t=>t>=begin&&t<end).map(t=>({t:t+1}));
    const events=breaks.length?[...this._history,...breaks].sort((a,b)=>a.t-b.t):this._history;
    let current=this._historicalDecision(begin)?.color||null;
    let previous=begin;
    const mark=(a,b,color)=>{
      if(!color||b<=a)return;
      const from=Math.max(0,Math.min(width-1,Math.floor((Math.max(a,begin)-begin)/(end-begin)*width)));
      const to=Math.max(from+1,Math.min(width,Math.ceil((Math.min(b,end)-begin)/(end-begin)*width)));
      for(let px=from;px<to;px++){
        if((palette[color]||0)>(palette[colors[px]]||0))colors[px]=color;
      }
    };
    for(const event of events){
      if(event.t<=begin)continue;
      if(event.t>end)break;
      mark(previous,event.t,current);
      current=this._historicalDecision(event.t)?.color||null;
      previous=event.t;
    }
    mark(previous,end,current);
    if(this._historicalDecision(end)?.color==='locked')colors[width-1]='locked';
    let svg='',from=0;
    while(from<width){
      const color=colors[from];let to=from+1;
      while(to<width&&colors[to]===color)to++;
      if(color)svg+=`<rect x="${plotLeft+from}" y="28" width="${to-from}" height="12" fill="${this._statusPaint(color)}"/>`;
      from=to;
    }
    this._stripCache={history:this._history,start:this._start,end:this._end,perspective,left:plotLeft,right:plotRight,svg};
    return svg;
  }
  _cursorDetail(entries, at, t) {
    const decision=this._historicalDecision(at);
    const safeTime=Number.isFinite(at)?at:(Number.isFinite(this._end)?this._end:Date.now());
    const time=lbDateTime(this._hass,new Date(safeTime),{day:'2-digit',month:'short',hour:'2-digit',minute:'2-digit'});
    const isLive=!this._day&&this._cursor === null && Number.isFinite(this._end) && Math.abs(safeTime-this._end)<=1000;
    const livePrefix=lbT(this._hass, 'history.now');
    const displayedTime=isLive?`${livePrefix} · ${time}`:time;
    const backendLabel=decision?this._recommendationLabels?.[decision.key]:null;
    // Fresh installations may temporarily lack the history translation WS
    // response. Never expose implementation keys such as recommendation.room_good.
    const label=decision?(typeof backendLabel==='string' && backendLabel.trim()
      && !backendLabel.startsWith('recommendation.') ? backendLabel
      : lbT(this._hass,`recommendation.${decision.key}`)):t('unknown');
    const lines=entries.map((m,i)=>{
      const records=this._series.get(m.key)||[];
      const nearest=this._atOrBefore(records,at);
      // Recorder records state changes, not necessarily every repeated report.
      // A known value remains the state until a real outage/update is recorded.
      let value='—';
      if(nearest&&Number.isFinite(nearest.v)){
        // Display the original recorded state first. A converted equivalent is
        // also useful when the unit changed during the selected time period.
        const hasRaw=nearest.raw!==null&&nearest.raw!==undefined&&nearest.rawUnit;
        const digits=Math.min(20,String(nearest.raw??"").split(".")[1]?.length||0);
        const formatted=hasRaw?lbNumberOptions(this._hass,digits,digits).format(Number(nearest.raw)):null;
        value=hasRaw?`${formatted} ${nearest.rawUnit}`:`${this._fmt(nearest.v)} ${m.unit}`;
        if(hasRaw&&this._historyUnit(nearest.rawUnit)!==this._historyUnit(m.unit)){
          value+=` (≈ ${this._fmt(nearest.v)} ${m.unit})`;
        }
      }
      return `<span class="reading"><span class="line ${m.key.endsWith('_out')?'outside':''}" style="--metric-color:${this._color(m.key,i)}"></span><span>${this._esc(lbHistoryLabel(this._hass,m.key))}</span><strong${value==='—'?' class="lb-technical"':''}>${this._esc(value)}</strong></span>`;
    }).join('');
    return `<div class="status"><strong>${this._esc(displayedTime)}</strong><span class="dot" style="background:${this._statusPaint(decision?.color)}"></span><span class="status-label${decision && decision.key!=='window_state_unknown'?'':' lb-technical'}">${this._esc(label)}</span></div>
      ${decision&&!decision.color?`<div class="hint lb-technical">${lbEscape(t('noColor'))}</div>`:''}<div class="values">${lines}</div>`;
  }
  async _retryHistoryRecording() {
    if (this._historyRetryBusy || this._historyStoreReadonly ||
        this._hass?.user?.is_admin !== true || !this._failedHistoryMetrics?.length) return;
    this._historyRetryBusy=true;
    try {
      await this._hass.callWS({type:'lueftungsberater/history_enable',
        entity:this._config.entity,metrics:[...this._failedHistoryMetrics],retry:true});
      this._failedHistoryMetrics=[];
      // Manual intervention is explicit; clear local cooldowns only here.
      this._enableRequested.clear();
      await this._refresh();
    } catch (error) {
      this._notice = lbT(this._hass, 'history.manual_retry_failed_check_the_home');
      this._render();
    } finally {
      this._historyRetryBusy=false;
    }
  }
  _render() {
    if (!this.shadowRoot||!this._config) return;
    // Live Recorder refreshes must not close the opened time selector or a
    // finger-driven cursor drag. Apply the newest graph after interaction.
    if(!this._replaceRoom && (this._pointerDragging ||
        (!this._rangeCommitted && this.shadowRoot.activeElement?.matches?.('[data-range]')))){
      const heading=this.shadowRoot.querySelector?.('h3');
      if(heading && !this._roomPending && this._roomName){
        heading.textContent=`${lbT(this._hass, 'history.title')} · ${this._roomName}`;
      }
      this._deferredRender=true;
      if(!this._day)this._updateCursorReadout?.();
      return;
    }
    if(this._replaceRoom){
      this._pointerDragging=false;
      if(this._pointerFrame)cancelAnimationFrame(this._pointerFrame);
      this._pointerFrame=null;
      this._replaceRoom=false;
    }
    this._deferredRender=false;
    this._rangeCommitted=false;
    const t = key => lbT(this._hass, `history.${key}`);
    const selected=this._selected(); const entries=selected.map(key=>this._metrics.find(m=>m.key===key)).filter(Boolean);
    const n=entries.length;
    const focusFamilies=[...new Set(entries.map(m=>lbHistoryFocusFamily(m.key)))];
    if(this._focusFamily&&!focusFamilies.includes(this._focusFamily))this._focusFamily=null;
    const focusLabel=lbT(this._hass, 'history.highlight_curves');
    const focusButtons=`<div class="focus-row" role="group" aria-label="${this._esc(focusLabel)}"><span class="focus-label">${this._esc(focusLabel)}</span><div class="focus-buttons"><button type="button" data-history-focus="" aria-pressed="${!this._focusFamily}">${lbEscape(lbT(this._hass, 'history.all'))}</button>${focusFamilies.map(family=>`<button type="button" data-history-focus="${this._esc(family)}" aria-pressed="${this._focusFamily===family}">${this._esc(lbHistoryFocusLabel(this._hass,family))}</button>`).join('')}</div></div>`;
    // The chart stays inside the actual card column (no forced 860px width).
    const measured=typeof this.getBoundingClientRect==='function' ? this.getBoundingClientRect().width : 0;
    const width=Math.max(290,Math.floor((measured>100?measured:this._chartWidth||600)-24));
    // One directly labelled Y-axis per PHYSICAL scale, inside the SVG.
    // Reserve enough pixels for a legible trace even on a 360px phone card.
    const scaleGroups=[...new Set(entries.map(m=>lbHistoryAxisGroup(m.key,m.unit)))];
    // SIMOCODE-style axis separation: one-sided (and unlimited) groups left,
    // dual-limit groups right. Axes stay tied to PHYSICAL units, not curves.
    const instrumentMetrics=entries.filter(m=>!m.key.endsWith('_out') &&
      (Number.isFinite(m.low)||Number.isFinite(m.high)));
    const instrumentGroups=[...new Set(instrumentMetrics.map(m=>lbHistoryAxisGroup(m.key,m.unit)))];
    const twoSided=group=>instrumentMetrics.some(m=>lbHistoryAxisGroup(m.key,m.unit)===group &&
      Number.isFinite(m.low)&&Number.isFinite(m.high));
    const leftGroups=scaleGroups.filter(group=>!twoSided(group));
    const rightGroups=scaleGroups.filter(twoSided);
    // Keep every trace and instrument lane. On small screens prioritise
    // the selected family for numeric labels. A compact lane still carries
    // its title and can be focused without changing the underlying series.
    const axisWidth=58;
    const compact=group=>instrumentGroups.includes(group)?12:0;
    const priority=[...scaleGroups];
    if(this._focusFamily){
      const focused=new Set(entries.filter(m=>lbHistoryFocusFamily(m.key)===this._focusFamily)
        .map(m=>lbHistoryAxisGroup(m.key,m.unit)));
      priority.sort((a,b)=>Number(focused.has(b))-Number(focused.has(a)));
    }
    const labelled=new Set();
    let remaining=width-116-scaleGroups.reduce((sum,g)=>sum+compact(g),0);
    for(const group of priority){
      const cost=axisWidth-compact(group);
      if(remaining>=cost){labelled.add(group);remaining-=cost;}
    }
    const laneWidth=g=>labelled.has(g)?axisWidth:compact(g);
    const sumWidth=groups=>groups.reduce((sum,g)=>sum+laneWidth(g),0);
    const plotLeft=10+sumWidth(leftGroups);
    const height=398,plotRight=width-10-sumWidth(rightGroups),top=86,bottom=height-48;
    const slot=group=>{
      const side=rightGroups.includes(group)?'right':'left';
      const groups=side==='right'?rightGroups:leftGroups;
      return {side,origin:(side==='right'?plotRight+3:10)+sumWidth(groups.slice(0,groups.indexOf(group)))};
    };
    const initial=Number.isFinite(this._start)?this._start:Date.now()-86400000;
    const finish=Number.isFinite(this._end)&&this._end>initial?this._end:initial+1;
    const x=t=>plotLeft+(Math.max(initial,Math.min(finish,t))-initial)/(finish-initial)*(plotRight-plotLeft);
    const py=p=>top+p*(bottom-top);
    const at=this._cursor??this._end??Date.now();
    const isDual=entries.some(m=>Number.isFinite(m.low));
    const groupAxes=new Map();
    for(const group of scaleGroups){
      const members=entries.filter(m=>lbHistoryAxisGroup(m.key,m.unit)===group);
      const bounded=members.find(m=>Number.isFinite(m.low)||Number.isFinite(m.high))||members[0];
      const bounds={...bounded,low:Number.isFinite(bounded.low)?bounded.low:null,
        high:Number.isFinite(bounded.high)?bounded.high:null};
      const refs=members.map(member=>this._series.get(member.key));
      const previous=this._axisValueCache.get(group);
      let values;
      if(previous && previous.refs.length===refs.length &&
          refs.every((ref,index)=>ref===previous.refs[index])){
        values=previous.values;
      } else {
        values=[];
        for(const ref of refs){
          for(const point of ref||[]){
            if(Number.isFinite(point.v))values.push(point.v);
          }
          // Stale overlay must remain on a meaningful Y scale even when
          // every visible numeric measurement is unavailable.
          if(Number.isFinite(ref?.outageContext?.value))values.push(ref.outageContext.value);
        }
        this._axisValueCache.set(group,{refs,values});
      }
      // If a setpoint lacks history its axis comes from the other real
      // temperature measurements. Never create a fake 0-1 setpoint axis.
      groupAxes.set(group,this._axis(bounds,values,entries.some(m=>Number.isFinite(m.low))));
    }
    const metricAxes=entries.map((m,i)=>{
      const data=this._series.get(m.key)||[];
      const span=plotRight-plotLeft;
      const isStep=m.key==='target_temp';
      const group=lbHistoryAxisGroup(m.key,m.unit);
      const axis=groupAxes.get(group);
      const cached=this._plotCache.get(m.key);
      if(cached && cached.data===data && cached.span===span && cached.isStep===isStep
          && cached.start===this._start && cached.end===this._end){return {m,i,group,axis,visible:cached.visible};}
      const visible=this._plotSamples(data,this._start,this._end,Math.max(250,2*span),isStep);
      this._plotCache.set(m.key,{data,span,isStep,start:this._start,end:this._end,axis,visible});
      return {m,i,group,axis,visible};
    });
    const guides=[0,0.38,0.40,0.72,0.95].map(p=>`<line x1="${plotLeft}" y1="${py(p)}" x2="${plotRight}" y2="${py(p)}" stroke="var(--divider-color,#555)" stroke-opacity=".6" stroke-dasharray="3 5"/>`).join('');
    const hasSamples=metricAxes.some(({m,visible})=>visible.length>0 ||
      this._outageRuns(this._series.get(m.key)||[],this._start,this._end).length>0);
    const condensed=metricAxes.some(({visible})=>Number.isFinite(visible.condensedSegments));
    // Full-width red bands are meaningful for ONE metric only. With several
    // independent scales they could falsely label a limitless wind curve red.
    const fullBands=n===1;
    // A high-only axis maps its good/high limit to .40, while a dual-limit
    // axis maps that boundary to .38. The red band must meet the SAME limit
    // as the curve/axis, not end ~5 SVG pixels early on CO2-like metrics.
    const upperRedBoundary=isDual?.38:.40;
    const topZone=fullBands&&entries.some(m=>Number.isFinite(m.high))?`<rect x="${plotLeft}" y="${py(0.04)}" width="${plotRight-plotLeft}" height="${py(upperRedBoundary)-py(.04)}" fill="${LB_HISTORY_ALERT_RED}" fill-opacity="0.12"/>`:'';
    const bottomZone=fullBands&&isDual?`<rect x="${plotLeft}" y="${py(.72)}" width="${plotRight-plotLeft}" height="${py(.95)-py(.72)}" fill="${LB_HISTORY_ALERT_RED}" fill-opacity="0.10"/><text x="${plotLeft+4}" y="${py(.91)}" font-size="10" fill="${LB_HISTORY_ALERT_RED}" opacity=".9">${lbEscape(lbT(this._hass, 'history.too_low_two_sided_values_only'))}</text>`:'';
    this._outageCondensed=false;
    const lines=metricAxes.map(({m,i,axis,visible})=>{
      // Never connect two real outages, and show isolated Recorder values as
      // circles: a path with a single 'M' command is otherwise invisible.
      const groups=[];let current=[],last=null;
      for(const point of visible){
        if(last!==null&&point.segment!==last){if(current.length)groups.push(current);current=[];}
        current.push(point);last=point.segment;
      }
      if(current.length)groups.push(current);
      const color=this._color(m.key,i);
      const dimmed=this._focusFamily && lbHistoryFocusFamily(m.key)!==this._focusFamily;
      const outages=this._outagePaths(this._series.get(m.key)||[],m,axis,x,py,color,this._start,this._end);
      return `<g data-history-curve="${this._esc(m.key)}" opacity="${dimmed?'.12':'1'}">${groups.map(group=>this._curvePaths(group,m,axis,x,py,color)).join('')}${outages}</g>`;
    }).join('');
    const axes=metricAxes.filter(({m})=>instrumentMetrics.some(item=>item.key===m.key)).map(({m,i})=>{
      const color=this._color(m.key,i);
      // Each red band belongs to exactly one named measurement. Outline it
      // in that curve's *own* color and repeat the same key, limit and color
      // below in the numeric scale legend. This remains unambiguous when
      // several physical units and independently mapped Y axes overlap.
      const group=lbHistoryAxisGroup(m.key,m.unit);
      const {side,origin}=slot(group);
      const ownIndex=entries.filter(previous=>lbHistoryAxisGroup(previous.key,previous.unit)===group).findIndex(item=>item.key===m.key);
      const position=origin+(side==='right'?1:1)+Math.min(ownIndex*5,Math.max(0,laneWidth(group)-12));
      const band=(from,to,kind,limit)=>{
        const direction=kind==='upper'?'>':'<';
        const description=`${lbHistoryLabel(this._hass,m.key)}: ${direction} ${this._fmt(limit)} ${m.unit||''}`.trim();
        return `<g data-axis-zone="${this._esc(m.key)}" data-axis-zone-kind="${kind}" aria-label="${this._esc(description)}"><title>${this._esc(description)}</title><rect x="${position}" y="${py(from)}" width="4" height="${py(to)-py(from)}" fill="${LB_HISTORY_ALERT_RED}" fill-opacity="0.98" stroke="${this._esc(color)}" stroke-width="1.5"/></g>`;
      };
      return (Number.isFinite(m.high)?band(.04,Number.isFinite(m.low)?.38:.40,'upper',m.high):'')+
        (Number.isFinite(m.low)?band(.72,.95,'lower',m.low):'');
    }).join('');
    // All physical scales need numeric ticks, including outdoor-only and
    // target-only selections. Threshold lanes remain indoor/limited only.
    const axisTicks=scaleGroups.map(group=>{
      const axis=groupAxes.get(group),member=entries.find(m=>lbHistoryAxisGroup(m.key,m.unit)===group);
      const {side,origin}=slot(group);
      const edge=side==='right'?origin+7:origin+axisWidth-3;
      const anchor=side==='right'?'start':'end';
      const unit=member?.unit||'';
      const title=`${group.split(':')[0]} ${unit}`.trim();
      if(!labelled.has(group))return `<g data-inline-axis="${this._esc(group)}" data-axis-side="${side}" aria-label="${this._esc(title)}"><title>${this._esc(title)}</title></g>`;
      const ticks=this._axisTickLabels(axis?.ticks||[]);
      return `<g data-inline-axis="${this._esc(group)}" data-axis-side="${side}" aria-label="${this._esc(title)}">
        <title>${this._esc(title)}</title>
        <text x="${edge}" y="${top-12}" text-anchor="${anchor}" font-size="11" fill="currentColor" font-weight="600">${this._esc(unit||group.split(':')[0])}</text>
        ${ticks.map(({p,label})=>`<text x="${edge}" y="${py(p)+4}" text-anchor="${anchor}" font-size="12" fill="currentColor">${this._esc(label)}</text>`).join('')}
      </g>`;
    }).join('');
    const instrumentLanes=instrumentGroups.map(group=>{
      const member=instrumentMetrics.find(m=>lbHistoryAxisGroup(m.key,m.unit)===group);
      const {side,origin}=slot(group);
      const axis=groupAxes.get(group);
      const position=origin+(side==='right'?1:1);
      const upper=Number.isFinite(member.high),lower=Number.isFinite(member.low);
      const greenTop=upper?py(upper&&lower?.38:.40):py(.04);
      const greenBottom=lower?py(.72):py(.95);
      return `<rect data-instrument-lane="${this._esc(group)}" x="${position}" y="${greenTop}" width="5" height="${Math.max(1,greenBottom-greenTop)}" rx="2" fill="#29a662" fill-opacity=".82"/>`;
    }).join('');
    const instrumentMarkers=instrumentMetrics.map((m,i)=>{
      const group=lbHistoryAxisGroup(m.key,m.unit);
      const {side,origin}=slot(group),axis=groupAxes.get(group);
      const ownIndex=instrumentMetrics.filter(other=>lbHistoryAxisGroup(other.key,other.unit)===group).findIndex(item=>item.key===m.key);
      const position=origin+3.5+Math.min(ownIndex*5,Math.max(0,laneWidth(group)-12));
      const point=this._atOrBefore(this._series.get(m.key)||[],at);
      const visible=point&&Number.isFinite(point.v);
      const vertical=visible?py(axis.y(point.v)):top;
      return `<circle data-axis-marker="${this._esc(m.key)}" cx="${position}" cy="${vertical}" r="4.5" fill="#fff" stroke="${this._esc(this._color(m.key,i))}" stroke-width="2" ${visible?'':'visibility="hidden"'}/>`;
    }).join('');
    const cursorX=x(Number.isFinite(at)?at:finish); const decision=this._historicalDecision(at);
    const strips=this._statusStrips(plotLeft,plotRight);
    const statusLane=`<g data-room-status-row><text x="${plotLeft}" y="18" font-size="12" font-weight="600" fill="currentColor">${this._esc(t('roomStatus'))}</text>
      <line x1="${plotLeft}" y1="50" x2="${plotRight}" y2="50" stroke="var(--divider-color,#666)" stroke-opacity=".7"/></g>`;
    const emptyPlot=n&&!hasSamples?`<text${this._loading?'':' class="lb-technical"'} x="${(plotLeft+plotRight)/2}" y="${py(.56)}" text-anchor="middle" font-size="13" fill="currentColor" opacity=".8">${this._esc(t(this._loading?'loading':'nohistory'))}</text>`:'';
    const showDetails = this._cursor !== null || this._isExpanded();
    const detailMarkup = showDetails ? this._cursorDetail(entries,at,t) : "";
    const settings=lbDisplaySettings(this._config);
    const windows=settings.show_windows?(this._periods||[]).map(([a,b])=>
      `<rect data-open-period x="${x(a)}" y="${top}" width="${Math.max(0,x(b)-x(a))}" height="${bottom-top}" fill="var(--primary-color,#03a9f4)" opacity="${lbLimit(settings.window_opacity,3,40,18)/100}"><title>${lbEscape(lbT(this._hass,"history.open_period"))}</title></rect>`).join(""):"";
    const dayInput=`<label class="key">${lbEscape(lbT(this._hass,"history.day"))} <input data-day type="date" value="${this._day||""}" max="${lbDayFormatter(this._hass)(Date.now())}"></label>
      ${this._day?`<button type="button" data-back-live>${lbEscape(lbT(this._hass,"history.now"))}</button>`:""}`;

    this.shadowRoot.innerHTML=`<style>
      .controls>*{min-width:0;max-width:100%;overflow-wrap:anywhere}
      .controls input,.controls button,.controls select{font:inherit;color:inherit;max-width:100%;box-sizing:border-box;min-height:38px;background:var(--card-background-color);border:1px solid var(--divider-color);border-radius:8px}
      .detail-toggle ha-icon{--mdc-icon-size:calc(24px * var(--lb-icon,1))}
      .reading{flex-wrap:wrap;min-width:0;overflow-wrap:anywhere}
      ha-card{display:block;padding:calc(16px * var(--lb-space,1));color:var(--primary-text-color);}
      h3{margin:0 0 calc(8px * var(--lb-space,1));font-size:calc(18px * var(--lb-font,1))} .hint{color:var(--secondary-text-color);font-size:calc(12px * var(--lb-font,1));line-height:1.5}
      .controls{display:flex;justify-content:space-between;align-items:center;gap:calc(10px * var(--lb-space,1));flex-wrap:wrap}
      select{background:var(--card-background-color);color:inherit;border:1px solid var(--divider-color);padding:calc(7px * var(--lb-space,1));border-radius:8px;font-size:calc(14px * var(--lb-font,1))}
      .chart-scroll{overflow:hidden;max-width:100%} svg{width:100%;max-width:100%;height:auto;touch-action:pan-y;user-select:none;cursor:crosshair;display:block}
      .line{height:3px;width:16px;display:inline-block;border-radius:3px;flex-shrink:0;background:var(--metric-color)} .line.outside{height:0;border-top:3px dashed var(--metric-color);background:transparent}
      .detail-toggle{display:flex;align-items:center;gap:calc(6px * var(--lb-space,1));border:0;padding:calc(8px * var(--lb-space,1)) 0;background:transparent;color:var(--secondary-text-color);font:inherit;cursor:pointer}.detail[hidden]{display:none}.detail{background:var(--secondary-background-color,var(--ha-card-background));border-radius:9px;padding:calc(10px * var(--lb-space,1));margin-top:calc(8px * var(--lb-space,1))}
      .focus-row{margin:calc(8px * var(--lb-space,1)) 0 calc(6px * var(--lb-space,1));display:grid;gap:calc(6px * var(--lb-space,1))}.focus-label{font-size:calc(12px * var(--lb-font,1));color:var(--secondary-text-color)}.focus-buttons{display:flex;gap:calc(5px * var(--lb-space,1));flex-wrap:wrap}.focus-buttons button{font:inherit;font-size:calc(12px * var(--lb-font,1));color:var(--primary-text-color);background:transparent;border:1px solid var(--divider-color,#666);border-radius:999px;padding:calc(6px * var(--lb-space,1)) calc(12px * var(--lb-space,1));min-height:32px;cursor:pointer}.focus-buttons button[aria-pressed=true]{background:var(--secondary-background-color,#404348);border-color:var(--primary-color,#888);font-weight:600}
      .status{display:flex;align-items:center;gap:calc(10px * var(--lb-space,1));flex-wrap:wrap;font-size:calc(13px * var(--lb-font,1))}.dot{width:9px;height:9px;border-radius:9px;display:inline-block}
      .values{display:flex;gap:calc(6px * var(--lb-space,1)) calc(16px * var(--lb-space,1));flex-wrap:wrap;margin-top:calc(7px * var(--lb-space,1))}.reading{display:flex;align-items:center;gap:calc(6px * var(--lb-space,1));font-size:calc(14px * var(--lb-font,1))}
      ${LB_TECHNICAL_STYLE}
      .reading strong{font-variant-numeric:tabular-nums} .status-label{font-weight:600}
      .key{font-size:calc(12px * var(--lb-font,1));color:var(--secondary-text-color)}
      @media(max-width:520px){ha-card{padding:calc(12px * var(--lb-space,1))} h3{font-size:calc(16px * var(--lb-font,1))}.reading{width:100%;justify-content:space-between}.reading strong{margin-left:auto} }
    </style><ha-card style="${lbSizeStyle(lbDisplaySettings(this._config))}"><div class="controls"><h3>${lbEscape(t('title'))} · ${this._esc(this._roomName||this._source()?.attributes?.room_name||this._config?.entity||'')}</h3><span class="key" data-range-loading role="status" aria-live="polite"></span><label class="key">${lbEscape(t('period'))} · ${lbEscape(lbT(this._hass, 'history.temporary'))} <select data-range ${this._day?"disabled":""}>${[6,24,48,24*7,24*30].map(h=>`<option value="${h}" ${Number(this._config.hours)===h?'selected':''}>${lbEscape(lbT(this._hass, h <= 24 ? 'history.hours_short' : 'history.days_short', {count:h <= 24 ? h : h / 24}))}</option>`).join('')}</select></label>${dayInput}</div>
    ${n||settings.show_windows?`${n?focusButtons:""}<div class="chart-scroll"><svg viewBox="0 0 ${width} ${height}" role="img" aria-label="${lbEscape(t('title'))}" data-chart>
      ${statusLane}${strips}${topZone}${bottomZone}${windows}${guides}${instrumentLanes}${axes}${lines}${axisTicks}${instrumentMarkers}${emptyPlot}<line x1="${cursorX}" x2="${cursorX}" y1="24" y2="${bottom}" stroke="var(--primary-text-color)" stroke-dasharray="3 3" stroke-width="1.4" visibility="${this._cursor === null ? 'hidden' : 'visible'}" data-cursor-line/>
      <rect x="${plotLeft}" y="0" width="${plotRight-plotLeft}" height="${height}" fill="transparent" data-hit/>
      <text x="${plotLeft}" y="${height-11}" font-size="11" fill="currentColor" opacity=".7">${this._esc(this._historyAxisLabel(this._start??Date.now(),this._end??Date.now(),this._config.hours))}</text>
      <text x="${plotRight}" y="${height-11}" font-size="11" fill="currentColor" text-anchor="end" opacity=".7">${this._esc(this._historyAxisLabel(this._end??Date.now(),this._start??Date.now(),this._config.hours))}</text>
      </svg></div>${condensed?`<p class="hint lb-technical" data-condensed-gaps>${lbEscape(t('condensedGaps'))}</p>`:''}${this._outageCondensed?`<p class="hint lb-technical" data-condensed-outages>${this._esc(lbT(this._hass, 'history.numerous_short_sensor_outages_were_condensed'))}</p>`:''}${this._historyInvalidUnits?`<p class="hint lb-technical" data-unsupported-units>${lbEscape(t('unsupportedUnits'))}</p>`:''}`:`<p class="hint lb-technical">${lbEscape(t('empty'))}</p>`}
      <button type="button" class="detail-toggle" data-details-toggle aria-expanded="${showDetails}" aria-controls="lb-readings"><ha-icon icon="mdi:chevron-${showDetails?'up':'down'}"></ha-icon>${this._esc(t('details'))}</button>
      <div class="detail" id="lb-readings" data-cursor-detail ${showDetails?'':'hidden'}>${detailMarkup}</div>
      <p class="hint">${this._notice?`<span class="lb-technical">${this._esc(this._notice)}</span>`:this._esc(t('units'))}${Number(this._config.hours)===720?' · '+lbEscape(t('retention')):''}</p>
      ${this._recorderExcluded?.length ? `<p class="hint lb-technical" data-recorder-excluded>${this._esc(lbT(this._hass, 'history.recorder_excluded'))}${this._esc(this._recorderExcluded.join(', '))}. ${this._esc(lbT(this._hass, 'history.recorder_help'))}</p>`:''}
      ${this._failedHistoryMetrics?.length && !this._historyStoreReadonly && this._hass?.user?.is_admin===true
        ? `<button type="button" data-history-retry ${this._historyRetryBusy?'disabled':''}>${lbEscape(lbT(this._hass, 'history.retry_history_recording'))}</button>` : ''}
      </ha-card>`;
    this.shadowRoot.querySelector('[data-history-retry]')?.addEventListener('click',()=>this._retryHistoryRecording());
    this.shadowRoot.querySelectorAll('[data-history-focus]').forEach(button=>button.addEventListener('click',()=>{
      this._focusFamily=button.getAttribute('data-history-focus')||null;
      // Preserve the lightweight opacity update whenever all axes fit.
      if(labelled.size<scaleGroups.length){
        this._render();
        this._updateCursorReadout?.();
        return;
      }
      for(const control of this.shadowRoot.querySelectorAll('[data-history-focus]')){
        control.setAttribute('aria-pressed',String((control.getAttribute('data-history-focus')||null)===this._focusFamily));
      }
      for(const curve of this.shadowRoot.querySelectorAll('[data-history-curve]')){
        const key=curve.getAttribute('data-history-curve');
        curve.setAttribute('opacity',String(this._focusFamily && lbHistoryFocusFamily(key)!==this._focusFamily ? .12 : 1));
      }
    }));
    const toggle = this.shadowRoot.querySelector('[data-details-toggle]');
    toggle?.addEventListener('click', () => {
      const expanded = this._cursor !== null || this._isExpanded();
      if (expanded) this._returnLive();
      this._setExpanded(!expanded);
    });
    const hit=this.shadowRoot.querySelector('[data-hit]');
    this._updateCursorReadout = () => {
      const selectionTime = this._cursor ?? this._end ?? Date.now();
      // Move cursor and refresh only the small readout, not thousands of SVG
      // paths or the cached status strip on every pointer movement.
      const cursor=this.shadowRoot.querySelector('[data-cursor-line]');
      if(cursor){
        const cursorPosition=x(selectionTime);
        cursor.setAttribute('visibility',this._cursor === null ? 'hidden' : 'visible');
        cursor.setAttribute('x1',cursorPosition);cursor.setAttribute('x2',cursorPosition);
      }
      for(const marker of this.shadowRoot.querySelectorAll('[data-axis-marker]')){
        const key=marker.getAttribute('data-axis-marker');
        const metric=instrumentMetrics.find(item=>item.key===key);
        if(!metric)continue;
        const point=this._atOrBefore(this._series.get(key)||[],selectionTime);
        const axis=groupAxes.get(lbHistoryAxisGroup(key,metric.unit));
        if(!point||!Number.isFinite(point.v)||!axis){marker.setAttribute('visibility','hidden');continue;}
        marker.setAttribute('cy',py(axis.y(point.v)));
        marker.removeAttribute('visibility');
      }
      const detail=this.shadowRoot.querySelector('[data-cursor-detail]');
      const visible = this._cursor !== null || this._isExpanded();
      if (detail) {
        detail.hidden = !visible;
        if (visible) detail.innerHTML=this._cursorDetail(entries,selectionTime,t);
      }
      toggle?.setAttribute('aria-expanded',String(visible));
      toggle?.querySelector('ha-icon')?.setAttribute('icon',visible?'mdi:chevron-up':'mdi:chevron-down');
    };
    const updateAt=(clientX,rect)=>{
      if(!Number.isFinite(this._start)||!Number.isFinite(this._end) ||
          !Number.isFinite(clientX)||!Number.isFinite(rect?.width))return;
      const frac=Math.max(0,Math.min(1,(clientX-rect.left)/Math.max(1,rect.width)));
      const timestamp=rect.left+rect.width-clientX <= 1 ? this._end : this._start+frac*(this._end-this._start);
      this._selectCursor(timestamp);
      if (this._cursor !== null) this._updateCursorReadout();
    };
    hit?.addEventListener('pointerdown',e=>{
      if(!Number.isFinite(this._start)||!Number.isFinite(this._end))return;
      this._pointerDragging=true;
      try{hit.setPointerCapture?.(e.pointerId);}catch(_error){/* detached DOM */}
      updateAt(e.clientX,hit.getBoundingClientRect());
    });
    hit?.addEventListener('pointermove',e=>{
      if(!Number.isFinite(this._start)||!Number.isFinite(this._end))return;
      if (!this._pointerDragging && !(e.pointerType==='mouse' && e.buttons===0)) return;
      this._pointerX = e.clientX;
      if (typeof requestAnimationFrame !== 'function') { updateAt(e.clientX,hit.getBoundingClientRect()); return; }
      if (this._pointerFrame == null) this._pointerFrame = requestAnimationFrame(() => {
        this._pointerFrame = null;
        if (hit.isConnected) updateAt(this._pointerX,hit.getBoundingClientRect());
      });
    });
    hit?.addEventListener('click',e=>updateAt(e.clientX,hit.getBoundingClientRect()));
    const release=e=>{
      this._pointerDragging=false;
      // The idle period starts after the finger/mouse has been released, too.
      if(Number.isFinite(this._cursor))this._selectCursor(this._cursor);
      try{if(hit.hasPointerCapture?.(e.pointerId))hit.releasePointerCapture(e.pointerId);}catch(_error){}
      if(this._deferredRender)this._render();
    };
    hit?.addEventListener('pointerup',release);
    hit?.addEventListener('pointercancel',release);
    const chooseDay=day=>{
      if(day&&!lbCalendarDay(this._hass,day))return;
      this._day=day||null;
      this._periodChosenAt=Date.now();
      this._exportReady=false;
      this._returnLive();
      this._historyCache.clear();this._configRevision++;
      this._refresh();
    };
    this.shadowRoot.querySelector("[data-day]")?.addEventListener("change",e=>chooseDay(e.target.value));
    this.shadowRoot.querySelector("[data-back-live]")?.addEventListener("click",()=>chooseDay(null));
    this.shadowRoot.querySelector('[data-range]')?.addEventListener('change',e=>{
      this._periodChosenAt=Date.now();
      this._exportReady=false;
      this._rangeCommitted=true;
      this._config={...this._config,hours:Number(e.target.value)};
      this._configRevision++; // discard obsolete pending requests for the old range
      const loadingLabel=this.shadowRoot.querySelector('[data-range-loading]');
      if(loadingLabel)loadingLabel.textContent=lbT(this._hass, 'history.loading_period');
      this._emptyHistoryRetryCount=0;
      this._returnLive();
      this._notice=null;
      // Preserve the native select while a request is pending; avoid replacing
      // its DOM with stale SVG/data from the previous range mid-interaction.
      this._refresh();
    });
    for (const event of ['pointerdown','keydown']) this.shadowRoot.querySelector('[data-range]')?.addEventListener(event,()=>{this._rangeCommitted=false;});
    this.shadowRoot.querySelector('[data-range]')?.addEventListener('blur',()=>{
      if(this._deferredRender){this._deferredRender=false;this._render();}
    });
  }
}
if(!customElements.get('lueftungsberater-history-card')){
  customElements.define('lueftungsberater-history-card',LueftungsberaterHistoryCard);
}
window.customCards=window.customCards||[];
if(!window.customCards.some(c=>c.type==='lueftungsberater-history-card')){
  window.customCards.push({type:'lueftungsberater-history-card',get name(){return lbPicker("picker.history.name")},get description(){return lbPicker("picker.history.description")},preview:true});
}

class LueftungsberaterHistoryCardEditor extends HTMLElement {
  constructor(){super();this.attachShadow({mode:'open'});this._availableMetrics=[];this._availableRoom=null;this._availableSignature=null;this._loadingRoom=null;this._loadingSignature=null;this._metricsRequestId=0;this._rooms=null;this._roomsRequested=false;this._roomsRequestFailed=false;this._roomsLastRequest=0;this._roomsTimer=null;this._editorInstance=null;}
  setConfig(c){
    const previous=this._config?.entity;
    this._inputConfig=c;
    const oldSignature=JSON.stringify(this._config||{});
    const {perspective:_legacyPerspective,...next}=c||{};
    this._config=next;
    if(this._pendingKey && this._pendingView) this._pendingKey=lbViewKey(next);
    if(previous!==next.entity)this._editorInstance=null;
    if(oldSignature!==JSON.stringify(next))this._render();
  }
  set hass(h){
    lbWatchLanguage(this, h);
    this._hass=h;this._trackEditor();this._loadRooms();
    // Only configured-source/availability changes need a new editor render.
    // Repeated sensor measurement updates do not destroy an open color picker.
    const signature=lbProfileSignature(h) + ":" + this._metricsSignature(this._config?.entity||'');
    const changed=signature!==this._editorStateSignature;
    this._editorStateSignature=signature;
    if(changed || !this.shadowRoot?.querySelector?.('[data-entity]'))this._render();
  }
  _trackEditor(){
    if(!this.isConnected || !this._hass)return;
    const owner=this._hass.connection||this._hass;
    let editors=LB_HISTORY_EDITORS.get(owner);
    if(editors===this._editors && editors)return;
    this._editors?.delete(this);
    if(!editors)LB_HISTORY_EDITORS.set(owner,editors=new Set());
    this._editors=editors;
    editors.add(this);
    this._showExportRange();
  }
  _showExportRange(clicked=false){
    const range=this.shadowRoot?.querySelector?.("[data-export-range]");
    if(!range)return;
    const target=lbHistoryTarget(this);
    const {view,preview}=target;
    if (preview && view._periodChosenAt && lbEditDialog(view)) this._usePreview=true;
    const issue=lbExportIssue(this,target);
    const message=clicked?this._exportProblem:issue;
    const status=this.shadowRoot.querySelector("[data-export-status]");
    status.textContent=message?lbT(this._hass,"editor."+message):"";
    range.textContent="";
    if(!view || issue==="export_missing")return;
    const label=lbT(this._hass,preview?"editor.export_preview":"editor.export_card");
    const period=view._day||lbT(this._hass,"history.hours_short",{count:view._config.hours});
    const zone=lbDisplayTimeZone(view._hass);
    range.textContent=[label,period,zone].filter(Boolean).join(" · ");
  }
  connectedCallback(){
    this._trackEditor();
    if(!this._focusListener){
      this._focusListener=()=>{
        if(this._pendingEditorRender){
          this._pendingEditorRender=false;
          setTimeout(()=>this._render(),0);
        }
      };
      this.shadowRoot.addEventListener?.('focusout',this._focusListener);
    }
    // Config subentries do not necessarily emit a state change (e.g. a new
    // room whose advisor is still unavailable). Refresh while editor is open.
    if(!this._roomsTimer)this._roomsTimer=setInterval(()=>this._loadRooms(),20000);
    this._loadRooms();
  }
  disconnectedCallback(){
    this._editors?.delete(this);
    this._editors=null;
    this._usePreview=false;
    this._pendingView=null;
    this._pendingKey=null;
    if(this._roomsTimer)clearInterval(this._roomsTimer);
    this._roomsTimer=null;
    if(this._focusListener){
      this.shadowRoot.removeEventListener?.('focusout',this._focusListener);
      this._focusListener=null;
    }
  }
  _loadRooms(){
    // Retry after transient WS failures; throttle normal HA state updates.
    // Never make a new backend request on every editor render/keystroke.
    if(this._roomsRequested||!this._hass?.callWS)return;
    const now=Date.now();
    const minInterval=this._roomsRequestFailed?5000:20000;
    if(this._roomsLastRequest && now-this._roomsLastRequest<minInterval)return;
    this._roomsRequested=true;
    this._roomsLastRequest=now;
    this._hass.callWS({type:'lueftungsberater/history_rooms'})
      .then(rooms=>{
        if(!Array.isArray(rooms))throw new Error('Invalid history room list');
        this._roomsRequestFailed=false;
        const changed=JSON.stringify(this._rooms)!==JSON.stringify(rooms);
        this._rooms=rooms;
        if(changed)this._render();
      })
      .catch(()=>{
        this._roomsRequestFailed=true;
        // Keep the previous list during reload. Only use live-state fallback
        // when no authoritative list has ever been fetched.
        if(!Array.isArray(this._rooms))this._render();
      })
      .finally(()=>{this._roomsRequested=false;});
  }
  _metricsSignature(entity){
    // Backend availability depends on configured sources, the presence of
    // advisor measurements, and air-quality value names; not every reading.
    // Avoid a WS request on every sensor state update or editor keystroke.
    const attrs=this._hass?.states?.[entity]?.attributes||{};
    const sources=Object.keys(attrs).filter(key=>key.startsWith('source_')).sort().map(key=>[key,attrs[key]]);
    const values=['co2_ppm','outdoor_co2_ppm','temperature_inside','temperature_outside',
      'humidity_inside','humidity_outside','target_temperature','surface_temperature',
      'surface_relative_humidity','absolute_humidity_difference','absolute_humidity_inside',
      'absolute_humidity_outside','wind_speed_kmh','wind_gust_kmh'];
    const availability=values.map(key=>attrs[key]!=null);
    const air=(key)=>Object.keys(attrs[key]||{}).sort();
    return JSON.stringify([entity,attrs.has_co2===true,sources,availability,
      air('indoor_air_quality_values'),air('air_quality_values')]);
  }
  _loadAvailableMetrics(entity,signature){
    if(!entity || !this._hass?.callWS ||
      (this._loadingRoom===entity && this._loadingSignature===signature) ||
      (this._availableRoom===entity && this._availableSignature===signature))return;
    this._loadingRoom=entity;
    this._loadingSignature=signature;
    const requestId=++this._metricsRequestId;
    this._hass.callWS({type:'lueftungsberater/history_metrics',entity})
      .then(metrics=>{
        if(requestId!==this._metricsRequestId)return;
        this._availableMetrics=Array.isArray(metrics)?metrics:[];
        this._availableRoom=entity;
        this._availableSignature=signature;
        if((this._config?.entity||'')===entity && this._metricsSignature(entity)===signature)this._render();
      })
      .catch(()=>{ /* Keep the conservative fallback until HA responds. */ })
      .finally(()=>{
        if(requestId===this._metricsRequestId){this._loadingRoom=null;this._loadingSignature=null;}
      });
  }
  _changed(patch){
    const next={...this._config,...patch};
    if(!this._pendingKey)this._pendingView=lbHistoryView(this);
    this._pendingKey=lbViewKey(next);
    this._inputConfig=next;
    this._config=next;
    const e=new Event('config-changed',{bubbles:true,composed:true});
    e.detail={config:next};this.dispatchEvent(e);
  }
  _render(force=false){if(!this._config||!this._hass)return;
    const focusedControl=this.shadowRoot?.activeElement;
    if(!force && focusedControl &&
        (focusedControl.matches?.('input[type=color]') || focusedControl.matches?.('select'))){
      this._pendingEditorRender=true;
      return;
    }
    this._pendingEditorRender=false;
    const liveAdvisors=Object.values(this._hass.states||{}).filter(s=>s.entity_id?.startsWith('sensor.')&&s.attributes?.instance_id&&s.attributes?.room_name&&s.attributes?.recommendation_key);
    const advisors=Array.isArray(this._rooms)
      ?this._rooms.map(room=>({
        entity_id:room.entity||'',instance_id:room.instance_id||'',
        instance_name:room.instance_name||'',room_id:room.room_id||'',
        room_name:room.room_name||'',available:room.available!==false,
      }))
      :liveAdvisors.map(s=>({entity_id:s.entity_id,instance_id:s.attributes.instance_id,
        instance_name:s.attributes.instance_name||s.attributes.instance_id,
        room_name:s.attributes.room_name,available:!['unknown','unavailable'].includes(s.state)}));
    // Never let an unavailable room disappear merely because its live advisor
    // attributes could not be produced. The backend list is authoritative.
    const instances=[...new Map(advisors.map(a=>[a.instance_id,a.instance_name])).entries()];
    const configured=this._config.entity||'';
    const configuredInstance=advisors.find(a=>a.entity_id===configured)?.instance_id;
    const instance=this._editorInstance||configuredInstance||instances[0]?.[0]||'';
    const instanceRooms=advisors.filter(a=>a.instance_id===instance);
    const selected=configured&&instanceRooms.some(a=>a.entity_id===configured)
      ?configured:(instanceRooms.find(a=>a.entity_id)?.entity_id||'');
    if(!this._config.entity&&selected && (Array.isArray(this._rooms)||this._roomsRequestFailed||!this._hass?.callWS)){
      this._changed({entity:selected});this._render();return;
    }
    const attrs=this._hass.states?.[selected]?.attributes||{};
    const known=LB_HISTORY_METRICS.map(key=>[key,lbHistoryLabel(this._hass,key)]);
    const signature=this._metricsSignature(selected);
    this._loadAvailableMetrics(selected,signature);
    const fallbackActive=known.filter(([key])=>{
      const map={co2_in:['source_co2','co2_ppm'],co2_out:['source_outdoor_co2','outdoor_co2_ppm'],temp_in:['source_temperature_inside','temperature_inside'],temp_out:['source_temperature_outside','temperature_outside'],humidity_in:['source_humidity_inside','humidity_inside'],humidity_out:['source_humidity_outside','humidity_outside']};
      if(map[key])return attrs[map[key][0]] || attrs[map[key][1]]!=null;
      const side=key.endsWith('_in')?'inside':'outside';const substance=key.split('_')[0];
      if(['pm25','pm10','no2','o3','voc','hcho'].includes(substance)){
        const prop={pm25:'pm2_5',pm10:'pm10',no2:'no2',o3:'o3',voc:'voc',hcho:'formaldehyde'}[substance];
        return attrs[`source_${substance==='hcho'?'formaldehyde':substance}_${side}`] || (attrs[side==='inside'?'indoor_air_quality_values':'air_quality_values']||{})[prop]!=null;
      }
      const extra={target_temp:'source_target_temperature',surface_temp:'source_surface_temperature',surface_humidity:null,absolute_delta:'source_absolute_humidity_difference',absolute_in:'source_absolute_humidity_inside',absolute_out:'source_absolute_humidity_outside',wind_out:'source_wind_outside',gust_out:'source_gust_outside'};
      return (extra[key] && attrs[extra[key]]) || (key==='surface_humidity' && (
        attrs.surface_relative_humidity!=null || (
          attrs.source_surface_temperature && attrs.source_humidity_inside && attrs.source_temperature_inside
        )
      ));
    });
    const active=this._availableRoom===selected && this._availableSignature===signature
      ? known.filter(([key])=>this._availableMetrics.some(metric=>metric.key===key))
      : fallbackActive;
    const esc=s=>String(s||'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
    const defaults=active.map(([key])=>key);
    const family=(defaults.includes("co2_in")?"co2_in":defaults[0])?.split("_")[0];
    const chosen=Array.isArray(this._config.metrics)?this._config.metrics:
      defaults.filter(key=>key.split("_")[0]===family);
    const defaultCurveColor=key=>lbHistoryDefaultColor(key);
    const label = key => lbT(this._hass, `history.editor.${key}`);
    this.shadowRoot.innerHTML=`<style>.editor{display:grid;gap:11px;padding:8px 2px} label{display:flex;align-items:center;gap:9px;font-size:14px;min-height:40px}select{width:100%;background:var(--card-background-color);color:var(--primary-text-color);padding:10px;border:1px solid var(--divider-color);border-radius:8px}input[type=checkbox]{width:18px;height:18px;flex-shrink:0}input[type=color]{width:38px;height:32px;border:0;padding:0;background:none} .metric{display:flex;align-items:center;justify-content:space-between;gap:8px;border-bottom:1px solid var(--divider-color)}.info{font-size:12px;color:var(--secondary-text-color)}</style><div class="editor">${lbSizing(this._hass,lbDisplaySettings(this._config),true)}<label>${lbEscape(label('instance'))}<select data-instance>${instances.map(([id,name])=>`<option value="${esc(id)}" ${id===instance?'selected':''}>${esc(name)}</option>`).join('')}</select></label><label>${lbEscape(label('room'))}<select data-entity>${instanceRooms.map(room=>`<option value="${esc(room.entity_id)}" ${!room.entity_id?'disabled':''} ${room.entity_id&&room.entity_id===selected?'selected':''}>${esc(room.room_name)}${room.available?'':` ${lbEscape(label('unavailable'))}`}${room.entity_id?'':` · ${lbEscape(label('unregistered'))}`}</option>`).join('')}</select></label><label>${lbEscape(lbT(this._hass, 'history.default_period'))}<select data-default-range>${[6,24,48,168,720].map(h=>`<option value="${h}" ${Number(this._config.hours||24)===h?'selected':''}>${lbEscape(lbT(this._hass, h <= 24 ? 'history.hours_short' : 'history.days_short', {count:h <= 24 ? h : h / 24}))}</option>`).join('')}</select></label><strong>${lbEscape(label('curves'))}</strong>${active.map(([key,label],index)=>`<div class="metric"><label><input type="checkbox" data-metric="${key}" ${chosen.includes(key)?'checked':''}/>${esc(lbHistoryLabel(this._hass,key))}</label><input type="color" aria-label="${esc(lbHistoryLabel(this._hass,key))}" data-color="${key}" value="${/^#[a-f0-9]{6}$/i.test(this._config.colors?.[key]||'')?this._config.colors[key]:defaultCurveColor(key,index)}"/></div>`).join('')}<p class="info">${lbEscape(label('help'))}</p><span data-export-range></span><button type="button" data-export>${lbEscape(lbT(this._hass,"editor.export"))}</button><span data-export-status role="status"></span></div>`;
    this._showExportRange();
    this.shadowRoot.querySelector("[data-export]")?.addEventListener("click",()=>{
      lbExport(this);
      this._showExportRange(true);
    });
    lbBindOptions(this.shadowRoot,change=>{
      const display_settings={...lbDisplaySettings(this._config)};
      change(display_settings);
      this._changed({display_settings});
      this._render(true);
    });
    this.shadowRoot.querySelector('[data-instance]')?.addEventListener('change',e=>{
      this._editorInstance=e.target.value;
      const first=advisors.find(a=>a.instance_id===this._editorInstance&&a.entity_id);
      if(first)this._changed({entity:first.entity_id,metrics:[]});
      this._render(true);
    });
    this.shadowRoot.querySelector('[data-entity]')?.addEventListener('change',e=>{
      if(e.target.value){
        this._metricsRequestId++;
        this._loadingRoom=null;this._loadingSignature=null;
        this._changed({entity:e.target.value,metrics:[]});
        this._render(true);
      }
    });
    this.shadowRoot.querySelector('[data-default-range]')?.addEventListener('change',e=>this._changed({hours:Number(e.target.value)}));
    this.shadowRoot.querySelectorAll('[data-metric]').forEach(input=>input.addEventListener('change',()=>{
      const chosen=[...this.shadowRoot.querySelectorAll('[data-metric]:checked')].map(n=>n.dataset.metric);
      this._changed({metrics:chosen});
      // New selections can change the available color family. Refresh the swatches
      // immediately so the editor and actual graph never show mismatched defaults.
      this._render(true);
    }));
    this.shadowRoot.querySelectorAll('[data-color]').forEach(input=>input.addEventListener('change',()=>this._changed({colors:{...(this._config.colors||{}),[input.dataset.color]:input.value}})));
  }
}
if(!customElements.get('lueftungsberater-history-card-editor'))customElements.define('lueftungsberater-history-card-editor',LueftungsberaterHistoryCardEditor);
