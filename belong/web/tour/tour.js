// The web app's tour (TRUST.md #135): a walk through a sample person's Belong, all in this browser. Its people, words
// and narration are fixed content (tour.json, voice/*.mp3); this script holds none of them. While it runs, the page
// draws the tour's own copy of a phone view and every action changes only that copy: nothing is sent to the server,
// nothing is saved, and no request but reading the tour's own files is made. Leaving it ("Start using Belong", Skip or
// Finish) opens the person's own, real Belong. Each step starts from its own saved checkpoint, so whatever the person
// changed while clicking around between steps is put back before the story plays on.
(() => {
"use strict";
const $ = id => document.getElementById(id);
const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const clone = o => JSON.parse(JSON.stringify(o));
const sleep = ms => new Promise(r => setTimeout(r, ms));
const fill = (t, v) => String(t || "").replace(/\{(\w+)\}/g, (m, k) => (k in v ? v[k] : m));
const PREF = "belong.tour";
const prefs = () => { try { return JSON.parse(window.localStorage.getItem(PREF) || "{}") || {}; } catch (e) { return {}; } };
const setPref = (k, v) => { const p = prefs(); p[k] = v; try { window.localStorage.setItem(PREF, JSON.stringify({ seen: !!p.seen, muted: !!p.muted })); } catch (e) { /* fine without */ } };
const svg = (d, s = 16) => `<svg viewBox="0 0 24 24" width="${s}" height="${s}" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;
const CHECK = svg('<path d="M20 6 9 17l-5-5"/>', 12);
const MIN = svg('<path d="M5 12h14"/>', 14), MAX = svg('<path d="m18 15-6-6-6 6"/>', 14);

let data = null;        // tour.json
let state = null;       // the tour's own phone view (the only thing its actions change)
let seq = 0;            // the order things were said in, for the concierge's one log
let fast = false;       // replaying to a checkpoint: no cursor, no waiting
let running = false, gen = 0, playAll = false, current = -1, played = new Set(), lastDone = false;
let checkpoints = {};   // step index -> { state, seq, ui }
let audio = null, timers = [], legendPos = null, minimized = false;
const App = () => window.BelongApp;
const steps = () => data.steps;
const groupOf = i => data.legend.findIndex(g => g.steps.includes(steps()[i].id));

// ---------- the tour's own transport: every action changes only its copy ----------
const later = (ms, f) => { if (fast) { f(); return; } const t = setTimeout(f, ms); timers.push(t); };
// A reply still on its way when its timer is cleared (a step restored, the tour left) is settled with nothing done, so
// no request of the page's stays waiting for it.
let waits = new Set();
const settle = () => { const w = waits; waits = new Set(); timers.forEach(clearTimeout); timers = []; w.forEach(done => done()); };
const say = (chat, entry) => { entry.s = ++seq; chat.push(entry); return entry; };
const L = id => state.listings.find(l => l.id === id);
const intro = id => { for (const l of state.listings) { const i = l.intros.find(x => x.intro_id === id); if (i) return [l, i]; } return [null, null]; };
function view() {
  const v = clone(state);
  v.chat_seq = { main: state.main_chat.map(m => m.s), listings: Object.fromEntries(state.listings.map(l => [l.id, l.chat.map(m => m.s)])) };
  return v;
}
const push = () => App().setView(view());
const reply = (text, extra) => say(state.main_chat, Object.assign({ from: "agent", text }, extra || {}));
const DELAY = 900;
const ACTIONS = {
  main_message(b) {
    say(state.main_chat, { from: "me", text: b.text });
    const turn = data.concierge.turns.find(t => t.text === b.text);
    return new Promise(resolve => { const done = () => { waits.delete(done); resolve(); }; waits.add(done); later(DELAY, () => {
      if (turn && turn.listing && !L(turn.listing)) {
        const l = clone(data.new_listings[turn.listing]); delete l.profile_fields;
        state.listings.push(l); state.current = l.id;
        reply(turn.reply, { listings: [l.id] });
      } else if (turn && turn.profile && L(turn.profile)) {
        const l = L(turn.profile);
        l.draft.fields = clone(data.new_listings[turn.profile].profile_fields); l.has_profile = true;
        reply(turn.reply, { listings: [l.id] });
      } else {
        const c = data.concierge.canned; reply(c[(seq + c.length) % c.length]);
      }
      done();
    }); });
  },
  message(b) {
    const [, i] = intro(b.intro_id); if (!i || i.status !== "connected") return { error: "You can message once you've both said yes." };
    i.thread.push({ mine: true, text: b.text, at: new Date().toISOString(), reactions: [] });
    return true;
  },
  react(b) {
    const [, i] = intro(b.intro_id), m = i && i.thread[b.index]; if (!m || m.mine) return true;
    const had = m.reactions.find(r => r.mine);
    m.reactions = m.reactions.filter(r => !r.mine);
    if (!had || had.emoji !== b.emoji) m.reactions.push({ emoji: b.emoji, mine: true });
    return true;
  },
  decide(b) {
    const [l, i] = intro(b.intro_id); if (!i || i.status !== "pending") return true;
    if (!b.yes) { l.intros = l.intros.filter(x => x !== i); return true; }
    i.status = "waiting";
    if (i.mutual) later(1200, () => {
      if (i.status !== "waiting") return;
      i.status = "connected"; i.thread = i.thread || [];
      reply(fill(data.concierge.both_yes, { name: i.view.fields.first_name }));
      push();
    });
    return true;
  },
  answer(b) {
    const l = L(b.listing_id); if (!l) return true;
    l.followups = l.followups.filter(q => q.question_id !== b.question_id);
    if (b.question_id === "broaden" && b.answer && b.answer.yes) { l.prefs = { notify_close: true, notify_questions: true }; reply(data.concierge.close_on); }
    return true;
  },
  set_active(b) { const l = L(b.listing_id); if (l && l.listed) l.active = !!b.active; return true; },
  set_prefs(b) { const l = L(b.listing_id); if (l) l.prefs = { notify_close: !!b.close, notify_questions: !!b.close }; return true; },
  delete_listing(b) { state.listings = state.listings.filter(l => l.id !== b.listing_id); return true; },
  save_draft(b) {
    const l = L(b.listing_id); if (!l || !b.draft) return true;
    for (const f of b.draft.fields || []) {
      const g = l.draft.fields.find(x => x.key === f.key);
      if (g && JSON.stringify(g.value) !== JSON.stringify(f.value)) {
        g.value = f.value; g.enabled = true;
        // The part named as its label reads on the profile, quoted: never lowercased into the sentence.
        say(l.chat, { from: "change", text: fill(data.concierge.changed, { label: "\u201c" + String(g.label) + "\u201d" }) });
      }
    }
    if (l.listed) l.unsaved = true;
    return true;
  },
  visibility(b) {
    const l = L(b.listing_id); if (!l) return true;
    for (const [k, v] of Object.entries(b.visibility || {})) { const f = l.draft.fields.find(x => x.key === k); if (f) f.visibility = v; }
    return true;
  },
  submit(b) {
    const l = L(b.listing_id); if (!l) return true;
    const was = l.listed;
    l.listed = true; l.active = true; l.has_profile = true; l.unsaved = false; l.entry = { accepted: true, problems: [] };
    if (!was) reply(data.concierge.live);
    return true;
  },
  info_edit(b) { const i = state.info.find(x => x.key === b.key && x.visibility === b.visibility); if (i) i.values = (b.values || []).slice(); return true; },
  info_visibility(b) { const i = state.info.find(x => x.key === b.key); if (i && !i.sensitive) i.visibility = b.visibility; return true; },
  info_remove(b) { state.info = state.info.filter(x => !(x.key === b.key && x.visibility === b.visibility)); return true; },
  settings(b) { Object.assign(state.settings, b.settings || {}); return true; },
  tab_settings(b) { Object.assign(state.tab, b.settings || {}); return true; },
  suggest_ask() {
    if (state.suggestion) { state.offered_suggestion = clone(state.suggestion); reply(fill(data.concierge.suggest, state.suggestion)); }
    return true;
  },
};
const transport = {
  async get() { return { phone: view(), version: null }; },
  async act(name, body) {
    const f = ACTIONS[name];
    const out = f ? await f(body || {}) : true;
    if (out && out.error) return out;
    return { phone: view(), version: null };
  },
};

// ---------- the controls: a legend of every step, draggable, minimizable ----------
function legendHtml() {
  const muted = !!prefs().muted, last = steps().length - 1;
  const cur = current >= 0 ? groupOf(current) : -1;
  const doneGroups = new Set([...played].map(groupOf));
  const line = current >= 0 ? steps()[current].line : "";
  const rows = data.legend.map((g, n) => {
    const done = g.steps.every(id => played.has(steps().findIndex(s => s.id === id)));
    return `<li><button class="t-step${done ? " done" : ""}" ${n === cur ? 'aria-current="step"' : ""} data-tour="jump" data-n="${n}"><span class="t-mark">${done || doneGroups.has(n) && done ? CHECK : ""}</span>${esc(g.title)}</button>
      ${n === cur && line ? `<p class="t-line" role="status">${esc(line)}</p>` : ""}</li>`;
  }).join("");
  const nextLabel = running ? "Playing" : "Play next step";
  return `<div class="t-head" data-tour-drag="1"><span class="label grow">Tour</span><span class="caption tertiary">${Math.max(0, cur + 1)} of ${data.legend.length}</span>
      <button class="icon-sq" id="tour-min" aria-label="${minimized ? "Show the tour" : "Minimize the tour"}" data-tour="min">${minimized ? MAX : MIN}</button></div>
    <ol class="t-steps">${rows}</ol>
    <div class="t-actions"><button class="btn${$("tour-card") ? " secondary" : ""} sm" id="tour-next" data-tour="next" ${running || current === last ? "disabled" : ""}>${nextLabel}</button>
      <button class="btn secondary sm" id="tour-all" data-tour="all" ${running || current === last ? "disabled" : ""}>Play all</button>
      <button class="btn ghost sm" id="tour-mute" aria-pressed="${muted}" data-tour="mute">${muted ? "Unmute" : "Mute"}</button>
      <button class="btn ghost sm" id="tour-leave" data-tour="leave">${lastDone ? "Finish" : "Skip tour"}</button></div>`;
}
function drawLegend() {
  let el = $("tour-legend");
  if (!el) { el = document.createElement("section"); el.id = "tour-legend"; el.className = "tour-legend"; el.setAttribute("aria-label", "Tour"); document.body.appendChild(el); }
  el.classList.toggle("min", minimized);
  el.innerHTML = legendHtml();
  if (legendPos) Object.assign(el.style, { left: legendPos.x + "px", top: legendPos.y + "px", right: "auto" });
}
function card(kind) {
  closeCard();
  const el = document.createElement("div"); el.id = "tour-card"; el.className = "tour-welcome";
  const first = kind === "welcome";
  el.innerHTML = `<div class="card md" role="dialog" aria-modal="true" aria-labelledby="tour-card-t"><img class="rail-logo" src="/ds/logo/belong-icon.svg" alt="Belong" width="40" height="40" style="margin: 0 auto var(--space-4)">
    <p class="body-l" id="tour-card-t" style="margin:0">${esc(steps()[first ? 0 : steps().length - 1].line)}</p>
    <div class="row">${first ? `<button class="btn" id="tour-start" data-tour="start">Start the tour</button><button class="btn ghost" id="tour-skip" data-tour="leave">Skip to your own Belong</button>`
      : `<button class="btn" id="tour-use" data-tour="leave">Start using Belong</button>`}</div></div>`;
  document.body.appendChild(el);
  const b = el.querySelector(".btn"); if (b && b.focus) b.focus();
  if ($("tour-legend")) drawLegend();
}
function closeCard() { const el = $("tour-card"); if (el) { el.remove(); if ($("tour-legend")) drawLegend(); } }

// ---------- the pointer, the ring around what a step is about, and the narration ----------
const POINTER = `<svg viewBox="0 0 24 24" width="22" height="22"><path d="M4 2l15 9-6.5 1.5L16 20l-3 1.5-3.5-7.5L4 18z" stroke-width="1.5" stroke-linejoin="round"/></svg>`;
function cursor() {
  let c = $("tour-cursor");
  if (!c) { c = document.createElement("div"); c.id = "tour-cursor"; c.className = "tour-cursor"; c.setAttribute("aria-hidden", "true"); c.innerHTML = POINTER;
    c.style.transform = `translate(${(window.innerWidth || 800) / 2}px, ${(window.innerHeight || 600) / 2}px)`; document.body.appendChild(c); }
  return c;
}
// The legend steps aside from whatever the tour is about to press or point at: to the first corner where it covers
// neither (unless the person has dragged it somewhere themselves).
const meets = (a, b) => a && b && a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;
function stepAside(...rects) {
  const box = $("tour-legend"); if (!box || legendPos || !box.getBoundingClientRect) return;
  const w = box.offsetWidth, h = box.offsetHeight, W = window.innerWidth, H = window.innerHeight;
  const corners = [{ left: W - w - 16, top: 16 }, { left: 60, top: 16 }, { left: W - w - 16, top: H - h - 16 }, { left: 60, top: H - h - 16 }];
  const fits = c => !rects.some(r => meets(r, { left: c.left, top: c.top, right: c.left + w, bottom: c.top + h }));
  const now = box.getBoundingClientRect();
  if (!rects.some(r => meets(r, now))) return;
  const pick = corners.find(fits) || corners[0];
  Object.assign(box.style, { left: pick.left + "px", top: pick.top + "px", right: "auto" });
}
async function pointAt(el) {
  if (fast || !el || !el.getBoundingClientRect) return;
  stepAside(el.getBoundingClientRect());
  const r = el.getBoundingClientRect(), c = cursor();
  c.style.opacity = "1";
  c.style.transform = `translate(${Math.round(r.left + r.width / 2)}px, ${Math.round(r.top + r.height / 2)}px)`;
  await sleep(700);
  const ripple = document.createElement("div"); ripple.className = "tour-ripple";
  ripple.style.left = Math.round(r.left + r.width / 2) + "px"; ripple.style.top = Math.round(r.top + r.height / 2) + "px";
  document.body.appendChild(ripple); setTimeout(() => ripple.remove(), 600);
  await sleep(200);
}
function placeRing() {
  const sel = current >= 0 && !fast ? steps()[current].ring : null;
  let ring = $("tour-ring");
  let el = null;
  if (sel) { try { el = document.querySelector(sel); } catch (e) { el = null; } }
  if (!el || !el.getBoundingClientRect) { if (ring) ring.remove(); return; }
  if (!ring) { ring = document.createElement("div"); ring.id = "tour-ring"; ring.className = "tour-ring"; ring.setAttribute("aria-hidden", "true"); document.body.appendChild(ring); }
  const r = el.getBoundingClientRect();
  if (r.width * r.height < (window.innerWidth * window.innerHeight) / 3) stepAside(r);
  Object.assign(ring.style, { left: r.left - 4 + "px", top: r.top - 4 + "px", width: r.width + 8 + "px", height: r.height + 8 + "px" });
}
function stopAudio() { if (audio) { try { audio.pause(); } catch (e) { /* gone */ } audio = null; } }
function playAudio(id) {
  stopAudio();
  if (fast || prefs().muted || typeof Audio !== "function") return Promise.resolve();
  return new Promise(done => {
    const a = new Audio(`/tour/voice/${id}.mp3`); audio = a;
    const end = () => { if (audio === a) audio = null; done(); };
    a.addEventListener("ended", end); a.addEventListener("error", end);
    const p = a.play(); if (p && p.catch) p.catch(end);
  });
}

// ---------- running a step: from its checkpoint, the pointer pressing and typing as a person would ----------
async function idle() { for (let n = 0; n < 200 && (App().busy || document.querySelector(".typing")); n++) await sleep(fast ? 10 : 100); }
async function run(a) {
  if (a.wait) { if (!fast) await sleep(a.wait); return; }
  if (a.idle) { await sleep(fast ? 0 : 300); await idle(); return; }
  if (a.revealed) { for (let n = 0; n < 80 && !(App().ui.selected === a.revealed && !App().ui.drafting); n++) await sleep(100); await sleep(fast ? 0 : 400); return; }
  if (a.reply) {
    const [, i] = intro(a.reply), text = data.replies[a.reply]; if (!i || !text) return;
    i.typing = true; push();
    await sleep(fast ? 0 : 1600);
    i.typing = false; i.thread.push({ mine: false, text, at: new Date().toISOString(), reactions: [] }); push();
    await sleep(fast ? 0 : 600);
    return;
  }
  const el = $(a.click || a.type);
  if (!el) return;
  await pointAt(el);
  if (a.click) { el.click(); await sleep(fast ? 0 : 250); return; }
  const text = a.turn !== undefined ? data.concierge.turns[a.turn].text : a.text;
  if (el.focus) el.focus();
  if (a.replace) el.value = "";
  for (let n = 1; n <= text.length; n++) {
    const box = $(a.type) || el;
    box.value = (a.replace ? "" : "") + text.slice(0, n);
    box.dispatchEvent(new Event("input", { bubbles: true }));
    if (!fast) await sleep(35);
  }
  if (fast) { const box = $(a.type) || el; box.value = text; box.dispatchEvent(new Event("input", { bubbles: true })); }
}
function save(i) { checkpoints[i] = { state: clone(state), seq, ui: App().snapshot() }; }
function restore(i) {
  const c = checkpoints[i]; if (!c) return false;
  settle();
  state = clone(c.state); seq = c.seq;
  App().restore(c.ui, view());
  const app = $("app"); if (app && app.classList) { app.classList.remove("tour-fade"); void app.offsetWidth; app.classList.add("tour-fade"); }
  return true;
}
// The checkpoint for step i: saved when the step before it finished, else made by replaying from the nearest one.
async function reach(i) {
  if (checkpoints[i]) return restore(i);
  let k = i; while (k > 0 && !checkpoints[k]) k--;
  restore(k);
  fast = true;
  try { for (let n = k; n < i; n++) { current = n; for (const a of steps()[n].do) await run(a); save(n + 1); } }
  finally { fast = false; }
  return restore(i);
}
const alive = my => my === gen;
async function playStep(i, my) {
  await reach(i);
  if (!alive(my)) return;
  current = i; drawLegend(); placeRing();
  const s = steps()[i];
  const voice = playAudio(s.audio);
  for (const a of s.do) { if (!alive(my)) return; await run(a); placeRing(); }
  await voice;
  if (!alive(my)) return;
  played.add(i); save(i + 1);
  if (i === steps().length - 1) { lastDone = true; card("done"); }
}
// One entry of the legend: its steps in order (a new listing's four, saying hello's two).
async function playGroup(g) {
  const my = ++gen;
  running = true; drawLegend();
  try {
    for (;;) {
      for (const id of data.legend[g].steps) { if (!alive(my)) return; await playStep(steps().findIndex(s => s.id === id), my); }
      if (!playAll || g >= data.legend.length - 1 || !alive(my)) break;
      g++;
    }
  } finally { if (alive(my)) { running = false; playAll = false; drawLegend(); placeRing(); } }
}
const nextGroup = () => { const g = current >= 0 ? groupOf(current) : -1; return Math.min(data.legend.length - 1, g + 1); };

// ---------- events of the tour's own controls ----------
function onClick(e) {
  const el = e.target && e.target.closest ? e.target.closest("[data-tour]") : null;
  if (!el) return;
  const what = el.dataset.tour;
  if (what === "start") { closeCard(); running = false; playGroup(0); }
  else if (what === "next") playGroup(nextGroup());
  else if (what === "all") { playAll = true; playGroup(nextGroup()); }
  else if (what === "jump") { stopAudio(); playAll = false; closeCard(); playGroup(+el.dataset.n); }
  else if (what === "mute") { setPref("muted", !prefs().muted); if (prefs().muted) stopAudio(); drawLegend(); }
  else if (what === "min") { minimized = !minimized; drawLegend(); }
  else if (what === "leave") leave();
}
function onDown(e) {
  const head = e.target && e.target.closest ? e.target.closest("[data-tour-drag]") : null;
  if (!head || (e.target.closest && e.target.closest("button")) || e.button !== 0) return;
  const box = $("tour-legend"), r0 = box.getBoundingClientRect(), dx = e.clientX - r0.left, dy = e.clientY - r0.top;
  e.preventDefault(); head.setPointerCapture(e.pointerId);
  const move = ev => { legendPos = { x: Math.round(Math.max(8, Math.min(window.innerWidth - r0.width - 8, ev.clientX - dx))), y: Math.round(Math.max(8, Math.min(window.innerHeight - 48, ev.clientY - dy))) };
    Object.assign(box.style, { left: legendPos.x + "px", top: legendPos.y + "px", right: "auto" }); };
  const up = () => { head.removeEventListener("pointermove", move); head.removeEventListener("pointerup", up); head.removeEventListener("pointercancel", up); };
  head.addEventListener("pointermove", move); head.addEventListener("pointerup", up); head.addEventListener("pointercancel", up);
}

async function load() {
  if (data) return data;
  const r = await fetch("/tour/tour.json", { credentials: "same-origin" });
  data = await r.json();
  return data;
}
// The sample view as of now: message times are "minutes ago" in the file.
function fresh() {
  const v = clone(data.view), t = Date.now();
  seq = 0;
  for (const m of v.main_chat) m.s = ++seq;
  for (const l of v.listings) {
    for (const m of l.chat) m.s = ++seq;
    for (const i of l.intros) { for (const m of (i.thread || [])) { m.at = new Date(t - (m.ago || 0) * 60000).toISOString(); delete m.ago; } }
  }
  return v;
}
async function begin(welcome) {
  await load();
  gen++; stopAudio(); closeCard();
  state = fresh(); current = -1; played = new Set(); lastDone = false; checkpoints = {}; running = false; playAll = false;
  App().useTour(view(), transport);
  Object.assign(App().ui, { nav: "belong", page: null, selected: "t-sail", drafting: null, thread: null, phone: { screen: "belong" } });
  App().render();
  save(0);
  drawLegend();
  if (welcome) card("welcome");
}
function leave() {
  gen++; running = false; playAll = false; stopAudio(); settle();
  for (const id of ["tour-legend", "tour-card", "tour-cursor", "tour-ring"]) { const el = $(id); if (el) el.remove(); }
  setPref("seen", true);
  active = false;
  App().startReal(true);
}
let active = false;
document.addEventListener("click", e => { if (active) onClick(e); }, true);
document.addEventListener("pointerdown", e => { if (active) onDown(e); });
window.addEventListener("resize", () => { if (active) placeRing(); });
// What a step points at can move as the page settles (a box growing, a pane sliding): the ring follows it.
setInterval(() => { if (active && running) placeRing(); }, 250);

window.BelongTour = {
  // A new account's first visit: the tour, with its welcome card.
  offer() { active = true; return begin(true); },
  // From the menu's Tour item: again from the start.
  start() { active = true; return begin(true); },
  afterRender() { if (active) placeRing(); },
  leave,
  get active() { return active; },
  // For the page's tests: the steps in order, and the step the tour is on.
  get steps() { return data ? data.steps.map(s => s.id) : []; },
  get current() { return current; },
  playGroup: g => playGroup(g),
  playAll: () => { playAll = true; return playGroup(nextGroup()); },
};
})();
