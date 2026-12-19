// Pipe tests/browser/wording_inputs.py to this program. --measure also accepts a pre-fix trace.
const fs = require("node:fs");
const path = require("node:path");
const assert = require("node:assert/strict");
const { chromium } = require("playwright");
const root = path.resolve(__dirname, "../../custom_components/lueftungsberater/frontend");
const input = JSON.parse(fs.readFileSync(0, "utf8"));

(async () => {
  const browser = await chromium.launch({headless:true,
    ...(process.env.CHROMIUM_PATH ? {executablePath:process.env.CHROMIUM_PATH} : {})});
  try {
    const page = await browser.newPage();
    const errors = [];
    page.on("pageerror", e => errors.push(e.message));
    await page.route("**/*", route => {
      const file = new URL(route.request().url()).pathname.slice(1);
      if (["lueftungsberater-card.js", "english.js"].includes(file))
        return route.fulfill({path:path.join(root, file), contentType:"text/javascript"});
      return route.fulfill({contentType:"text/html", body:'<!doctype html><meta charset="utf-8"><style>ha-card{display:block;width:700px}</style><main></main><script type="module" src="/lueftungsberater-card.js"></script>'});
    });
    await page.goto("http://room.test/");
    await page.evaluate(() => customElements.whenDefined("lueftungsberater-card"));
    const results = await page.evaluate(({frames,traces}) => {
      const output = [];
      for (const {language,profile,low,ids} of traces) for (const remote of [false,true]) {
        const card = document.createElement("lueftungsberater-card");
        const entity = "sensor.room";
        if (!remote) card.setConfig({entity,force_expanded:true});
        document.querySelector("main").append(card);
        let last, changes=0, measured=0, missing=0;
        const seen = new Set();
        for (const [step,id] of ids.entries()) {
          const attrs = frames[id][Number(remote)];
          const state = {entity_id:entity, state:attrs.recommendation_key,
            attributes:attrs,last_updated:new Date(1720000000000+step*1000).toISOString()};
          if(remote)card.setConfig({remote_snapshot:state,force_expanded:true});
          card.hass = {language,locale:{language},config:{unit_system:{temperature:"°C"}},
            states:remote ? {} : {[entity]:state}};
          const dom=card.shadowRoot, el=dom.querySelector(".reason");
          if(!el?.getClientRects().length || el.textContent.trim()!==attrs.reason)
            throw Error("Rendered explanation mismatch "+[profile,step,remote,language,el?.textContent,attrs.reason]);
          const text = el.textContent.trim();
          if (step && last!==text) changes++;
          last=text;
          seen.add(JSON.stringify([attrs.status,attrs.recommendation_key,attrs.reason_category]));
          if(["routine","opportunity"].includes(profile)) continue;
          if(attrs.status!==profile) throw Error("Unexpected colour");
          const value=step%2 ? low : 44;
          const facts=dom.querySelector(".facts");
          if(value!==null) {
            const values=[...(facts?.textContent || "").matchAll(/(\d+)(?:[.,]0+)?\s*µg\/m³/g)].map(m=>Number(m[1]));
            if(!values.includes(value))throw Error("Live value "+[profile,step,language,remote,value,facts?.textContent]);
            measured++;
          }
          // The remote allow-list deliberately excludes local sensor IDs.
          if(!remote) {
            const node=dom.querySelector(".facts .lb-missing");
            if(Boolean(node)!==(value===null))throw Error("Missing status "+[profile,step,value,dom.querySelector(".facts")?.innerHTML]);
            if(node){
              if(!node.getClientRects().length || getComputedStyle(node).textDecorationStyle!=="dotted")
                throw Error("Technical hint hidden");
              missing++;
            }
          }
        }
        card.remove();
        if(seen.size!==1)throw Error("Decision or category changed");
        output.push({language,profile,low,remote,changes,measured,missing,steps:ids.length});
      }
      return output;
    }, input);
    assert.deepEqual(errors,[]);
    assert.equal(results.length,84);
    if(!process.argv.includes("--measure"))for(const item of results)
      assert.equal(item.changes,item.profile==="yellow" ? 0 : 1, JSON.stringify(item));
    console.log(JSON.stringify({version:browser.version(),results}));
  } finally { await browser.close(); }
})().catch(err=>{console.error(err);process.exitCode=1;});
