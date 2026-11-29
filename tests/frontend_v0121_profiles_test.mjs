import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const root = new URL("../custom_components/lueftungsberater/frontend/", import.meta.url);
const file = name => fs.readFileSync(new URL(name,root),"utf8");
const source = file("lueftungsberater-card.js").replace(/^import LB_ENGLISH .*?;$/m,
  file("english.js").replace(/^export default /m,"const LB_ENGLISH = "));
const ctx = {Intl, Date, HTMLElement:class {},customElements:{define(){},get(){}},
  document:{documentElement:{lang:"en"}},navigator:{language:"en-GB"},window:{customCards:[]}};
vm.createContext(ctx);
vm.runInContext(source + "\nglobalThis.profile={lbPrepareLanguage,lbT,lbNumberOptions,lbDateTime,lbTextFormats,lbTextCacheKey};",ctx);
const {lbPrepareLanguage,lbT,lbNumberOptions,lbDateTime,lbTextFormats,lbTextCacheKey}=ctx.profile;
let reads=0;
const profile=(language,messages)=>({language:"en",locale:{language},callWS:async()=>{reads++;return {messages};},
  config:{time_zone:"Europe/Berlin"}});
const fr=profile("fr-CA",{setup_title:"Configurer {room}"}), tr=profile("tr",{setup_title:"Kurulum"});
await Promise.all([lbPrepareLanguage(fr),lbPrepareLanguage(fr),lbPrepareLanguage(tr)]);
assert.equal(reads,2);
assert.equal(lbT(fr,"setup.title",{room:"Cuisine"}),"Configurer Cuisine");
assert.equal(lbT(tr,"setup.title"),"Kurulum");
assert.equal(lbT(fr,"editor.room"),lbT(profile("en",{}),"editor.room"));
assert.equal(lbPrepareLanguage(fr),null);
fr.locale={language:"de",number_format:"decimal_comma",date_format:"YMD",time_format:"24"};
assert.equal(lbNumberOptions(fr,1).format(2345.6),"2.345,6");
assert.equal(lbDateTime(fr,new Date("2026-07-01T12:30:00Z"),{year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit"}),"2026-07-01, 14:30");
assert.equal(lbTextFormats(fr).time_format,"24");
fr.locale={language:"en",time_format:"12",number_format:"none"};
assert.equal(lbTextFormats(fr).time_format,"12");
assert.equal(lbTextFormats(fr).group_separator,"");
assert.match(lbDateTime(fr,new Date("2026-07-01T12:30:00Z"),{hour:"numeric",minute:"2-digit"}),/2:30.*PM/i);
console.log("PASS: dynamically installed profile, fallback, concurrent profiles, cache, date, time zone and number conventions");

// Cache keys include the actual display zone, not only the profile preference.
assert.equal(lbTextFormats(fr).display_time_zone,"Europe/Berlin");
const serverKey=lbTextCacheKey(fr,{});
fr.config={time_zone:"America/New_York"};
assert.equal(lbTextFormats(fr).display_time_zone,"America/New_York");
assert.notEqual(lbTextCacheKey(fr,{}),serverKey);
fr.locale.time_zone="local";
assert.equal(lbTextFormats(fr).display_time_zone,Intl.DateTimeFormat().resolvedOptions().timeZone);
assert.notEqual(lbTextCacheKey(fr,{}),serverKey);
