import assert from "node:assert/strict";
import vm from "node:vm";
import {source} from "./card_source.mjs";

const window = Object.assign(new EventTarget(), {customCards: [], location: {pathname: "/"}});
const document = Object.assign(new EventTarget(), {hidden: false});
let time = 0;
const ctx = vm.createContext({
  console, setTimeout, clearTimeout, window, document, Date: {now: () => time},
  HTMLElement: class { attachShadow() { this.shadowRoot = {}; } },
  customElements: { get() {}, define() {} }
});
const {History, Overview} = vm.runInContext(source + `
  ({History: LueftungsberaterHistoryCard, Overview: LueftungsberaterOverviewCard})
`, ctx);

const history = new History();
history._config = {entity: "sensor.room"};
const field = {matches: selector => selector === "[data-range]"};
history.shadowRoot.activeElement = field;
const rendered = [];
history._updateCursorReadout = () => rendered.push(history._cursor);
for (const selection of [null, 1000, null]) {
  history._cursor = selection;
  history._render();
  assert.equal(history.shadowRoot.activeElement, field);
}
assert.deepEqual(rendered, [null, 1000, null]);

for (const event of ["visibilitychange", "pageshow"]) {
  const overview = new Overview();
  const updates = [];
  const target = event === "pageshow" ? window : document;
  const fire = () => target.dispatchEvent(new Event(event));
  overview._hass = {connected: true, connection: {}};
  overview._destroyDialog = overview._ensureRemoteTimer = () => {};
  overview._renderOverview = () => updates.push("row");
  overview._refreshRemoteDialog = () => updates.push("dialog");
  overview._fetchRemote = () => assert.fail("no extra remote read");
  for (let cycle = 0; cycle < 2; cycle++) {
    overview._remoteReadFailed = overview._remoteNeedsDiscovery = false;
    overview._remoteLastRead = time;
    overview.connectedCallback();
    time += 89999;
    fire();
    assert.deepEqual(updates, []);
    time++;
    document.hidden = true;
    fire();
    assert.deepEqual(updates, []);
    document.hidden = false;
    fire();
    fire();
    assert.deepEqual(updates.splice(0), ["row", "dialog"]);
    assert.equal(overview._remoteReadFailed, true);
    overview.disconnectedCallback();
    overview._remoteReadFailed = false;
    fire();
    assert.deepEqual(updates, []);
  }
}
