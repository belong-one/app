// A small stand-in for a browser, for tests/test_webapp_page.py: enough of the DOM (markup parsed into elements, ids,
// simple selectors, events that bubble to the document), a fake clock for timers, a recording fetch, localStorage
// (or one that throws) and an Audio that ends by itself. It runs the web app's own scripts (app.js, tour/tour.js)
// unchanged. Nothing here reaches the network.
"use strict";
const vm = require("vm");
const fs = require("fs");

const VOID = new Set(["input", "img", "br", "meta", "link", "hr", "source"]);
const decode = s => String(s).replace(/&(amp|lt|gt|quot|#39);/g, (m, k) => ({ amp: "&", lt: "<", gt: ">", quot: '"', "#39": "'" }[k]));
const encode = s => String(s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function makeEnv(cfg) {
  let now = 0, timerId = 0;
  const timers = [];
  const calls = [];
  const listeners = {};
  const audios = [], audioEls = [];   // each voice's file, and the voices themselves (to see whether they're muted)

  class Text { constructor(t) { this.text = t; this.parent = null; } get outerHTML() { return this.text; } }
  class Element {
    constructor(tag, attrs) {
      this.tagName = tag.toUpperCase(); this.attrs = attrs || new Map(); this.children = []; this.parent = null;
      this.style = {}; this.scrollTop = 0; this.scrollHeight = 1000; this.clientHeight = 500; this.offsetWidth = 300; this.offsetHeight = 200;
      this._listeners = {};
      const self = this;
      this.classList = {
        add: (...c) => { const s = new Set(self.className.split(/\s+/).filter(Boolean)); c.forEach(x => s.add(x)); self.className = [...s].join(" "); },
        remove: (...c) => { self.className = self.className.split(/\s+/).filter(x => x && !c.includes(x)).join(" "); },
        toggle: (c, on) => { const has = self.classList.contains(c); if (on === undefined ? !has : on) self.classList.add(c); else self.classList.remove(c); },
        contains: c => self.className.split(/\s+/).includes(c),
      };
      this.dataset = new Proxy({}, {
        get: (t, k) => { if (typeof k !== "string") return undefined; const a = "data-" + k.replace(/[A-Z]/g, m => "-" + m.toLowerCase()); return self.attrs.has(a) ? decode(self.attrs.get(a)) : undefined; },
        set: (t, k, v) => { self.attrs.set("data-" + k.replace(/[A-Z]/g, m => "-" + m.toLowerCase()), encode(v)); return true; },
        has: (t, k) => self.attrs.has("data-" + String(k).replace(/[A-Z]/g, m => "-" + m.toLowerCase())),
      });
    }
    get id() { return this.attrs.has("id") ? decode(this.attrs.get("id")) : ""; }
    set id(v) { this.attrs.set("id", encode(v)); }
    get className() { return this.attrs.has("class") ? decode(this.attrs.get("class")) : ""; }
    set className(v) { this.attrs.set("class", encode(v)); }
    get disabled() { return this.attrs.has("disabled"); }
    get checked() { return this._checked !== undefined ? this._checked : this.attrs.has("checked"); }
    set checked(v) { this._checked = !!v; }
    get value() {
      if (this._value !== undefined) return this._value;
      if (this.tagName === "TEXTAREA") return decode(this.children.map(c => c.outerHTML).join(""));
      if (this.tagName === "SELECT") { const o = this.querySelectorAll("option"), s = o.find(x => x.attrs.has("selected")) || o[0]; return s ? decode(s.attrs.get("value") || "") : ""; }
      return this.attrs.has("value") ? decode(this.attrs.get("value")) : "";
    }
    set value(v) { this._value = String(v); }
    get childElementCount() { return this.children.filter(c => c instanceof Element).length; }
    getAttribute(k) { return this.attrs.has(k) ? decode(this.attrs.get(k)) : null; }
    setAttribute(k, v) { this.attrs.set(k, encode(v)); }
    removeAttribute(k) { this.attrs.delete(k); }
    hasAttribute(k) { return this.attrs.has(k); }
    get innerHTML() { return this.children.map(c => c.outerHTML).join(""); }
    set innerHTML(html) { this.children = parse(String(html)); this.children.forEach(c => { c.parent = this; }); }
    get textContent() { return decode(this.children.map(c => c instanceof Element ? c.textContent : c.text).join("")); }
    set textContent(v) { this.children = [new Text(encode(v))]; this.children[0].parent = this; }
    get outerHTML() {
      const a = [...this.attrs].map(([k, v]) => v === null ? ` ${k}` : ` ${k}="${v}"`).join("");
      const t = this.tagName.toLowerCase();
      return VOID.has(t) ? `<${t}${a}>` : `<${t}${a}>${this.innerHTML}</${t}>`;
    }
    *walk() { for (const c of this.children) if (c instanceof Element) { yield c; yield* c.walk(); } }
    querySelectorAll(sel) { const out = []; for (const e of this.walk()) if (matches(e, sel)) out.push(e); return out; }
    querySelector(sel) { for (const e of this.walk()) if (matches(e, sel)) return e; return null; }
    matches(sel) { return matches(this, sel); }
    closest(sel) { let e = this; while (e instanceof Element) { if (matches(e, sel)) return e; e = e.parent; } return null; }
    contains(x) { while (x) { if (x === this) return true; x = x.parent; } return false; }
    appendChild(c) { c.parent = this; this.children.push(c); return c; }
    remove() { if (this.parent) this.parent.children = this.parent.children.filter(c => c !== this); this.parent = null; }
    focus() { doc.activeElement = this; }
    blur() { doc.activeElement = doc.body; }
    setSelectionRange() {}
    scrollIntoView() {}
    setPointerCapture() {}
    // A test may lay elements out itself (env.rectOf); otherwise every element is the same small box.
    getBoundingClientRect() { const r = env.rectOf(this); return r || { left: 0, top: 0, right: 100, bottom: 40, width: 100, height: 40 }; }
    getClientRects() { return [this.getBoundingClientRect()]; }
    addEventListener(t, f) { (this._listeners[t] ||= []).push(f); }
    removeEventListener(t, f) { this._listeners[t] = (this._listeners[t] || []).filter(x => x !== f); }
    dispatchEvent(ev) { return dispatch(this, ev); }
    click() { return dispatch(this, new Event("click", { bubbles: true })); }
  }
  class Event {
    constructor(type, o) { this.type = type; Object.assign(this, o || {}); this.defaultPrevented = false; }
    preventDefault() { this.defaultPrevented = true; }
    stopPropagation() { this.stopped = true; }
  }
  function dispatch(target, ev) {
    ev.target = target;
    if (ev.type === "click" && target.tagName === "INPUT" && /checkbox/.test(target.getAttribute("type") || "")) {
      target.checked = !target.checked;
      const ch = new Event("change", { bubbles: true }); setTimeout(() => dispatch(target, ch), 0);
    }
    for (const f of (listeners[ev.type + ":capture"] || []).slice()) f(ev);
    for (const f of (target._listeners[ev.type] || []).slice()) f(ev);
    if (!ev.stopped) for (const f of (listeners[ev.type] || []).slice()) f(ev);
    return !ev.defaultPrevented;
  }
  // Simple selectors: tag, #id, .class, [attr], [attr="v"], compounds of them, descendant (a b) and lists (a, b).
  function matchOne(e, s) {
    s = s.trim();
    if (!s) return false;
    if (/:has\(|:not\(/.test(s)) throw new Error("unsupported selector " + s);
    const parts = s.match(/\[[^\]]+\]|[#.]?[^#.\[\s]+/g) || [];
    return parts.every(p => {
      if (p[0] === "#") return e.id === p.slice(1);
      if (p[0] === ".") return e.classList.contains(p.slice(1));
      if (p[0] === "[") { const m = /^\[([^=\]]+)(?:="?([^"\]]*)"?)?\]$/.exec(p); if (!m) return false; return e.attrs.has(m[1]) && (m[2] === undefined || decode(e.attrs.get(m[1])) === m[2]); }
      return e.tagName === p.toUpperCase();
    });
  }
  function matches(e, sel) {
    return sel.split(",").some(alt => {
      const chain = alt.trim().split(/\s+/);
      if (!matchOne(e, chain[chain.length - 1])) return false;
      let i = chain.length - 2, p = e.parent;
      while (i >= 0 && p instanceof Element) { if (matchOne(p, chain[i])) i--; p = p.parent; }
      return i < 0;
    });
  }
  function parse(html) {
    const root = new Element("root"), stack = [root];
    const re = /<!--[\s\S]*?-->|<(\/?)([a-zA-Z][\w-]*)((?:\s+[^\s=>\/]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+))?)*)\s*(\/?)>|([^<]+)/g;
    let m;
    while ((m = re.exec(html))) {
      const top = stack[stack.length - 1];
      if (m[5] !== undefined) { const t = new Text(m[5]); t.parent = top; top.children.push(t); continue; }
      if (!m[2]) continue;
      const tag = m[2].toLowerCase();
      if (m[1]) { for (let i = stack.length - 1; i > 0; i--) if (stack[i].tagName === tag.toUpperCase()) { stack.length = i; break; } continue; }
      const attrs = new Map(), ar = /([^\s=>\/]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g;
      let a; while ((a = ar.exec(m[3] || ""))) attrs.set(a[1], a[2] !== undefined ? a[2] : a[3] !== undefined ? a[3] : a[4] !== undefined ? a[4] : null);
      const el = new Element(tag, attrs); el.parent = top; top.children.push(el);
      if (!m[4] && !VOID.has(tag)) stack.push(el);
    }
    return root.children;
  }

  const html = new Element("html"), body = new Element("body");
  html.appendChild(body);
  body.innerHTML = '<div id="app"></div><div id="toast" role="status" aria-live="polite"></div>';
  const doc = {
    documentElement: html, body, activeElement: body, readyState: "complete", hidden: false,
    getElementById: id => { for (const e of html.walk()) if (e.id === id) return e; return null; },
    querySelector: s => html.querySelector(s), querySelectorAll: s => html.querySelectorAll(s),
    createElement: t => new Element(t),
    addEventListener(t, f, cap) { (listeners[t + (cap === true ? ":capture" : "")] ||= []).push(f); },
    removeEventListener() {},
    contains: x => html.contains(x),
  };
  const winListeners = {};
  const storage = (() => {
    const m = new Map();
    const s = { getItem: k => (m.has(k) ? m.get(k) : null), setItem: (k, v) => { m.set(k, String(v)); }, removeItem: k => { m.delete(k); }, _map: m };
    return s;
  })();
  if (cfg.seen) storage.setItem("belong.tour", JSON.stringify({ seen: true, muted: false }));
  const replaced = [];
  function respond(status, obj) { return Promise.resolve({ status, ok: status < 400, json: () => Promise.resolve(JSON.parse(JSON.stringify(obj))) }); }
  function fetchStub(url, opts) {
    opts = opts || {};
    const method = (opts.method || "GET").toUpperCase(), body = opts.body ? JSON.parse(opts.body) : null;
    calls.push({ method, url, body });
    const path = url.split("?")[0];
    if (path.startsWith("/tour/")) return path === "/tour/tour.json" ? respond(200, JSON.parse(cfg.tourJson)) : respond(404, {});
    if (path === "/me/phone") { const out = env.onPhone(); return out ? respond(out.status, out.body) : respond(200, env.view()); }
    if (path === "/me/proof") { const out = env.onProof(body); return out ? respond(out.status, out.body) : respond(404, { error: "not here" }); }
    if (path === "/me/state") return respond(200, { account: { username: "ada.test" } });
    if (path === "/me/logout") return respond(200, { account: null, next: "https://belong.one/signin.html" });
    if (path === "/me/tour/concierge") {
      const out = env.onTour(body); if (!out) return respond(404, { error: "not here" });
      return out.delay ? new Promise(r => setTimeout(() => r(respond(out.status || 200, out.body)), out.delay)) : respond(out.status || 200, out.body);
    }
    if (path.startsWith("/me/do/")) {
      // (delay: the answer takes that long, as an agent's turn does, while polls go on)
      const out = env.onAct(path.slice(7), body), send = () => respond(out.status || 200, out.body || env.view());
      return out.delay ? new Promise(r => setTimeout(() => r(send()), out.delay)) : send();
    }
    return respond(404, { error: "not here" });
  }
  class Audio {
    constructor(src) { this.src = src; this._l = {}; audios.push(src); audioEls.push(this); }
    addEventListener(t, f) { (this._l[t] ||= []).push(f); }
    play() { setTimeout(() => (this._l.ended || []).forEach(f => f()), 3000); return Promise.resolve(); }
    pause() {}
  }
  function setTimeout(f, ms) { const id = ++timerId; timers.push({ id, at: now + Math.max(0, ms || 0), f }); return id; }
  function clearTimeout(id) { const i = timers.findIndex(t => t.id === id); if (i >= 0) timers.splice(i, 1); }
  const width = cfg.width || 1440;
  const win = {
    innerWidth: width, innerHeight: cfg.height || 900,
    matchMedia: q => { let ok = true; const mn = /min-width:\s*(\d+)/.exec(q), mx = /max-width:\s*(\d+)/.exec(q), w = win.innerWidth;
      if (mn) ok = w >= +mn[1]; if (mx) ok = ok && w <= +mx[1]; if (/prefers-/.test(q)) ok = false;
      return { matches: ok, addEventListener() {} }; },
    addEventListener(t, f) { (winListeners[t] ||= []).push(f); },
    requestAnimationFrame: f => setTimeout(f, 16), cancelAnimationFrame: clearTimeout,
    location: { replace: u => replaced.push(u), assign: u => replaced.push(u), pathname: cfg.pathname || "/", search: "", hash: cfg.hash || "" },
    confirm: () => true,
  };
  Object.defineProperty(win, "localStorage", { get() { if (cfg.storage === "throws") throw new Error("blocked"); return storage; } });
  const ctx = vm.createContext({
    console, document: doc, window: win, fetch: fetchStub, setTimeout, clearTimeout, setInterval: () => 0, clearInterval() {},
    performance: { now: () => now }, Event, Audio, JSON, Promise, Date, Math, Map, Set, Proxy, Number, String, Array, Object, RegExp, Error,
    requestAnimationFrame: win.requestAnimationFrame, cancelAnimationFrame: win.cancelAnimationFrame, location: win.location,
    history: { replaceState: (st, t, u) => { win.location.hash = String(u).includes("#") ? String(u).slice(String(u).indexOf("#")) : ""; } },
    navigator: {}, URL, encodeURIComponent, isNaN, isFinite, parseInt,
  });
  Object.defineProperty(ctx, "localStorage", { get() { return win.localStorage; } });
  ctx.window.document = doc;
  ctx.window.fetch = fetchStub;
  for (const k of ["setTimeout", "clearTimeout", "Audio", "Event"]) ctx.window[k] = ctx[k];
  const env = {
    ctx, calls, audios, audioEls, replaced, storage, timers,
    view: () => ({ phone: cfg.phone, version: cfg.version || "v1" }),
    onAct: () => ({}),
    onProof: () => null,  // a test's own answer to POST /me/proof ({status, body})
    onPhone: () => null,  // a test's own answer to GET /me/phone ({status, body}), else the view
    onTour: () => null,   // the tour's Concierge on the server: none unless a test answers for it
    rectOf: () => null,
    // A resize or a rotation: the window's new size, then the event.
    resize(w, h) { win.innerWidth = w; win.innerHeight = h; env.fire("resize"); },
    load(file) { vm.runInContext(fs.readFileSync(file, "utf8"), ctx, { filename: file }); },
    async flush() { for (let i = 0; i < 20; i++) await new Promise(r => setImmediate(r)); },
    async advance(ms) {
      const until = now + ms;
      for (;;) {
        await env.flush();
        timers.sort((a, b) => a.at - b.at || a.id - b.id);
        const t = timers[0];
        if (!t || t.at > until) break;
        timers.shift(); now = t.at; t.f();
      }
      now = until; await env.flush();
    },
    // Time passes for at least ms, then on until the play p has finished (a long entry outlasting ms), at most 10 minutes.
    async settle(p, ms = 60000) {
      let done = false; p.then(() => { done = true; }, () => { done = true; });
      await env.advance(ms);
      for (let t = 0; t < 600000 && !done; t += 500) await env.advance(500);
      return p;
    },
    get now() { return now; },
    el: id => doc.getElementById(id),
    app: () => doc.getElementById("app").innerHTML,
    page: () => body.innerHTML,
    click(id) { const e = doc.getElementById(id); if (!e) throw new Error("no element " + id); e.click(); },
    type(id, text) { const e = doc.getElementById(id); if (!e) throw new Error("no element " + id); e.focus(); e.value = text; dispatch(e, new Event("input", { bubbles: true })); },
    key(id, key) { const e = doc.getElementById(id); dispatch(e, new Event("keydown", { bubbles: true, key })); },
    change(id, checked) { const e = doc.getElementById(id); e.checked = checked; dispatch(e, new Event("change", { bubbles: true })); },
    fire(type, props) { for (const f of (winListeners[type] || [])) f(Object.assign(new Event(type), props || {})); },
    writes: () => calls.filter(c => c.method !== "GET" || !c.url.startsWith("/tour/")),
  };
  return env;
}
module.exports = { makeEnv };
