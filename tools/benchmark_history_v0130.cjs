// Run with Node, Playwright and CHROMIUM_PATH. Report isolated renderer heap.
const fs=require("node:fs"),path=require("node:path"),http=require("node:http");
const {chromium}=require("playwright");
const root=path.resolve(process.argv[2],"custom_components/lueftungsberater/frontend");
const server=http.createServer((req,res)=>{
  const name=req.url.split("?")[0].slice(1);
  if(["lueftungsberater-card.js","english.js"].includes(name)){
    res.setHeader("Content-Type","text/javascript");
    return res.end(fs.readFileSync(path.join(root,name)));
  }
  res.end('<!doctype html><meta charset="utf-8"><script type=module src="/lueftungsberater-card.js"></script><main></main>');
});
let browser;
(async()=>{
  await new Promise(resolve=>server.listen(0,"127.0.0.1",resolve));
  browser=await chromium.launch({executablePath:process.env.CHROMIUM_PATH,headless:true});
  for(const [width,hours,count] of [[360,6,1],[768,48,2],[1440,720,1],[360,720,2]]){
    const page=await browser.newPage({viewport:{width,height:1800}});
    const cdp=await page.context().newCDPSession(page);
    const heap=async(gc=true)=>{
      if(gc)await cdp.send("HeapProfiler.collectGarbage");
      return (await cdp.send("Runtime.getHeapUsage")).usedSize/1048576;
    };
    await page.goto("http://127.0.0.1:"+server.address().port);
    await page.evaluate(async()=>{
      await customElements.whenDefined("lueftungsberater-history-card");
      customElements.define("ha-card",class extends HTMLElement{
        constructor(){super();this.style.display="block"}
      });
      window.calls=0;
      const keys=["co2_in","temp_in"];
      window.hass={connection:{},language:"en",user:{is_admin:false},config:{time_zone:"Europe/Berlin"},
        states:{"sensor.room":{entity_id:"sensor.room",state:"open_now",attributes:{room_name:"Room"}}},
        callWS:async m=>m.type.endsWith("/history_metrics")?keys.map(k=>({key:k,unit:k==="co2_in"?"ppm":"°C",source:"sensor."+k,low:null,high:k==="co2_in"?1000:24})):
          m.type.endsWith("/history_room_info")?{room:"demo",enabled:[],helpers:{}}:{},
        callApi:async(_,q)=>{
          calls++;
          const uri=new URL(q,location.href);
          const from=Date.parse(decodeURIComponent(uri.pathname.split("/").at(-1)));
          const end=Date.parse(uri.searchParams.get("end_time"));
          const ids=uri.searchParams.get("filter_entity_id").split(",");
          await new Promise(r=>setTimeout(r,25));
          return keys.filter(k=>ids.includes("sensor."+k)).map(k=>{
            const data=[];
            for(let t=from,i=0;t<end;t+=60000,i++){
              const v=k==="co2_in"?750+(i*7)%400:18+(i*3)%10;
              data.push({entity_id:"sensor."+k,state:i%97===60?"unavailable":String(v),attributes:{unit_of_measurement:k==="co2_in"?"ppm":"°C"},last_updated:new Date(t).toISOString()});
            }
            return data;
          });
        }};
      window.cards=[];
    });
    const base=await heap();
    let peak=base;
    const id=setInterval(()=>heap(false).then(n=>peak=Math.max(peak,n)).catch(()=>{}),20);
    const result=await page.evaluate(async({hours,count})=>{
      const t=performance.now();
      for(let i=0;i<count;i++){
        const card=document.createElement("lueftungsberater-history-card");
        card.setConfig({entity:"sensor.room",hours,metrics:["co2_in","temp_in"]});
        document.querySelector("main").append(card);card.hass=hass;cards.push(card);
      }
      while(cards.some(c=>c._loading))await new Promise(r=>setTimeout(r,15));
      return {ms:performance.now()-t,calls,points:cards.map(c=>[...c._series.values()].reduce((s,arr)=>s+arr.length,0))};
    },{hours,count});
    clearInterval(id);
    const used=await heap();
    const cache=await page.evaluate(async(hours)=>{
      for(const c of cards)c.setConfig({entity:"sensor.room",hours,metrics:["co2_in"]});
      while(cards.some(c=>c._loading))await new Promise(r=>setTimeout(r,15));
      return cards.map(c=>[...c._historyCache.keys()]);
    },hours);
    const deselected=await heap();
    await page.evaluate(()=>{cards.forEach(c=>c.remove());cards=[];});
    const after=await heap();
    console.log(JSON.stringify({version:browser.version(),width,hours,count,...result,cache,used:used-base,peak:Math.max(used,peak)-base,deselected:deselected-base,after:after-base}));
    await page.close();
  }
})().catch(err=>{console.error(err);process.exitCode=1;}).finally(async()=>{await browser?.close();server.close();});

