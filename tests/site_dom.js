// The website's own pages (site/signin.html, site/account.html with _account-script.html) in the stand-in browser of
// tests/webapp_dom.js, for tests/test_site_pages.py: the page's markup in the body, its own inline script run
// unchanged, and what the stand-in lacks for them (the hidden and disabled attributes, append and replaceWith, a
// dialog's showModal and close, WebAuthn's navigator.credentials, the account site's routes). Every request is
// recorded and answered by the test's own table; nothing here reaches the network.
"use strict";
const vm = require("vm");
const { makeEnv } = require("./webapp_dom.js");

function makeSite(cfg) {
  const env = makeEnv({ phone: {}, width: cfg.width || 1200, seen: false, storage: "ok", hash: cfg.hash || "",
                        pathname: cfg.pathname || "/", tourJson: "{}" });
  const ctx = env.ctx, doc = ctx.document, win = ctx.window;
  const proto = Object.getPrototypeOf(doc.body);
  const flag = name => ({ configurable: true,
    get() { return this.attrs.has(name); },
    set(v) { if (v) this.attrs.set(name, null); else this.attrs.delete(name); } });
  Object.defineProperty(proto, "hidden", flag("hidden"));
  Object.defineProperty(proto, "disabled", flag("disabled"));
  proto.append = function (...nodes) { for (const n of nodes) this.appendChild(n); };
  proto.replaceWith = function (node) {
    const p = this.parent; if (!p) return;
    p.children = p.children.map(c => (c === this ? node : c)); node.parent = p; this.parent = null;
  };
  proto.showModal = function () { this.open = true; };
  proto.close = function () { this.open = false; if (typeof this.onclose === "function") this.onclose(); };

  doc.body.innerHTML = cfg.markup;
  const meta = doc.createElement("meta");
  meta.setAttribute("name", "belong-app"); meta.content = cfg.app;
  doc.documentElement.appendChild(meta);

  // What the account site answers: the test's table by path (an object, or a function of the body), else 404.
  const requests = [];
  const answers = cfg.answers || {};
  ctx.fetch = win.fetch = (url, o) => {
    o = o || {};
    const path = url.startsWith(cfg.app) ? url.slice(cfg.app.length) : url;
    const body = o.body ? JSON.parse(o.body) : undefined;
    requests.push({ path, method: o.method || "GET", body, credentials: o.credentials });
    let a = answers[path];
    if (typeof a === "function") a = a(body);
    const [status, obj] = a === undefined ? [404, { error: "not here" }] : Array.isArray(a) ? a : [200, a];
    return Promise.resolve({ status, ok: status < 400, json: () => Promise.resolve(JSON.parse(JSON.stringify(obj))) });
  };
  // WebAuthn: each ceremony's options are recorded; the device answers with a fixed credential.
  const ceremonies = [];
  const buf = s => new TextEncoder().encode(s).buffer;
  const cred = kind => ({ rawId: buf("cred-1"), response: kind === "get"
    ? { clientDataJSON: buf("{}"), authenticatorData: buf("auth"), signature: buf("sig"), userHandle: buf("user") }
    : { clientDataJSON: buf("{}"), attestationObject: buf("att") } });
  ctx.navigator.credentials = {
    get: async o => { ceremonies.push({ kind: "get", publicKey: o.publicKey }); return cred("get"); },
    create: async o => { ceremonies.push({ kind: "create", publicKey: o.publicKey }); return cred("create"); },
  };
  if (cfg.webauthn !== false) win.PublicKeyCredential = function () {};
  win.top = win.self = win;
  Object.assign(ctx, { URLSearchParams, TextEncoder, crypto: globalThis.crypto, MessageChannel, btoa, atob, Uint8Array,
                       innerHeight: 900, addEventListener() {} });

  const site = {
    env, ctx, doc, requests, ceremonies,
    el: id => doc.getElementById(id),
    writes: () => requests.filter(r => r.method !== "GET"),
    run(code) { vm.runInContext(code, ctx, { filename: cfg.pathname || "page" }); },
    // Real time passes (the puzzle's hashing is the platform's own) until the condition holds, at most 5 seconds.
    async until(cond) {
      for (let i = 0; i < 500 && !cond(); i++) { await new Promise(r => setTimeout(r, 10)); await env.flush(); }
      await env.flush();
    },
    submit(id) { site.el(id).dispatchEvent(new ctx.Event("submit", { bubbles: true })); },
    click(id) { site.el(id).click(); },
    shown(id) { let e = site.el(id); if (!e) return false; while (e && e.attrs) { if (e.attrs.has("hidden")) return false; e = e.parent; } return true; },
  };
  site.settle = async () => { for (let i = 0; i < 5; i++) { await new Promise(r => setTimeout(r, 5)); await env.flush(); } };
  return site;
}
module.exports = { makeSite };
