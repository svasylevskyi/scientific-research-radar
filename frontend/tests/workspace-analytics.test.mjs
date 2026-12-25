import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { runInNewContext } from "node:vm";
import ts from "typescript";

const workspace = "https://workspace.getresearchradar.com";
const now = Date.UTC(2026, 7, 31, 14);
const config = { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 };
const source = name => readFile(new URL("../src/analytics/" + name + ".ts", import.meta.url), "utf8");
const consent = ts.transpileModule(await source("consent"), { compilerOptions: config }).outputText;
const server = ts.transpileModule(await source("server"), { compilerOptions: config }).outputText;
const tracking = ts.transpileModule((await source("workspace"))
  .replace("import.meta.env.VITE_WORKSPACE_ANALYTICS", "mode"), { compilerOptions: config }).outputText;

function fixture({ mode = "preview", site = "workspace", origin = "https://workspace.radar.test", blocked = false } = {}) {
  const values = new Map(), writes = [], frames = [], events = [], scripts = [];
  const document = Object.assign(new EventTarget(), {
    createElement(type) {
      assert.equal(type, "iframe");
      return { remove() { this.removed = true; }, contentWindow: {
        document: { title: "Workspace", referrer: "", body: { childElementCount: 0 },
          createElement: () => ({}), head: { append: script => scripts.push(script) } },
      }};
    },
    body: { append(frame) {
      frame.contentWindow.location = { href: frame.src };
      frames.push(frame);
    }},
  });
  Object.defineProperty(document, "cookie", {
    get: () => [...values].map(([k,v]) => k + "=" + v).join("; "),
    set(line) {
      if (blocked) throw Error("Storage blocked");
      writes.push(line);
      const [k,v] = line.split(";")[0].split("=");
      if (!v) values.delete(k); else values.set(k,v);
    },
  });
  const window = Object.assign(new EventTarget(), {
    setInterval(callback) { this.tick = callback; }, clearInterval() {}, cookieStore: new EventTarget(),
  });
  window.addEventListener("radar:analytics-preview", e => events.push(JSON.parse(JSON.stringify(e.detail))));
  const location = { origin, pathname: "/radar/register", search: "?token=private", hash: "#secret" };
  const globals = { document, window, location, Event, CustomEvent, URL, mode, Date: class extends Date { static now() { return now; } } };
  const prefs = {}, api = {};
  runInNewContext(consent, { ...globals, exports: prefs });
  runInNewContext(tracking, { ...globals, exports: api, require: key => key === "./consent" ? prefs : { site } });
  const bridge = {}, links = [], withdrawals = [];
  runInNewContext(server, { ...globals, exports: bridge,
    require: key => key === "./workspace" ? api : { linkAnalytics: async body => { links.push(JSON.stringify(body)); return true; } },
    fetch: async (url, opts) => { withdrawals.push([url, opts]); return { ok: true }; },
  });
  return { api, values, location, writes, frames, events, scripts, window, bridge, links, withdrawals };
}

test("scope requires an explicit build mode, a trusted workspace and Radar routes", () => {
  for (const options of [{mode:"off"}, {mode:"preview",origin:workspace}, {mode:"live"},
    {site:"admin",origin:"https://admin.radar.test"}, {site:"public"}, {site:"single",origin:workspace},
    {mode:"live", origin:workspace + ".example.org"}, {mode:"live", site:"admin",origin:workspace}]) {
    const {api,writes,frames} = fixture(options);
    assert.equal(api.preferencesEnabled("/radar/register"),false);
    assert.equal(api.choose("allow"),false);
    api.syncConsent();
    assert.deepEqual([writes,frames],[[],[]]);
  }
  const {api} = fixture({site:"single",origin:"http://localhost:5173"});
  assert.ok(api.preferencesEnabled("/radar/login"));
  for (const path of ["/admin/login","/radar2","/","/about"]) assert.equal(api.preferencesEnabled(path),false);
});

test("shared cookie follows Webflow calendar months and fails closed on malformed or duplicate choices", () => {
  const { api, values, writes } = fixture();
  for (const value of ["", "v2.allow." + now, "v1.allow."+(now+10), "v1.grant."+now,
    "v1.allow." + Date.UTC(2026,1,28,14)]) {
    values.set("rr_analytics",value);
    assert.equal(api.currentChoice(),null);
  }
  assert.ok(api.choose("allow"));
  assert.equal(writes[0],"rr_analytics=v1.allow."+now+"; Expires=Sun, 28 Feb 2027 14:00:00 GMT; Path=/; Secure; SameSite=Lax; Domain=radar.test");
  values.set("rr_analytics","v1.allow."+now+"; rr_analytics=v1.deny."+now);
  assert.equal(api.currentChoice(),null);
  const locked = fixture({blocked:true});
  assert.equal(locked.api.choose("allow"),false);
  assert.equal(locked.api.currentChoice(),null);
});

test("opt-in is separate from registration, and preview emits only the three named outcomes", () => {
  const { api, events, location, frames, values } = fixture();
  api.registrationStarted(202,true);
  api.registrationConfirmed(201);
  api.choose("deny");
  api.registrationConfirmed(201);
  api.choose("allow");
  api.registrationStarted(202,false);
  api.registrationStarted(200,true);
  api.registrationConfirmed(200);
  assert.deepEqual(events,[]);
  api.registrationStarted(202,true);
  api.registrationConfirmed(201);
  location.pathname = "/radar/register/plan";
  api.registrationConfirmed(201);
  const quote = { code:"explorer", interval:"annual", currency:"EUR", net_amount_minor:7899, sandbox:true,
    customer:"private", url:"https://checkout.stripe.com/private" };
  for (const bad of [null, {}, ...[{code:"free"},{code:"constructor"},{code:"custom"},{interval:"week"},
    {currency:"USD"},{net_amount_minor:0},{net_amount_minor:10.1},{sandbox:undefined}].map(fields=>({...quote,...fields}))]) {
    api.checkoutStarted(bad);
  }
  api.checkoutStarted(quote);
  assert.deepEqual(events, [
    {name:"begin_registration",params:{method:"email"}},
    {name:"sign_up",params:{method:"email"}},
    {name:"begin_checkout",params:{plan_tier:"explorer",billing_interval:"yearly",currency:"EUR",value:78.99,
      items:[{item_id:"explorer_yearly",item_name:"Explorer",price:78.99,quantity:1}]}},
  ]);
  assert.equal(frames.length,0);
  values.set("rr_analytics","v1.deny."+now);
  api.checkoutStarted(quote);
  assert.equal(events.length,3);
});

test("no tag loads in a fallback document or one with a private referrer", () => {
  for (const fields of [{referrer:workspace+"/radar/register?email=private"},{title:"Application"},{body:{childElementCount:1}}]) {
    const {api,frames,scripts} = fixture({mode:"live",origin:workspace});
    api.choose("allow");
    Object.assign(frames[0].contentWindow.document,fields);
    frames[0].onload();
    assert.ok(frames[0].removed);
    assert.equal(scripts.length,0);
  }
});

test("isolated loader uses neutral context, rejects sandbox quotes and drops work on withdrawal", () => {
  const { api, location, frames, scripts, values, window } = fixture({mode:"live",origin:workspace});
  const release = api.observeConsent(()=>{});
  assert.equal(frames.length,0);
  api.choose("allow");
  assert.equal(frames.length,1);
  api.registrationStarted(202,true);
  values.set("rr_analytics","v1.deny."+now);
  window.cookieStore.dispatchEvent(new Event("change"));
  frames[0].onload();
  assert.ok(frames[0].removed);
  assert.equal(scripts.length,0);
  api.choose("allow");
  frames[1].onload();
  const target = frames[1].contentWindow;
  assert.equal(frames[1].referrerPolicy,"no-referrer");
  assert.deepEqual(scripts.map(s=>s.src),["https://www.googletagmanager.com/gtag/js?id=G-GT60BYE3TB"]);
  const queue = target.dataLayer;
  assert.deepEqual([...queue].filter(x=>x[0]==="consent").map(x=>x[2].analytics_storage),["denied","granted"]);
  const config = queue.find(x=>x[0]==="config")[2];
  assert.equal(config.send_page_view,false);
  assert.equal(config.cookie_domain,"getresearchradar.com");
  assert.equal(config.page_location, workspace+"/");
  assert.equal(config.page_referrer,"");
  assert.equal(config.page_title,"Workspace");
  api.registrationConfirmed(201);
  location.pathname = "/radar/subscription";
  const quote = {code:"researcher",interval:"monthly",currency:"EUR",net_amount_minor:2000,sandbox:true};
  api.checkoutStarted(quote);
  api.checkoutStarted({...quote,sandbox:false});
  assert.deepEqual([...queue].filter(x=>x[0]==="event").map(x=>x[1]),["sign_up","begin_checkout"]);
  assert.doesNotMatch(JSON.stringify(queue),/secret|private|register|subscription/);
  for (const name of ["_ga","_ga_GT60BYE3TB","other"]) values.set(name,"test");
  values.set("rr_analytics","v1.deny."+now);
  window.tick();
  assert.ok(frames[1].removed);
  assert.equal(target["ga-disable-G-GT60BYE3TB"],true);
  assert.equal(queue.length,0);
  assert.deepEqual([...values.keys()],["rr_analytics","other"]);
  for (const path of ["/radar/reset-password", "/radar/digests/private", "/radar/login", "/admin/users"]) {
    location.pathname = path;
    api.choose("allow");
    api.registrationConfirmed(201);
    api.checkoutStarted({...quote,sandbox:false});
  }
  assert.equal(frames.length,2);
  release();
});

test("workspace bridge requires opt-in, a GA client, and a signed-in subscriber", async () => {
  const { api, bridge, links, withdrawals, window, values, frames } = fixture({mode:"live", origin:workspace});
  const user = {role:"user", is_active:true, id:"not-shared"};
  const stop = bridge.observeServerConsent(user);
  window.tick();
  assert.equal(links.length + withdrawals.length, 0);
  api.choose("allow");
  window.tick();
  assert.equal(links.length, 0);
  frames[0].onload();
  const get = frames[0].contentWindow.dataLayer.find(x => x[0] === "get");
  assert.equal(get[2], "session_id");
  values.set("_ga", "GA1.1.987654.1750100000");
  get[3](Math.floor(now / 1000));
  await new Promise(resolve => setImmediate(resolve));
  window.tick();
  assert.deepEqual(links, [JSON.stringify({session_id:Math.floor(now / 1000)})]);
  values.set("rr_analytics", "v1.deny." + now);
  window.tick();
  window.tick();
  assert.equal(withdrawals.length, 1);
  assert.equal(withdrawals[0][0], "/api/v1/analytics/withdraw");
  assert.equal(withdrawals[0][1].keepalive, true);
  assert.equal(withdrawals[0][1].headers, undefined);
  stop();
  for (const [mode, actor] of [["live", null], ["live", {role:"admin", is_active:true}], ["preview", user]]) {
    const f = fixture({mode,origin:mode === "live" ? workspace : "https://workspace.radar.test"});
    f.api.choose("allow");
    f.values.set("_ga", "GA1.1.987654.1750100000");
    f.bridge.observeServerConsent(actor);
    assert.deepEqual(f.links, []);
  }
});
