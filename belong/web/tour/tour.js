// The web app's tour (TRUST.md #135): a walk through a sample person's Belong, all in this browser. Its people, words
// and narration are fixed content (tour.json, voice/*.mp3); this script holds none of them. While it runs, the page
// draws the tour's own copy of a phone view and every action changes only that copy: nothing is saved. The one request
// besides reading the tour's own files is a Concierge message the story doesn't script: it goes, with the copy as it is,
// to the person's own agent (POST /me/tour/concierge, tour_agent.py), which keeps nothing and sends back what changed. Leaving it ("Start using Belong", Skip or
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
const setPref = (k, v) => { const p = prefs(); p[k] = v; try { window.localStorage.setItem(PREF, JSON.stringify({ seen: !!p.seen, muted: !!p.muted, ...(p.captions !== undefined ? { captions: !!p.captions } : {}) })); } catch (e) { /* fine without */ } };
const svg = (d, s = 16) => `<svg viewBox="0 0 24 24" width="${s}" height="${s}" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;
const MIN = svg('<path d="M5 12h14"/>', 14), MAX = svg('<path d="m18 15-6-6-6 6"/>', 14);
const PLAY_I = svg('<path d="M8 5.5v13l10.5-6.5z" fill="currentColor"/>', 14), PAUSE_I = svg('<path d="M9 5.5v13M15 5.5v13"/>', 14);
const SPEAKER = '<path d="M11 5 6 9H3v6h3l5 4z"/>';
const CC = svg('<rect x="3" y="5" width="18" height="14" rx="2.5"/><path d="M10.5 10.2a2.2 2.2 0 1 0 0 3.6"/><path d="M17 10.2a2.2 2.2 0 1 0 0 3.6"/>', 16);
const SOUND = svg(SPEAKER + '<path d="M15.5 8.5a5 5 0 0 1 0 7"/><path d="M18.5 5.5a9 9 0 0 1 0 13"/>', 16), SILENT = svg(SPEAKER + '<path d="m16 9.5 5 5"/><path d="m21 9.5-5 5"/>', 16);

let data = null;        // tour.json
let state = null;       // the tour's own phone view (the only thing its actions change)
let seq = 0;            // the order things were said in, for the concierge's one log
let fast = false;       // replaying to a checkpoint: no cursor, no waiting
let fastBy = -1;        // the play (gen) whose replay that is
let running = false, gen = 0, playAll = false, current = -1, played = new Set(), lastDone = false;
let checkpoints = {};   // step index -> { state, seq, ui, desk }
const clock = () => (typeof performance !== "undefined" && performance.now ? performance.now() : Date.now());
let stepT0 = 0;         // when the step playing now began (its narration's clock when there is no voice)
let audio = null, timers = [], legendPos = null, minimized = false, paused = null;  // paused: { step, all } while paused part-way
let missed = [];        // anything a step could not find to press or type into: said out loud (console), never skipped quietly
const App = () => window.BelongApp;
const steps = () => data.steps;
const groupOf = i => data.legend.findIndex(g => g.steps.includes(steps()[i].id));
// The dashboard and the phone's layout draw different controls, so a step may say what it presses on the phone
// (phone_do) and what it points at there (phone_ring); otherwise the same serves both.
const onPhone = () => !App().isDesk();
const doOf = s => (onPhone() && s.phone_do) || s.do;
const ringOf = s => (onPhone() && s.phone_ring !== undefined ? s.phone_ring : s.ring);
// A ring is a selector, {in: an id, up: the nearest enclosing selector}, {last: a selector's last match}, or a list of
// those (the first one on screen).
function findRing(spec) {
  for (const o of [].concat(spec || [])) {
    let el = null;
    try {
      if (typeof o === "string") el = document.querySelector(o);
      else if (o && o.in) { const b = $(o.in); el = b && (o.up ? b.closest(o.up) : b); }
      else if (o && o.last) { const all = document.querySelectorAll(o.last); el = all.length ? all[all.length - 1] : null; }   // the newest one
    } catch (e) { el = null; }
    if (el && el.getBoundingClientRect) return el;
  }
  return null;
}

// ---------- the tour's own transport: every action changes only its copy ----------
const later = (ms, f) => { if (fast) { f(); return; } const t = setTimeout(f, ms); timers.push(t); };
// A reply still on its way when its timer is cleared (a step restored, the tour left) is settled with nothing done, so
// no request of the page's stays waiting for it.
let waits = new Set();
let epoch = 0;          // bumped whenever the copy is put back or left: a Concierge answer for an older one is dropped
const settle = () => { epoch++; if (state) state.main_busy = false; const w = waits; waits = new Set(); timers.forEach(clearTimeout); timers = []; w.forEach(done => done()); };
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
// The tour's Concierge on the server (POST /me/tour/concierge): the sample goes with each message and nothing is kept
// there. Resolves to its answer, or null (no agent, an error, or no network: the tour's own words then).
async function concierge(text, context, sample) {
  try {
    const r = await fetch("/me/tour/concierge", { method: "POST", credentials: "same-origin", cache: "no-store",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text, context: typeof context === "string" ? context : null, sample }) });
    if (r.ok) return await r.json();
    if (r.status === 400 || r.status === 429) { const o = await r.json(); return o && typeof o.error === "string" ? { error: o.error } : null; }
    return null;
  } catch (e) { return null; }
}
// What the agent changed, made to the tour's own copy, each through the same rule the tour's own taps use.
function applyEffects(effects, typed) {
  for (const e of Array.isArray(effects) ? effects : []) {
    if (!e || typeof e !== "object") continue;
    if (e.op === "new" && e.listing && !L(e.id)) { state.listings.push(Object.assign(e.listing, { chat: [] })); state.current = e.id; }
    else if (e.op === "listing") {
      const l = L(e.id); if (!l) continue;
      say(l.chat, { from: "main", text: e.said, typed });
      if (e.reply) say(l.chat, { from: "agent", text: e.reply, via: "main" });
      if (e.draft) { l.draft = e.draft; if (l.listed) l.unsaved = true; else l.title = e.title || l.title; }
      if (e.ready) l.has_profile = true;
    }
    else if (e.op === "active") ACTIONS.set_active({ listing_id: e.id, active: e.active });
    else if (e.op === "delete") ACTIONS.delete_listing({ listing_id: e.id });
    else if (e.op === "answer") ACTIONS.decide({ intro_id: e.intro_id, yes: e.yes });
    else if (e.op === "settings") Object.assign(state.settings, e.settings || {});
    else if (e.op === "info" && Array.isArray(e.info)) state.info = e.info;
    else if (e.op === "suggestion_done") state.offered_suggestion = null;
  }
}
const DELAY = 900;
const ACTIONS = {
  main_message(b) {
    // what it's about and when, as the real Concierge keeps them (subjects apart, one subject's history on its own)
    const about = typeof b.context === "string" ? b.context : state.offered_suggestion ? "suggest" : null, stamp = () => new Date().toISOString();
    say(state.main_chat, { from: "me", text: b.text, about, at: stamp() });
    const turn = data.concierge.turns.find(t => t.text === b.text);
    return new Promise(resolve => { const done = () => { waits.delete(done); resolve(); }; waits.add(done); later(DELAY, () => {
      if (turn && turn.listing && !L(turn.listing)) {
        const l = clone(data.new_listings[turn.listing]); delete l.profile_fields;
        state.listings.push(l); state.current = l.id;
        reply(turn.reply, { listings: [l.id], about, at: stamp() });
      } else if (turn && turn.profile && L(turn.profile)) {
        const l = L(turn.profile);
        l.draft.fields = clone(data.new_listings[turn.profile].profile_fields); l.has_profile = true;
        reply(turn.reply, { listings: [l.id], about, at: stamp() });
      } else {
        // Anything else: the person's own agent answers about this sample (tour_agent.py), and the changes it made come
        // back for this copy alone. With no agent to answer (or none reachable), the tour's own fixed words.
        const ask = epoch, sample = clone(state); sample.main_chat = state.main_chat.slice(0, -1);
        state.main_busy = true; push();
        concierge(b.text, b.context, sample).then(out => {
          if (ask !== epoch) return;   // the step was restored or the tour left meanwhile (settle let it go)
          try {
            // the suggestion it asked about holds for this one turn, as the real Concierge has it
            if (state.offered_suggestion && about === "suggest") state.offered_suggestion = null;
            if (out && typeof out.reply === "string") {
              applyEffects(out.effects, b.text);
              reply(out.reply, { ...(out.opened && out.opened.length ? { listings: out.opened } : {}), about, at: stamp() });
            } else if (out && typeof out.error === "string") {
              reply(out.error, { about, at: stamp() });   // its own words: today's allowance used, or still replying
            } else {
              const c = data.concierge.canned; reply(c[(seq + c.length) % c.length], { about, at: stamp() });
            }
          } finally { state.main_busy = false; done(); }
        });
        return;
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
    if (i.mutual) later(data.mutual_ms || 1200, () => {   // they say yes too, a moment later (timed to the narration)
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
    if (state.suggestion) { state.offered_suggestion = clone(state.suggestion); reply(fill(data.concierge.suggest, state.suggestion), { about: "suggest", at: new Date().toISOString() }); }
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
    // Each entry fills with orange from left to right as the tour goes through it, and stays filled once done.
    const fill = done ? 1 : n === cur ? (shownOf === cur ? shownFrac : progress()) : 0;
    return `<li${n === cur ? ' class="cur"' : ""}><button class="t-step${done ? " done" : ""}" ${n === cur ? 'aria-current="step"' : ""} data-tour="jump" data-n="${n}"><span class="t-fill" ${n === cur ? 'id="tour-seek"' : ""} aria-hidden="true" data-fill="${(fill * 100).toFixed(1)}"></span><span class="t-name">${esc(g.title)}</span>${done ? '<span class="t-said">, done</span>' : ""}</button></li>`;
  }).join("");
  // Minimized: only the entry it is on (or about to start), its fill, a play or pause icon and the button that opens it,
  // at the legend's own width.
  if (minimized) {
    const n = cur >= 0 ? cur : 0, g = data.legend[n], done = g.steps.every(id => played.has(steps().findIndex(s => s.id === id)));
    const fill = done ? 1 : n === cur ? (shownOf === cur ? shownFrac : progress()) : 0;
    const toggle = running ? `<button class="icon-sq" id="tour-pause" aria-label="Pause" data-tour="pause">${PAUSE_I}</button>`
      : paused ? `<button class="icon-sq" id="tour-resume" aria-label="Resume" data-tour="resume">${PLAY_I}</button>`
      : current < 0 && !$("tour-card") ? `<button class="icon-sq" id="tour-play" aria-label="Play" data-tour="play">${PLAY_I}</button>`
      : `<button class="icon-sq" id="tour-next" aria-label="Play" data-tour="next" ${current === last ? "disabled" : ""}>${PLAY_I}</button>`;
    return `<div class="t-mini" data-tour-drag="1"><span class="t-step t-mini-step"${n === cur ? ' aria-current="step"' : ""}><span class="t-fill" ${n === cur ? 'id="tour-seek"' : ""} aria-hidden="true" data-fill="${(fill * 100).toFixed(1)}"></span><span class="t-name">${esc(g.title)}</span></span>
      ${toggle}<button class="icon-sq" id="tour-min" aria-label="Show the tour" data-tour="min">${MAX}</button></div>${line ? `<p class="t-said" role="status">${esc(line)}</p>` : ""}`;
  }
  // Playing: the first button pauses. Paused part-way: it resumes from the step it was on.
  return `<div class="t-head" data-tour-drag="1"><span class="label grow">Belong Tour</span><span class="caption tertiary">${Math.max(0, cur + 1)} of ${data.legend.length}</span>
      <button class="icon-sq" id="tour-min" aria-label="${minimized ? "Show the tour" : "Minimize the tour"}" data-tour="min">${minimized ? MAX : MIN}</button></div>
    <ol class="t-steps">${rows}</ol>${line ? `<p class="t-said" role="status">${esc(line)}</p>` : ""}
    <div class="t-actions">${running ? `<button class="btn sm" id="tour-pause" data-tour="pause">Pause</button>`
      : paused ? `<button class="btn sm" id="tour-resume" data-tour="resume">Resume</button>`
      : current < 0 && !$("tour-card") ? `<button class="btn sm" id="tour-play" data-tour="play">Play</button>`
      : `<button class="btn${$("tour-card") ? " secondary" : ""} sm" id="tour-next" data-tour="next" ${current === last ? "disabled" : ""}>Play</button>`}
      <button class="btn ghost sm" id="tour-leave" data-tour="${lastDone ? "leave" : "skip"}">${lastDone ? "Finish" : "Skip"}</button>${mediaHtml()}</div>`;
}
// ---------- sound and captions: their two buttons sit bottom right; captions show bottom center, a sentence at a time ----------
// Captions are on unless the person turns them off (the owner's choice: on by default).
let soundBlocked = false, speaking = null, silent = null;   // speaking: the line being said now (playAudio)
const captionsOn = () => prefs().captions !== false;
// (they sit at the right end of the legend's row of buttons)
const mediaHtml = () => { const muted = !!prefs().muted, cc = captionsOn();
  return `<span class="t-media" role="group" aria-label="Sound and captions"><button class="icon-sq" id="tour-cc" aria-label="Captions" aria-pressed="${cc}" data-tour="cc">${CC}</button><button class="icon-sq" id="tour-mute" aria-label="Mute" aria-pressed="${muted}" data-tour="mute">${muted ? SILENT : SOUND}</button></span>`; };
function drawMedia() { if ($("tour-legend")) drawLegend(); else drawCaption(); }
const sayOf = id => { const st = steps().find(x => x.audio === id); return st ? st : data.intro && data.intro.audio === id ? data.intro : null; };
const durOf = id => { const st = sayOf(id); return (st && st.dur) || 5; };
// The sentence being said now: the line split at its sentence ends, chosen by how far through the line the voice is.
function captionNow() {
  if (!speaking || !captionsOn()) return "";
  const st = sayOf(speaking.id), text = st && st.said; if (!text) return "";
  const parts = text.match(/[^.!?…]+(?:[.!?…]+["”’]?|$)\s*/g) || [text];
  const f = lineFrac(speaking);
  let at = 0; const total = parts.reduce((t, x) => t + x.length, 0);
  for (const x of parts) { at += x.length; if (at / total >= Math.min(1, f) - 1e-9) return x.trim(); }
  return parts[parts.length - 1].trim();
}
function drawCaption() {
  const text = captionNow();
  let el = $("tour-caption");
  if (!text) { if (el) el.remove(); return; }
  if (!el) { el = document.createElement("div"); el.id = "tour-caption"; el.className = "tour-caption"; el.setAttribute("aria-hidden", "true"); document.body.appendChild(el); }   // (screen readers hear each step's line already)
  if (el.textContent !== text) el.textContent = text;
}
// While the tour plays, the viewer's own pointer is hidden so only Maya's shows. Moving the mouse brings it back for a
// moment (to reach Pause), and it hides again once still; over the tour's own controls it stays. Paused, ended or left,
// it is always there.
let stillT = null;
function syncPointer() {
  const root = document.documentElement;
  if (!root || !root.classList) return;
  root.classList.toggle("tour-playing", active && running);
  if (!(active && running)) { clearTimeout(stillT); root.classList.remove("tour-pointer-moved"); }
}
document.addEventListener("pointermove", e => {
  if (!active || !running || e.pointerType === "touch") return;
  const root = document.documentElement;
  root.classList.add("tour-pointer-moved");
  clearTimeout(stillT);
  const onControls = e.target && e.target.closest && e.target.closest("#tour-legend, #tour-card, #tour-confirm");
  if (!onControls) stillT = setTimeout(() => root.classList.remove("tour-pointer-moved"), 1500);
});
function drawLegend() {
  syncPointer();
  let el = $("tour-legend");
  if (!el) { el = document.createElement("section"); el.id = "tour-legend"; el.className = "tour-legend"; el.setAttribute("aria-label", "Belong Tour"); document.body.appendChild(el); }
  el.classList.toggle("min", minimized);
  el.innerHTML = legendHtml();
  for (const f of el.querySelectorAll(".t-fill")) f.style.width = f.getAttribute("data-fill") + "%";
  drawCaption();
  showProgress();
  placeLegend();
}
// The orange line under the active entry: how far the tour is through it, step by step and, while a step speaks, through
// its narration.
// How far the tour is through the entry it is on, 0 to 1, by time: each step counts for as long as its voice lasts (its
// "dur" in tour.json), and within a step the voice's own clock moves it (or the time since the step began, with no
// voice). It only ever moves forward within an entry, and holds while a step finishes what it does after its line.
let stepFrac = 0, stepFracOf = -1;
function progress() {
  if (current < 0) return 0;
  const ids = data.legend[groupOf(current)].steps, k = ids.indexOf(steps()[current].id);
  const dur = id => { const st = steps().find(x => x.id === id); return (st && st.dur) || 5; };
  const total = ids.reduce((t, id) => t + dur(id), 0), before = ids.slice(0, k).reduce((t, id) => t + dur(id), 0);
  if (ids.every(id => played.has(steps().findIndex(x => x.id === id)))) return 1;   // a finished entry is full
  if (stepFracOf !== current) { stepFracOf = current; stepFrac = 0; }
  let f = 0;
  if (played.has(current)) f = 1;
  else if (audio && audio.duration > 0 && isFinite(audio.duration)) f = audio.currentTime / audio.duration;
  else if (running) f = (clock() - stepT0) / (dur(ids[k]) * 1000);
  stepFrac = Math.max(stepFrac, Math.min(1, f));
  return Math.max(0, Math.min(1, (before + stepFrac * dur(ids[k])) / total));
}
// Drawn every frame while the tour plays, so it moves steadily; a redrawn legend starts its fill where it was.
// A step that ends sooner than its voice's length (muted, the voice cut short) doesn't snap the fill forward: it glides
// there over a moment.
let shownFrac = 0, shownOf = -1, shownAt = 0;
function showProgress() {
  const el = $("tour-seek"), target = progress(), g = current >= 0 ? groupOf(current) : -1, t = clock();
  if (g !== shownOf || target < shownFrac) { shownOf = g; shownFrac = target; }
  else shownFrac += (target - shownFrac) * Math.min(1, (t - shownAt) / 300);
  if (Math.abs(target - shownFrac) < 0.005) shownFrac = target;   // the glide's last hair, so a finished entry reads full
  shownAt = t;
  if (el && el.style) el.style.width = (shownFrac * 100).toFixed(2) + "%";
}
// (it keeps going after the play stops until the fill has caught up, so a finished entry ends full)
function seekLoop() {
  showProgress(); drawCaption();
  const behind = current >= 0 && Math.abs(progress() - shownFrac) > 0.001;
  if (active && typeof requestAnimationFrame === "function" && (running || behind)) requestAnimationFrame(seekLoop); else seeking = false;
}
let seeking = false;
const startSeek = () => { if (!seeking && typeof requestAnimationFrame === "function") { seeking = true; requestAnimationFrame(seekLoop); } };
function card(kind) {
  closeCard();
  const el = document.createElement("div"); el.id = "tour-card"; el.className = "tour-welcome";
  const first = kind === "welcome";
  // The end: the wordmark, a thank-you, and either their own Belong or more time with Maya's.
  el.innerHTML = `<div class="card md" role="dialog" aria-modal="true" aria-labelledby="tour-card-t">${first ? "" : `<img class="wordmark tour-end-mark on-light" src="/ds/logo/belong-wordmark-small-ink.svg" alt="Belong"><img class="wordmark tour-end-mark on-dark" src="/ds/logo/belong-wordmark-small-cream.svg" alt="Belong">`}
    <p class="body-l" id="tour-card-t" style="margin:0">${esc(first ? data.intro.line : data.end.line).replace(/\n/g, "<br>")}</p>
    <div class="row">${first ? `<button class="btn" id="tour-start" data-tour="start">Start tour</button><button class="btn ghost" id="tour-skip" data-tour="leave">Skip</button>`
      : `<button class="btn" id="tour-use" data-tour="leave">Start using Belong</button><button class="btn ghost" id="tour-explore" data-tour="explore">Keep exploring</button>`}</div></div>`;
  document.body.appendChild(el);
  const b = el.querySelector(".btn"); if (b && b.focus) b.focus();
  if ($("tour-legend")) drawLegend();
}
// Skip asks first (Finish, at the end, doesn't); the tour holds still while it asks, and plays on if they stay.
let skipWas = null;
function askSkip() {
  if ($("tour-confirm")) return;
  skipWas = running ? { step: current } : null;
  if (running) pause();
  const el = document.createElement("div"); el.id = "tour-confirm"; el.className = "tour-welcome";
  el.innerHTML = `<div class="card md" role="alertdialog" aria-modal="true" aria-labelledby="tour-confirm-t">
    <p class="body-l" id="tour-confirm-t" style="margin:0">Are you sure you want to skip the tour and head to your new dashboard?</p>
    <div class="row"><button class="btn" id="tour-skip-go" data-tour="leave">Skip the tour</button><button class="btn ghost" id="tour-skip-stay" data-tour="stay">Keep watching</button></div></div>`;
  document.body.appendChild(el);
  const b = $("tour-skip-stay"); if (b && b.focus) b.focus();
}
function stay() {
  const el = $("tour-confirm"); if (el) el.remove();
  const was = skipWas; skipWas = null;
  if (was && paused) { const p = paused; playAll = true; playGroup(groupOf(p.step), p.step); }
}
function closeCard() { const el = $("tour-card"); if (el) { el.remove(); if ($("tour-legend")) drawLegend(); } }

// ---------- the pointer, the ring around what a step is about, and the narration ----------
const POINTER = `<svg viewBox="0 0 24 24" width="18" height="18"><path d="M5 2.5v16.8l4.1-4 2.9 6.4 2.3-1-2.9-6.3h5.8z" stroke-width="1.3" stroke-linejoin="round"/></svg>`;
function cursor() {
  let c = $("tour-cursor");
  if (!c) { c = document.createElement("div"); c.id = "tour-cursor"; c.className = "tour-cursor"; c.setAttribute("aria-hidden", "true"); c.innerHTML = POINTER;
    c.style.transition = "opacity var(--duration-base)";   // its moves are drawn frame by frame below, never a CSS jump
    Object.assign(hand, { x: (window.innerWidth || 800) / 2, y: (window.innerHeight || 600) / 2, shown: false, moving: 0, rest: clock() });
    c.style.opacity = "0"; document.body.appendChild(c); drawHand(hand.x, hand.y); }
  return c;
}
// One hand on one mouse: the pointer never vanishes and reappears somewhere else. Once on screen it stays for the rest of
// the tour; every move is a glide from where it is, along a slight arc, quicker for short moves; it rides along with the
// page while the camera zooms; and while nothing happens it drifts a few pixels, as a resting hand does. With reduced
// motion it steps straight to each place (the CSS's own slide) and holds still.
const hand = { x: 0, y: 0, shown: false, moving: 0, rest: 0 };   // where the hand means to be, drift aside; moving: the move drawing it
let drawn = { x: 0, y: 0 }, drifting = false, moveSeq = 0;          // where it is drawn now
// A move owns the hand while it draws; when it ends (or a newer play cuts it off) the hand is where it was drawn, and a
// move that a newer one has taken over leaves the hand to that one.
const takeHand = () => (hand.moving = ++moveSeq);
// The hand comes to rest where it is drawn now, its drift starting again from nothing (pause, play starting again).
const restHand = () => { if (hand.shown && !hand.moving) { hand.x = drawn.x; hand.y = drawn.y; hand.rest = clock(); } };
const dropHand = id => { if (hand.moving !== id) return; hand.x = drawn.x; hand.y = drawn.y; hand.moving = 0; hand.rest = clock(); };
const stillMotion = () => typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;
const easeInOut = p => (p < 0.5 ? 2 * p * p : 1 - Math.pow(-2 * p + 2, 2) / 2);
// It is always drawn inside the window: never off past an edge (a narrowed window, a move under way when it changed).
function drawHand(x, y) {
  const W = window.innerWidth || 800, H = window.innerHeight || 600;
  x = Math.min(W - 12, Math.max(6, x)); y = Math.min(H - 12, Math.max(6, y));
  const c = $("tour-cursor"); drawn = { x, y }; if (c) c.style.transform = `translate(${Math.round(x)}px, ${Math.round(y)}px)`;
  if (hand.shown) hoverAt(x, y);
}
// The hand hovers as a mouse does: what is under its tip, and everything that holds it, takes the page's own hover look.
// Every :hover rule of the page's stylesheets is copied once with .t-hover in its place (mirrorHover), and the element
// under the tip and its ancestors carry .t-hover while the hand is over them, so any hover effect, now or added later,
// shows for Maya's pointer too. The cursor itself takes no pointer events, so the page underneath is what it finds.
let hovered = [], mirrored = false;
function mirrorHover() {
  if (mirrored) return;
  mirrored = true;
  const copy = list => {
    for (const r of [...list]) {
      if (r.cssRules && !r.selectorText) { try { copy(r.cssRules); } catch (_) { /* a rule list it can't read */ } continue; }
      if (!r.selectorText || !r.selectorText.includes(":hover")) continue;
      const sel = r.selectorText.split(",").filter(p => p.includes(":hover")).map(p => p.replace(/:hover/g, ".t-hover")).join(",");
      const home = r.parentRule || r.parentStyleSheet;
      try { home.insertRule(`${sel} { ${r.style.cssText} }`, (home.cssRules || []).length); } catch (_) { /* a selector it can't take */ }
    }
  };
  for (const sheet of [...(document.styleSheets || [])]) { try { copy(sheet.cssRules); } catch (_) { /* another origin's sheet */ } }
}
function hoverAt(x, y) {
  if (typeof document.elementFromPoint !== "function") return;
  mirrorHover();
  const now = [];
  for (let el = document.elementFromPoint(x + 1, y + 1); el && el !== document.documentElement; el = el.parentElement) now.push(el);
  for (const el of hovered) if (!now.includes(el)) el.classList.remove("t-hover");
  for (const el of now) if (!hovered.includes(el)) el.classList.add("t-hover");
  hovered = now;
}
const clearHover = () => { for (const el of hovered) el.classList.remove("t-hover"); hovered = []; };
function showHand() { const c = cursor(); if (!hand.shown) { hand.shown = true; hand.rest = clock(); c.style.opacity = "1"; } startDrift(); }
function startDrift() {
  if (drifting || fast || stillMotion() || typeof requestAnimationFrame !== "function") return;
  drifting = true;
  const tick = () => {
    if (!hand.shown || !active || !$("tour-cursor")) { drifting = false; return; }
    if (!hand.moving && running) {   // paused, between plays: the hand holds still where it is
      const t = clock(), amp = Math.min(1, (t - hand.rest) / 1200);   // eases in after each move, so nothing jumps
      const ox = 2 * Math.sin(t / 560) + 1.25 * Math.sin(t / 870 + 1.3), oy = 1.75 * Math.sin(t / 640 + 2.1) + 1 * Math.sin(t / 410 + 0.4);
      drawHand(hand.x + amp * ox, hand.y + amp * oy);
    }
    requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
}
// The hand glides from where it is drawn now to (x, y). A newer play taking over stops it where it is.
async function glide(x, y, g0 = gen) {
  showHand();
  const x0 = drawn.x, y0 = drawn.y, dx = x - x0, dy = y - y0, d = Math.hypot(dx, dy);
  const id = takeHand();
  try {
    if (d < 1) return;
    if (fast || stillMotion()) { drawHand(x, y); if (!fast) await sleep(650); return; }
    const ms = Math.min(900, 280 + d * 0.45);
    const bow = Math.min(60, d * 0.12) * (dx >= 0 ? 1 : -1);   // a wrist's arc, not a ruler's line
    const qx = x0 + dx / 2 - (dy / d) * bow, qy = y0 + dy / 2 + (dx / d) * bow, t0 = clock();
    for (;;) {
      const e = easeInOut(Math.min(1, (clock() - t0) / ms)), u = 1 - e;
      drawHand(u * u * x0 + 2 * u * e * qx + e * e * x, u * u * y0 + 2 * u * e * qy + e * e * y);
      if (e >= 1 || gen !== g0) return;
      await sleep(16);
    }
  } finally { dropHand(id); }
}
// Where the page's zoom is this moment, mid-transition included.
function camNow(fallback) {
  try {
    if (typeof getComputedStyle !== "function") return fallback;
    const m = getComputedStyle($("app")).transform;
    if (!m || m === "none") return { s: 1, x: 0, y: 0 };
    const v = m.match(/-?[0-9.e]+/g).map(Number);
    if (v.length >= 6) return { s: v[0], x: v[4], y: v[5] };
  } catch (e) { /* no layout here */ }
  return fallback;
}
// The legend stays where it is (the owner's choice): top right until the person drags it, then where they put it, for the
// rest of the tour. It never moves or shrinks by itself; it only stays wholly inside the window (after a resize or a
// rotation too), and the person can minimize it to its title bar.
let pointed = null;     // what the pointer is on now
function setFit(box, n) { box.classList.toggle("fit1", n === 1); box.classList.toggle("fit2", n === 2); }
function placeLegend() {
  const box = $("tour-legend"); if (!box || !box.getBoundingClientRect) return;
  const W = window.innerWidth, H = window.innerHeight, m = W < 600 ? 8 : 16;
  setFit(box, minimized ? 2 : 0);
  const w = box.offsetWidth, h = box.offsetHeight;
  const x = legendPos ? legendPos.x : W - w - m, y = legendPos ? legendPos.y : m;
  const left = Math.round(Math.max(m, Math.min(W - w - m, x))), top = Math.round(Math.max(m, Math.min(H - h - m, y)));
  if (box.style.left === left + "px" && box.style.top === top + "px") return;
  Object.assign(box.style, { left: left + "px", top: top + "px", right: "auto", bottom: "auto" });
}
// The camera: on the dashboard the page zooms in on what a step is pressing or showing (the menu button, the Concierge's
// box, the profile), then back out. It scales the page itself (#app); the tour's own pointer, ring and legend sit above
// it, unscaled, and follow what they point at on screen. Never on the phone's layout or while catching up.
let cam = { s: 1, x: 0, y: 0 }, camLock = null;   // camLock: { g: the part of the list, spec: the ring the camera has framed }
// The camera holds on what it framed for the rest of that part of the list while each step is about something inside it
// (the hidden details inside the profile it framed); a step about another area (the listing's profile after the
// Concierge) is framed in its turn.
// (looked up afresh each time: the page redraws its elements)
const holds = (i, el) => {
  if (!camLock || camLock.g !== groupOf(i) || !el) return false;
  const area = findRing(camLock.spec);
  return !!area && (area === el || (typeof area.contains === "function" && area.contains(el)));
};
const CAM_MS = 600;
const GAP_STEP = 900, GAP_PART = 1600;   // the pause after a step, and after the last step of a part of the list
let camGen = 0;
function setCam(c) {
  const app = $("app"); if (!app || !app.style) return;
  // The hand stays on the same spot of the page while the page zooms under it (only the newest zoom moves it).
  // A move under way when the zoom starts (or one made during it) has the hand: the ride picks it up again from where the
  // hand is once that move lets go, never from a spot it held before.
  const from = camNow(cam), mine = ++camGen;
  let ride = hand.shown && !hand.moving ? { px: (hand.x - from.x) / from.s, py: (hand.y - from.y) / from.s } : null;
  const rideTo = m => {
    if (!hand.shown || mine !== camGen) return;
    if (hand.moving) { ride = null; return; }
    if (!ride) { ride = { px: (hand.x - m.x) / m.s, py: (hand.y - m.y) / m.s }; return; }
    hand.x = ride.px * m.s + m.x; hand.y = ride.py * m.s + m.y; if (!drifting || !running) drawHand(hand.x, hand.y);
  };
  cam = c; if (c.s === 1) camLock = null;
  const on = c.s !== 1 || c.x || c.y;
  Object.assign(app.style, { transformOrigin: "0 0", transition: fast ? "none" : `transform ${CAM_MS}ms var(--ease-standard)`,
    transform: on ? `translate(${c.x}px, ${c.y}px) scale(${c.s})` : "" });
  if (document.documentElement && document.documentElement.classList) document.documentElement.classList.toggle("tour-zoomed", !!on);
  // The ring and the hand ride along every frame while the page zooms, then settle where their targets end up.
  if (!fast && typeof requestAnimationFrame === "function") {
    const t0 = clock();
    const follow = () => {
      placeRing();
      const p = (clock() - t0) / CAM_MS;
      if (p >= 1) { rideTo(c); if (p < 1.1) requestAnimationFrame(follow); return; }
      const e = easeInOut(p);   // where the CSS's own zoom is, when the page can't say
      rideTo(camNow({ s: from.s + (c.s - from.s) * e, x: from.x + (c.x - from.x) * e, y: from.y + (c.y - from.y) * e }));
      requestAnimationFrame(follow);
    };
    requestAnimationFrame(follow);
  } else rideTo(c);
}
function zoomOut() { if (cam.s !== 1 || cam.x || cam.y) setCam({ s: 1, x: 0, y: 0 }); }
// Zoom so el fills at most `share` of the window (never past `most`), centered on it.
async function zoomOn(el, most = 1.5, share = 0.6, recenter = false) {
  if (fast || onPhone()) { zoomOut(); return; }
  if (!el || !el.getBoundingClientRect) return;  // nothing to show yet: the camera stays where it is
  const r = el.getBoundingClientRect(), W = window.innerWidth, H = window.innerHeight;
  // Already zoomed in and it's wholly in view (a detail on the profile it is showing, the next step's part of the same
  // screen): the camera holds still. It moves only for something out of view, so there are no small movements.
  // (Framing a new area recenters on it even so.)
  if (!recenter && cam.s > 1 && r.left >= 8 && r.top >= 8 && r.right <= W - 8 && r.bottom <= H - 8) return;
  // where it is on the unzoomed page
  const x0 = (r.left - cam.x) / cam.s, y0 = (r.top - cam.y) / cam.s, w0 = r.width / cam.s, h0 = r.height / cam.s;
  if (!(w0 > 0 && h0 > 0)) return;
  const sc = Math.max(1, Math.min(most, (W * share) / w0, (H * share) / h0));
  // Centered on what it shows, even against the page's edge (the space past the edge is the page's own ground), unless
  // the step keeps the camera inside the page ("keep_edge": the profile in step 1).
  const keep = current >= 0 && steps()[current].keep_edge;
  const center = (v, lo) => Math.round(keep ? Math.min(0, Math.max(lo, v)) : v);
  const next = sc === 1 ? { s: 1, x: 0, y: 0 }
    : { s: +sc.toFixed(3), x: center(W / 2 - sc * (x0 + w0 / 2), W - sc * W), y: center(H / 2 - sc * (y0 + h0 / 2), H - sc * H) };
  if (Math.abs(next.s - cam.s) < 0.02 && Math.abs(next.x - cam.x) < 4 && Math.abs(next.y - cam.y) < 4) return;
  setCam(next);
  await sleep(CAM_MS);
  placeRing();
}
// What the tour shows or presses is brought on screen first (a match card below a listing's profile on the phone).
// Only on the phone's layout: on the dashboard the camera shows things, and scrolling a zoomed page would pan it under the
// pointer.
function bringIn(el, where) { if (!onPhone()) return; try { if (el && el.scrollIntoView) el.scrollIntoView({ block: where, inline: "nearest" }); } catch (e) { /* older browsers */ } }
async function pointAt(el, press = true) {
  if (fast || !el || !el.getBoundingClientRect) return;
  bringIn(el, "center");
  // Something inside the part a step is about (a detail on the profile, the Concierge's box): the camera frames that part
  // once and holds; anything else (the menu button, New listing) it zooms in on itself.
  // Once a part of the list has framed what it is about, the camera stays fixed for the rest of it: whatever is pressed
  // in view, it doesn't move (only something out of view brings it along).
  const r0 = el.getBoundingClientRect();
  const inView = r0.left >= 0 && r0.top >= 0 && r0.right <= window.innerWidth && r0.bottom <= window.innerHeight;
  // A step said over the whole screen (wide) keeps the camera out, whatever it presses.
  const wide = current >= 0 && steps()[current] && steps()[current].wide;
  if (wide || (camLock && camLock.g === groupOf(current) && inView)) { /* fixed */ }
  else await zoomOn(el, 1.6, 0.35);
  pointed = el.getBoundingClientRect(); placeLegend();
  const r = el.getBoundingClientRect();
  await glide(r.left + r.width / 2, r.top + r.height / 2);
  await sleep(press ? 140 : 0);   // a beat on the target before the press
  if (!press) return;
  const ripple = document.createElement("div"); ripple.className = "tour-ripple";
  ripple.style.left = Math.round(hand.x) + "px"; ripple.style.top = Math.round(hand.y) + "px";
  document.body.appendChild(ripple); setTimeout(() => ripple.remove(), 600);
  await sleep(200);
}
function placeRing() {
  // No step draws an outline around what it is about (the owner's choice; a step can ask for one with "outline": true):
  // the camera still frames its ring.
  const el = current >= 0 && !fast && steps()[current].outline === true ? findRing(ringOf(steps()[current])) : null;
  let ring = $("tour-ring");
  if (!el) { if (ring) ring.remove(); placeLegend(); return; }
  if (!ring) { ring = document.createElement("div"); ring.id = "tour-ring"; ring.className = "tour-ring"; ring.setAttribute("aria-hidden", "true"); document.body.appendChild(ring); }
  const r = el.getBoundingClientRect();
  Object.assign(ring.style, { left: r.left - 4 + "px", top: r.top - 4 + "px", width: r.width + 8 + "px", height: r.height + 8 + "px" });
  placeLegend();
}
// One line being said: its voice plays (muted, unheard, while Mute is on), or with a browser that won't play it, the line
// runs silently for its own length so its captions can be read and the tour keeps its pace. Stopping (pause, skip, a
// step pressed) ends it, the voice fading out over a moment instead of cutting off.
function finishLine(m) {
  if (m.done === null) return;
  clearTimeout(m.timer); m.timer = null;
  if (m.audio) { if (audio === m.audio) audio = null; fadeOut(m.audio); m.audio = null; }
  if (speaking === m) speaking = null;
  if (silent === m.stop) silent = null;
  const d = m.done; m.done = null; drawCaption(); d();
}
const lineFrac = m => m.audio && m.audio.duration > 0 && isFinite(m.audio.duration) ? m.audio.currentTime / m.audio.duration
  : Math.min(1, (clock() - m.t0) / (durOf(m.id) * 1000));
function quietLine(m, f) {   // silently, from fraction f of the line
  if (m.audio) { if (audio === m.audio) audio = null; fadeOut(m.audio); m.audio = null; }
  clearTimeout(m.timer);
  m.t0 = clock() - f * durOf(m.id) * 1000;
  m.timer = setTimeout(() => finishLine(m), Math.max(0, (1 - f) * durOf(m.id) * 1000));
  drawCaption();
}
function voiceLine(m, f) {   // out loud, from fraction f of the line
  clearTimeout(m.timer); m.timer = null;
  const a = new Audio(`/tour/voice/${m.id}.mp3`); audio = m.audio = a;
  a.muted = !!prefs().muted;   // Mute is a real mute: the voice plays on, unheard, and comes back where it is
  a.addEventListener("ended", () => { if (m.audio === a) finishLine(m); });
  // The browser won't play it: captions come on by themselves, and the line goes on silently from where it was.
  const blocked = () => { if (m.audio !== a) return; soundBlocked = true; drawMedia(); quietLine(m, f); };
  a.addEventListener("error", blocked);
  if (f > 0) a.addEventListener("loadedmetadata", () => { try { if (a.duration > 0) a.currentTime = f * a.duration; } catch (e) { /* from the start */ } });
  const p = a.play(); if (p && p.catch) p.catch(blocked);
  drawCaption();
}
function stopAudio() {
  const m = speaking;
  if (m) finishLine(m);
  else if (audio) { fadeOut(audio); audio = null; }
}
function fadeOut(a) {
  if (!a) return;
  const halt = () => { try { a.pause(); } catch (e) { /* gone */ } };
  if (a.paused || typeof setInterval !== "function") return halt();
  let v = 1;
  const t = setInterval(() => { v -= 0.2; if (v <= 0) { clearInterval(t); halt(); } else { try { a.volume = v; } catch (e) { clearInterval(t); halt(); } } }, 25);
}
function playAudio(id) {
  stopAudio();
  if (fast) return Promise.resolve();
  return new Promise(done => {
    const m = speaking = { id, t0: clock(), done, timer: null, audio: null };
    m.stop = () => finishLine(m); silent = m.stop;
    if (typeof Audio !== "function") quietLine(m, 0); else voiceLine(m, 0);
  });
}
// Muting or unmuting part-way through a line only silences or restores the voice that is playing: nothing starts over.
function soundChanged() {
  const m = speaking; if (!m || m.done === null || !m.audio) return;
  try { m.audio.muted = !!prefs().muted; } catch (e) { /* fine */ }
}

// ---------- running a step: from its checkpoint, the pointer pressing and typing as a person would ----------
// The step's own clock for words said in it: the voice's while one plays (a slow load holds it back with the voice),
// else the time since the step began. untilVoice waits until that clock reaches ms.
function voiceT(ms) {
  const since = clock() - stepT0, ct = audio && typeof audio.currentTime === "number" ? audio.currentTime * 1000 : null;
  return ct === null ? since : ct > 0 ? ct : since > ms + 1500 ? since : 0;
}
async function untilVoice(ms, g0, what) {
  for (let n = 0; n < 600; n++) {
    const t = voiceT(ms);
    if (t >= ms) return;
    await sleep(Math.max(10, Math.min(50, ms - t))); stopIfOld(g0, what);
  }
}
async function idle() { for (let n = 0; n < 200 && (App().busy || document.querySelector(".typing")); n++) await sleep(fast ? 10 : 100); }
// A newer play (a legend entry pressed, a resize across layouts, the tour left) took over while this one waited: it stops
// where it is, quietly, and never presses, types or writes anything onto the newer one's screen.
const stopIfOld = (g0, what) => { if (gen !== g0) throw new Missed(what); };
async function run(a, g0) {
  if (a.wait) { if (!fast) await sleep(a.wait); return; }
  if (a.idle) { await sleep(fast ? 0 : 300); await idle(); return; }
  if (a.revealed) { for (let n = 0; n < 80 && !(App().ui.selected === a.revealed && !App().ui.drafting); n++) await sleep(100); await sleep(fast ? 0 : 400); return; }
  if (a.reply) {
    // Only someone both said yes to can write back; anything else is the story gone wrong, and said so.
    const [, i] = intro(a.reply), text = data.replies[a.reply];
    if (!i || !text || i.status !== "connected") return miss(a.reply);
    i.typing = true; push();
    await sleep(fast ? 0 : 1600);
    stopIfOld(g0, a.reply);
    i.typing = false; (i.thread = i.thread || []).push({ mine: false, text, at: new Date().toISOString(), reactions: [] }); push();
    await sleep(fast ? 0 : 600);
    return;
  }
  // "at": the moment in the step's narration (ms) the next action waits for, so the pointer moves on the word it goes
  // with. It follows the voice's own clock while one plays (a slow load holds it back with the voice), else the time
  // since the step began.
  if (a.at !== undefined) {
    if (fast) return;
    await untilVoice(a.at, g0, "at");
    return;
  }
  // The camera zooms in on something at a word of the narration (zoom: what, as a ring is given; s: how far, 1.6 by
  // default), and holds on it for the rest of that part, as a step's own framing does.
  if (a.zoom) {
    let el = findRing(a.zoom);
    for (let n = 0; n < 40 && !el; n++) { await sleep(100); stopIfOld(g0, "zoom"); el = findRing(a.zoom); }
    if (!el) return miss(JSON.stringify(a.zoom));
    camLock = null;
    await zoomOn(el, typeof a.s === "number" ? a.s : 1.6, 0.9, true); stopIfOld(g0, "zoom");
    if (cam.s > 1) camLock = { g: groupOf(current), spec: a.zoom };
    return;
  }
  // The pointer draws a loop around something, as a presenter would with their hand: it fades in at the loop's start
  // (or glides there if it is already on screen), goes once around a little past where it began, and stays there.
  // With reduced motion it just points.
  if (a.circle) {
    let el = findRing(a.circle);
    for (let n = 0; n < 40 && !el; n++) { await sleep(100); stopIfOld(g0, "circle"); el = findRing(a.circle); }
    if (!el) return miss(JSON.stringify(a.circle));
    if (fast) return;
    const still = typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (still) { await pointAt(el, false); pointed = null; return; }
    bringIn(el, "nearest");
    const W = window.innerWidth, H = window.innerHeight;
    const r = el.getBoundingClientRect(), pad = typeof a.pad === "number" ? a.pad : 14;   // (pad: a tighter loop)
    const cx = r.left + r.width / 2, cy = r.top + r.height / 2, rx = r.width / 2 + pad, ry = r.height / 2 + pad;
    const a0 = Math.PI * 1.15, turn = Math.PI * 2 * 1.08;   // starts upper left, goes clockwise a little past the start
    // a steady hand's pace whatever the size: about 1.6 px a millisecond around the loop
    const ms = a.ms || Math.min(1300, Math.max(700, (turn / (Math.PI * 2)) * Math.PI * Math.sqrt((rx * rx + ry * ry) / 2) * 2 / 1.6));
    const easeSine = p => (1 - Math.cos(Math.PI * p)) / 2;
    const at = th => {
      const wob = 1 + 0.035 * Math.sin(th * 3 + 0.6);   // a hand's loop, not a compass's
      return [Math.min(W - 12, Math.max(6, cx + Math.cos(th) * rx * wob)), Math.min(H - 12, Math.max(6, cy + Math.sin(th) * ry * wob))];
    };
    await glide(...at(a0), g0); stopIfOld(g0, "circle");
    const t0 = clock(), id = takeHand();
    try {
      for (;;) {
        const p = Math.min(1, (clock() - t0) / ms);
        drawHand(...at(a0 + turn * easeSine(p)));
        if (p >= 1) break;
        await sleep(16); stopIfOld(g0, "circle");
      }
    } finally { dropHand(id); }
    return;
  }
  // The pointer goes to something and rests there without pressing it (what the narration has just come to).
  if (a.point) {
    let el = findRing(a.point);
    for (let n = 0; n < 40 && !el; n++) { await sleep(100); stopIfOld(g0, "point"); el = findRing(a.point); }
    if (!el) return miss(JSON.stringify(a.point));
    await pointAt(el, false); pointed = null; stopIfOld(g0, "point");
    return;
  }
  const id = a.click || a.type;
  // What it presses may still be on its way to the screen (a pane sliding in, a reply arriving): wait for it a while.
  let el = $(id);
  for (let n = 0; n < 40 && !el; n++) { await sleep(100); stopIfOld(g0, id); el = $(id); }
  if (!el) return miss(id);
  await pointAt(el);
  pointed = null;
  stopIfOld(g0, id);
  if (a.click) { el.click(); await sleep(fast ? 0 : 250); return; }
  const text = a.turn !== undefined ? data.concierge.turns[a.turn].text : a.text;
  if (el.focus) el.focus();
  if (a.replace) el.value = "";
  // Typed as she says it (words: each word's [start, end] in the step's voice, ms): every word appears while she says it,
  // its letters spread across the word, the space after it with its last letter.
  const words = text.split(" ");
  if (Array.isArray(a.words) && a.words.length === words.length && !fast) {
    let typed = "";
    for (let k = 0; k < words.length; k++) {
      const [start, end] = a.words[k], w = words[k] + (k < words.length - 1 ? " " : "");
      await untilVoice(start, g0, id);
      const each = Math.max(12, (end - start) / Math.max(1, w.length));
      for (const ch of w) {
        typed += ch;
        const box = $(a.type) || el; box.value = typed; box.dispatchEvent(new Event("input", { bubbles: true }));
        await sleep(each); stopIfOld(g0, id);
      }
    }
    return;
  }
  for (let n = 1; n <= text.length; n++) {
    const box = $(a.type) || el;
    box.value = (a.replace ? "" : "") + text.slice(0, n);
    box.dispatchEvent(new Event("input", { bubbles: true }));
    if (!fast) { await sleep(35); stopIfOld(g0, id); }
  }
  if (fast) { const box = $(a.type) || el; box.value = text; box.dispatchEvent(new Event("input", { bubbles: true })); }
}
// A step that can't find what it presses stops there, says so (console, and BelongTour.missed for the page's tests),
// and play-all stops with it: the story never carries on as if it had happened.
class Missed extends Error {}
function miss(what) {
  const step = current >= 0 ? steps()[current].id : null;
  missed.push({ step, what, phone: onPhone() });
  if (typeof console !== "undefined" && console.warn) console.warn(`Tour step ${step}: ${what} isn't on screen`);
  throw new Missed(what);
}
// Checkpoints remember the layout they were made in: a screen saved on the dashboard means nothing on the phone.
// (never with the Concierge busy: an answer on its way when a step is saved is let go when it is put back)
function save(i) { const c = clone(state); c.main_busy = false; checkpoints[i] = { state: c, seq, ui: App().snapshot(), desk: App().isDesk() }; }
function restore(i) {
  const c = checkpoints[i]; if (!c) return false;
  settle();
  // Already as the checkpoint has it (the step before just finished, nothing changed since: the story's view, the page's
  // places, and nothing open or typed that a redraw would close): the screen stays as it is, with no redraw. Otherwise it
  // is put back at once, without fading the page.
  const same = seq === c.seq && JSON.stringify(state) === JSON.stringify(c.state) && App().rests(c.ui);
  if (same) return true;
  setCam({ s: 1, x: 0, y: 0 });
  state = clone(c.state); seq = c.seq;
  App().restore(c.ui, view());
  return true;
}
// The checkpoint for step i: saved when the step before it finished, else made by replaying from the nearest one. The
// replay belongs to its play (my): one a newer play took over from stops at once.
async function reach(i, my) {
  const desk = App().isDesk(), usable = k => checkpoints[k] && (k === 0 || checkpoints[k].desk === desk);
  if (usable(i)) return restore(i);
  let k = i; while (k > 0 && !usable(k)) k--;
  restore(k);
  // Fast belongs to this replay: one a newer play took over from never turns it off under the newer one's replay.
  fast = true; fastBy = my;
  try { for (let n = k; n < i; n++) { stopIfOld(my, "replay"); current = n; for (const a of doOf(steps()[n])) { stopIfOld(my, "replay"); await run(a, my); } stopIfOld(my, "replay"); save(n + 1); } }
  finally { if (fastBy === my) fast = false; }
  return restore(i);
}
const alive = my => my === gen;
async function playStep(i, my) {
  await reach(i, my);
  if (!alive(my)) return;
  current = i; stepT0 = clock(); drawLegend(); placeRing();
  const s = steps()[i];
  if (s.wide) zoomOut();   // a step said over the whole screen (the closing line of an entry): the camera zooms out first
  const voice = playAudio(s.audio);
  // After the step's presses: the camera stays while what the step is about is still partly in view; otherwise it frames it.
  const focus = async () => {
    const el = findRing(ringOf(s)); bringIn(el, "nearest"); placeRing();
    if (!alive(my) || !el || !el.getBoundingClientRect) return;
    const r = el.getBoundingClientRect(), seen = r.right > 0 && r.bottom > 0 && r.left < window.innerWidth && r.top < window.innerHeight;
    if (!(cam.s > 1 && seen) && !holds(i, el)) await zoomOn(el, 1.35, 0.9);
  };
  // The moment what the step is about is on screen (the profile, as soon as Profile is pressed), the camera frames it, and
  // then holds while the steps after are about something inside it.
  const frame = async () => {
    const el = findRing(ringOf(s));
    if (!alive(my) || !el || !el.getBoundingClientRect || holds(i, el)) return;
    camLock = null;   // a new area: the camera moves on from the old one
    await zoomOn(el, 1.6, 0.9, true); if (cam.s > 1) camLock = { g: groupOf(i), spec: ringOf(s) };
  };
  // Already zoomed in on this part's earlier area and this step is about another one that's on screen now: frame it first.
  if (cam.s > 1) await frame();
  stepT0 = clock();
  for (const a of doOf(s)) { if (!alive(my)) return; await run(a, my); placeRing(); if (a.click) await frame(); }
  await focus();
  await voice;
  if (!alive(my)) return;
  played.add(i); save(i + 1);
  // A breath before the next step; at the end of a part of the list the camera first zooms back out, then a longer one.
  if (i < steps().length - 1 && !fast) {
    const nextGroup = groupOf(i + 1) !== groupOf(i);
    if (nextGroup) zoomOut();
    await sleep(nextGroup ? GAP_PART : typeof s.gap === "number" ? s.gap : GAP_STEP);   // (a step may set its own: gap)
  }
  if (i === steps().length - 1) { zoomOut(); lastDone = true; card("done"); }
}
// One entry of the legend: its steps in order (the profile's three, a new listing's five). However it starts (a button of
// the welcome card or the legend, a resize, BelongTour's own calls), the welcome or last card goes first: no step plays
// underneath it.
// from: a step of that entry to begin at (Resume after a pause), else its first.
async function playGroup(g, from = -1) {
  const my = ++gen;
  closeCard();
  // Starting at an entry counts the ones before it as seen (full) and this one and those after as not yet (empty), so
  // going back to an earlier entry shows its progress again.
  steps().forEach((_, n) => { if (groupOf(n) < g) played.add(n); else if (from < 0 || n >= from) played.delete(n); });
  restHand(); paused = null; running = true; drawLegend(); startSeek();
  if (hand.shown) startDrift();
  try {
    for (;;) {
      for (const id of data.legend[g].steps) {
        const i = steps().findIndex(s => s.id === id);
        if (i < from) continue;
        if (!alive(my)) return; await playStep(i, my);
      }
      from = -1;
      if (!playAll || g >= data.legend.length - 1 || !alive(my)) break;
      g++;
    }
  } catch (e) {
    if (!(e instanceof Missed)) throw e;
  } finally { pointed = null; if (alive(my)) { running = false; playAll = false; drawLegend(); placeRing(); } }
}
const nextGroup = () => { const g = current >= 0 ? groupOf(current) : -1; return Math.min(data.legend.length - 1, g + 1); };

// The intro: Start the tour closes the welcome card and Maya says hello, then the tour waits, paused, for Play. The intro
// is no step of the list; pressing Play while she speaks starts the tour at once.
function playIntro() {
  closeCard(); drawLegend();
  const my = gen;
  playAudio(data.intro.audio).then(() => { if (my === gen && !running) drawLegend(); });
}
// Pause: the play stops where it is (its voice too), the camera zooms back out and the pointer holds still where it is; Resume plays that
// step again from its checkpoint, and on through the tour if it was playing all.
function pause() {
  if (!running) return;
  const step = current, all = playAll;
  gen++; running = false; playAll = false; stopAudio(); settle(); pointed = null;
  restHand(); zoomOut();
  paused = step >= 0 ? { step, all } : null;
  drawLegend(); placeRing();
}

// ---------- events of the tour's own controls ----------
function onClick(e) {
  const el = e.target && e.target.closest ? e.target.closest("[data-tour]") : null;
  if (!el) return;
  const what = el.dataset.tour;
  if (what === "start") playIntro();
  else if (what === "play") { stopAudio(); playAll = true; playGroup(0); }  // Play from the start plays it all
  else if (what === "pause") pause();
  // Every way of playing plays on to the end of the tour (the owner's choice: there is no separate Play all).
  else if (what === "resume" && paused) { const p = paused; playAll = true; playGroup(groupOf(p.step), p.step); }
  else if (what === "next") { playAll = true; playGroup(nextGroup()); }
  else if (what === "jump") { stopAudio(); playAll = true; playGroup(+el.dataset.n); }
  else if (what === "mute") {
    // Muting turns captions on (and the line goes on silently, so they can be read); unmuting leaves captions as they are.
    const m = !prefs().muted; setPref("muted", m);
    if (m) setPref("captions", true);
    soundChanged(); drawMedia();
  }
  else if (what === "cc") { setPref("captions", !captionsOn()); drawMedia(); }
  else if (what === "min") { minimized = !minimized; drawLegend(); }
  else if (what === "skip") askSkip();
  else if (what === "explore") closeCard();   // Maya's Belong stays, to click around in; Finish leaves it
  else if (what === "stay") stay();
  else if (what === "leave") leave();
}
function onDown(e) {
  const head = e.target && e.target.closest ? e.target.closest("[data-tour-drag]") : null;
  if (!head || (e.target.closest && e.target.closest("button")) || e.button !== 0) return;
  const box = $("tour-legend"), r0 = box.getBoundingClientRect(), dx = e.clientX - r0.left, dy = e.clientY - r0.top;
  e.preventDefault(); head.setPointerCapture(e.pointerId);
  const move = ev => { legendPos = { step: current, x: Math.round(Math.max(8, Math.min(window.innerWidth - r0.width - 8, ev.clientX - dx))), y: Math.round(Math.max(8, Math.min(window.innerHeight - r0.height - 8, ev.clientY - dy))) };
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
  { const c = $("tour-cursor"); if (c) c.remove(); hand.shown = false; hand.moving = 0; clearHover(); }
  state = fresh(); current = -1; played = new Set(); lastDone = false; checkpoints = {}; running = false; playAll = false; missed = []; legendPos = null; paused = null;
  App().useTour(view(), transport); deskWas = App().isDesk();
  Object.assign(App().ui, { nav: "belong", page: null, selected: "t-movies", drafting: null, thread: null, phone: { screen: "belong" } });
  // Maya has read her chat with Inés already (Found shows it read, at the bottom); Rafael's last message is new to her.
  App().ui.seen = Object.fromEntries((data.read || []).map(id => [id, ((intro(id)[1] || {}).thread || []).length]));
  App().render();
  save(0);
  drawLegend();
  if (welcome) card("welcome");
}
function leave() {
  gen++; running = false; playAll = false; stopAudio(); settle();
  setCam({ s: 1, x: 0, y: 0 });
  for (const id of ["tour-legend", "tour-card", "tour-cursor", "tour-ring", "tour-caption", "tour-confirm"]) { const el = $(id); if (el) el.remove(); }
  clearHover();
  setPref("seen", true);
  active = false; syncPointer();
  App().startReal(true);
}
let active = false;
document.addEventListener("click", e => { if (active) onClick(e); }, true);
document.addEventListener("pointerdown", e => { if (active) onDown(e); });
// A resize or a rotation: the ring and the legend follow at once. Crossing between the dashboard and the phone's layout
// mid-step draws different controls, so the step starts again from its checkpoint in the new layout (after the page
// has redrawn itself for it).
let deskWas = null, relayout = 0;
window.addEventListener("resize", () => {
  if (!active) return;
  zoomOut();
  if (hand.shown) { drawHand(drawn.x, drawn.y); if (!hand.moving) { hand.x = drawn.x; hand.y = drawn.y; } }   // back inside the window
  placeRing();
  clearTimeout(relayout);
  relayout = setTimeout(() => {
    const d = App().isDesk(), was = deskWas; deskWas = d;
    placeRing();
    if (was === null || was === d || !running || current < 0) return;
    const g = groupOf(current), all = playAll;
    gen++; running = false; settle();
    playAll = all; playGroup(g);
  }, 120);
});
// What a step points at can move as the page settles (a box growing, a pane sliding): the ring follows it.
setInterval(() => { if (active && running) placeRing(); if (active) { showProgress(); drawCaption(); } }, 250);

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
  get missed() { return missed.slice(); },
  playGroup: g => { playAll = false; return playGroup(g); },   // that entry alone, as its row in the legend plays it
  playAll: () => { playAll = true; return playGroup(nextGroup()); },
};
})();
