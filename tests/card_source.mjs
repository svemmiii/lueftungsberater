// vm.Script runs a classic script. Supply the same module import and ready
// profile catalogs as a connected HA frontend before exercising each card.
import fs from "node:fs";
const root = new URL("../custom_components/lueftungsberater/", import.meta.url);
const read = path => fs.readFileSync(new URL(path, root), "utf8");
const packs = {};
for (const file of fs.readdirSync(new URL("translations/", root))) {
  const {common} = JSON.parse(read("translations/" + file));
  packs[file.replace(".json", "")] = Object.fromEntries(Object.entries(common)
    .filter(([k]) => /^(ui_|rec_)/.test(k)).map(([k, v]) =>
      [k.startsWith("ui_") ? k.slice(3) : "recommendation_" + k.slice(4), v]));
}
export const source = read("frontend/lueftungsberater-card.js")
  .replace(/^import LB_ENGLISH .*?;$/m, "const LB_ENGLISH = " + JSON.stringify(packs.en) + ";")
  .replace("const LB_PACK_REQUESTS", "for (const [code, pack] of Object.entries(" +
    JSON.stringify(packs) + ")) LB_PACKS.set(code, pack);\nconst LB_PACK_REQUESTS");
