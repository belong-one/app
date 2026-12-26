// The Belong web app (app.html; SPEC §2 "The web app"; TRUST.md #134): the signed-in person's own listings, matches,
// Found chats and the Concierge, drawn from their own phone view (GET /me/phone, through the Warden's exit check) and
// changed only through their phone's own actions (POST /me/do/<action>). Wide windows get the dashboard (the approved
// mockup); phone-sized windows get the phone's own layout. No inline script and no inline handlers: every control
// names its action in data-act (a fixed table, ACTS), and every value from the server is escaped where it is written.
// The tour (tour/tour.js) swaps in its own sample view and a transport that sends nothing (TRUST.md #135).
(() => {
"use strict";

// ---------- helpers ----------
const $ = id => document.getElementById(id);
const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const cap = t => t ? t.charAt(0).toUpperCase() + t.slice(1) : t;
// Lowercased at the start for the middle of a sentence, unless it starts with capitals together (an initialism).
const low = t => t && !/^\p{Lu}\p{Lu}/u.test(t) ? t.charAt(0).toLowerCase() + t.slice(1) : t;
const val = v => Array.isArray(v) ? v.join(", ") : v;
const andList = v => { const a = [].concat(v).map(String); return a.length > 1 ? `${a.slice(0, -1).join(", ")} and ${a[a.length - 1]}` : a[0] || ""; };
const orList = v => { const a = [].concat(v).map(String); return a.length > 1 ? `${a.slice(0, -1).join(", ")} or ${a[a.length - 1]}` : a[0] || ""; };
const hasValue = v => Array.isArray(v) ? v.length > 0 : v !== null && v !== undefined && v !== "";
const composing = e => e.isComposing || e.keyCode === 229;
const mm = q => { try { return !!(window.matchMedia && window.matchMedia(q).matches); } catch (e) { return false; } };
const isDesk = () => mm("(min-width: 1024px)");
// Room on the chat's desktop layout for a panel beside the column (app.css says the same width): the rail (44px), the
// padding either side and the gap (3 x 24px), a readable column (640px) and the panel (440px) come to about 1200px.
const isWide = () => mm("(min-width: 1200px)");
const reduced = () => mm("(prefers-reduced-motion: reduce)");
const badge = (tone, text) => `<span class="badge ${tone}">${esc(text)}</span>`;
const clone = o => JSON.parse(JSON.stringify(o));
const now = () => (typeof performance !== "undefined" && performance.now ? performance.now() : Date.now());
const store = {
  get(k) { try { return window.localStorage.getItem(k); } catch (e) { return null; } },
  set(k, v) { try { window.localStorage.setItem(k, v); } catch (e) { /* fine without */ } },
  del(k) { try { window.localStorage.removeItem(k); } catch (e) { /* nothing stored */ } },
};

// The few reactions a message can get (demo.py REACTIONS: the one place emoji appear).
const REACTIONS = ["👍", "❤️", "😂", "😮", "🙏"];

// ---------- icons (Lucide shapes, inline) ----------
const svg = (d, s = 18, w = 2) => `<svg viewBox="0 0 24 24" width="${s}" height="${s}" fill="none" stroke="currentColor" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;
const GEAR = svg('<path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"/><circle cx="12" cy="12" r="3"/>');
const HOUSE = svg('<path d="M15 21v-8a1 1 0 0 0-1-1h-4a1 1 0 0 0-1 1v8"/><path d="M3 10a2 2 0 0 1 .709-1.528l7-5.999a2 2 0 0 1 2.582 0l7 5.999A2 2 0 0 1 21 10v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>', 16, 2.75);
const CHAT = svg('<path d="M7.9 20A9 9 0 1 0 4 16.1L2 22Z"/>', 20);
const CHAT_S = svg('<path d="M7.9 20A9 9 0 1 0 4 16.1L2 22Z"/>', 15);
const SMILE_PLUS = svg('<path d="M22 11v1a10 10 0 1 1-9-10"/><path d="M8 14s1.5 2 4 2 4-2 4-2"/><line x1="9" x2="9.01" y1="9" y2="9"/><line x1="15" x2="15.01" y1="9" y2="9"/><path d="M16 5h6"/><path d="M19 2v6"/>', 16);
const NEW_TAB = svg('<path d="M15 3h6v6"/><path d="M10 14 21 3"/><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>', 14);
const X_ICON = svg('<path d="M18 6 6 18"/><path d="m6 6 12 12"/>', 14);
const CHEV_L = svg('<path d="m11 17-5-5 5-5"/><path d="m18 17-5-5 5-5"/>', 16);
const CHEV_R = svg('<path d="m6 17 5-5-5-5"/><path d="m13 17 5-5-5-5"/>', 16);
const TRASH = svg('<path d="M3 6h18"/><path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6"/><path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2"/>', 16);
const PLUS = svg('<path d="M5 12h14"/><path d="M12 5v14"/>', 18);
const HISTORY = svg('<path d="M3 12a9 9 0 1 0 2.6-6.4L3 8"/><path d="M3 3v5h5"/><path d="M12 7.5v4.5l3 2"/>', 18);
const PIN = svg('<path d="M12 17v5"/><path d="M9 10.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H8a2 2 0 0 0 0 4 1 1 0 0 1 1 1z"/>', 16);
const UNPIN = svg('<path d="M12 17v5"/><path d="M15 9.34V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H7.89"/><path d="m2 2 20 20"/><path d="M9 9v1.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V16a1 1 0 0 0 1 1h11"/>', 16);
const UP = svg('<path d="m18 15-6-6-6 6"/>', 16), DOWN = svg('<path d="m6 9 6 6 6-6"/>', 16);
const SUN = svg('<circle cx="12" cy="12" r="4"/><path d="M12 2v2"/><path d="M12 20v2"/><path d="m4.93 4.93 1.41 1.41"/><path d="m17.66 17.66 1.41 1.41"/><path d="M2 12h2"/><path d="M20 12h2"/><path d="m6.34 17.66-1.41 1.41"/><path d="m19.07 4.93-1.41 1.41"/>', 18);
const MOON = svg('<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/>', 18);
// The wordmark for each theme: ink on the light ground, cream on the dark one (belong.css swaps them).
const WORDMARK = '<img class="wordmark on-light" src="/ds/logo/belong-wordmark-small-ink.svg" alt="Belong">' +
  '<img class="wordmark on-dark" src="/ds/logo/belong-wordmark-small-cream.svg" alt="Belong">';
const BICON = '<img class="rail-logo" src="/ds/logo/belong-icon.svg" alt="Belong" width="32" height="32">';

// ---------- what the person's agent drafted, read as their phone reads it (the phone's profile rules) ----------
const KIND_LABELS = { dating: "Dating", other: "Something else" };
const UNDERSTOOD = ["kind", "wants_gender", "wants_age"];
const detailParts = key => { const m = /^(me|them|both):(.+)$/.exec(key || ""); return m ? { about: m[1], name: m[2] } : null; };
const isDetail = v => !!v && typeof v === "object" && !Array.isArray(v);
const detailValues = (about, values) => about === "me" ? [].concat(values).map(String).join(", ") : orList(values);
// Genders as they are shown, everywhere (schema.GENDER_LABELS): the stored values stay internal. All three: Anyone.
const GENDER_LABELS = { woman: "Female", man: "Male", nonbinary: "Other" };
const genderText = v => [].concat(v ?? []).map(x => GENDER_LABELS[x] || x).join(", ");
const shownText = (k, v) => k === "gender" || k === "wants_gender" ? genderText(v) : val(v);
const optionText = (k, o) => k === "kind" ? KIND_LABELS[o] || o : k === "gender" || k === "wants_gender" ? GENDER_LABELS[o] || o : o;
const spanOf = v => { const m = /^(\d+)-(\d+)$/.exec(v || ""); return m ? [+m[1], +m[2]] : null; };
const agesText = a => a ? (a[1] >= 99 ? `${a[0]} or older` : `${a[0]}–${a[1]}`) : "";
function wantsText(genders, ages) {
  const g = Array.isArray(genders) ? genders : genders ? [genders] : [];
  const who = g.length >= 3 ? "Anyone" : orList(g.map(x => GENDER_LABELS[x] || x));
  return [who, agesText(ages)].filter(Boolean).join(", ");
}
function matchFacts(fields, dating) {
  const skip = ["first_name", "seeking", "offering", "headline", ...UNDERSTOOD];
  const facts = [], wishes = [];
  for (const [k, v] of Object.entries(fields || {})) {
    const d = detailParts(k);
    if (skip.includes(k)) continue;
    if (!d || !isDetail(v)) { facts.push({ key: k, text: shownText(k, v) }); continue; }
    const values = v.values || [];
    if (d.about === "them") wishes.push({ key: k, text: `${cap(d.name)}: ${detailValues(d.about, values)}${v.required === false ? " (ideally)" : ""}` });
    else facts.push({ key: k, text: `${cap(d.name)}: ${detailValues(d.about, values)}` });
  }
  const wants = dating && (fields.wants_gender || fields.wants_age) ? wantsText(fields.wants_gender, spanOf(fields.wants_age)) : "";
  return { facts, wishes, wants };
}
function draftValues(c) {
  const shown = {}, hidden = [];
  for (const f of (c.draft ? c.draft.fields : [])) {
    if (!f.enabled || !hasValue(f.value)) continue;
    if (f.visibility === "hidden") hidden.push(f); else shown[f.key] = f.value;
  }
  return { shown, hidden };
}
function layoutFor(c) {
  const d = c.draft, { shown } = draftValues(c);
  if (d && d.kind === "dating") return "dating";
  if (shown.pay) return "offer";
  return "general";
}
const CLIENT_WORDS = new Set(["customer", "customers", "client", "clients", "student", "students", "learner", "learners",
  "beginner", "beginners", "pupil", "pupils", "patient", "patients", "buyer", "buyers", "tenant", "tenants", "renter",
  "apprentice", "mentee", "mentees", "novice", "homeowner", "homeowners", "household", "households", "people", "anyone"]);
const FILLER = new Set(["a", "an", "the", "or", "and", "of", "for", "to", "in", "on", "who", "with", "need", "needs", "needing",
  "looking", "someone", "person", "this"]);
const words = t => String(t || "").toLowerCase().split(/[^\p{L}\p{N}]+/u).filter(Boolean);
function sides(shown) {
  const seek = words(shown.seeking), off = words(shown.offering);
  const clientIn = ws => ws.some(w => CLIENT_WORDS.has(w) || ["need", "needs", "needing", "wants"].includes(w));
  const core = ws => ws.filter(w => !FILLER.has(w) && !CLIENT_WORDS.has(w));
  const a = new Set(core(seek)), b = new Set(core(off));
  const same = shown.seeking && shown.seeking === shown.offering;
  if (!shown.offering || same) return { side: "needs", main: shown.seeking, other: null };
  if (clientIn(off) && !clientIn(seek)) return { side: "needs", main: shown.seeking, other: null };
  if (clientIn(seek) && !clientIn(off)) return { side: "offers", main: shown.offering, other: null };
  const within = (x, y) => [...x].every(w => y.has(w));
  if (a.size && b.size && (within(a, b) || within(b, a)) && seek[seek.length - 1] === off[off.length - 1])
    return { side: "needs", main: shown.seeking, other: null };
  return { side: "both", main: shown.seeking, other: shown.offering };
}
function lookingFor(c, l) {
  const { shown } = draftValues(c), w = (l && l.wants) || {}, said = w.said || {};
  const genders = shown.wants_gender ? [].concat(shown.wants_gender) : said.genders || [];
  return { genders, ages: spanOf(shown.wants_age) || said.ages || null, def: w.default };
}
function canSave(c, l) {
  const d = c.draft;
  if (!d || (d.kind === "dating" && !lookingFor(c, l).genders.length)) return false;
  const items = checklist(c, l);
  // While the draft's agent still has questions (checklist's "asks" item), Start matching isn't offered.
  return (items[0].done && items[1].done && !items.some(i => i.asks)) || l.listed;
}
// The questions the draft's agent still asks first (schema.ASK_FIRST), as agent.asks_first reads them (checklist reads
// the same, written out, so it runs on its own).
function asksFirst(d) {
  return d && Array.isArray(d.ask_first) ? d.ask_first.filter(q => typeof q === "string" && q.trim()) : [];
}
function checklist(c, l) {
  const d = c.draft, { shown, hidden } = draftValues(c);
  const online = ["Online", "In person or online"].includes(shown.format);
  const where = { done: !!(shown.city || shown.country) || online, label: "Where", ask: "I'm based in ", need: true };
  const looking = shown.seeking && !shown.offering
    ? { done: false, label: "What you are to them", ask: "To them, I'm ", need: true }
    : { done: !!(shown.seeking && shown.offering), label: "Who you're looking for", ask: "I'm looking for ", need: true };
  const hiddenItem = { done: hidden.length > 0, label: "A hidden detail", optional: true, ask: "Something private that could improve my matches: " };
  const lf = lookingFor(c, l);
  const essentials = d && d.kind === "dating"
    ? [{ done: lf.genders.length > 0, label: "Interested in", ask: "I'm interested in ", need: true }, where,
       { done: !!lf.ages, label: "Their age", ask: "Ideally aged ", optional: true }]   // (else the listing's default ages: agent.still_needs)
    : [looking, where];
  // What the draft's agent still asks before matching could find the right people (schema.ASK_FIRST, agent.asks_first),
  // only while it has some and the listing isn't live yet (a live listing's Save changes never waits for it:
  // agent.save_needs): answering them, or telling their agent they don't matter or to go ahead, is what's left to do,
  // and Start matching waits for it (agent.still_needs' NEED_ANSWERS; canSave). A change here is made there too. Last,
  // so the essentials keep their places.
  if (d && Array.isArray(d.ask_first) && d.ask_first.some(q => typeof q === "string" && q.trim()) && !(l && l.listed))
    essentials.push({ done: false, label: "Your agent's questions", ask: "", need: true, asks: true });
  if (d && Array.isArray(d.suggestions)) return [...essentials.map(i => ({ ...i, quiet: true })),
                                                 ...d.suggestions.map(x => ({ done: false, label: x.label, ask: x.ask }))];
  if (d && d.by === "quick") return essentials;
  const format = { done: !!shown.format, label: "In person or online", ask: "I'd prefer to meet " };
  switch (layoutFor(c)) {
    case "offer": {
      const offering = sides(shown).side === "offers";
      return [looking, where, { done: !!shown.pay, label: offering ? "Your rate" : "What you'll pay", ask: offering ? "I charge " : "I can pay " }, format];
    }
    case "dating": return [...essentials, hiddenItem];
    default: return [looking, where, format, hiddenItem];
  }
}
const IN_WORDS = [
  { key: "gender", say: () => "Gender:", text: v => GENDER_LABELS[v] || v },
  { key: "format", say: (o, v) => v === "In person or online" ? "I'm happy to meet" : "I'd prefer to meet", lower: true },
  { key: "pay", say: o => o.offering ? "My rate is" : o.seeking ? "My budget is" : null },
];
function detailSentence(f, word) {
  const d = detailParts(f.key), name = d.name;
  const values = [].concat(f.value).map(v => String(v).toLowerCase() === "any" ? `any ${name}` : String(v));
  const plural = /s$/.test(name) && !/(?:ss|us|is)$/.test(name);
  if (d.about === "me") return [`My ${name} ${plural ? "are" : "is"} `, word(f.key, andList(values))];
  if (d.about === "both") return [`The ${name} ${plural ? "are" : "is"} `, word(f.key, orList(values))];
  return [`${f.required === false ? "Ideally, I'd" : "I'd"} like their ${name} to be `, word(f.key, orList(values))];
}
function profileWords(c, l) {
  const d = c.draft, { shown } = draftValues(c), layout = layoutFor(c), items = checklist(c, l);
  const fields = d ? d.fields : [];
  const labelOf = k => ((fields.find(f => f.key === k) || {}).label || k);
  const ask = label => items.findIndex(i => i.label === label);
  const word = (key, text) => ({ key, text, label: labelOf(key) });
  const asks = !(d && (Array.isArray(d.suggestions) || d.by === "quick"));
  const blank = (label, text) => asks ? { blank: true, text, label, n: ask(label) } : null;
  const place = [shown.city, shown.country].filter(Boolean).join(", ");
  const where = place ? word(shown.city ? "city" : "country", place) : blank("Where", "add a place");
  const at = where ? [" in ", where] : [], based = where ? [["I'm based in ", where]] : [];
  const sd = sides(shown), offering = sd.side === "offers";
  const seeking = !offering && sd.side === "needs" && !!shown.seeking;
  const used = new Set(["first_name", "age_band", "city", "country", "seeking", "offering", "headline", ...UNDERSTOOD]);
  const sentences = [];
  if (layout === "dating") {
    const lf = lookingFor(c, l), who = wantsText(lf.genders, null), ages = agesText(lf.ages);
    const whom = who ? word("wants_gender", who) : blank("Interested in", "add who");
    const aged = ages ? word("wants_age", ages) : blank("Their age", "add ages");
    sentences.push(["Interested in: ", whom || "someone", ...(aged ? [", aged ", aged] : []), ...at]);
  } else if (shown.headline) {
    const alts = [place, shown.city, shown.country].filter(Boolean).map(s => String(s).replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|");
    let h = String(shown.headline).trim();
    if (alts) h = h.replace(new RegExp(`\\s+in\\s+(?:${alts})[\\s.!]*$`, "iu"), "");
    h = h.replace(/[\s.]+$/u, "");
    const own = /^\p{L}{3,}ing(?=\s|$)/u.test(h);
    sentences.push(own ? ["I'm ", word("headline", low(h))] : [word("headline", cap(h))], ...based);
  } else if (shown.offering && (sd.side === "offers" || !shown.seeking)) {
    sentences.push(["I'm ", word("offering", shown.offering), ...at]);
  } else if (sd.side === "both") {
    sentences.push(["I'm ", word("offering", shown.offering), ", looking for ", word("seeking", shown.seeking), ...at]);
  } else {
    const what = shown.seeking ? word("seeking", shown.seeking) : blank("Who you're looking for", "add who or what");
    sentences.push(...(what ? [["I'm looking for ", what, ...at]] : based));
  }
  for (const w of IN_WORDS) {
    const say = w.say({ offering, seeking }, shown[w.key]);
    if (!hasValue(shown[w.key]) || !say || (w.key === "gender" && layout !== "dating")) continue;
    used.add(w.key);
    const v = w.text ? w.text(shown[w.key]) : andList(shown[w.key]);
    sentences.push([`${say} `, word(w.key, w.lower ? low(v) : v)]);
  }
  const order = { me: 0, both: 1, them: 2 };
  const open = fields.filter(f => detailParts(f.key) && f.key in shown)
    .sort((a, b) => order[detailParts(a.key).about] - order[detailParts(b.key).about]);
  for (const f of open) { used.add(f.key); sentences.push(detailSentence(f, word)); }
  const facts = [];
  if (shown.kind && shown.kind !== "other") facts.push(word("kind", KIND_LABELS[shown.kind] || shown.kind));
  for (const [k, v] of Object.entries(shown)) if (!used.has(k) && hasValue(v)) facts.push(word(k, shownText(k, v)));
  return { sentences, facts };
}
const started = c => !!(c.draft && (c.draft.intent_text || Object.keys(draftValues(c).shown).some(k => !["first_name", "age_band"].includes(k))));
function progressOf(items) { const need = items.filter(i => i.need); return { done: need.filter(i => i.done).length, total: need.length }; }
const definition = f => detailParts(f.key) ? { about: f.about, name: f.name, compare: f.compare, steps: f.steps, required: f.required } : {};
const draftBody = d => ({ intent_text: d.intent_text, exactness: d.exactness,
  fields: d.fields.map(f => ({ key: f.key, value: f.value, enabled: !!f.enabled, visibility: f.visibility, confirmed: !!f.confirmed, ...definition(f) })) });

// ---------- state ----------
let P = null;          // the person's own view: their phone's, from the server (or the tour's sample, in the tour)
let version = null;
let account = null;    // their username, for the chip (GET /me/state), best effort
const ui = {
  nav: "belong", selected: null, filter: "all", sort: "needs", menu: false, csOpen: false, csShut: false, page: null, editing: null, gear: false, gearConfirm: false,
  focusPane: "listings", search: "", thread: null, reactOpen: null, drafts: {}, heldMain: null, filledPrompt: null, openMatches: {}, dialog: null, focusNext: null, caretEnd: false,
  resetScroll: null, justShown: null, drafting: null, parked: null, greets: [], deciding: {}, ages: {}, cRelevant: false, cSending: null, tSending: {}, cSeen: null, seen: {}, oppSeen: {}, notesRead: notesReadLoad(), phone: { screen: "belong" },
  concierge: { pinned: true, open: true, x: null, y: null, h: null, fw: null, fh: null },
  // Changes made on a listing's profile since it was last saved, held on this page until Save (heldEdits).
  edits: {},
  // The chat's own cards: which listing cards are open in place, which one asks before it deletes, the matches said yes
  // to on this visit (their card stays to show how it goes), and an opportunity card's picks.
  chatOpen: {}, chatDel: null, chatKept: {}, oppPicks: {}, chatPicked: {},
  // A public badge application's proof before it is sent (a photo made smaller, a line of text, a link), in memory only.
  proofPhoto: {}, proofIdPhoto: {}, proofText: {}, proofLink: {}, leaveAsk: null,
  // On wide screens what the agent shows opens beside the chat (sideOn): the entry the person opened there (pick), whether
  // they closed it, every entry that has had something to open (known: only one new to it, last in the log, ends their
  // choice), whether a newer one waits while they work in the panel (held), and the control that opened it.
  side: { pick: null, closed: false, known: {}, held: false, from: null },
  // What the page opens on (the owner's choice): one chat with the person's agent ("chat"), and the listings, matches
  // and chats with matches a menu item away ("dashboard"). The tour shows the dashboard alone.
  mode: "chat",
};
const chatFirst = () => ui.mode === "chat" && !tourOn;
// /chat/<id>: one chat of the person's own in a window of its own (the match card's pop-out button). The server serves
// it only signed in and only for a connection of that account's own (server.chat_window); this page shows just that chat
// from the same view as the main page (GET /me/phone), live, with its own Send.
const POP = (((typeof location === "object" && location && location.pathname) || "").match(/^\/chat\/([A-Za-z0-9_-]{1,64})$/) || [])[1] || null;
const popUrl = id => "/chat/" + encodeURIComponent(id);
// Cards open beside the chat (the owner's choice) on the chat's own screen when the window has room; inline otherwise.
const sideOn = () => chatFirst() && !ui.page && isDesk() && isWide();
let pending = 0;       // this page's own requests on their way
let turnPending = 0;   // agent turns of this page's own on their way (polls come faster meanwhile)
let epoch = 0;         // which transport's turn it is: leaving the tour or starting it begins a new one
let tourOn = false;

// ---------- layout memory (pane sizes, collapsed panes and the concierge's place only; never ids or text) ----------
const LAYOUT_KEY = "belong.desk.v3";
const LIMITS = { listings: [220, 480], profile: [300, 560], person: [240, 480] };
const clampW = (k, v) => { const [a, b] = LIMITS[k]; return Math.round(Math.max(a, Math.min(b, v))); };
const layout = (() => {
  const w = window.innerWidth || 1440;
  const d = { widths: { listings: w < 1280 ? 260 : 300, profile: w < 1280 ? 340 : 400, person: 300 }, collapsed: { listings: false, profile: false, person: false } };
  try {
    const raw = store.get(LAYOUT_KEY), v = raw ? JSON.parse(raw) : null;
    if (v && v.v === 3) {
      for (const k of Object.keys(d.widths)) if (v.widths && typeof v.widths[k] === "number") d.widths[k] = clampW(k, v.widths[k]);
      for (const k of Object.keys(d.collapsed)) if (v.collapsed && typeof v.collapsed[k] === "boolean") d.collapsed[k] = v.collapsed[k];
      const c = v.concierge || {};
      for (const k of ["pinned", "open"]) if (typeof c[k] === "boolean") ui.concierge[k] = c[k];
      for (const k of ["h", "x", "y", "fw", "fh"]) if (typeof c[k] === "number" && isFinite(c[k])) ui.concierge[k] = Math.round(c[k]);
    }
  } catch (e) { /* defaults */ }
  return d;
})();
function saveLayout() {
  const C = ui.concierge;
  store.set(LAYOUT_KEY, JSON.stringify({ v: 3, widths: layout.widths, collapsed: layout.collapsed,
    concierge: { pinned: C.pinned, open: C.open, h: C.h, x: C.x, y: C.y, fw: C.fw, fh: C.fh } }));
}

// ---------- the person's view, read ----------
const listings = () => (P && P.listings) || [];
const L = id => listings().find(l => l.id === id);
const statusOf = l => l.listed ? (l.active ? "live" : "paused") : "draft";
const hasProfile = l => !!(l && (l.listed || l.has_profile));
// A draft they have begun (said something about) with no profile yet: among their listings like any other, opening its
// chat to carry on, so leaving its chat (Finish later, another tab, an emptied question list) never loses it.
const begunDraft = l => !!l && !hasProfile(l) && (l.chat || []).some(m => m.from === "me" || m.from === "main");
const onList = l => hasProfile(l) || begunDraft(l);
const titleOf = l => cap(l.title || "New listing");
const hide = () => ((P && P.view && P.view.hide) || []);
const shownIntros = l => hide().includes("close_matches") ? l.intros.filter(i => !i.close) : l.intros;
const pendingOf = l => statusOf(l) === "paused" ? 0 : shownIntros(l).filter(i => i.status === "pending").length;
const questionsOf = l => (l.followups || []).filter(q => q.question_id !== "broaden");
const needsYou = l => pendingOf(l) + questionsOf(l).length > 0;
// A live listing with no match: fixed words, whatever the board holds (a paused one keeps "No matches yet").
const STILL_MATCHING = "Still matching";
const statusText = l => ({ live: "Matching", paused: "Paused", draft: "Draft" })[statusOf(l)];
const statusBadge = l => statusOf(l) === "live" ? badge("accent", "Matching") : badge("", statusText(l));
function summary(l) {
  if (statusOf(l) === "draft") return "Not matching yet";
  const n = shownIntros(l).filter(i => i.status !== "closed").length, w = pendingOf(l);
  if (!n) return statusOf(l) === "live" ? STILL_MATCHING : "No matches yet";
  return `${n} match${n === 1 ? "" : "es"}${w ? `, ${w} waiting on you` : ""}`;
}
function lastAt(l) {
  let t = 0;
  for (const i of l.intros) for (const m of (i.thread || [])) t = Math.max(t, Date.parse(m.at) || 0);
  return t + l.n;  // newer listings first, then their latest chat
}
function visibleListings() {
  // A listing being drafted in the Concierge is in its chat, not the column, until its profile has been put together
  // (revealDraft) or they leave its chat (onList) or close it.
  let ls = listings().filter(l => onList(l) && !(ui.drafting && ui.drafting.lid === l.id && conciergeVisible()));
  if (ui.filter !== "all") ls = ls.filter(l => statusOf(l) === ui.filter);
  const by = {
    needs: (a, b) => (pendingOf(b) + questionsOf(b).length) - (pendingOf(a) + questionsOf(a).length) || b.n - a.n,
    recent: (a, b) => lastAt(b) - lastAt(a),
    title: (a, b) => titleOf(a).localeCompare(titleOf(b)),
  }[ui.sort] || ((a, b) => b.n - a.n);
  return ls.slice().sort(by);
}
// The people both said yes to (Found): each connected introduction, with the listing it came from.
const foundAll = () => listings().flatMap(l => l.intros.filter(i => i.status === "connected").map(i => ({ ...i, listing: l })));
const F = id => foundAll().find(i => i.intro_id === id);
const nameOf = i => (i.view && i.view.fields && i.view.fields.first_name) || "Someone";
const threadOf = i => i.thread || [];
// A message on its way shows as a bubble of its own only until the server's copy is there: a poll can bring that copy
// back before the answer does (the server keeps the message first), and the person's words never show twice.
const mineInThread = id => { const i = F(id); return i ? threadOf(i).filter(m => m.mine).length : 0; };
const mineInConcierge = () => conciergeLog().filter(m => m.from === "me").length;
const stillSending = p => !!p && p.mine === p.count();
// What holds the Concierge's composer: a message of theirs only until Belong's copy of it is there; from then on
// Belong's own word on that turn (main_busy) does. A read can bring the reply before the send's own answer comes, and
// the person may then write the next one at once, whatever it says.
const mainHeld = () => !!(P && P.main_busy) || stillSending(ui.cSending) || assembling();
const unread = i => { const t = threadOf(i), seen = ui.seen[i.intro_id]; return seen === undefined ? true : t.length > seen && !t[t.length - 1].mine; };
const foundDot = i => unread(i) && (threadOf(i).length === 0 ? ui.seen[i.intro_id] === undefined : !threadOf(i)[threadOf(i).length - 1].mine);
// Read but not answered: the last message in the chat is theirs.
const awaitingReply = i => { const t = threadOf(i); return t.length > 0 && !t[t.length - 1].mine; };
const markSeen = i => { if (i) ui.seen[i.intro_id] = threadOf(i).length; };
// Found's order, as a messaging app's: the most recent first, by each chat's latest message; a match nobody has written
// in yet is the newest of all (it just happened), so it stays on top while its first messages are written. Unread chats
// keep their dot but don't move ahead of newer ones, so an opened chat never jumps down the list.
const lastActive = i => { const t = threadOf(i), m = t[t.length - 1]; return m ? (Date.parse(m.at) || 0) : Infinity; };
const foundOrder = (a, b) => lastActive(b) - lastActive(a);
const beltCount = () => listings().filter(hasProfile).reduce((n, l) => n + pendingOf(l) + questionsOf(l).length, 0);
const foundCount = () => foundAll().filter(foundDot).length;
const msgTime = at => {
  if (!at) return "";
  const d = new Date(at), today = new Date();
  if (isNaN(d)) return String(at);
  const time = d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  return d.toDateString() === today.toDateString() ? time : `${d.toLocaleDateString([], { month: "short", day: "numeric" })}, ${time}`;
};

// One concierge log: everything the person's agent says (main_chat), and what each listing's own agent said that the
// concierge didn't pass on itself, in the order said (chat_seq). A listing's opening line belongs to its own chat.
function conciergeLog() {
  if (!P) return [];
  const seq = P.chat_seq || {}, out = [];
  (P.main_chat || []).forEach((m, i) => out.push({ ...m, seq: (seq.main || [])[i] != null ? seq.main[i] : i, ord: i }));
  for (const l of listings()) {
    const s = (seq.listings || {})[l.id] || [];
    (l.chat || []).forEach((m, i) => {
      if ((i === 0 && m.from === "agent") || m.from === "main" || m.via === "main") return;
      out.push({ ...m, seq: s[i] != null ? s[i] : Number.MAX_SAFE_INTEGER, lid: l.id, ord: 1e6 + i });
    });
  }
  out.sort((a, b) => a.seq - b.seq || a.ord - b.ord);   // (ord: their order; "at" is when, where a message has it)
  // What was said before a listing existed (about a new listing or a suggestion) belongs to the listing it led to:
  // the reply that opened it names it (listings), and the messages of that subject just before it get its id too.
  let led = null, of = null;
  for (let i = out.length - 1; i >= 0; i--) {
    const m = out[i], s = m.lid || m.about || null;
    if (m.listings && m.listings.length && (s === "new" || s === "suggest")) { led = m.listings[0]; of = s; }
    else if (s !== of || (m.listings && m.listings.length)) { led = null; of = null; }
    if (led && s === of) out[i] = { ...m, led };
  }
  return out;
}
const agentLines = () => conciergeLog().filter(m => m.from !== "me" && m.from !== "change").length;
const conciergeBusy = () => !!(P && (P.main_busy || stillSending(ui.cSending) || listings().some(l => l.agent_busy)));
const updating = () => listings().some(l => l.agent_busy) && !(P && P.main_busy) && !stillSending(ui.cSending);
const conciergeUnread = () => ui.cSeen === null ? 0 : Math.max(0, agentLines() - ui.cSeen);
const conciergeVisible = () => chatFirst() ? !ui.page : isDesk() ? (ui.nav === "belong" && (!ui.page || ui.page === "profile") && ui.concierge.open) : ui.phone.screen === "chat" && ui.phone.chat === "main";

// What the concierge is looking at: the open page or listing, so the person never has to name it. Every message to it
// carries this (its context: "me", "new", one of their listing ids, or none).
function cContext() {
  if (ui.page === "profile") return { id: "me", label: "Your profile" };
  if (chatFirst()) return null;
  if (ui.page || (isDesk() && ui.nav === "found")) return null;
  if (!isDesk() && ui.phone.screen !== "chat" && ui.phone.screen !== "listing" && !ui.drafting) return null;
  if (ui.drafting) return { id: ui.drafting.lid || "new", label: "New listing", isNew: true };
  const l = isDesk() ? L(ui.selected) : L(ui.phone.lid || ui.selected);
  return l && hasProfile(l) ? { id: l.id, label: titleOf(l) } : null;
}
const placeholderFor = ctx => !ctx ? "Message" : ctx.isNew ? "Describe your new listing" : ctx.id === "me" ? "Discuss your profile" : "Discuss this listing";

// ---------- transport ----------
const realTransport = {
  async get(light) {
    const r = await fetch("/me/phone" + (light ? "?light=1" : ""), { credentials: "same-origin", cache: "no-store" });
    const data = await r.json().catch(() => ({}));
    if (r.status === 401) { signingIn = true; location.replace(data.signin || "/"); return null; }
    if (r.status === 429) return null;  // read again a moment later
    if (!r.ok) throw Object.assign(new Error(data.error || "Belong couldn't be reached."), { status: r.status });
    return data;
  },
  // Proof for a public badge application: its own path, the only one that takes a photo.
  async proof(body) {
    const r = await fetch("/me/proof", { method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const data = await r.json().catch(() => ({}));
    if (r.status === 401) { location.replace(data.signin || "/"); return { error: "Sign in first." }; }
    if (r.status === 500) return { error: HELD_NOTE, held: true };  // the proof was taken, the view refused
    if (!r.ok) return { error: data.error || "That didn't work. Try again." };
    return data;
  },
  async act(name, body, opts = {}) {
    const r = await fetch("/me/do/" + encodeURIComponent(name), { method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}), ...(opts.keepalive ? { keepalive: true } : {}) });
    const data = await r.json().catch(() => ({}));
    if (r.status === 401) { location.replace(data.signin || "/"); return { error: "Sign in first." }; }
    if (r.status === 500) return { error: HELD_NOTE, held: true };  // the view refused: the last good one stays
    if (!r.ok) return { error: data.error || "That didn't work. Try again." };
    return data;
  },
};
// When Belong refuses to send a view (its Warden's exit check found something it couldn't show safely), the page keeps
// the last good view on screen, says so once in fixed words and keeps reading again: never a blank page (TRUST.md #152).
const HELD_NOTE = "Your page couldn't be updated just now. It keeps trying.";
let heldSaid = false, signingIn = false;
function heldView() { if (!heldSaid) { heldSaid = true; toast(HELD_NOTE); } }
let transport = realTransport;

// Views in the order Belong made them: an action's answer is the view just after it, so a read of the page asked for
// before that answer came may hold the view from before the action and is dropped (the next read brings the latest).
// Each read notes viewSeq when it is asked for; each action's answer moves actSeq on.
let viewSeq = 0, actSeq = 0;
function tookAction(data) { if (data && data.phone) actSeq = ++viewSeq; }
// A light view (a hidden tab's) keeps the suggestion and opportunities it leaves out, so it is no longer the view its
// version names: the next full view is always taken, never skipped as unchanged.
function take(data, light, asked) {
  if (!data || !data.phone) return false;
  if (asked !== undefined && asked <= actSeq) return false;
  const v = data.version ? (light ? "light:" : "") + data.version : null;
  if (v && v === version) return false;
  const keep = light && P ? { suggestion: P.suggestion, opportunities: P.opportunities } : null;
  P = data.phone; version = v;
  if (keep) Object.assign(P, keep);
  applyEdits();
  if (ui.cSeen === null) ui.cSeen = agentLines();
  return true;
}
// One of the phone's actions; its answer is the new view. A refusal says why, in the person's words. A view Belong held
// back (500) comes only after the action was done, so it counts as done ({ held: true }): a message sent stays sent.
// An action begun on another transport (the tour's, left meanwhile) counts for nothing here: its answer is dropped and
// it is no longer among this page's requests on their way (startReal and useTour start those again from none).
async function act(name, body, opts = {}) {
  const mine = epoch;
  pending++; if (opts.turn) turnPending++;
  lastInput = now();
  try {
    const out = await transport.act(name, body || {});
    if (mine !== epoch) return false;
    if (out && out.held) { heldView(); return { held: true }; }
    if (out && out.error) { toast(out.error); return false; }
    tookAction(out); take(out);
    return out || true;
  } catch (e) { if (mine === epoch) toast("Belong couldn't be reached. Try again."); return false; }
  finally { if (mine === epoch) { pending--; if (opts.turn) turnPending--; afterChange(); } }
}
function newEpoch() { epoch++; pending = 0; turnPending = 0; }
function afterChange() {
  if (!P) return;
  const before = ui.lastAgentLines;
  ui.lastAgentLines = agentLines();
  if (before !== undefined && ui.lastAgentLines > before) pingConcierge();
  checkDrafting();
  forgetHandledNotes();
  keepKinds();   // a change of kind that waited for their agent
  render();
}

// ---------- polling: matches arrive and agents answer while the page is open ----------
let pollTimer = 0, lastInput = now(), polling = false, lastPoll = 0, idle = false;
function schedule() {
  clearTimeout(pollTimer);
  if (tourOn) return;
  if (now() - lastInput > 30 * 60 * 1000) { idle = true; return; }  // 30 minutes with nothing done: stop until they're back
  const hidden = typeof document.hidden === "boolean" && document.hidden;
  const ms = turnPending || (P && (P.main_busy || listings().some(l => l.agent_busy))) || (ui.drafting && ui.drafting.revealAt) ? 2500 : hidden ? 60000 : 5000;
  pollTimer = setTimeout(poll, ms);
}
async function poll() {
  if (tourOn || polling) return schedule();
  polling = true; lastPoll = now();
  try {
    const hidden = typeof document.hidden === "boolean" && document.hidden, asked = ++viewSeq;
    const data = await transport.get(hidden);
    if (data) heldSaid = false;
    if (!tourOn && take(data, hidden, asked)) afterChange();
  } catch (e) { if (e && e.status === 500 && !tourOn) heldView(); /* the next one tries again */ }
  finally { polling = false; schedule(); }
}
function wake() { lastInput = now(); idle = false; if (!tourOn && now() - lastPoll > 1500) { clearTimeout(pollTimer); poll(); } else schedule(); }

// Back after a long while on a page that kept its focus: a tap or a key reads again at once and polling goes on.
function touched() { lastInput = now(); if (idle) wake(); }

// ---------- a new listing, drafted in the concierge ----------
// The listing joins the column only once its profile exists (has_profile: what Start matching needs, the server's
// rule). The first time it does, the page says it is putting the profile together for at least 1.5 seconds and until
// this page's saves have finished, then the profile is there.
const REVEAL_HOLD = 1500;
function checkDrafting() {
  const d = ui.drafting;
  if (!d || !d.lid) return;
  const l = L(d.lid);
  if (!l) { ui.drafting = { lid: null }; return; }
  if (hasProfile(l) && !d.revealAt) {
    d.revealAt = now();
    setTimeout(revealDraft, REVEAL_HOLD);
  }
}
function revealDraft() {
  const d = ui.drafting;
  if (!d || !d.revealAt) return;
  const l = L(d.lid);
  if (!l) { ui.drafting = { lid: null }; render(); return; }
  if (pending || (P && P.main_busy) || l.agent_busy) { setTimeout(revealDraft, 150); return; }
  ui.drafting = null; ui.selected = l.id; ui.justShown = l.id; ui.editing = null;
  if (!isDesk()) ui.phone = { screen: "listing", lid: l.id, back: { screen: "belong" } };
  render();
}
const assembling = () => !!(ui.drafting && ui.drafting.revealAt);

// ---------- shared pieces ----------
const avatar = (name, cls = "") => `<span class="avatar${cls}" aria-hidden="true">${esc(String(name || "?").charAt(0).toUpperCase())}</span>`;
const agentAvatar = big => `<span class="avatar ai" aria-hidden="true">${big ? CHAT : CHAT_S}</span>`;
const firstName = () => String((P && P.name) || "").trim().split(/\s+/)[0] || "";
// The profile icon's styles (Settings; TRUST.md #138), the first the default: the server keeps its own copy
// (schema.AVATAR_STYLES) and takes only one of these. Drawn only for the person themselves, never for anyone else.
const AVATARS = [["coral", "Coral"], ["mint", "Mint"], ["ink", "Ink"], ["cream", "Cream"], ["split", "Coral and mint"], ["rings", "Coral rings"], ["ember", "Ember"], ["peach", "Peach"], ["forest", "Forest"], ["seafoam", "Seafoam"], ["sand", "Sand"], ["slate", "Slate"], ["dusk", "Coral and ink"], ["stripes", "Mint stripes"], ["azure", "Azure"]];
// (ui.avatar: a choice shown at once, on its way to the account; the account's own style once it is kept or refused)
const myAvatar = () => { const k = ui.avatar || (P && P.avatar); return AVATARS.some(([a]) => a === k) ? k : AVATARS[0][0]; };
// The profile icon's style: shown at once, kept on the account with one set_avatar once the choice rests (a click sends
// it straight away; arrows through the swatches send only where they stop), and put back if Belong doesn't keep it.
let avatarTimer = 0;
function chooseAvatar(k, wait) {
  if (!AVATARS.some(([a]) => a === k) || !P) return;
  ui.focusNext = "av-" + k; ui.avatar = k; render();
  clearTimeout(avatarTimer); avatarTimer = 0;
  if (wait) avatarTimer = setTimeout(sendAvatar, wait); else sendAvatar();
}
function sendAvatar() {
  const k = ui.avatar; avatarTimer = 0;
  if (!k || !P) { ui.avatar = null; return; }
  if (P.avatar === k) { ui.avatar = null; render(); return; }
  act("set_avatar", { style: k }).then(() => { if (ui.avatar === k && !avatarTimer) { ui.avatar = null; render(); } });
}
// The chat's looks (the owner's choice), the first the default: each a class on the chat's root (app.css), plus the
// shared part it takes (cs-lined: a transcript with a prompt or label before each line). The viewer's own convenience,
// kept in this browser alone (never sent anywhere); what isn't one of these reads as the first.
const CHAT_STYLES = [["hybrid", "Hybrid", "cs-lined"], ["mono", "Mono", "cs-lined"], ["messenger", "Messenger", ""]];
const CHAT_STYLE_KEY = "belong.chatStyle";
const chatStyleOf = k => CHAT_STYLES.some(([a]) => a === k) ? k : CHAT_STYLES[0][0];
let chatStyle = chatStyleOf(store.get(CHAT_STYLE_KEY));
function chooseChatStyle(k) {
  if (!CHAT_STYLES.some(([a]) => a === k)) return;
  // The tiles stay open after a choice (closed only by a click outside them or on the button again).
  chatStyle = k; store.set(CHAT_STYLE_KEY, k); ui.csOpen = true; ui.csShut = false; ui.focusNext = "cs-" + k; render();
}
// Its switch, a radio group at the bottom right of the chat on the desktop layout (the phone's has no room beside its
// composer; the choice made there holds on any layout). Each swatch is a small picture of its look.
// Each look's tile: its own fill and mark, so the three tell apart at a glance (a prompt, a name column, bubbles).
const CS_GLYPHS = {
  mono: '<span class="cs-g-mono">&gt;_</span>',
  hybrid: '<span class="cs-g-col">&gt;</span><span class="cs-g-sans">Aa</span>',
  messenger: svg('<path d="M14 9a2 2 0 0 1-2 2H6l-4 4V4a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2z"/><path d="M18 9h2a2 2 0 0 1 2 2v11l-4-4h-6a2 2 0 0 1-2-2v-1"/>', 16),
};
// The rail's chat style button (above dark mode): its three tiles open beside it on hover, or on a click or Enter for
// touch and the keyboard (focus then goes to the chosen tile; Escape closes it and goes back to the button).
function chatStyleMenu() {
  return `<span class="rail-cs-wrap${ui.csOpen ? " open" : ui.csShut ? " shut" : ""}"><button class="icon-sq rail-cs" id="cs-btn" aria-label="Chat style" title="Chat style" aria-haspopup="true" aria-expanded="${!!ui.csOpen}" data-act="cs-toggle">${CHAT_S}</button>
    <div class="cs-pop">${chatStylePicker()}</div></span>`;
}
function chatStylePicker() {
  const swatch = ([k, label]) => `<button type="button" class="cs-swatch" role="radio" id="cs-${k}" aria-checked="${k === chatStyle}" aria-label="${label}" title="${label}" tabindex="${k === chatStyle ? 0 : -1}" data-act="set-chat-style" data-style="${k}" data-on-key="cs-key"><span class="cs-prev cs-prev-${k}" aria-hidden="true">${CS_GLYPHS[k] || ""}</span></button>`;
  return `<div class="cs-pick" role="radiogroup" aria-label="Chat style">${CHAT_STYLES.map(swatch).join("")}</div>`;
}
const myMonogram = () => `<span class="monogram av-${myAvatar()}" aria-hidden="true">${esc(firstName().charAt(0).toUpperCase())}</span>`;

function introCard(l, i, ctx, away) {
  const f = (i.view && i.view.fields) || {};
  const m = matchFacts(f, (f.kind || l.kind) === "dating"), { facts, wishes } = m;
  // Under the name, what they're looking for: who they'd like to meet (dating), else what they show they're seeking.
  const wants = m.wants || (hasValue(f.seeking) && !isDetail(f.seeking) ? val(f.seeking) : "");
  let action = "", status = "";
  if (i.status === "pending" && statusOf(l) !== "paused") {
    action = `<div class="row" style="margin-top: var(--space-5)"><button class="btn secondary grow" data-primary id="${ctx}yes-${esc(i.intro_id)}" data-act="decide" data-id="${esc(i.intro_id)}" data-yes="1">Say yes</button><button class="btn secondary" id="${ctx}no-${esc(i.intro_id)}" data-act="decide" data-id="${esc(i.intro_id)}" data-yes="0">Not now</button></div>`;
  } else if (i.status === "waiting") status = badge("", "Waiting on the other person");
  else if (i.status === "closed") action = `<p class="body-s secondary" style="margin: var(--space-4) 0 0">Not this time.</p>`;
  else if (i.status === "connected") {
    status = badge("success", "Introduced");
    // In the chat, the chat with them is right in the card (chatThreadHtml); elsewhere Open chat goes to it.
    action = ctx === "c" && chatFirst() ? chatThreadHtml(i) : `<button class="btn secondary sm" style="margin-top: var(--space-4)" id="${ctx}open-${esc(i.intro_id)}" data-act="open-chat" data-id="${esc(i.intro_id)}">Open chat</button>`;
  }
  // Saying yes gives the card a green outline (kept while waiting for them); once they say yes too, the card turns green.
  // Not now blinks it red, then it fades away before it goes. The moment's animation keeps its place through a redraw
  // (a negative delay).
  const d = ui.deciding[i.intro_id] || null;
  const said = i.status === "waiting" || i.status === "connected";
  const cls = (said ? " said-yes" : "") + (i.status === "connected" ? " both-yes" : "") + (d ? (d.yes ? " yes-now" : " deciding-no") : "");
  const delay = d ? ` style="animation-delay: -${Math.round(now() - d.at)}ms"` : "";
  // Away from its listing (the chat, notifications), the card says which listing the match is for.
  const forWhat = away ? `<p class="caption tertiary chat-card-title" style="margin:0 0 var(--space-2)">${esc(titleOf(l))}</p>` : "";
  return `<div class="card sm intro${cls}" data-intro="${esc(i.intro_id)}"${delay}>${forWhat}${i.close ? `<p class="caption text-ai" style="margin:0 0 var(--space-2)">Close match</p>` : ""}
    <div class="row"><h3 class="heading-l grow">${esc(nameOf(i))}</h3>${status}</div>
    ${wants ? `<p class="body-s secondary" style="margin: var(--space-2) 0 0">${m.wants ? "Interested in: " : "Looking for "}${esc(wants)}</p>` : ""}
    <div style="margin-top: var(--space-3)">${facts.map(x => `<span class="tag">${esc(x.text)}</span>`).join("")}</div>
    ${wishes.length ? `<p class="caption secondary" style="margin: var(--space-3) 0 var(--space-1)">What they'd like</p><div>${wishes.map(x => `<span class="tag">${esc(x.text)}</span>`).join("")}</div>` : ""}
    ${i.view && i.view.reason ? `<p class="reason">${esc(i.view.reason)}</p>` : ""}${action}</div>`;
}
function broadenHtml(l) {
  const q = (l.followups || []).find(x => x.question_id === "broaden");
  if (!q) return statusOf(l) === "live" ? `<p class="body-s secondary" style="margin:0">${STILL_MATCHING}.</p>`
    : `<p class="body-s secondary" style="margin:0">No matches yet.</p>`;
  return `<div class="broaden"><p class="body-s" style="margin:0">${esc(q.question_text)}</p>
    <p class="caption secondary" style="margin: var(--space-1) 0 var(--space-3)">People who are almost what you asked for. It's one-way: they aren't told about you.</p>
    <div class="row"><button class="btn sm secondary" data-primary id="br-yes-${esc(l.id)}" data-act="answer" data-lid="${esc(l.id)}" data-q="broaden" data-yes="1">Yes, include them</button><button class="btn secondary sm" id="br-no-${esc(l.id)}" data-act="answer" data-lid="${esc(l.id)}" data-q="broaden" data-yes="0">No thanks</button></div></div>`;
}
function questionCard(l, q) {
  const a = q.answer || { type: "yes_no" }, k = `${l.id}-${q.question_id}`;
  let controls;
  if (a.type === "age_range") {
    // What they typed stays through every redraw until it is answered (ui.ages); else the listing's default ages.
    const [lo, hi] = (l.wants && l.wants.default) || ["", ""], typed = ui.ages[k] || {};
    const box = (end, v, label) => `<input class="input" id="fu-${end}-${esc(k)}" type="number" value="${esc(typed[end] !== undefined ? typed[end] : v)}" min="18" max="99" aria-label="${label}" data-on-input="age-typed" data-k="${esc(k)}" data-end="${end}">`;
    controls = `<div class="row">${box("min", lo, "From age")}<span class="body-s secondary">to</span>${box("max", hi, "To age")}</div>
      <button class="btn secondary sm" style="margin-top: var(--space-3)" data-act="answer-ages" data-lid="${esc(l.id)}" data-q="${esc(q.question_id)}">Answer</button>`;
  } else {
    controls = `<div class="row"><button class="btn secondary sm" data-act="answer" data-lid="${esc(l.id)}" data-q="${esc(q.question_id)}" data-yes="1">Yes</button><button class="btn secondary sm" data-act="answer" data-lid="${esc(l.id)}" data-q="${esc(q.question_id)}" data-yes="0">No</button></div>
      ${q.question_id === "also_offer" ? `<p class="caption tertiary" style="margin: var(--space-2) 0 0">If you say yes, your listing is updated to match. Nobody is told you were asked.</p>` : ""}`;
  }
  return `<div class="card sm intro question">${badge("accent", "Question from Belong")}<h3 class="heading-m" style="margin: var(--space-3) 0">${esc(q.question_text)}</h3>${controls}</div>`;
}
function matchesHtml(l, ctx) {
  if (statusOf(l) === "draft") return `<div class="empty"><p class="body-s secondary">Matches show here once you start matching.</p></div>`;
  const intros = shownIntros(l), qs = questionsOf(l);
  return `${statusOf(l) === "paused" ? `<p class="body-s secondary paused-note">Paused, not matched.</p>` : ""}
    ${qs.length ? `<div class="stack" style="margin-bottom: var(--space-4)">${qs.map(q => questionCard(l, q)).join("")}</div>` : ""}
    ${intros.length ? `<div class="stack">${intros.map(i => introCard(l, i, ctx)).join("")}</div>` : statusOf(l) === "live" ? broadenHtml(l) : ""}
    ${l.more_matches ? `<button class="btn ghost sm" style="margin-top: var(--space-3)" id="more-${esc(l.id)}" data-act="more-matches" data-lid="${esc(l.id)}">More matches</button>` : ""}`;
}

// ---------- a profile: the listing's own, or the person's main profile (Your info) ----------
// noAge: the profile, where the age is its own shown row.
function helloHtml(noAge) {
  const [first, ...rest] = String((P && P.name) || "").trim().split(/\s+/);
  // Their own profile icon style (Your info's choice, myAvatar) on every profile of theirs: each listing's and Your info.
  return `<div class="hello-head"><span class="monogram lg av-${myAvatar()}" aria-hidden="true">${esc((first || "?").charAt(0).toUpperCase())}</span>
      <div class="grow"><h3 class="hello-name">Hi, I'm <span class="drop">${esc(first)}</span>${rest.length ? " " + esc(rest.join(" ")) : ""}.</h3>
        ${P && P.age_band && !noAge ? `<div class="caption secondary"><span class="age-label">Age</span>${esc(String(P.age_band).replace("-", "–"))}</div>` : ""}</div></div>`;
}
const ALWAYS_SHOWN = f => ["seeking", "offering"].includes(f.key) || (detailParts(f.key) && detailParts(f.key).about !== "me");
function editorValue(f) {
  const open = detailParts(f.key);
  if (open && f.compare === "steps") return [].concat(f.value || []);
  if (f.multi && f.options && f.options.length) return [].concat(f.value || []);
  return Array.isArray(f.value) ? f.value.join(", ") : (f.value == null ? "" : String(f.value));
}
function fieldControl(f, e) {
  const open = detailParts(f.key), label = esc(f.label);
  if (open && f.compare === "steps") return `<div class="segmented steps" role="group" aria-label="${label}">${(f.steps || []).map((o, n) => {
      const on = [].concat(e.value || []).includes(o);
      return `<button class="${on ? "on" : ""}" id="edit-step-${n}" aria-pressed="${on}" data-act="edit-step" data-n="${n}">${esc(o)}</button>`; }).join("")}</div>`;
  // (each choice says whether it is on, and keeps its id so focus stays on it through the redraw a tap makes)
  if (f.multi && f.options && f.options.length) return `<div role="group" aria-label="${label}">${f.options.map((o, n) => {
      const on = [].concat(e.value || []).includes(o);
      return `<button class="tag${on ? " on" : ""}" id="edit-chip-${n}" aria-pressed="${on}" data-act="edit-chip" data-n="${n}">${esc(optionText(f.key, o))}</button>`; }).join("")}</div>`;
  if (f.options && f.options.length) return `<select class="select" id="edit-input" aria-label="${label}" data-on-change="edit-value"><option value="">Choose…</option>${f.options.map(o =>
      `<option value="${esc(o)}" ${o === e.value ? "selected" : ""}>${esc(optionText(f.key, o))}</option>`).join("")}</select>`;
  return `<input class="input" id="edit-input" aria-label="${label}" value="${esc(e.value)}"${f.multi ? ` placeholder="Separate with commas"` : ""} data-on-input="edit-value" data-on-key="edit-key">`;
}
function editorHtml(label, control, opts) {
  const e = ui.editing;
  const choice = opts.always ? `<span class="caption tertiary">Always shown, so the right person can find you</span>`
    : opts.sensitive && opts.info ? `<span class="caption tertiary">Always hidden</span>`
    : `<div class="segmented" role="group" aria-label="Shown or hidden">
        <button id="vis-shown" class="${e.hidden ? "" : "on"}" aria-pressed="${!e.hidden}" data-act="edit-vis" data-h="0">Shown</button>
        <button id="vis-hidden" class="hidden-choice${e.hidden ? " on" : ""}" aria-pressed="${e.hidden}" data-act="edit-vis" data-h="1">Hidden</button></div>`;
  return `<div class="fact-edit" role="group" aria-label="Change ${esc(low(label))}">
    <label class="label tertiary" for="edit-input">${esc(label)}</label>${control}
    <div class="row">${choice}<span class="grow"></span>
      ${opts.info ? `<button class="btn ghost sm danger-text" id="edit-remove" data-act="edit-remove">Remove</button>` : ""}
      <button class="btn ghost sm" id="edit-cancel" data-act="edit-cancel">Cancel</button>
      <button class="btn secondary sm" data-primary id="edit-done" data-act="edit-done">Done</button></div>
    ${e.hidden ? `<div class="hidden-note">Used for matching, never shown</div>` : ""}</div>`;
}
function offersHtml(l) {
  const offers = l.offers || [];
  if (!offers.length) return "";
  return `<div class="offers-band"><div class="offers" role="group" aria-label="Change these too">
    <p class="label" style="margin:0">Change these too?</p>
    <p class="caption secondary" style="margin: var(--space-1) 0 var(--space-2)">They still say what you just changed.</p>
    ${offers.map(o => `<div class="offer"><div class="grow"><span class="caption tertiary">${esc(o.label)}</span><div class="body-s">${esc(o.after)}</div></div>
      <button class="btn secondary sm" data-act="offers" data-lid="${esc(l.id)}" data-keys="${esc(o.key)}" aria-label="Change ${esc(low(o.label))} to ${esc(o.after)}">Change</button></div>`).join("")}
    <div class="row" style="margin-top: var(--space-2)">${offers.length > 1 ? `<button class="btn secondary sm" data-act="offers" data-lid="${esc(l.id)}" data-keys="*">Change all</button>` : ""}
      <button class="btn ghost sm" data-act="offers" data-lid="${esc(l.id)}" data-keys="">Leave as is</button></div></div></div>`;
}
function showRequestsHtml(l) {
  const asked = l.show_requests || [];
  if (!asked.length) return "";
  return `<div class="offers-band">${asked.map(r => `<div class="offers" role="group"><div class="offer" style="border:0"><div class="grow body-s">Your AI asked to show ${esc(low(r.label))}.</div>
      <button class="btn secondary sm" data-act="confirm-shown" data-lid="${esc(l.id)}" data-key="${esc(r.key)}" data-yes="1">Show it</button>
      <button class="btn ghost sm" data-act="confirm-shown" data-lid="${esc(l.id)}" data-key="${esc(r.key)}" data-yes="0">Not now</button></div></div>`).join("")}</div>`;
}
// What the draft's agent still asks before Start matching (its checklist item): the questions, in the agent's color, with
// Finish later (the draft kept, back to their listings) and Cancel listing (deleted, the same path as Delete listing).
// Going on without answering is said to their agent in the chat. Never coral.
function askFirstHtml(l) {
  const asks = asksFirst(l.draft);
  if (!asks.length || l.listed) return "";
  return `<div class="offers-band"><div class="offers" role="group" aria-label="Your agent's questions"><div class="offer" style="border:0"><div class="grow body-s text-ai">${asks.map(esc).join("<br>")}</div></div>
      <div class="row"><button class="btn secondary sm" id="later-${esc(l.id)}" data-act="finish-later" data-lid="${esc(l.id)}">Finish later</button>
      <button class="btn ghost sm" id="cancel-${esc(l.id)}" data-act="del-go" data-lid="${esc(l.id)}">Cancel listing</button></div></div></div>`;
}
function listingProfileHtml(l, top) {
  const c = { draft: l.draft };
  const fade = ui.justShown === l.id ? " drop-in" : "";
  if (!l.draft) return `<div class="profile-top${fade}">${top || ""}<div class="hello">${helloHtml()}</div></div>`;
  const fields = l.draft.fields || [], byKey = k => fields.find(f => f.key === k);
  const e = ui.editing && ui.editing.lid === l.id ? ui.editing : null;
  const on = k => e && e.key === k ? " on" : "";
  const { hidden } = draftValues(c), items = checklist(c, l), { done, total } = progressOf(items);
  const { sentences, facts } = profileWords(c, l);
  const something = started(c);
  const part = w => typeof w === "string" ? esc(w)
    : w.blank ? `<span class="word blank" role="button" tabindex="0" data-act="ask" data-lid="${esc(l.id)}" data-n="${w.n}" data-on-key="part-key">${esc(w.text)}</span>`
    : `<span class="word${on(w.key)}" role="button" tabindex="0" id="w-${esc(l.id)}-${esc(w.key)}" data-act="edit" data-lid="${esc(l.id)}" data-key="${esc(w.key)}" data-on-key="part-key" aria-label="Change ${esc(low(w.label))}: ${esc(w.text)}">${esc(w.text)}</span>`;
  const ends = s => { const x = s[s.length - 1]; return typeof x !== "string" && x && /[.!?]$/.test(x.text); };
  const sentence = s => s.map(part).join("") + (ends(s) ? "" : ".");
  const wordKeys = new Set(sentences.flat().filter(w => w && typeof w !== "string" && !w.blank).map(w => w.key));
  const editorFor = f => editorHtml(f.label, fieldControl(f, e), { always: ALWAYS_SHOWN(f) || f.locked, sensitive: f.sensitive });
  const wordEdit = e && wordKeys.has(e.key) && byKey(e.key) && byKey(e.key).visibility !== "hidden" ? editorFor(byKey(e.key)) : "";
  const factRow = w => { const f = byKey(w.key);
    if (e && e.key === w.key && f && !wordKeys.has(w.key)) return editorFor(f);
    const locked = !f || f.locked || f.fixed;
    return `<div class="fact-row"><span class="label tertiary">${esc(w.label)}</span><span>${locked ? `<span class="fact">${esc(w.text)}</span>`
      : `<button class="fact${on(w.key)}" id="fact-${esc(l.id)}-${esc(w.key)}" data-act="edit" data-lid="${esc(l.id)}" data-key="${esc(w.key)}" aria-label="Change ${esc(low(w.label))}: ${esc(w.text)}">${esc(w.text)}</button>`}</span></div>`; };
  const hiddenRow = f => e && e.key === f.key ? editorFor(f)
    : `<div class="body-s hidden-row">${esc(f.label)}: <button class="fact${on(f.key)}" id="fact-${esc(l.id)}-${esc(f.key)}" data-act="edit" data-lid="${esc(l.id)}" data-key="${esc(f.key)}" aria-label="Change ${esc(low(f.label))}: ${esc(shownText(f.key, f.value))}">${esc(shownText(f.key, f.value))}</button></div>`;
  const entry = l.entry;
  const draft = statusOf(l) === "draft", saving = isInflight("submit", l.id) || !!l.saving;
  const ready = canSave(c, l) && !heldKind(l), busy = l.agent_busy || pending > 0, edited = hasEdits(l);
  const discard = edited && !saving ? `<button class="btn ghost sm" id="discard-${esc(l.id)}" data-act="discard-edits" data-lid="${esc(l.id)}">Discard changes</button>` : "";
  const savingLine = text => `<span class="caption text-ai grow" role="status">${text}</span>`;
  return `<div class="profile-top${fade}">${top || ""}
      ${entry && !entry.accepted ? `<div class="notice body-s" style="background: var(--accent-error-muted); padding: var(--space-3); border-radius: var(--radius-md)">${(entry.problems || []).map(esc).join("<br>")}</div>` : ""}
      <div class="hello">${helloHtml()}${something && sentences.length ? `<p class="in-words">${sentences.map(sentence).join(" ")}</p>` : ""}${wordEdit}</div>
      ${showRequestsHtml(l)}${offersHtml(l)}</div>
    ${something && facts.length ? `<div class="profile-details${fade}"><div class="facts">${facts.map(factRow).join("")}</div></div>` : ""}
    ${hidden.length ? `<div class="hidden-band${fade}"><div class="row"><span class="label grow">Other people never see this</span>${badge("ai", "Hidden")}</div>
        ${hidden.map(hiddenRow).join("")}
        <div class="hidden-note" style="margin-top: var(--space-2)">Used for matching, never shown</div></div>` : ""}
    ${draft ? `${askFirstHtml(l)}<div class="profile-details"><div class="progress-row"><span class="caption secondary">${done === total ? "Ready to start matching" : `${done} of ${total} complete`}</span>
        <div class="progress" role="progressbar" aria-label="Profile complete" aria-valuemin="0" aria-valuemax="${total}" aria-valuenow="${done}"><span style="width:${total ? Math.round(100 * done / total) : 0}%"></span></div></div>
      <div class="row" style="margin-top: var(--space-4)">${saving ? savingLine("Starting matching") : `<span class="grow"></span>`}${discard}<button class="btn secondary sm" data-primary id="start-${esc(l.id)}" data-act="submit" data-lid="${esc(l.id)}" ${saving ? `aria-busy="true" ` : ""}${ready && !busy && !saving ? "" : "disabled"}>Start matching</button></div></div>`
      : l.unsaved || edited || saving ? `<div class="profile-details"><div class="row">${saving ? savingLine("Saving your changes") : `<span class="caption secondary grow">Matching sees your changes once you save them.</span>`}${discard}<button class="btn secondary sm" data-primary id="save-${esc(l.id)}" data-act="submit" data-lid="${esc(l.id)}" ${saving ? `aria-busy="true" ` : ""}${ready && !busy && !saving ? "" : "disabled"}>Save changes</button></div></div>` : ""}`;
}
// The suggestion a row's button was drawn for, by its key and value (never its place in the list).
function sugOf(el) { return ((P && P.info_suggested) || []).find(y => y.key === el.dataset.key && y.value === el.dataset.value); }

// The person's main profile (Your info): what's true about them everywhere; each new listing starts from it.
function mainProfileHtml() {
  const items = (P && P.info) || [];
  const e = ui.editing && ui.editing.lid === "me" ? ui.editing : null;
  const id = i => `${i.key}|${i.visibility}`;
  const isEd = i => e && e.key === id(i);
  const shown = items.filter(i => i.visibility !== "hidden"), hidden = items.filter(i => i.visibility === "hidden");
  const city = shown.find(i => i.key === "city");
  const sentence = city ? (isEd(city) ? "" : `<p class="in-words">I live in <span class="word" role="button" tabindex="0" id="w-me-city" data-act="edit-info" data-id="${esc(id(city))}" data-on-key="part-key" aria-label="Change ${esc(low(city.label))}: ${esc(val(city.values))}">${esc(val(city.values))}</span>.</p>`) : "";
  const editorFor = i => editorHtml(i.label, `<input class="input" id="edit-input" aria-label="${esc(i.label)}" value="${esc(e.value)}" placeholder="Separate with commas" data-on-input="edit-value" data-on-key="edit-key">`,
    { info: true, sensitive: i.sensitive });
  const row = i => isEd(i) ? editorFor(i)
    : `<div class="fact-row"><span class="label tertiary">${esc(i.label)}</span><span><button class="fact" id="fact-me-${esc(id(i))}" data-act="edit-info" data-id="${esc(id(i))}" aria-label="Change ${esc(low(i.label))}: ${esc(val(i.values))}">${esc(val(i.values))}</button></span></div>`;
  const gender = P && P.gender ? `<div class="fact-row"><span class="label tertiary">Gender</span><span><span class="fact">${esc(GENDER_LABELS[P.gender] || P.gender)}</span></span></div>` : "";
  // Their age band: what every listing shows of their age.
  const age = P && P.age_band ? `<div class="fact-row"><span class="label tertiary">Age</span><span><span class="fact">${esc(String(P.age_band).replace("-", "–"))}</span></span></div>` : "";
  // Their own birthday: an account fact only their own view carries, never shown to anyone (it only gives the age
  // band), so it sits with what is hidden.
  const born = P && P.birthday ? String(P.birthday).split("-").map(Number) : null;
  // An unverified account kept from before birthdays adds its own once (set_birthday), so its age band keeps up.
  const addBirthday = !born && !tourOn && P && P.account && !P.id_verified;
  const birthday = born ? `<div class="body-s hidden-row">Birthday: <span class="fact">${esc(new Date(born[0], born[1] - 1, born[2]).toLocaleDateString(undefined, { year: "numeric", month: "long", day: "numeric" }))}</span></div>`
    : addBirthday ? `<div class="fact-row"><label class="label tertiary" for="me-birthday">Birthday</label><span class="row"><input class="input" id="me-birthday" type="date" autocomplete="bday" value="${esc(ui.birthday || "")}" data-on-input="birthday" data-on-change="birthday"><button class="btn secondary sm" id="me-birthday-save" data-act="save-birthday">Save</button></span></div>` : "";
  const facts = shown.filter(i => i !== city || isEd(i));
  // What a listing's chat heard them say about themselves: suggested, never in their profile until they add it (one
  // tap) or let it go. A hidden one sits in the hidden band's look. Never coral: Add is secondary, Dismiss ghost.
  const suggested = (P && P.info_suggested) || [];
  const from = x => { const l = ((P && P.listings) || []).find(y => y.id === x.listing); return l && l.title ? `From ${l.title}` : "From a listing's chat"; };
  const sugRow = (x, n) => `<div class="fact-row suggest-row"><span class="grow"><span class="label tertiary">${esc(x.label)}</span> <span class="body-s">${esc(x.value)}</span><br><span class="caption tertiary">${esc(from(x))}</span></span>
      <span class="row"><button class="btn secondary sm" id="sug-add-${n}" data-act="info-accept" data-key="${esc(x.key)}" data-value="${esc(x.value)}" aria-label="Add ${esc(x.value)} to your profile">Add</button><button class="btn ghost sm" id="sug-no-${n}" data-act="info-dismiss" data-key="${esc(x.key)}" data-value="${esc(x.value)}" aria-label="Dismiss ${esc(x.value)}">Dismiss</button></span></div>`;
  const sugShown = suggested.map((x, n) => x.visibility === "hidden" ? "" : sugRow(x, n)).join("");
  const sugHidden = suggested.map((x, n) => x.visibility === "hidden" ? sugRow(x, n) : "").join("");
  const suggestions = (sugShown ? `<div class="profile-details suggested"><p class="label secondary" style="margin:0 0 var(--space-2)">Suggested for your profile</p>${sugShown}</div>` : "")
    + (sugHidden ? `<div class="hidden-band suggested"><div class="row"><span class="label grow">Suggested for your profile</span>${badge("ai", "Hidden")}</div>${sugHidden}
      <div class="hidden-note" style="margin-top: var(--space-2)">Not used until you add it, never shown</div></div>` : "");
  // Their public badges they hold, drawn as badges; hovering or focusing one says what it means (one line Belong's AI
  // wrote once for the badge, the same for everyone, through the Warden's check) and how it was verified, in Belong's
  // fixed words (badges.proven_line). Never its severity, which is Belong's own.
  // Only the ones turned on (at most 3): one turned off is kept, but never on their profile.
  const held = ((P && P.badges && P.badges.applications) || []).filter(a => a.state === "held" && a.active !== false);
  // Under their name, unlabeled (a badge reads as one), in green (the owner's choice).
  const badgeRows = held.length ? `<div class="held-badges" role="list" aria-label="Badges">${held.map(a => {
    const tip = `tip-${idPart(a.ref)}`;
    return `<span class="held-badge-wrap" role="listitem"><span class="badge success held-badge" tabindex="0" aria-describedby="${tip}">${esc(a.name)}</span><span class="held-tip" role="tooltip" id="${tip}"><span class="held-tip-name">${esc(a.name)}</span>${a.about ? `<span class="body-s">${esc(a.about)}</span>` : ""}${a.proven ? `<span class="caption secondary">${esc(a.proven)}</span>` : ""}</span></span>`;
  }).join("")}</div>` : "";
  return `<div class="profile-top"><div class="hello">${helloHtml(true)}${badgeRows}${sentence}${city && isEd(city) ? editorFor(city) : ""}</div></div>
    <div class="profile-details"><div class="facts">${age}${gender}${facts.filter(i => i !== city).map(row).join("")}</div>
      ${!items.length ? `<p class="body-s secondary" style="margin:0">Tell your agent about yourself: where you live, what you do, the languages you speak.</p>` : ""}</div>
    ${suggestions}
    ${hidden.length || birthday ? `<div class="hidden-band"><div class="row"><span class="label grow">Other people never see this</span>${badge("ai", "Hidden")}</div>
      ${birthday}${hidden.map(i => isEd(i) ? editorFor(i) : `<div class="body-s hidden-row">${esc(i.label)}: <button class="fact" id="fact-me-${esc(id(i))}" data-act="edit-info" data-id="${esc(id(i))}" aria-label="Change ${esc(low(i.label))}: ${esc(val(i.values))}">${esc(val(i.values))}</button></div>`).join("")}
      <div class="hidden-note" style="margin-top: var(--space-2)">Used for matching, never shown</div></div>` : ""}`;
}

// A listing's own settings, the same in the gear's popover and in its card in the chat (ids: each place's own).
const deleteNote = l => `${statusOf(l) === "live" ? "It stops being matched, and its matches and chats go." : statusOf(l) === "paused" ? "Its matches and chats go." : "The draft goes."} This can't be undone.`;
function gearRows(l, ids) {
  const st = statusOf(l), prefs = l.prefs || {};
  const row = (id, label, note, checked, change, disabled) => `<label class="pop-row" for="${esc(id)}"><span class="pop-text"><span class="pop-label">${label}</span><span class="pop-note">${note}</span></span>
      <input type="checkbox" class="switch" id="${esc(id)}" ${checked ? "checked" : ""} ${disabled ? "disabled" : ""} data-on-change="${change}" data-lid="${esc(l.id)}"></label>`;
  return `${row(ids.active, "Active", st === "draft" ? "Once you start matching" : st === "live" ? "Being matched" : "Paused, not matched", st === "live", "set-active", st === "draft")}
    ${row(ids.close, "Close matches", "People who almost fit, both ways", !!prefs.notify_close, "set-close", false)}
    <div class="pop-sep" role="separator"></div>`;
}
function gearPop(l) {
  if (!ui.gear) return "";
  if (ui.gearConfirm) return `<div class="gear-pop confirm" role="alertdialog" aria-labelledby="del-t" aria-describedby="del-n">
      <span class="pop-label" id="del-t">Delete this listing?</span>
      <p class="pop-note" id="del-n">${deleteNote(l)}</p>
      <div class="pop-actions"><button class="btn secondary sm" id="del-cancel" data-act="del-cancel">Cancel</button>
        <button class="btn destructive sm" id="del-go" data-act="del-go" data-lid="${esc(l.id)}">Delete</button></div></div>`;
  return `<div class="gear-pop" role="dialog" aria-label="Settings for ${esc(l.title)}">
    ${gearRows(l, { active: "gear-active", close: "gear-close" })}
    <button class="pop-row danger" id="gear-del" data-act="gear-del">${TRASH}<span>Delete listing</span></button></div>`;
}

// The concierge's log as bubbles: a listing's own agent says which listing it means.
// A new listing opens with the Concierge offering its help: a moment of its writing, then the
// question, in the chat where the listing was started (it stays there for the rest of the visit).
const GREET_MS = 700, GREETING = "How can I assist?";
// A greeting's place: right before the first thing the person said after pressing New listing (its "mine": how many
// of their own messages there were then), or last while they haven't said anything since. Their own messages are only
// ever added, never moved or renumbered, unlike the rest of the log (a notice moves to the end, a reload renumbers), so
// it never drifts below a reply.
const mineCount = log => log.filter(m => m.from === "me").length;
function greetingHtml(g) {
  return now() - g.t < GREET_MS ? `<div class="bubble agent typing" aria-label="Your agent is writing"><span></span><span></span><span></span></div>`
    : `<div class="bubble agent">${esc(GREETING)}</div>`;
}
// A new subject in the Concierge's chat (another listing, your own profile, a new listing, a suggestion) starts under a
// thin line, so the topics read apart. With "Show relevant chat history only" on, the chat shows only what was about
// the subject the Concierge is looking at now (that listing, your profile, the new listing), and needs no lines.
const TOPIC_BREAK = `<hr class="topic-break">`;
const subjectOf = m => m.lid || m.led || m.about || null;   // (led: the listing a new listing's first words led to)
function aboutNow(m, ctx) {
  if (!ctx) return true;
  const s = subjectOf(m);
  if (ctx.isNew) return s === "new" || s === "suggest" || (!!ui.drafting && !!ui.drafting.lid && s === ui.drafting.lid);
  return s === ctx.id;
}
// An agent's words as plain text, even when a model sent markdown: escaped first, then **bold** drawn bold (the one
// pattern, on text already escaped), and every other mark taken out (heading marks, stray asterisks, underscores and
// backticks round a word); a list item stays its own line, its bullet a plain "-" (only at a line's start, so "2 * 3"
// stays as it is). Never HTML from the model's words.
function agentText(t) {
  return esc(t).replace(/(^|\n)[ \t]*#{1,6}[ \t]+/g, "$1").replace(/\*\*([^*]+?)\*\*/g, "<strong>$1</strong>")
    .replace(/\*\*|`+/g, "").replace(/(^|\n)[ \t]*[*•][ \t]+/g, "$1- ").replace(/(^|[\s(])[*_]([^*_\s][^*_]*?)[*_](?=[\s.,;:!?)]|$)/g, "$1$2");
}
// The cards the agent put under a reply, and which kinds and ids any reply in the log asks for ("kind:id", "kind:*").
const refsOf = m => m && m.from === "agent" && Array.isArray(m.cards) ? m.cards.filter(c => c && typeof c.kind === "string") : [];
const refers = (m, kind, id) => refsOf(m).some(c => c.kind === kind && (c.id == null || c.id === id));
function askedIn(log) {
  const keys = new Set();
  for (const m of log) for (const c of refsOf(m)) keys.add(`${c.kind}:${c.id == null ? "*" : c.id}`);
  return (kind, id) => keys.has(`${kind}:*`) || (id != null && keys.has(`${kind}:${id}`));
}
let overviewNow = new Set();  // the listings drawn inside the listings card at the last render (conciergeBubbles)
// Beside the chat: an entry's own key (the same entry keeps it as the log grows), the words naming what it opens, and
// the quiet control at the end of its line that opens it in the panel.
const entryKey = m => `${m.lid || "main"}-${m.ord}`.replace(/[^\w-]/g, "-");
const namesOf = labels => labels.length > 1 ? `${labels[0]} and ${labels.length - 1} more` : labels[0] || "";
const refButton = (g, on, panel) => `<button class="ref-btn${on ? " on" : ""}" id="ref-${esc(g.key)}"${panel ? ` aria-controls="chat-side"` : ""} aria-expanded="${on ? "true" : "false"}" data-act="side-open" data-key="${esc(g.key)}">Open ${esc(namesOf(g.labels))}</button>`;
// The panel is there only while it shows something (the owner's choice): with nothing open and nothing waiting there
// is no frame, and the chat has the layout to itself. What the panel shows: the entry the person opened, else the latest entry with something to open, and under it what
// waits on them that no entry refers to. Only a newer entry with something to open (last in the log, never seen with
// any before) opens by itself and ends their choice, or that they closed it; when the latest one goes away, the older
// one it falls back to changes nothing. While they work in the panel (focus there, or an editor open) a newer one waits
// behind its line's control and opens once they have left the panel.
let sideNow = { group: null, atEnd: [] }, sideShown = null;
function typingInSide() {
  if (ui.editing) return true;
  const ae = document.activeElement, side = $("chat-side");
  return !!(ae && side && side.contains && side.contains(ae) && (ae.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(ae.tagName)));
}
function inSide() {
  if (ui.editing) return true;
  const ae = document.activeElement, side = $("chat-side");
  return !!(ae && side && side.contains && side.contains(ae));
}
function sideFor(groups, atEnd) {
  const S = ui.side, latest = groups.length ? groups[groups.length - 1].key : null;
  const newer = !!latest && !S.known[latest];
  // A reply with one thing to open opens it at once, over what they're looking at (the owner's choice), unless they're
  // typing or changing something in the panel (typingInSide): that waits, as any newer reply does while they work there.
  const single = newer && groups[groups.length - 1].labels.length === 1;
  for (const g of groups) S.known[g.key] = true;
  if (newer && sideShown && !S.closed && (single ? typingInSide() : inSide())) { S.pick = S.pick || sideShown; S.held = true; }
  else if (newer) { S.pick = null; S.closed = false; S.from = null; S.held = false; }
  else if (S.held && !inSide()) { S.pick = null; S.from = null; S.held = false; }
  const byKey = k => groups.find(g => g.key === k) || null;
  const group = S.closed ? null : (S.pick && byKey(S.pick)) || byKey(latest);
  const key = group ? group.key : null;
  if (key !== sideShown) { if (sideShown !== null || key) ui.resetScroll = ui.resetScroll || "chat-side"; sideShown = key; }
  return { group, atEnd };
}
function sideHtml() {
  const { group, atEnd } = sideNow;
  // Under an open group the waiting items are a group of their own; alone, the heading already names them.
  const waiting = !atEnd.length ? "" : `<div class="chat-open"${group ? ` role="group" aria-label="Waiting on you"` : ""}>${atEnd.map(chatItemHtml).join("")}</div>`;
  const title = group ? cap(namesOf(group.labels)) : atEnd.length ? "Waiting on you" : "";
  const head = title ? `<div class="side-head"><h2 class="heading-s grow" id="h-side" tabindex="-1">${esc(title)}</h2>
      ${group ? `<button class="btn ghost sm" id="side-close" aria-label="Close" data-act="side-close">Close</button>` : ""}</div>` : "";
  if (!title) return "";
  // What waits on them stays in sight above it (notesHtml): "Waiting on you" alone can't be closed.
  return `<aside class="chat-side" id="chat-side" role="complementary" aria-label="Cards">${notesHtml()}${head}<div class="side-body" data-scroll="chat-side">${group ? group.html() : ""}${waiting}</div></aside>`;
}
// While nothing is open beside the chat, its place holds a few things to ask (the owner's choice), in the person's own
// voice: each fills the composer and sends nothing. Which ones follow from what they have, by one rule: a prompt about
// something only once they have it (matches with a live listing, their listings with one). Fixed words, no AI; each
// gets its answer with or without a model (main_agent.start_asked, show_asked, named_asked).
const hasLive = () => listings().some(l => statusOf(l) === "live");
const PROMPTS = [
  ["new", "Make a new listing", () => true],
  ["matches", "Any new matches?", hasLive],
  ["questions", "Any new questions?", hasLive],
  ["listings", "Show my listings", () => listings().length > 0],
  ["edit-listings", "Edit my listings", () => listings().length > 0],
  ["pause-listing", "Pause a listing", hasLive],
  ["remove-listing", "Remove a listing", () => listings().length > 0],
  ["all-matches", "Show my matches", () => listings().length > 0],
  ["close-matches", "Show close matches", () => listings().some(l => (l.intros || []).some(i => i.close))],
  ["connections", "Show my connections", () => listings().some(l => (l.intros || []).some(i => i.status === "connected"))],
  ["opportunities", "Any opportunities?", () => !!(P && P.tab && P.tab.opportunities)],
  ["show-profile", "Show my profile", () => true],
  ["profile", "Update my profile", () => true],
  ["settings", "Show my settings", () => true],
  ["badge-new", "Create a badge", () => !!(P && P.badges && P.badges.can_apply)],
  ["badge-remove", "Remove a badge", () => !!(P && P.badges && ((P.badges.applications || []).length || (P.badges.held || []).length))],
  ["receipts", "Show my receipts", () => true],
];
// Their own ones first, from their own view by fixed rules: a listing by its title as their phone shows it (the one
// they have open first, then those waiting on them, then the rest in order; at most PROMPT_LISTINGS listings and
// PROMPT_LISTING_MAX prompts), and an item of their info by its label (shown, never sensitive: never a value, never
// anything hidden; at most PROMPT_INFO). A listing with no title of its own (own_title: not a stand-in like "New
// listing"), a name with no letter or digit, or one too long to fit, is left out rather than cut, so each names it
// exactly as their phone does, in words the agent without a model reads back.
const PROMPT_LISTINGS = 2, PROMPT_LISTING_MAX = 3, PROMPT_INFO = 2, PROMPT_NAME_MAX = 40;
const idPart = t => String(t).replace(/[^A-Za-z0-9_-]+/g, "-");
const nameable = t => !!t && /[\p{L}\p{N}]/u.test(t) && t.length <= PROMPT_NAME_MAX;
function personalPrompts() {
  const out = [], named = l => !!l.own_title && nameable(l.title) && nameable(titleOf(l));
  const cur = L(P && P.current), all = listings().filter(named);
  const order = [...new Set([...(cur && named(cur) ? [cur] : []), ...all.filter(needsYou), ...all])].slice(0, PROMPT_LISTINGS);
  const mine = [];
  for (const l of order) {
    const t = low(titleOf(l)), key = "l-" + idPart(l.id), st = statusOf(l);
    if (st === "live") {  // new matches: the one fixed "Any new matches?" (the owner's choice), not one per listing
      if (questionsOf(l).length) mine.push([key + "-questions", `Any new questions for ${t}?`]);
    } else if (st === "paused") mine.push([key + "-resume", `Resume ${t}`]);
    else if (canSave({ draft: l.draft }, l)) mine.push([key + "-start", `Start matching for ${t}`]);
    else mine.push([key + "-edit", `Edit ${t}`]);
  }
  out.push(...mine.slice(0, PROMPT_LISTING_MAX));
  const labels = new Set();
  for (const i of (P && P.info) || []) {
    if (i.sensitive || i.visibility !== "shown" || !nameable(i.label)) continue;
    const label = low(String(i.label));
    if (labels.has(label.toLowerCase()) || labels.size >= PROMPT_INFO) continue;
    labels.add(label.toLowerCase());
    out.push(["i-" + idPart(i.key), `Update ${label} on my profile`]);
  }
  return out;
}
// Every prompt now: theirs first, then the fixed ones, each text once; [key, text]. A fixed one their own already
// cover is left out (new matches, or new questions, when every live listing has its own; editing their listings when
// they have one and it has its own), and the fixed ones are never cut for theirs.
function promptList() {
  const seen = new Set(), keys = new Set(), mine = personalPrompts(), has = new Set(mine.map(([k]) => k));
  const live = listings().filter(l => statusOf(l) === "live"), all = listings();
  const own = l => "l-" + idPart(l.id);
  const covered = {
    matches: live.length > 0 && live.every(l => has.has(own(l) + "-matches")),
    questions: live.length > 0 && live.every(l => has.has(own(l) + "-questions")),
    "edit-listings": all.length === 1 && ["-matches", "-resume", "-start", "-edit"].some(e => has.has(own(all[0]) + e)),
  };
  // A notification takes its words: while one shows them, the suggestions leave them out.
  for (const [k, , t] of notifications()) { seen.add(t.toLowerCase()); keys.add(k); }
  return [...mine, ...PROMPTS.filter(([k, , when]) => !covered[k] && when())].filter(([k, t]) => {
    const n = t.toLowerCase();
    if (seen.has(n) || keys.has(k)) return false;
    seen.add(n); keys.add(k); return true;
  });
}
// Above the suggestions, what waits on the person (the owner's choice): a list, one row for each thing their own view
// already marks with a red dot or a count, from the same functions (so the list and the dots never disagree). Each row
// is [key, shown, sent]: shown, a fixed statement of what happened, true for any listing or state; sent, the fixed words
// a click sends like a suggestion, which the agent answers with or without a model. A match waiting on them on a
// listing ("You have new matches on" its title; never the other person, no one is named before both say yes, and
// never a number of them), or a question from Belong on it, by the listing's title as their phone shows it ("Any new
// matches?" sent when the title isn't its own or can't be said back); a connection's chat with new messages, or a new
// connection nobody has written in yet, by that connection's first name as Found shows it (main_agent.connection_asked;
// "Show my connections" sent, and no name shown, when two share it or it has none); public badge applications waiting
// on their proof, counted (their own); and, with opportunities on, one not yet on their screen on this visit. Nothing
// hidden, never what a chat says, no count of anyone. Each goes by itself once the state it came from clears
// (answered, read, sent, seen). The most waiting first: matches and questions in the listings' own order of what waits
// on them, then chats, newest first; at most NOTE_MAX. Dedupe with the suggestions is by the sent words.
const NOTE_MAX = 5;
// Every row there could be, before rows marked read or sending the same words are left out.
function noteRows() {
  if (!P) return [];
  const out = [], named = l => !!l.own_title && nameable(l.title) && nameable(titleOf(l)), own = l => "l-" + idPart(l.id);
  const waiting = listings().filter(l => hasProfile(l) && needsYou(l))
    .sort((a, b) => (pendingOf(b) + questionsOf(b).length) - (pendingOf(a) + questionsOf(a).length) || b.n - a.n);
  for (const l of waiting) {
    const ok = named(l), t = ok ? low(titleOf(l)) : null, q = questionsOf(l).length;
    if (pendingOf(l)) out.push(ok ? [own(l) + "-matches", `You have new matches on ${titleOf(l)}`, `Any new matches for ${t}?`, pendingOf(l)]
      : ["matches", "You have new matches", "Any new matches?", pendingOf(l)]);
    if (q) out.push(ok ? [own(l) + "-questions", `${titleOf(l)} has ${q === 1 ? "a question" : "questions"} for you`, `Any new questions for ${t}?`, q]
      : ["questions", q === 1 ? "You have a question from Belong" : "You have questions from Belong", "Any new questions?", q]);
  }
  const found = foundAll(), first = i => { const n = i.view && i.view.fields && i.view.fields.first_name; return typeof n === "string" ? n.trim() : ""; };
  // A chat stays here while the last word is theirs (the owner's choice): unread, or read and not yet answered.
  for (const i of found.filter(i => foundDot(i) || awaitingReply(i)).sort(foundOrder)) {
    const n = first(i), one = nameable(n) && found.filter(o => first(o).toLowerCase() === n.toLowerCase()).length === 1;
    // How many of theirs came since the person last read it (the dot's own rule): a new connection has none yet.
    const t = threadOf(i), from = ui.seen[i.intro_id] === undefined ? 0 : ui.seen[i.intro_id];
    const k = t.slice(from).filter(m => !m.mine).length;
    const shown = !t.length ? (one ? `You're connected with ${n}` : "You have a new connection")
      : !foundDot(i) ? (one ? `${n} is waiting for your reply` : "A chat is waiting for your reply")
      : `You have ${k > 1 ? "new messages" : "a new message"}${one ? ` from ${n}` : ""}`;
    out.push(one ? ["c-" + idPart(i.intro_id), shown, `Open my chat with ${n}`, t.length] : ["connections", shown, "Show my connections", t.length]);
  }
  const B = P.badges || {}, proof = B.can_check ? (B.applications || []).filter(a => a.state === "proof").length : 0;
  if (proof) out.push(["badges", `${proof} badge application${proof > 1 ? "s" : ""} waiting on your proof`, "Show my badges", proof]);
  const newOpps = P.tab && P.tab.opportunities ? (P.opportunities || []).filter(o => !ui.oppSeen[o.id]) : [];
  if (newOpps.length) out.push(["opportunities", "New opportunities", "Any opportunities?", newOpps.map(o => o.id).join(",")]);
  return out;
}
// A read mark whose row is gone (what it counted was handled) is forgotten with each new view, so the same count
// coming back later shows again. (Not in the tour: its sample view isn't this account's.)
function forgetHandledNotes() {
  if (tourOn || !P) return;
  const live = new Set(noteRows().map(r => r[0])), gone = Object.keys(ui.notesRead).filter(k => !live.has(k));
  if (gone.length) { gone.forEach(k => delete ui.notesRead[k]); store.set(notesReadKey(), JSON.stringify(ui.notesRead)); }
}
// all: every row, not only the first NOTE_MAX on screen.
function notifications(all) {
  // Two rows that send the same words are one (two connections sharing a name: one row for all of them).
  // One marked read stays away until what it counts changes (a new match, message or application): notesRead.
  const keys = new Set(), texts = new Set();
  const rows = noteRows().filter(([k, , t, n]) => {
    if (keys.has(k) || texts.has(t.toLowerCase()) || ui.notesRead[k] === String(n)) return false;
    keys.add(k); texts.add(t.toLowerCase()); return true;
  });
  return all ? rows : rows.slice(0, NOTE_MAX);
}
// Read marks on this browser (keys and counts only, never names or words), a function so the ui can load them early.
function notesReadKey() { return "belong.notesRead"; }
function notesReadLoad() {
  try { const o = JSON.parse(store.get(notesReadKey()) || "{}"); return o && typeof o === "object" && !Array.isArray(o) ? o : {}; } catch (e) { return {}; }
}
// Every notification is marked read (those past the first few on screen too), with what it counts; it shows again
// only once that changes.
function markNotesRead() {
  for (const [k, , , n] of notifications(true)) ui.notesRead[k] = String(n);
  store.set(notesReadKey(), JSON.stringify(ui.notesRead));
  render();
}
const promptBtn = (k, text) => `<button type="button" class="prompt-btn" id="pr-${esc(k)}" data-act="prompt-fill" data-key="${esc(k)}">${esc(text)}</button>`;
// The notifications as a list: stacked full-width rows, the red dot first, each a button showing what happened; in its
// own look, apart from the suggestion chips below. Nothing at all, not even a heading, while nothing waits. Wherever
// the right-hand side shows something: above the suggestions, or above the side panel while that has their place.
function notesHtml() {
  const notes = notifications();
  return notes.length ? `<div class="chat-notes" id="chat-notes" role="group" aria-labelledby="h-notes"><div class="row notes-head"><p class="label tertiary grow" id="h-notes">Notifications</p><button type="button" class="btn ghost sm" id="notes-read" data-act="notes-read">Mark all read</button></div>
    <ul class="note-list">${notes.map(([k, shown]) => `<li><button type="button" class="note-btn" id="nt-${esc(k)}" data-act="prompt-fill" data-key="${esc(k)}"><span class="unread-dot" aria-hidden="true"></span><span class="note-text">${esc(shown)}</span></button></li>`).join("")}</ul></div>` : "";
}
function promptsHtml() {
  const list = promptList();
  return `<div class="chat-aside" id="chat-aside">${notesHtml()}<div class="chat-prompts" id="chat-prompts" role="group" aria-labelledby="h-prompts"><p class="label tertiary" id="h-prompts">Suggestions</p>
    <div class="prompt-list">${list.map(([k, text]) => promptBtn(k, text)).join("")}</div></div></div>`;
}
// A prompt goes in the composer as if typed, focus there with the caret at its end. What they typed is never lost, and
// never sent with it as one message: an empty box, or one holding only another prompt (one on the list now, or the
// last one filled, which the list may since have dropped), takes it in place; anything else they wrote is held aside
// (ui.heldMain) and comes back in the box once that message is sent.
// A notification is one more of these, the same path (sayFixed).
function fillPrompt(k) {
  const notes = notifications().map(([key, , t]) => [key, t]), list = [...notes, ...promptList()], p = list.find(([key]) => key === k);
  if (p) sayFixed(p[1], list.map(([, t]) => t));
}
// Fixed words said as if typed (a suggestion, a notification, a narrower badge picked on a reply): what was typed is
// held aside unless it is only such words (known, or the last ones filled).
function sayFixed(text, known) {
  const typed = (ui.drafts.main || "").trim();
  if (typed && typed !== ui.filledPrompt && !(known || []).includes(typed)) ui.heldMain = ui.heldMain ? ui.heldMain + "\n" + typed : typed;
  ui.drafts.main = text; ui.filledPrompt = text;
  ui.focusNext = "comp-main"; ui.caretEnd = true;
  // Sent at once, as if typed and entered (the owner's choice); while a reply is still coming it waits in the box.
  if (mainHeld()) render(); else sendConcierge();
}
// The narrower badges a refusal of a name too broad offers, as buttons on that very reply (the agent's entry's choices,
// each let through by the Warden): secondary, never coral; a tap asks for that badge (pickBadge).
function choiceButtons(m, n) {
  const picks = m.from === "agent" && Array.isArray(m.choices) ? m.choices.filter(x => typeof x === "string" && x) : [];
  return picks.length ? `<div class="row wrap reply-choices" role="group" aria-label="Narrower badges">${picks.map((x, i) => `<button class="btn secondary sm" id="bpick-${n}-${i}" data-act="badge-choice" data-name="${esc(x)}">${esc(x)}</button>`).join("")}</div>` : "";
}
// A narrower badge picked on a reply asks for it as usual: their own words to their Concierge, sent at once like a
// suggestion (fillPrompt), what they had typed held aside.
function pickBadge(name) {
  if (typeof name !== "string" || !name) return;
  sayFixed(`I'd like the ${name} badge.`, []);
}
function conciergeBubbles() {
  // The "relevant history only" toggle is the dashboard's alone (the main chat has none), so it never narrows the chat.
  const ctx = cContext(), only = ui.cRelevant && !!ctx && !chatFirst();
  let said = 0;
  const log = conciergeLog().map(m => ({ ...m, said: m.from === "me" ? ++said : null })).filter(m => !only || aboutNow(m, ctx));
  // On the chat's own screen, a listing the agent opened shows as a card under the latest reply that names it.
  // Any other listing the log refers to (a notice of it, its agent's words) shows under the latest entry about it, so
  // every listing a line mentions can be opened, with its settings, right there.
  // A card the agent put under a reply (cards: a fixed kind and an id of their own) refers to what it names, so that
  // item is drawn under it, from the phone's current view, once.
  const cardAt = {}, aboutAt = {}, asked = askedIn(log);
  if (chatFirst()) log.forEach((m, n) => {
    const named = [...(m.from === "agent" && Array.isArray(m.listings) ? m.listings : []), ...refsOf(m).filter(c => c.kind === "listing").map(c => c.id)];
    // A listing whose profile isn't made yet (hasProfile) gets no card and no link until it is (the owner's choice).
    for (const id of named) if (L(id) && hasProfile(L(id))) cardAt[id] = n;
    for (const id of [m.lid, m.led]) if (id && L(id) && hasProfile(L(id))) aboutAt[id] = n;
  });
  for (const id of Object.keys(aboutAt)) if (!(id in cardAt)) cardAt[id] = aboutAt[id];
  // A listing opened from the listings card opens there, in place, and nowhere else, while that card is the latest
  // entry referring to it: a newer reply naming the listing draws it under itself, by the usual rule.
  let overviewAt = -1;
  log.forEach((m, n) => { if (refers(m, "listings")) overviewAt = n; });
  const overview = new Set(listings().map(l => l.id).filter(id => overviewAt >= 0 && !!ui.chatPicked[id] && !(id in cardAt && cardAt[id] > overviewAt)));
  const inOverview = id => overview.has(id);
  overviewNow = overview;
  for (const id of Object.keys(cardAt)) if (inOverview(id)) delete cardAt[id];
  // And every open item the phone holds, once: under the latest entry that refers to it, else at the end (chatItems).
  const items = chatFirst() ? chatItems(lid => lid in cardAt || inOverview(lid), asked, inOverview) : [], itemAt = {}, atEnd = [];
  for (const it of items) {
    let at = -1;
    log.forEach((m, n) => { if (it.of(m)) at = n; });
    if (at < 0) atEnd.push(it); else (itemAt[at] = itemAt[at] || []).push(it);
  }
  const itemsFor = list => (list || []).map(chatItemHtml).join("");
  // What each entry opens: its listing cards and its items. Inline, they draw under it; beside the chat (sideOn), the
  // entry gets a control that opens them in the panel, which shows one entry's at a time (sideFor). An item is there
  // only when it shows more than the entry already says or offers something to do: one whose said(m) holds (all it
  // shows is in the entry's words, and it has no action) draws nowhere and gets no control.
  const groups = {};
  log.forEach((m, n) => {
    const ids = Object.keys(cardAt).filter(id => cardAt[id] === n), its = (itemAt[n] || []).filter(it => !(it.said && it.said(m)));
    if (ids.length || its.length) groups[n] = { key: entryKey(m), html: () => ids.map(id => chatListingCard(L(id))).join("") + itemsFor(its),
      // An item's label names one; several items sharing it take its plural (its "labels", else the same word).
      labels: [...new Set([...ids.map(id => low(titleOf(L(id)))),
        ...its.map(it => its.filter(o => o.label === it.label).length > 1 ? it.labels || it.label : it.label)])] };
  });
  const side = sideOn();
  if (side) sideNow = sideFor(Object.values(groups), atEnd);
  const shownKey = side && sideNow.group ? sideNow.group.key : null, panel = side && (!!sideNow.group || sideNow.atEnd.length > 0);
  const under = n => !groups[n] ? "" : side ? " " + refButton(groups[n], groups[n].key === shownKey, panel) : "";
  const below = n => !groups[n] || side ? "" : groups[n].html();
  // In the main chat (chat mode) one flowing conversation: no line between subjects and no listing name above them
  // (the owner's choice); the dashboard keeps both.
  let lastLid = null;
  const flow = only || chatFirst();
  const out = log.map((m, n) => {
    const subject = subjectOf(m), brk = !flow && n > 0 && subject !== lastLid ? TOPIC_BREAK : "";
    const next = log[n + 1], runEnds = !next || (next.from === "me") !== (m.from === "me") || subjectOf(next) !== subject;
    const time = runEnds && m.at ? `<span class="msg-time ${m.from === "me" ? "me" : ""}">${esc(msgTime(m.at))}</span>` : "";
    if (m.from === "change") { lastLid = subject; return `${brk}<p class="change-line">${esc(m.text)}${under(n)}</p>${below(n)}`; }
    const about = !flow && m.lid && m.lid !== lastLid && L(m.lid) ? `<p class="caption tertiary" style="margin: var(--space-3) 0 0">${esc(titleOf(L(m.lid)))}</p>` : "";
    lastLid = subject;
    return `${brk}${about}<div class="bubble ${m.from === "me" ? "me" : "agent"}">${m.from === "me" ? esc(m.text) : agentText(m.text)}${under(n)}</div>${choiceButtons(m, n)}${time}${below(n)}`;
  });
  // each sits right before the first thing they said after New listing was pressed (mineCount), under a line of its
  // own: a new listing is a new subject
  for (const g of ui.greets.slice().reverse()) {
    if (only && !(ctx && ctx.isNew)) continue;
    const i = log.findIndex(m => m.said !== null && m.said > g.mine);
    const at = i < 0 ? out.length : i;
    out.splice(at, 0, (at > 0 && !flow ? TOPIC_BREAK : "") + greetingHtml(g));
  }
  const sending = stillSending(ui.cSending) ? `<div class="bubble me">${esc(ui.cSending.text)}</div>` : "";
  const status = assembling() ? `<div class="assembling" role="status"><span class="lines" aria-hidden="true"><span></span><span></span><span></span></span>Putting your profile together</div>`
    : updating() ? `<div class="bubble agent working" role="status"><span class="typing" aria-hidden="true"><span></span><span></span><span></span></span>Updating your profile</div>`
    : conciergeBusy() ? `<div class="bubble agent typing" aria-label="Your agent is writing"><span></span><span></span><span></span></div>` : "";
  const end = atEnd.length && !side ? `<div class="chat-open" role="group" aria-label="Waiting on you">${itemsFor(atEnd)}</div>` : "";
  return out.join("") + end + sending + status;
}
function composerHtml(id, label, disabled) {
  // The Concierge's composer on the dashboard has the "Show relevant chat history only" toggle above its Send button;
  // the main chat's has none (the owner's choice).
  const send = `<button class="btn secondary" data-primary id="send-${esc(id)}" data-act="send" data-id="${esc(id)}" ${disabled ? "disabled" : ""}>Send</button>`;
  const side = id === "main" && !chatFirst() ? `<div class="composer-side"><button class="icon-sq c-history" id="c-history" aria-pressed="${!!ui.cRelevant}" aria-label="Show relevant chat history only" title="Show relevant chat history only" data-act="c-history">${HISTORY}</button>${send}</div>` : send;
  return `<div class="composer-bar"><textarea class="textarea" id="comp-${esc(id)}" rows="1" aria-label="${esc(label)}" placeholder="${esc(label)}"
      data-on-input="draft" data-on-key="comp-key" data-id="${esc(id)}">${esc(ui.drafts[id] || "")}</textarea>
    ${side}</div>`;
}
function messageRows(i) {
  const t = threadOf(i), name = nameOf(i);
  return t.map((m, n) => {
    const prev = t[n - 1], next = t[n + 1];
    const first = !prev || prev.mine !== m.mine, last = !next || next.mine !== m.mine;
    const key = `${i.intro_id}:${n}`, open = ui.reactOpen === key;
    const theirs = (m.reactions || []).find(r => !r.mine), mine = (m.reactions || []).find(r => r.mine);
    const side = m.mine ? (theirs ? `<span class="reaction" aria-label="${esc(name)} reacted ${esc(theirs.emoji)}">${esc(theirs.emoji)}</span>` : "")
      : `<button class="${mine ? "reaction mine" : "react-btn"}" id="rb-${esc(i.intro_id)}-${n}" aria-label="${mine ? `Your reaction ${esc(mine.emoji)}, change it` : "React to this message"}" aria-expanded="${open}" data-act="react-open" data-key="${esc(key)}">${mine ? esc(mine.emoji) : SMILE_PLUS}</button>`;
    const picker = open && !m.mine ? `<div class="react-picker" role="menu" aria-label="Reactions" aria-orientation="horizontal" data-list>${REACTIONS.map((e, k) =>
      `<button role="menuitem" data-item id="rp-${esc(i.intro_id)}-${n}-${k}" class="${mine && mine.emoji === e ? "on" : ""}" data-act="react" data-id="${esc(i.intro_id)}" data-n="${n}" data-e="${k}" aria-label="React ${e}">${e}</button>`).join("")}</div>` : "";
    const av = m.mine ? "" : last ? avatar(name) : `<span class="avatar-space"></span>`;
    const bubble = `<div class="bubble ${m.mine ? "me" : "them"}">${esc(m.text)}</div>`;
    // A message their agent sent for them says so, on both sides.
    const by = m.agent ? `<span class="msg-by caption tertiary">${m.mine ? "Sent by your agent" : `Sent by ${esc(name)}'s agent`}</span>` : "";
    return `<div class="msg-row ${m.mine ? "me" : "them"}${first ? " first" : ""}${last ? " last" : ""}">${av}
      <div class="msg-col"><div class="bubble-wrap">${m.mine ? side + bubble : bubble + side}${picker}</div>${by}${last && m.at ? `<span class="msg-time">${esc(msgTime(m.at))}</span>` : ""}</div></div>`;
  }).join("") + (stillSending(ui.tSending[i.intro_id]) ? `<div class="msg-row me first last"><div class="msg-col"><div class="bubble-wrap"><div class="bubble me">${esc(ui.tSending[i.intro_id].text)}</div></div></div></div>` : "")
    + (i.typing ? `<div class="msg-row them first last">${avatar(name)}<div class="msg-col"><div class="bubble them typing" aria-label="${esc(name)} is writing"><span></span><span></span><span></span></div></div></div>` : "");
}
// A connection's chat inside its card in the main chat: the same messages, reactions and composer as Found's.
function chatThreadHtml(i) {
  // Its header's pop-out button opens this chat in a window of its own (pop-chat); the link itself is the way when a
  // popup is blocked.
  const pop = `<a class="icon-sq chat-pop" id="cpop-${esc(i.intro_id)}" href="${esc(popUrl(i.intro_id))}" target="_blank" data-act="pop-chat" data-id="${esc(i.intro_id)}" aria-label="Open chat in a new window" title="Open chat in a new window">${NEW_TAB}</a>`;
  return `<div class="thread chat-thread" data-chat-thread="${esc(i.intro_id)}"><div class="chat-thread-head"><span class="caption secondary">Chat with ${esc(nameOf(i))}</span>${pop}</div><div class="thread-pane" role="log" aria-live="polite" aria-label="Chat with ${esc(nameOf(i))}" data-scroll="clog-${esc(i.intro_id)}" data-log>
      <p class="caption tertiary thread-note">You both said yes. Only the two of you can see this conversation.</p>${messageRows(i)}</div>${composerHtml(i.intro_id, "Message " + nameOf(i))}</div>`;
}
function threadHtml(i, where) {
  const back = where === "phone" ? `<button class="btn ghost sm back" id="back-btn" aria-label="Back" data-act="phone-back"><span class="back-chev" aria-hidden="true"></span></button>` : "";
  const head = where === "phone" || where === "pop" ? `<div class="thread-head">${back}${avatar(nameOf(i))}<div class="grow"><span class="heading-s">${esc(nameOf(i))}</span><span class="caption secondary">for ${esc(low(titleOf(i.listing)))}</span></div></div>` : "";
  return `<div class="thread${where === "desk" ? " in-group-thread" : ""}">${head}<div class="thread-pane" role="log" aria-live="polite" aria-label="Chat with ${esc(nameOf(i))}" data-scroll="log-${esc(i.intro_id)}" data-log>
      <p class="caption tertiary thread-note">You both said yes. Only the two of you can see this conversation.</p>${messageRows(i)}</div>${composerHtml(i.intro_id, "Message " + nameOf(i))}</div>`;
}
// The chat's own window (/chat/<id>): that one chat and nothing else of the page.
function popHtml() {
  const i = F(POP);
  document.title = i ? `${nameOf(i)} on Belong` : "Belong";
  return `<main class="pop-chat">${i ? threadHtml(i, "pop") : `<p class="empty-line">This chat isn't available.</p>`}</main>`;
}
function personHtml(i) {
  if (!i) return `<p class="empty-line">No one selected</p>`;
  const f = (i.view && i.view.fields) || {}, mine = (i.listing.draft && i.listing.draft.fields) || [];
  const labelOf = k => { const d = detailParts(k); if (d) return cap(d.name); const m = mine.find(x => x.key === k); return m ? m.label : cap(String(k).replace(/_/g, " ")); };
  const rows = Object.entries(f).filter(([k]) => !["first_name", "headline", ...UNDERSTOOD].includes(k)).map(([k, v]) => {
    const text = isDetail(v) ? detailValues((detailParts(k) || {}).about, v.values || []) : shownText(k, v);
    return `<div class="fact-row"><span class="label tertiary">${esc(labelOf(k))}</span><span class="body-s">${esc(text)}</span></div>`; }).join("");
  return `<div class="hello-head"><span class="monogram lg" aria-hidden="true">${esc(nameOf(i).charAt(0).toUpperCase())}</span><div class="grow"><p class="person-name">${esc(nameOf(i))}</p><span class="caption secondary">Matched for ${esc(low(titleOf(i.listing)))}</span></div></div>
    <div class="facts" style="margin-top: var(--space-5)">${rows}</div>
    ${i.view && i.view.reason ? `<p class="reason">${esc(i.view.reason)}</p>` : ""}`;
}

function menuHtml(up, side) {
  if (!ui.menu) return "";
  const items = [["profile", "Profile"], ["settings", "Settings"]];
  if (!tourOn) items.push(chatFirst() ? ["dashboard", "Dashboard"] : ["chat", "Chat"]);
  return `<div class="menu${up ? " up" : ""}${side ? " side" : ""}" role="menu" aria-label="Menu" data-list>${up ? "" : `<div class="menu-who" role="presentation"><span class="body-s">${esc(P && P.name)}</span>${account && account.username ? `<span class="caption secondary">${esc(account.username)}</span>` : ""}</div>`}
    ${items.map(([v, label]) => `<button role="menuitem" data-item id="mi-${v}" data-act="menu-item" data-page="${v}">${label}</button>`).join("")}
    <a role="menuitem" data-item class="sep" id="mi-account" href="/account" target="_blank" rel="noopener" data-act="menu-out"><span class="grow">Account</span>${NEW_TAB}<span class="sr-only">, opens in a new tab</span></a>
    <button role="menuitem" data-item id="mi-logout" data-act="logout-ask">Log out</button></div>`;
}
function userChip() {
  return `<div class="user-foot"><button class="user-chip" id="user-chip" aria-expanded="${ui.menu}" aria-haspopup="menu" aria-label="${esc(P && P.name)}, menu" data-act="menu-toggle">
      ${myMonogram()}
      <span class="grow user-text"><span class="label">${esc(P && P.name)}</span>${account && account.username ? `<span class="caption tertiary">${esc(account.username)}</span>` : ""}</span>
      <span class="chevron" aria-hidden="true" style="transform: rotate(-135deg); margin-top: 4px"></span></button>${menuHtml(true)}</div>`;
}
const PAGE_TITLES = { profile: "Profile", settings: "Settings", receipts: "Receipts" };
function pageHtml(p) {
  if (p === "profile") return `<div class="page-wrap"><div class="card md main-profile">${mainProfileHtml()}</div>
      <p class="caption secondary" style="margin: var(--space-3) 0 0">Your first name and username are changed in Account.</p></div>`;
  if (p === "settings") {
    const s = (P && P.settings) || {}, t = (P && P.tab) || {};
    const row = (id, label, note, checked, change) => `<label class="pop-row" for="${id}"><span class="pop-text"><span class="pop-label">${label}</span><span class="pop-note">${note}</span></span>
      <input type="checkbox" class="switch" id="${id}" ${checked ? "checked" : ""} data-on-change="${change}"></label>`;
    const mine = myAvatar(), initial = esc(firstName().charAt(0).toUpperCase());
    const swatch = ([k, label]) => `<button type="button" class="av-swatch" role="radio" id="av-${k}" aria-checked="${k === mine}" aria-label="${label}" title="${label}" tabindex="${k === mine ? 0 : -1}" data-act="set-avatar" data-style="${k}" data-on-key="av-key"><span class="monogram av-${k}" aria-hidden="true">${initial}</span></button>`;
    return `<div class="page-wrap"><div class="card pop-rows">
      <div class="pop-row av-row"><span class="pop-text"><span class="pop-label" id="av-label">Profile icon</span></span>
        <div class="av-swatches" role="radiogroup" aria-labelledby="av-label">${AVATARS.map(swatch).join("")}</div></div>
      <div class="pop-sep" role="separator"></div>
      ${row("set-close", "Always include close matches", "New listings start with them on", !!s.always_close, "set-always-close")}
      <div class="pop-sep" role="separator"></div>
      ${row("set-suggest", "Suggestions", "One line below your listings", t.suggestions !== false, "set-suggestions")}
      ${row("set-opps", "Opportunities", "Listings looking for what you could offer", !!t.opportunities, "set-opportunities")}
      <div class="pop-sep" role="separator"></div>
      <button class="pop-row" id="set-receipts" data-act="menu-item" data-page="receipts"><span class="pop-text"><span class="pop-label">Receipts</span><span class="pop-note">Every check the Warden ran</span></span></button>
      ${isDesk() ? `<div class="pop-sep" role="separator"></div>
      <button class="pop-row" id="set-tour" data-act="menu-item" data-page="tour"><span class="pop-text"><span class="pop-label">Tour</span><span class="pop-note">Watch it again</span></span></button>` : ""}</div></div>`;
  }
  if (p === "receipts") {
    const rs = ((P && P.receipts) || []).slice().reverse();
    return `<div class="page-wrap"><div class="card md">${rs.map(r => `<div class="receipt-row">${badge(r.result === "pass" ? "success" : "error", r.result === "pass" ? "Pass" : "Fail")}
        <span class="grow">${esc(String(r.check || "").replace(/_/g, " "))}</span><span class="receipt" title="${esc(r.hash)}">${esc(String(r.hash || "").slice(0, 10))}…</span></div>`).join("")
      || `<p class="body-s tertiary" style="margin:0">No receipts yet. Every check the Warden runs on your listings leaves one here.</p>`}</div></div>`;
  }
  return "";
}
function dialogHtml() {
  if (ui.dialog !== "logout") return "";
  return `<div class="dlg-scrim" data-act="dlg-scrim"><div class="card md dlg" role="alertdialog" aria-modal="true" aria-labelledby="dlg-t" aria-describedby="dlg-n">
    <h2 class="heading-m" id="dlg-t">Log out of Belong?</h2><p class="body-s secondary" id="dlg-n" style="margin: var(--space-2) 0 0">Your listings keep matching while you're away.</p>
    <div class="pop-actions"><button class="btn secondary sm" id="dlg-cancel" data-act="dlg-cancel">Cancel</button><button class="btn secondary sm" id="dlg-go" data-act="logout">Log out</button></div></div></div>`;
}
const suggestionLine = cls => P && P.suggestion && (P.tab || {}).suggestions !== false && !P.offered_suggestion
  ? `<p class="caption secondary ${cls}">${esc(cap(P.suggestion.seeking))} is wanted in ${esc(P.suggestion.city)}. <button class="text-btn" id="suggest-start" data-act="suggest">Start a listing</button></p>` : "";

// ---------- the dashboard ----------
const railCount = (n, what) => n ? `<span class="rail-count" aria-label="${n} ${what}">${n > 9 ? "9+" : n}</span>` : "";
// Light unless the person chose dark with the button (the owner's choice: the system's setting is never followed).
function isDark() { return document.documentElement.dataset.theme === "dark"; }
// The far-left rail. On the dashboard: the B. mark, the Belong and Found tabs, light and dark. On the chat at desktop
// widths (the owner's choice): no tabs, and under light and dark the person's own button with the menu (the dashboard
// among its items); the chat then has no menu button of its own.
function appRail() {
  const chat = chatFirst();
  const tab = (k, label, count) => `<button id="nav-${k}" class="rail-tab${ui.nav === k ? " on" : ""}" aria-current="${ui.nav === k ? "page" : "false"}" data-act="nav" data-to="${k}">${count}<span class="logo-tab">${label}<span class="stop-t">.</span></span></button>`;
  const me = chat ? `<span class="rail-me-wrap"><button class="rail-me" id="menu-btn" aria-expanded="${ui.menu}" aria-haspopup="menu" aria-label="${esc(P && P.name)}, menu" title="${esc(P && P.name)}" data-act="menu-toggle">${myMonogram()}</button>${menuHtml(false, true)}</span>` : "";
  return `<nav class="app-rail" aria-label="Main"><button class="logo-home" id="logo-home" aria-label="Back to the chat" title="Chat" data-act="logo-home">${BICON}</button>
      ${chat ? "" : tab("belong", "Belong", railCount(beltCount(), "waiting on you")) + tab("found", "Found", railCount(foundCount(), "unread"))}
      <span class="grow"></span>
      ${chat ? chatStyleMenu() : ""}<button class="icon-sq theme-btn" id="theme-btn" aria-label="${isDark() ? "Light mode" : "Dark mode"}" title="${isDark() ? "Light mode" : "Dark mode"}" data-act="theme">${isDark() ? SUN : MOON}</button>${me}</nav>`;
}
function deskHtml() {
  const showConcierge = (ui.nav === "belong" && !ui.page) || ui.page === "profile";
  return `<div class="desk-shell">${appRail()}
    <div class="desk-wrap"><main class="desk" id="desk">${(ui.nav === "found" ? paneFoundList() : paneListings()) + sep("listings")}
      <div class="right-wrap">${ui.page ? pagePanel() : ui.nav === "found" ? foundGroup() : rightTop()}${showConcierge && ui.concierge.pinned ? conciergeHtml() : ""}</div></main></div></div>
    ${showConcierge && !ui.concierge.pinned ? conciergeHtml() : ""}${dialogHtml()}`;
}
function sep(k) {
  const [a, b] = LIMITS[k];
  return `<div class="sep" id="sep-${k}" role="separator" tabindex="0" aria-orientation="vertical" aria-label="Resize the ${k} pane"
    aria-valuemin="${a}" aria-valuemax="${b}" aria-valuenow="${layout.collapsed[k] ? 0 : layout.widths[k]}" data-down="sep" data-on-key="sep-key" data-k="${k}"></div>`;
}
function rail(k, label, dot) {
  return `<section class="pane rail" id="pane-${k}" aria-label="${esc(label)}, collapsed"><button class="rail-btn" id="exp-${k}" aria-label="Expand ${esc(low(label))}" data-act="collapse" data-k="${k}">${k === "listings" ? CHEV_R : CHEV_L}<span class="rail-label">${esc(label)}</span>${dot ? '<span class="unread-dot" aria-label="needs you"></span>' : ""}</button></section>`;
}
const collapseBtn = (k, label) => `<button class="icon-sq" id="col-${k}" aria-label="Collapse ${esc(label)}" title="Collapse" data-act="collapse" data-k="${k}">${k === "listings" ? CHEV_L : CHEV_R}</button>`;
function paneListings() {
  if (layout.collapsed.listings) return rail("listings", "Listings", beltCount() > 0);
  const ls = visibleListings();
  const opt = (v, t, cur) => `<option value="${v}" ${cur === v ? "selected" : ""}>${t}</option>`;
  return `<section class="pane pane-listings" id="pane-listings" data-pane="listings" aria-labelledby="h-listings">
    <div class="pane-head"><h2 class="heading-s grow" id="h-listings" tabindex="-1">Your listings</h2><button class="icon-sq" id="new-listing" aria-label="New listing" title="New listing" data-act="new-listing">${PLUS}</button>${collapseBtn("listings", "listings")}</div>
    <div class="pane-tools"><select class="select" id="f-filter" aria-label="Filter listings" data-on-change="filter">${opt("all", "All", ui.filter)}${opt("live", "Live", ui.filter)}${opt("draft", "Drafts", ui.filter)}${opt("paused", "Paused", ui.filter)}</select>
      <select class="select" id="f-sort" aria-label="Sort listings" data-on-change="sort">${opt("needs", "Needs you first", ui.sort)}${opt("recent", "Recent activity", ui.sort)}${opt("title", "Title", ui.sort)}</select></div>
    <div class="pane-body" data-scroll="listings-body">${ls.length ? `<ul class="rows" data-list aria-label="Your listings">${ls.map(l => `<li><button class="lrow${statusOf(l) === "paused" ? " paused" : ""}" data-item id="row-${esc(l.id)}" aria-current="${ui.selected === l.id && !ui.page && !ui.drafting}" data-act="select" data-id="${esc(l.id)}">
        <span class="lrow-top"><span class="lrow-title">${esc(titleOf(l))}</span>${needsYou(l) ? '<span class="unread-dot" aria-label="needs you"></span>' : ""}</span>
        <span class="lrow-meta"><span class="status-text">${statusText(l)}</span> · ${esc(summary(l))}</span></button></li>`).join("")}</ul>`
      : ui.filter === "all" && listings().some(onList) ? ""  // only the draft in the chat beside it
      : `<p class="empty-line">${listings().some(onList) ? "No listings here" : "No listings yet"}</p>`}
      ${suggestionLine("suggest-line")}</div>
    ${userChip()}</section>`;
}
function paneFoundList() {
  if (layout.collapsed.listings) return rail("listings", "Your matches", foundCount() > 0);
  const q = ui.search.trim().toLowerCase();
  const fs = foundAll().filter(i => !q || nameOf(i).toLowerCase().includes(q))
    .sort(foundOrder);
  return `<section class="pane pane-listings" id="pane-listings" data-pane="listings" aria-labelledby="h-listings">
    <div class="pane-head"><h2 class="heading-s grow" id="h-listings" tabindex="-1">Your matches</h2>${collapseBtn("listings", "your matches")}</div>
    <div class="pane-tools"><input class="input" type="search" id="found-search" placeholder="Search" aria-label="Search people" value="${esc(ui.search)}" data-on-input="search"></div>
    <div class="pane-body" data-scroll="listings-body">${fs.length ? `<ul class="rows" data-list aria-label="Found">${fs.map(i => {
      const lt = threadOf(i).slice(-1)[0];
      return `<li><button class="lrow" data-item id="frow-${esc(i.intro_id)}" aria-current="${ui.thread === i.intro_id && !ui.page}" data-act="open-chat" data-id="${esc(i.intro_id)}">
        <span class="lrow-top">${avatar(nameOf(i))}<span class="lrow-title">${esc(nameOf(i))}</span>${foundDot(i) ? '<span class="unread-dot" aria-label="new messages"></span>' : ""}</span>
        <span class="lrow-meta">${esc(lt ? (lt.mine ? "You: " : "") + lt.text : "You both said yes")}</span></button></li>`; }).join("")}</ul>`
      : `<p class="empty-line">${q ? "No one by that name" : "No one yet"}</p>`}</div>${userChip()}</section>`;
}
function pagePanel() {
  return `<section class="pane page-panel" id="pane-page" data-pane="listing" aria-labelledby="h-listing">
    <div class="group-head"><button class="btn ghost sm" id="page-back" aria-label="Back" data-act="page-back"><span class="back-chev" aria-hidden="true"></span></button>
      <h2 class="heading-s grow" id="h-listing" tabindex="-1">${PAGE_TITLES[ui.page] || ""}</h2></div>
    <div class="pane-body" data-scroll="page-body" ${ui.page === "receipts" ? "data-keep" : ""}>${pageHtml(ui.page)}</div></section>`;
}
function newListingNote() {
  return `<div class="pane-body"><div class="empty"><p class="eyebrow">New listing</p><p class="body-s secondary new-note">Your profile appears once the Concierge knows what you're looking for and where.</p>
    ${assembling() ? `<div class="assembling" role="status" style="margin: var(--space-6) auto 0; max-width: max-content"><span class="lines" aria-hidden="true"><span></span><span></span><span></span></span>Putting your profile together</div>` : ""}</div></div>`;
}
function rightTop() {
  const l = !ui.drafting && L(ui.selected);
  if (ui.drafting || !l || !hasProfile(l)) {
    const body = ui.drafting ? newListingNote()
      : `<div class="pane-body"><div class="empty"><p class="heading-m">What are you looking for?</p><p class="body-s secondary">Start a listing and tell the Concierge, in your own words.</p></div></div>`;
    return `<div class="listing-group"><div class="group-head"><h2 class="heading-s grow" id="h-listing" tabindex="-1">${ui.drafting ? "New listing" : "Listing"}</h2></div>${body}</div>`;
  }
  const n = shownIntros(l).length;
  const matches = `<section class="pane pane-listing in-group" id="pane-listing" data-pane="listing" aria-labelledby="h-matches">
      <div class="sub-head"><h3 class="label grow" id="h-matches" tabindex="-1">Matches${n ? ` (${n})` : ""}</h3></div>
      <div class="pane-body" data-scroll="listing-body">${matchesHtml(l, "d")}</div></section>`;
  const profile = layout.collapsed.profile ? rail("profile", "Listing profile", false) : `<section class="pane pane-profile in-group" id="pane-profile" data-pane="profile" aria-labelledby="h-profile">
      <div class="sub-head"><h3 class="label grow" id="h-profile" tabindex="-1">Listing profile</h3>${collapseBtn("profile", "the listing profile")}</div>
      <div class="pane-body" data-scroll="profile-body">${listingProfileHtml(l, "")}</div></section>`;
  return `<div class="listing-group">
    <div class="group-head"><h2 class="heading-s grow" id="h-listing" tabindex="-1">${esc(titleOf(l))}</h2>${statusBadge(l)}
      <button class="gear" id="gear-btn" aria-expanded="${ui.gear}" aria-label="Settings for ${esc(l.title)}" title="Settings" data-act="gear">${GEAR}</button>${gearPop(l)}</div>
    <div class="right-row">${matches}${sep("profile")}${profile}</div></div>`;
}
function foundGroup() {
  const i = ui.thread && F(ui.thread);
  if (!i) return `<div class="listing-group"><div class="chat-empty">${foundAll().length ? "Choose someone from Your matches" : "People you've both said yes to show here."}</div></div>`;
  const chat = `<section class="pane pane-listing in-group" id="pane-thread" data-pane="chats" aria-labelledby="h-chat">
      <div class="sub-head"><h3 class="label grow" id="h-chat" tabindex="-1">Chat</h3></div>${threadHtml(i, "desk")}</section>`;
  const person = layout.collapsed.person ? rail("person", "Their profile", false) : `<section class="pane pane-profile in-group" id="pane-person" data-pane="person" aria-labelledby="h-person">
      <div class="sub-head"><h3 class="label grow" id="h-person" tabindex="-1">Their profile</h3>${collapseBtn("person", "their profile")}</div>
      <div class="pane-body" data-scroll="person-body">${personHtml(i)}</div></section>`;
  return `<div class="listing-group">
    <div class="group-head">${avatar(nameOf(i))}<h2 class="heading-s" id="h-listing" tabindex="-1">${esc(nameOf(i))}</h2><span class="caption secondary grow">for ${esc(low(titleOf(i.listing)))}</span></div>
    <div class="right-row">${chat}${sep("person")}${person}</div></div>`;
}
// The concierge: a row along the bottom (pinned), or a window that floats (unpinned). Either can be minimized.
let pingAt = 0, pingTimer = 0;
function pingConcierge() {
  pingAt = now(); clearTimeout(pingTimer);
  pingTimer = setTimeout(() => { const el = $("concierge"); if (el) el.classList.remove("c-ping"); }, 1900);
}
function conciergeHtml() {
  const C = ui.concierge, log = conciergeLog(), lt = log[log.length - 1], unreadN = conciergeUnread();
  const head = `<div class="c-head" ${C.pinned ? "" : `data-down="c-drag"`}>
      ${agentAvatar(false)}<span class="grow c-title"><span class="heading-s">Concierge</span>${C.open ? ""
        : `<span class="caption secondary c-peek">${esc(lt ? (lt.from === "me" ? "You: " : "") + lt.text : "")}</span>`}</span>
      ${unreadN && !C.open ? '<span class="unread-dot" aria-label="new message"></span>' : ""}
      <button class="icon-sq" id="c-pin" aria-pressed="${!C.pinned}" aria-label="${C.pinned ? "Unpin: float the Concierge" : "Pin the Concierge to the bottom"}" title="${C.pinned ? "Unpin" : "Pin"}" data-act="c-pin">${C.pinned ? UNPIN : PIN}</button>
      <button class="icon-sq" id="c-min" aria-expanded="${C.open}" aria-label="${C.open ? "Minimize the Concierge" : "Open the Concierge"}" title="${C.open ? "Minimize" : "Open"}" data-act="c-min">${C.open ? DOWN : UP}</button></div>`;
  const ctx = cContext();
  const ctxRow = C.open && ctx ? `<div class="c-context" aria-live="polite"><span class="caption tertiary">Looking at</span><span class="c-ctx-chip" id="c-ctx">${esc(ctx.label)}</span></div>` : "";
  const body = C.open ? `<div class="chat-pane" role="log" aria-live="polite" aria-label="Concierge" data-scroll="log-main" data-log>${conciergeBubbles()}</div>${ctxRow}${composerHtml("main", placeholderFor(ctx), mainHeld())}` : "";
  const st = [];
  if (!C.pinned && C.x != null) st.push(`left:${C.x}px`, `top:${C.y}px`, "right:auto", "bottom:auto");
  if (C.open && C.pinned && C.h) st.push(`height:${C.h}px`);
  if (C.open && !C.pinned && C.fw) st.push(`width:${C.fw}px`, `height:${C.fh}px`);
  const grip = C.pinned && C.open ? `<div class="c-grip" id="c-grip" role="separator" tabindex="0" aria-orientation="horizontal" aria-label="Resize the Concierge" data-down="c-grip" data-on-key="c-grip-key"></div>` : "";
  const ping = now() - pingAt < 1800 ? " c-ping" : "";
  const waiting = !C.open && unreadN ? " c-waiting" : "";
  return `<section class="concierge ${C.pinned ? "c-dock" : "c-float"}${C.open ? " open" : ""}${ping}${waiting}" id="concierge" data-pane="concierge" aria-label="Concierge"${st.length ? ` style="${st.join(";")}"` : ""}>${grip}${head}${body}</section>`;
}

// ---------- the phone layout ----------
// The listing's own profile, editable as on the dashboard, with Start matching while it is a draft; the dashboard opens
// it with its matches.
// In the chat, Open unfolds the card where it is (never another screen): its matches, questions and settings.
function chatListingCard(l) {
  const open = hasProfile(l) && !!ui.chatOpen[l.id];
  const top = `<div class="listing-title-row"><h3 class="heading-s grow">${esc(titleOf(l))}</h3>${statusBadge(l)}
      ${hasProfile(l) ? `<button class="btn ghost sm" id="cl-open-${esc(l.id)}" aria-expanded="${open}" data-act="cl-toggle" data-lid="${esc(l.id)}">${open ? "Close" : "Open"}</button>` : ""}</div>`;
  return `<div class="card chat-card" data-pane="chat-${esc(l.id)}">${hasProfile(l) ? listingProfileHtml(l, top) : `${top}<p class="caption secondary" style="margin:0">Putting your profile together</p>`}
    ${open ? `<div class="chat-more" id="cl-more-${esc(l.id)}">${statusOf(l) !== "draft" ? `<div class="chat-matches">${matchesHtml(l, "c")}</div>` : ""}${chatGear(l)}</div>` : ""}</div>`;
}
function chatGear(l) {
  const id = esc(l.id);
  if (ui.chatDel === l.id) return `<div class="chat-gear" role="alertdialog" aria-labelledby="cl-del-t-${id}" aria-describedby="cl-del-n-${id}">
      <span class="pop-label" id="cl-del-t-${id}">Delete this listing?</span><p class="pop-note" id="cl-del-n-${id}">${deleteNote(l)}</p>
      <div class="pop-actions"><button class="btn secondary sm" id="cl-del-cancel-${id}" data-act="cl-del-cancel" data-lid="${id}">Cancel</button>
        <button class="btn destructive sm" id="cl-del-go-${id}" data-act="del-go" data-lid="${id}">Delete</button></div></div>`;
  return `<div class="chat-gear" role="group" aria-label="Settings for ${esc(l.title)}">${gearRows(l, { active: `cl-active-${l.id}`, close: `cl-close-${l.id}` })}
    <button class="pop-row danger" id="cl-del-${id}" data-act="cl-del" data-lid="${id}">${TRASH}<span>Delete listing</span></button></div>`;
}
// Every open item the person's phone holds, from its current view (so each shows its live status), with what in the
// log refers to it: a match waiting on them (and one they said yes to on this visit, to show how it goes), a question,
// what's offered to change, a show request, the agent's question about opportunities, an opportunity card and the
// suggestion. One rule places them all (conciergeBubbles): under the latest entry that refers to each, else at the end.
// A listing whose card is in the chat holds its own offers and show requests (its profile), and while it is open, its
// matches and questions too, so nothing shows twice. carded(lid): whether that listing's card is in the chat.
function chatItems(carded, asked, inOverview) {
  asked = asked || (() => false);
  inOverview = inOverview || (() => false);
  const out = [], tab = (P && P.tab) || {};
  for (const l of listings()) {
    // The agent's questions before Start matching, with the person's own way past them (askFirstHtml), also while a
    // new listing has no profile yet (they hold it), unless the listing's card in the chat already has them.
    if (askFirstHtml(l) && !carded(l.id))
      out.push({ key: "asks:" + l.id, label: "questions", of: m => m.lid === l.id || m.led === l.id, html: () => askFirstHtml(l) });
    if (!hasProfile(l)) continue;
    const of = m => m.lid === l.id || m.led === l.id || (m.from === "agent" && Array.isArray(m.listings) && m.listings.includes(l.id));
    const held = carded(l.id), open = held && !!ui.chatOpen[l.id];
    if (!open) {
      for (const i of l.intros) {
        // A match the agent put here (one match, a listing's matches as the layout shows them, all of them, or a
        // connection) shows in any state; a paused listing's draws without its buttons (introCard).
        const wanted = asked("match", i.intro_id) || (asked("matches", l.id) && shownIntros(l).includes(i)) || (i.status === "connected" && asked("connections"));
        const live = statusOf(l) !== "paused" && shownIntros(l).includes(i) && (i.status === "pending" || ui.deciding[i.intro_id] || ui.chatKept[i.intro_id]);
        if (live || wanted) out.push({ key: "intro:" + i.intro_id, label: `${nameOf(i)}'s match`, html: () => introCard(l, i, "c", true),
          of: m => of(m) || refers(m, "match", i.intro_id) || refers(m, "matches", l.id) || (i.status === "connected" && refers(m, "connections")) });
      }
      for (const q of l.followups || []) out.push({ key: `q:${l.id}:${q.question_id}`, label: "questions", of: m => of(m) || refers(m, "questions", l.id), html: () => q.question_id === "broaden" ? broadenHtml(l) : questionCard(l, q) });
    }
    if (!held && (l.offers || []).length) out.push({ key: "offers:" + l.id, label: low(titleOf(l)), of, html: () => offersHtml(l) });
    if (!held && (l.show_requests || []).length) out.push({ key: "show:" + l.id, label: low(titleOf(l)), of, html: () => showRequestsHtml(l) });
  }
  if (P && P.asking) out.push({ key: "ask", label: "opportunities", of: m => m.from === "agent" && !!m.ask, html: askHtml });
  if (tab.opportunities) for (const o of P.opportunities || []) {
    if (!hide().includes("opportunities") || asked("opportunity", o.id) || asked("opportunities"))
      out.push({ key: "opp:" + o.id, label: "opportunities", of: m => refers(m, "opportunity", o.id) || refers(m, "opportunities"), html: () => opportunityCard(o) });
  }
  // Their own public badge applications, each once the agent put its card here (a fixed kind and a ref of their own), or
  // all of them when it showed their badges. One that is over is never among them: it is deleted from their view at
  // once, the agent's reply saying why (and offering any narrower badges as buttons on that reply: choiceButtons).
  for (const b of ((P && P.badges) || {}).applications || []) if (asked("badge_application", b.ref) || asked("badges"))
    out.push({ key: "bapp:" + b.ref, label: "badge", labels: "badges", of: m => refers(m, "badge_application", b.ref) || refers(m, "badges"), html: () => badgeAppCard(b) });
  if (P && P.suggestion && tab.suggestions !== false && !P.offered_suggestion) out.push({ key: "suggest", label: "suggestion", of: () => false, html: suggestionCard });
  // What the agent shows only when asked: the profile, the listings, receipts and settings, each its own card, named.
  const titled = (kind, html) => () => `<div role="group" aria-label="${esc(PAGE_TITLES[kind])}"><p class="caption tertiary chat-card-title">${esc(PAGE_TITLES[kind])}</p>${html()}</div>`;
  for (const [kind, html] of [["profile", titled("profile", profileCard)], ["listings", () => listingsCard(inOverview)], ["receipts", titled("receipts", () => pageHtml("receipts"))], ["settings", titled("settings", () => pageHtml("settings"))]])
    if (asked(kind)) out.push({ key: kind, label: kind === "listings" ? "your listings" : low(PAGE_TITLES[kind]), of: m => refers(m, kind), html });
  return out;
}
// Their main profile in the chat, editable as on the Profile page (hidden items in the fixed look).
const profileCard = () => `<div class="card md main-profile">${mainProfileHtml()}</div>`;
// Every listing with its status and what waits on them; Open unfolds its own card right here, already open (its
// Close folds it back to its row). A listing with no profile yet has nothing to open. inOverview(id): whether that
// listing is drawn here (a newer reply naming it draws it there instead, and its row stays a row).
function listingsCard(inOverview) {
  inOverview = inOverview || (() => false);
  const rows = listings().map(l => inOverview(l.id) ? chatListingCard(l)
    : `<div class="row listings-row"><div class="grow"><span class="heading-s">${esc(titleOf(l))}</span><div class="caption secondary">${esc(summary(l))}${questionsOf(l).length ? `, ${questionsOf(l).length} question${questionsOf(l).length === 1 ? "" : "s"}` : ""}</div></div>
      ${statusBadge(l)}${hasProfile(l) && !ui.chatPicked[l.id] ? `<button class="btn ghost sm" id="lc-open-${esc(l.id)}" aria-expanded="false" data-act="lc-open" data-lid="${esc(l.id)}">Open</button>` : ""}</div>`);
  return `<div class="card md listings-card" role="group" aria-label="Your listings">${rows.join("") || `<p class="body-s secondary" style="margin:0">No listings yet.</p>`}</div>`;
}
const chatItemHtml = it => `<div class="chat-item" data-chat-item="${esc(it.key)}">${it.html()}</div>`;
const askHtml = () => `<div class="row"><button class="btn secondary sm" id="ask-yes" data-act="opp-ask" data-yes="1">Yes, show me</button><button class="btn ghost sm" id="ask-no" data-act="opp-ask" data-yes="0">No thanks</button></div>`;
const suggestionCard = () => `<div class="card sm intro"><p class="body-s" style="margin:0">${esc(cap(P.suggestion.seeking))} is wanted in ${esc(P.suggestion.city)}.</p>
    <div class="row" style="margin-top: var(--space-3)"><button class="btn secondary sm" id="suggest-start" data-act="suggest">Start a listing</button><button class="btn ghost sm" id="suggest-no" data-act="suggest-dismiss">Dismiss</button></div></div>`;
// An opportunity card: who, what they're looking for, and what they'd like that your info lacks, asked
// right here from the choices their own listing shows; once picked, Interested is a direct match.
function oppAsks(o) {
  const f = (o.view && o.view.fields) || {};
  return (o.missing || []).map(label => {
    const key = Object.keys(f).find(k => /^(them|both):/.test(k) && k.split(":").slice(1).join(":").toLowerCase() === String(label).toLowerCase());
    const v = key ? f[key] : null;
    const opts = [].concat(isDetail(v) ? v.values || [] : v == null ? [] : v).filter(x => typeof x === "string");
    return { label, name: key ? key.split(":").slice(1).join(":") : String(label).toLowerCase(), opts };
  });
}
// A public badge application of theirs (badges.py, "Applying"): the badge's name, its proof in fixed words, and its state:
// waiting for the badge to open, send your proof (what to send said first, the same for everyone: a photo only where a
// document shows it, a register or license number only where a register does, a link where a profile does; never answer
// fields, as every public badge is verified and answers to questions are no proof; held only until Belong's proof check
// decides, and when it was sent back, why, before sending again), being checked, or held (with Leave, and how it was
// proven). One that is over has no card: it is deleted from their view at once.
// Withdraw and Leave ask first, then a destructive button does it. Never a count, never who else asked. A badge with its
// own words (its line of what to send, its checklist of what the proof must show) shows those, never generic ones; what a
// refused proof didn't show is said in its checklist's own words.
// What each kind of proof is, in plain words (badges.KIND_SEND, the same words): said while the badge isn't open yet.
const PROOF_WORDS = {identity_document: "a clear photo of your passport, national identity card or driving license",
  email_code: "a code sent to your organization's mail",
  public_register: "your registration or license number as it appears on your license, so it can be checked with whoever issued it",
  issuer_confirms: "a photo of the certificate, card or letter that grants it",
  profile_code: "a code on your profile at a site that shows it"};
// How a held badge was verified, by kind (badges.PROVEN_KIND, the same words): only where its row has no line of its own.
const VERIFIED_WORDS = {identity_document: "an identity document", email_code: "a code sent to an organization's mail",
  public_register: "a public register", issuer_confirms: "a letter, certificate or card from whoever grants it",
  profile_code: "a code on a public profile"};
// How long a held badge lasts, when it lapses: plain and short, nothing when it never does.
const LAPSE_LINE = "You'll renew it when your proof expires, or after a year.";
// Why it waits for proof again (badges.AGAIN), each followed by what to send.
const AGAIN_WORDS = {not_shown: "That proof didn't clearly show you hold this badge. Please send one that does.",
  unreadable: "That proof couldn't be read. Please send a clearer one.",
  wrong_kind: "That isn't a kind of proof this badge accepts. Please send one that is.",
  expired: "That proof has expired. Please send one that's still current.",
  names_differ: "The name on your ID doesn't match the name on your other document. Please send photos where they match.",
  page_unreachable: "Belong couldn't open that page. Please send the link again once the page is public.",
  code_missing: "Your code wasn't on that page. Please send the link again once your code is on your profile.",
  badge_changed: "Belong changed what this badge asks for. Please send what its card asks for."};
// Why it waits for proof again when the check named which part of what was sent it was about (badges.AGAIN_PART,
// the same fixed words, by code and part), in place of AGAIN_WORDS' own line.
const AGAIN_PART_WORDS = {"not_shown:document": "The document you sent didn't clearly show you hold this badge. Please send one that does.",
  "not_shown:id": "The photo of your ID didn't clearly show it. Please send one that does.",
  "not_shown:number": "Belong couldn't find that number in the register. Please send it exactly as the register shows it.",
  "not_shown:profile": "Your profile didn't clearly show you hold this badge. Please send one that does.",
  "unreadable:document": "The photo of your document couldn't be read. Please send a clearer one.",
  "unreadable:id": "The photo of your ID couldn't be read. Please send a clearer one.",
  "unreadable:number": "That number couldn't be read. Please send it exactly as the register shows it.",
  "unreadable:profile": "Your profile page couldn't be read. Please send a link to a page that can be.",
  "wrong_kind:document": "The document you sent isn't the kind this badge needs. Please send one that is.",
  "wrong_kind:id": "What you sent as your ID isn't an official identity document. Please send one that is.",
  "wrong_kind:number": "That number isn't the kind this badge needs. Please send one that is.",
  "wrong_kind:profile": "That profile isn't on a site that shows this badge. Please send one that is.",
  "expired:document": "The document you sent has expired. Please send one that's still current.",
  "expired:id": "Your ID has expired. Please send one that's still current.",
  "expired:number": "The registration for that number has expired. Please send one that's still current.",
  "expired:profile": "Your profile shows it has expired. Please send one that shows it's still current."};
// A check that gave no verdict yet is tried again soon (badges.CHECK_LATE).
const CHECK_LATE = "Checking is taking longer than usual. Belong will keep trying.";
const BADGE_OFF = "Turned off: you keep it, but it isn't on your profile.";  // badges.ACTIVE_OFF
const PHOTO_KINDS = ["identity_document", "issuer_confirms"];
// A badge whose two document kinds Belong's review chose to need together (badges.two_slots): the credential document's
// photo and an identity document's, each in a slot of its own. Kinds needed together are said with "and", any one with
// "or" (badges.proof_line, proven_line).
const twoPhotos = (kinds, together) => !!together && kinds.includes("identity_document") && kinds.includes("issuer_confirms");
const joined = (words, together, alone) => together && words.length > 1 ? `${words.slice(0, -1).join(", ")} and ${words[words.length - 1]}` : words.join(alone);
const NEEDS_AI = "Checking proof needs Belong's AI, which isn't on here.";
const ID_BY_CHECK = "Your ID check covers your ID.";
// A country's name in English from its ISO 3166-1 alpha-2 code (the browser's own list), or "" when it has none (a
// code it doesn't know, or one it names only as the unknown region, ZZ's own name).
const REGIONS = (() => { try { return new Intl.DisplayNames(["en"], { type: "region" }); } catch (e) { return null; } })();
function regionName(code) {
  if (!REGIONS || typeof code !== "string" || !/^[A-Z]{2}$/.test(code)) return "";
  try { const n = REGIONS.of(code); return n && n !== code && n !== REGIONS.of("ZZ") ? n : ""; } catch (e) { return ""; }
}
const APP_PILLS = {waiting: ["", "Waiting"], proof: ["", "Send proof"], checking: ["ai", "Being checked"], held: ["success", "Owned"]};
// Where they hold a badge (badges.py, "Where an applicant holds the badge"): asked first on its card, a country and,
// only where that country grants it region by region, a region from the list Belong's research gave. Theirs alone.
const PLACE_LOOKING = "Looking up how it's verified there.";
const PLACE_NO = "Belong found that this badge isn't granted there. Pick another place if you hold it somewhere else.";
function placeHtml(b, id) {
  const place = b.place && typeof b.place.country === "string" ? b.place : null;
  const pick = (ui.placePick || {})[b.ref] || {};
  if (b.place_ask === "country" || ui.placeEdit === b.ref) {
    const codes = ((P.badges && P.badges.countries) || []).map(c => [c, regionName(c)]).filter(x => x[1])
      .sort((x, y) => x[1].localeCompare(y[1]));
    const chosen = pick.country || (place ? place.country : b.place_hint) || "";
    return `${b.place_state === "no" ? `<p class="body-s text-error" role="alert">${esc(PLACE_NO)}</p>` : ""}
      <label class="field-label" for="place-country-${id}">Where do you hold it?</label>
      <select class="select" id="place-country-${id}" data-on-change="place-country" data-ref="${id}"><option value="">Choose a country</option>${codes.map(([c, n]) => `<option value="${esc(c)}"${c === chosen ? " selected" : ""}>${esc(n)}</option>`).join("")}</select>
      <div class="row" style="margin-top: var(--space-3)"><button class="btn secondary sm" id="bplace-${id}" data-act="set-place" data-ref="${id}">Continue</button></div>`;
  }
  if (b.place_ask === "region" && place) {
    const regions = Array.isArray(b.regions) ? b.regions.filter(r => typeof r === "string") : [];
    return `<label class="field-label" for="place-region-${id}">Where in ${esc(regionName(place.country) || place.country)} do you hold it?</label>
      <select class="select" id="place-region-${id}" data-on-change="place-region" data-ref="${id}"><option value="">Choose one</option>${regions.map(r => `<option value="${esc(r)}"${r === pick.region ? " selected" : ""}>${esc(r)}</option>`).join("")}</select>
      <div class="row" style="margin-top: var(--space-3)"><button class="btn secondary sm" id="bplace-${id}" data-act="set-place" data-ref="${id}">Continue</button>
      <button class="btn ghost sm" id="bplace-other-${id}" data-act="place-change" data-ref="${id}">Another country</button></div>`;
  }
  if (!place) return "";
  const where = [place.region, regionName(place.country) || place.country].filter(Boolean).join(", ");
  return `<div class="row"><p class="caption secondary grow" id="bwhere-${id}">You hold it in ${esc(where)}.</p><button class="btn ghost sm" id="bplace-change-${id}" data-act="place-change" data-ref="${id}" aria-describedby="bwhere-${id}">Change</button></div>
    ${b.place_state === "looking" ? `<p class="caption text-ai" role="status">${esc(PLACE_LOOKING)}</p>` : ""}`;
}
function badgeAppCard(b) {
  const id = esc(b.ref), canCheck = !!(P.badges && P.badges.can_check);
  // Without Belong's proof checker, an application waiting for proof can't be sent any: it reads as waiting.
  const [tone, text] = b.state === "proof" && !canCheck ? APP_PILLS.waiting : APP_PILLS[b.state] || APP_PILLS.waiting;
  const kinds = b.proof ? b.proof.kinds : [], together = !!(b.proof && b.proof.together);
  // Under the name: while it waits to open, what they'll send in plain words; once held, what it means and how it was
  // verified (badges.proven_line); while proof is due, nothing generic (the badge's own line and checklist say it).
  // Then, where it lapses, when it is renewed.
  // Their own ID check stands in for a photo of their ID (badges.public_proof, TRUST.md #165): no ID slot is asked.
  const idByCheck = !!b.id_checked && kinds.includes("identity_document");
  const both = twoPhotos(kinds, together) && !idByCheck, docOnly = twoPhotos(kinds, together) && idByCheck;
  const sends = joined(kinds.map(k => PROOF_WORDS[k] || k), together, ", or ");
  const how = b.state === "waiting" ? `You'll send ${esc(sends)}.`
    : b.state === "held" ? [b.about, b.proven || `Verified by ${joined(kinds.map(k => VERIFIED_WORDS[k] || k), together, " or ")}.`]
      .filter(Boolean).map(esc).join(" ") : "";
  const lapse = b.proof && b.proof.lapses ? LAPSE_LINE : "";
  const proof = how || lapse ? `<p class="caption secondary">${[how, esc(lapse)].filter(Boolean).join(" ")}</p>` : "";
  // Withdraw or Leave: the first tap asks, then Cancel or a destructive button that does it.
  const leave = word => ui.leaveAsk === b.ref
    ? `<div class="row" style="margin-top: var(--space-3)"><button class="btn secondary sm" id="bcancel-${id}" data-act="leave-public-cancel">Cancel</button>
      <button class="btn destructive sm" id="bgo-${id}" data-act="leave-public" data-ref="${id}">${word}</button></div>`
    : `<div class="row" style="margin-top: var(--space-3)"><button class="btn ghost sm" id="bleave-${id}" data-act="leave-public-ask" data-ref="${id}">${word}</button></div>`;
  let body = "";
  if (b.state === "waiting") body = `<p class="body-s">Your application waits until the badge opens.</p>${leave("Withdraw")}`;
  else if (b.state === "checking") body = `<p class="body-s">Belong is checking your proof.</p>${b.late ? `<p class="caption secondary" role="status">${esc(CHECK_LATE)}</p>` : ""}${leave("Withdraw")}`;
  // A badge they hold is removed with a trash icon at the card's bottom right (it is an icon on their profile, not a room they
  // leave); a tap asks first, with Cancel and Remove below.
  // Its switch says whether it is on their profile (at most 3 on at once; turning on one more is refused in the server's
  // fixed words); off, it is kept but never shown or used, and the card says so. The switch is small, at the card's top
  // right, the success green of its "Owned" status while on (never coral).
  else if (b.state === "held") body = `${b.until ? `<p class="body-s">Until ${esc(b.until)}.</p>` : ""}${b.active === false ? `<p class="caption secondary">${esc(BADGE_OFF)}</p>` : ""}${ui.leaveAsk === b.ref ? leave("Remove") : ""}`;
  else if (b.state === "proof" && !canCheck) body = `<p class="body-s">${esc(NEEDS_AI)}</p>${leave("Withdraw")}`;
  else if (b.state === "proof") {
    // What it didn't show, in the badge's own checklist words (badges.missing_lines), never the check's own words.
    const missed = Array.isArray(b.missing) && b.missing.length ? [`It didn't show: ${b.missing.join("; ")}.`] : [];
    const items = Array.isArray(b.checklist) ? b.checklist : [];
    const must = items.length ? `<p class="label tertiary" id="bmust-${id}">It needs to show</p><ul class="body-s checklist" aria-labelledby="bmust-${id}">${items.map(i => `<li>${esc(i)}</li>`).join("")}</ul>` : "";
    // Where it comes from: each main country's own document or register (badges.stored_where), the same for everyone;
    // the person finds their own by eye and nothing is sent about which. A code this browser can't name is left out.
    const where = (Array.isArray(b.where) ? b.where : []).map(e => e && typeof e.proof === "string" ? [regionName(e.country), e.proof] : null)
      .filter(e => e && e[0]);
    const from = where.length ? `<p class="label tertiary" id="bfrom-${id}">Where it comes from</p><ul class="body-s checklist" aria-labelledby="bfrom-${id}">${where.map(([n, p]) => `<li><span class="where-country">${esc(n)}:</span> ${esc(p)}</li>`).join("")}</ul>` : "";
    // What proves it where they hold it (that place's research), in place of the badge's own list.
    const docs = Array.isArray(b.documents) ? b.documents.filter(x => typeof x === "string") : [];
    const papers = docs.length ? `<p class="label tertiary" id="bdocs-${id}">Documents that show it there</p><ul class="body-s checklist" aria-labelledby="bdocs-${id}">${docs.map(x => `<li>${esc(x)}</li>`).join("")}</ul>${typeof b.register === "string" && b.register ? `<p class="body-s">${esc(b.register)}</p>` : ""}` : "";
    // While the place is asked or still being looked up, the card shows only that: none of the badge's own words or
    // proof fields, which may not be what that place needs.
    const held = placeHtml(b, id), asked = b.place_ask === "country" || b.place_ask === "region" || ui.placeEdit === b.ref
      || b.place_state === "looking";
    const said = `${b.again ? `<p class="body-s text-error" role="alert">${esc([(b.again_part && AGAIN_PART_WORDS[`${b.again}:${b.again_part}`]) || AGAIN_WORDS[b.again] || AGAIN_WORDS.wrong_kind, ...missed].join(" "))}</p>` : ""}${held}${asked ? "" : `<p class="body-s">${esc(b.guide || "")}</p>${papers}${must}${from}`}`;
    const photo = kinds.some(k => PHOTO_KINDS.includes(k) && !(idByCheck && k === "identity_document")),
      register = kinds.includes("public_register");
    const byCheck = idByCheck ? `<p class="caption secondary">${esc(ID_BY_CHECK)}</p>` : "";
    // A code on a public profile: their own one-time code, where such a profile shows the badge, and the link field.
    const profile = kinds.includes("profile_code") && typeof b.code === "string";
    const sites = Array.isArray(b.sites) ? b.sites.filter(x => typeof x === "string") : [];
    const profileSlot = profile ? `<p class="label tertiary" id="bcode-${id}" style="margin-top: var(--space-3)">Your code</p>
      <div class="row"><code class="body-s grow" id="bcodev-${id}">${esc(b.code)}</code><button class="btn ghost sm" id="bcopy-${id}" data-act="copy-code" data-ref="${id}" aria-describedby="bcode-${id}">Copy</button></div>
      ${sites.length ? `<p class="label tertiary" id="bsites-${id}">Put it on your profile at</p><ul class="body-s checklist" aria-labelledby="bsites-${id}">${sites.map(x => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}
      <label class="field-label" for="proof-link-${id}">Link to your profile</label>
      <input class="input" id="proof-link-${id}" type="url" inputmode="url" maxlength="300" placeholder="https://" value="${esc((ui.proofLink || {})[b.ref] || "")}" data-on-input="proof-link" data-ref="${id}">` : "";
    const added = !!(ui.proofPhoto || {})[b.ref];
    const idAdded = !!(ui.proofIdPhoto || {})[b.ref];
    // Two photos: the document's own, then the ID's (held on this page only until sent, never shown back).
    const idSlot = both ? `<p class="field-label" id="proof-id-l-${id}" style="margin-top: var(--space-3)">Your ID</p>
      ${filePick(`proof-id-${id}`, "proof-id-photo", id, idAdded)}` : "";
    const fields = `${byCheck}${photo ? `<p class="field-label" id="proof-file-l-${id}">${both || docOnly ? "The document that grants it" : "Photo of your proof"}</p>
      ${filePick(`proof-file-${id}`, "proof-photo", id, added)}${idSlot}` : ""}
      ${register ? `<label class="field-label" for="proof-text-${id}"${photo ? ` style="margin-top: var(--space-3)"` : ""}>Register or license number</label>
      <input class="input" id="proof-text-${id}" maxlength="40" value="${esc((ui.proofText || {})[b.ref] || "")}" data-on-input="proof-text" data-ref="${id}">` : ""}${profileSlot}`;
    const send = `<div class="row" style="margin-top: var(--space-3)"><button class="btn secondary sm" id="bproof-${id}" data-act="send-proof" data-ref="${id}">Send proof</button></div>`;
    // Where they hold it comes first: nothing to send until it is said.
    body = asked ? `${said}${leave("Withdraw")}` : `${said}${fields}${send}${leave("Withdraw")}`;
  }
  const trash = b.state === "held" && ui.leaveAsk !== b.ref ? `<button class="btn ghost sm icon-only" id="bleave-${id}" data-act="leave-public-ask" data-ref="${id}" aria-label="Remove badge" title="Remove badge">${TRASH}</button>` : "";
  const shown = b.state === "held" ? `<input type="checkbox" class="switch sm live" id="bactive-${id}" ${b.active !== false ? "checked" : ""} data-on-change="badge-active" data-ref="${id}" aria-label="Shown on your profile" title="Shown on your profile">` : "";
  return `<div class="card sm intro"><div class="row badge-head">${badge(tone, text)}${shown}</div><h3 class="heading-m" style="margin: var(--space-3) 0">${esc(b.name)}</h3>${proof}${body}${trash ? `<div class="row" style="justify-content: flex-end; margin-top: var(--space-2)">${trash}</div>` : ""}</div>`;
}
// A photo field in the page's own words: the browser's own file field is kept out of sight (it would say no file is
// chosen again after every redraw), a button that opens it, and "Photo added." once one is held on this page.
function filePick(fid, act, ref, added) {
  return `<div class="row file-pick"><input class="sr-only" type="file" id="${fid}" accept="image/jpeg,image/png,image/webp" data-on-change="${act}" data-ref="${ref}" aria-labelledby="${fid.replace(/-(?=[^-]*$)/, "-l-")} ${fid}-b">
    <label class="btn secondary sm" id="${fid}-b" for="${fid}">${added ? "Change photo" : "Choose photo"}</label>${added ? `<span class="caption secondary" role="status">Photo added.</span>` : ""}</div>`;
}
// A proof photo, made smaller and saved again as a JPEG on this page before it is sent (so it is never more than it
// needs to be, and carries none of the file's own data, such as where it was taken). In this page's memory only.
function shrinkPhoto(file) {
  return new Promise(resolve => {
    if (!file || !/^image\//.test(file.type)) return resolve(null);
    // Read as a data: URL, which the page's image policy (img-src 'self' data:) allows; a blob: URL would be refused.
    const reader = new FileReader(), img = new Image();
    img.onload = () => {
      const k = Math.min(1, 1600 / Math.max(img.width, img.height)), c = document.createElement("canvas");
      c.width = Math.max(1, Math.round(img.width * k)); c.height = Math.max(1, Math.round(img.height * k));
      c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
      resolve(c.toDataURL("image/jpeg", 0.85));
    };
    img.onerror = () => resolve(null);
    reader.onload = () => { img.src = String(reader.result || ""); };
    reader.onerror = () => resolve(null);
    reader.readAsDataURL(file);
  });
}
async function sendProof(ref) {
  const b = (((P && P.badges) || {}).applications || []).find(a => a.ref === ref);
  const photo = (ui.proofPhoto || {})[ref] || null, text = ((ui.proofText || {})[ref] || "").trim() || null;
  const kinds = (b && b.proof && b.proof.kinds) || [], idByCheck = !!b && !!b.id_checked && kinds.includes("identity_document");
  const both = !!b && !!b.proof && twoPhotos(kinds, b.proof.together) && !idByCheck, idPhoto = both ? (ui.proofIdPhoto || {})[ref] || null : null;
  // With their ID check standing in for their ID, a badge an ID alone proves needs nothing more sent.
  const byCheckAlone = idByCheck && (!(b.proof && b.proof.together) || kinds.length === 1);
  const link = ((ui.proofLink || {})[ref] || "").trim() || null;
  if (both && !(photo && idPhoto)) { toast("Add both photos first."); return; }
  if (!photo && !text && !link && !byCheckAlone) { toast("Add your proof first."); return; }
  if (!transport.proof) { toast("Proof is sent from your own account."); return; }
  const mine = epoch;
  pending++; lastInput = now();
  try {
    const out = await transport.proof({ ref, photo, ...(both ? { id_photo: idPhoto } : {}), text, ...(link ? { link } : {}) });
    if (mine !== epoch) return;
    if (out && out.error && !out.held) { toast(out.error); return; }
    if (ui.proofPhoto) delete ui.proofPhoto[ref]; if (ui.proofIdPhoto) delete ui.proofIdPhoto[ref]; if (ui.proofText) delete ui.proofText[ref]; if (ui.proofLink) delete ui.proofLink[ref];
    if (out && out.held) { heldView(); return; }  // the proof went; the next read brings the view
    tookAction(out); take(out);
  } catch (e) { if (mine === epoch) toast("Belong couldn't be reached. Try again."); }
  finally { if (mine === epoch) { pending--; afterChange(); } }
}
function opportunityCard(o) {
  ui.oppSeen[o.id] = true;   // on their screen now: no longer a notification (notifications)
  const f = (o.view && o.view.fields) || {}, { facts, wishes } = matchFacts(f, false), id = esc(o.id);
  const picks = ui.oppPicks[o.id] || {}, asks = oppAsks(o), ready = asks.every(a => picks[a.name]);
  return `<div class="card sm intro opp-card"><div class="row"><h3 class="heading-l grow">${esc(f.first_name || "Someone")}</h3></div>
    ${hasValue(f.seeking) && !isDetail(f.seeking) ? `<p class="body-s secondary" style="margin: var(--space-2) 0 0">Looking for ${esc(val(f.seeking))}</p>` : ""}
    ${facts.length ? `<div style="margin-top: var(--space-3)">${facts.map(x => `<span class="tag">${esc(x.text)}</span>`).join("")}</div>` : ""}
    ${wishes.length ? `<p class="caption secondary" style="margin: var(--space-3) 0 var(--space-1)">What they'd like</p><div>${wishes.map(x => `<span class="tag">${esc(x.text)}</span>`).join("")}</div>` : ""}
    ${o.view && o.view.reason ? `<p class="reason">${esc(o.view.reason)}</p>` : ""}
    ${asks.map((a, k) => `<div style="margin-top: var(--space-3)"><p class="caption secondary" style="margin: 0 0 var(--space-1)">Your ${esc(low(a.label))}? (shown)</p>
      <div role="group" aria-label="Your ${esc(low(a.label))}, shown">${a.opts.map((v, n) => `<button class="tag${picks[a.name] === v ? " on" : ""}" aria-pressed="${picks[a.name] === v}" id="opp-pick-${id}-${k}-${n}" data-act="opp-pick" data-id="${id}" data-k="${k}" data-n="${n}">${esc(v)}</button>`).join("")}</div></div>`).join("")}
    <div class="row" style="margin-top: var(--space-4)"><button class="btn secondary sm" id="opp-take-${id}" data-act="opp-take" data-id="${id}" ${ready ? "" : "disabled"}>Interested</button><button class="btn ghost sm" id="opp-no-${id}" data-act="opp-dismiss" data-id="${id}">Not interested</button></div></div>`;
}
// The page opens on this (the owner's choice): one chat with the person's agent, full screen on every layout, the menu
// (with the dashboard) in its top bar. Profile, Settings and Receipts open over it.
function chatHtml() {
  const desk = isDesk(), look = CHAT_STYLES.find(([k]) => k === chatStyle);
  const top = desk ? "" : `<header class="chat-top"><button class="logo-home" id="logo-home" aria-label="Back to the chat" title="Chat" data-act="logo-home">${WORDMARK}</button><span class="grow"></span>
    <span style="position: relative"><button class="menu-btn" id="menu-btn" aria-expanded="${ui.menu}" aria-haspopup="menu" aria-label="Menu" data-act="menu-toggle"><span></span><span></span><span></span></button>${menuHtml(false)}</span></header>`;
  const body = ui.page
    ? `<div class="chat-col chat-page" data-scroll="chat-page"><div class="group-head"><button class="btn ghost sm" id="page-back" aria-label="Back" data-act="page-back"><span class="back-chev" aria-hidden="true"></span></button>
        <h2 class="heading-s" id="h-page" tabindex="-1">${PAGE_TITLES[ui.page] || ""}</h2></div>${pageHtml(ui.page)}</div>`
    : `<div class="chat-col"><div class="chat-pane" role="log" aria-live="polite" aria-label="Your agent" data-scroll="log-main" data-log>${conciergeBubbles()}</div>
        ${composerHtml("main", "Message", mainHeld())}</div>${sideOn() ? sideHtml() || promptsHtml() : ""}`;
  const chat = `<div class="chat-app cs-${look[0]}${look[2] ? " " + look[2] : ""}">${top}<main class="chat-main" id="chat-main">${body}</main></div>`;
  return (desk ? `<div class="desk-shell">${appRail()}${chat}</div>` : chat) + dialogHtml();
}
function phoneHtml() {
  const Ph = ui.phone, scr = Ph.screen;
  if (scr === "chat") {
    if (Ph.chat === "main") {
      const ctx = cContext();
      const head = `<div class="thread-head"><button class="btn ghost sm back" id="back-btn" aria-label="Back" data-act="phone-back"><span class="back-chev" aria-hidden="true"></span></button>${agentAvatar(true)}
        <div class="grow"><span class="heading-s text-ai">Concierge</span>${ui.drafting ? `<span class="caption secondary">Your profile appears once the Concierge knows what you're looking for and where.</span>` : ctx ? `<span class="caption secondary">Looking at ${esc(ctx.label)}</span>` : ""}</div></div>`;
      return `<div class="phone-app"><div class="pscreen flush" data-pane="phone"><div class="thread concierge">${head}<div class="chat-pane" role="log" aria-live="polite" aria-label="Concierge" data-scroll="log-main" data-log>${conciergeBubbles()}</div>${composerHtml("main", placeholderFor(ctx), mainHeld())}</div></div>${dialogHtml()}</div>`;
    }
    const i = F(Ph.chat);
    if (i) return `<div class="phone-app"><div class="pscreen flush" data-pane="phone">${threadHtml(i, "phone")}</div>${dialogHtml()}</div>`;
    ui.phone = { screen: "belong" };
    return phoneHtml();
  }
  const onTab = scr === "belong" || scr === "found";
  const mainDot = conciergeUnread() > 0;
  const top = `<div class="ptop">${WORDMARK}${onTab ? "" : `<button class="home-btn" id="home-btn" aria-label="Home" title="Home" data-act="phone-go" data-screen="belong">${HOUSE}</button>`}
    <button class="home-btn" id="agent-btn" aria-label="Concierge" title="Concierge" data-act="open-concierge">${CHAT}${mainDot ? '<span class="dot" aria-label="new message"></span>' : ""}</button>
    <span style="position: relative"><button class="menu-btn" id="menu-btn" aria-expanded="${ui.menu}" aria-haspopup="menu" aria-label="Menu" data-act="menu-toggle"><span></span><span></span><span></span></button>${menuHtml(false)}</span></div>`;
  let body = "";
  if (scr === "belong") {
    // Every begun draft too: this screen and its chat are never up together, so none is ever only in a closed chat.
    const ls = listings().filter(onList).sort((a, b) => b.n - a.n);
    body = `<div class="list-head"><h2 class="heading-m grow" id="h-phone" tabindex="-1">Your listings</h2><button class="btn secondary sm" data-primary id="p-new" data-act="new-listing">New listing</button></div>
      <div class="stack">${ls.map(phoneCard).join("") || `<p class="empty-line">No listings yet</p>`}</div>${suggestionLine("")}`;
  } else if (scr === "found") {
    const fs = foundAll().slice().sort(foundOrder);
    body = `<div class="list-head"><h2 class="heading-m grow" id="h-phone" tabindex="-1">Found</h2></div><div class="stack" id="found-list">${fs.map(i => { const lt = threadOf(i).slice(-1)[0];
      return `<button class="found-card" id="fc-${esc(i.intro_id)}" data-act="open-chat" data-id="${esc(i.intro_id)}">${avatar(nameOf(i))}
        <span class="grow"><span class="heading-s">${esc(nameOf(i))}</span><span class="caption secondary">for ${esc(low(titleOf(i.listing)))}</span><span class="caption secondary msg-preview">${esc(lt ? (lt.mine ? "You: " : "") + lt.text : "You both said yes")}</span></span>
        ${foundDot(i) ? '<span class="unread-dot" aria-label="new messages"></span>' : ""}</button>`; }).join("") || `<p class="empty-line">No one yet</p>`}</div>`;
  } else if (scr === "listing") {
    const l = L(Ph.lid);
    if (!l || !hasProfile(l)) { ui.phone = { screen: "belong" }; return phoneHtml(); }
    const top2 = `<div class="listing-title-row"><h2 class="heading-m" id="h-phone" tabindex="-1">${esc(titleOf(l))}</h2>${statusBadge(l)}
      <button class="gear" id="gear-btn" aria-expanded="${ui.gear}" aria-label="Settings for ${esc(l.title)}" title="Settings" data-act="gear">${GEAR}</button>${gearPop(l)}</div>`;
    const lastAgent = conciergeLog().slice().reverse().find(m => m.from === "agent");
    body = `${listingProfileHtml(l, top2)}${statusOf(l) !== "draft" ? `<div class="p-matches" style="margin-top: var(--space-4)">${matchesHtml(l, "p")}</div>` : ""}
      <div class="peek-wrap"><button class="peek-bar" id="peek-${esc(l.id)}" data-act="open-concierge" aria-label="Open the Concierge">
        <span class="row"><span class="eyebrow grow" style="color: var(--text-ai)">Concierge</span>${mainDot ? '<span class="unread-dot" aria-hidden="true"></span>' : ""}<span class="chevron" aria-hidden="true" style="transform: rotate(-135deg); margin-top: 4px"></span></span>
        ${updating() ? `<span class="bubble agent working">Updating your profile</span>` : lastAgent ? `<span class="bubble agent">${esc(lastAgent.text)}</span>` : ""}</button></div>`;
  } else if (scr === "page") {
    body = `<h2 class="heading-s page-title" id="h-phone" tabindex="-1">${PAGE_TITLES[Ph.page] || ""}</h2>${pageHtml(Ph.page)}`;
  }
  const tabs = onTab ? `<nav class="tabbar" aria-label="Main">${[["belong", "Belong.", beltCount() > 0], ["found", "Found.", foundCount() > 0]].map(([id, label, dot]) =>
    `<button id="tab-${id}" class="${scr === id ? "on" : ""}" aria-current="${scr === id ? "page" : "false"}" data-act="phone-go" data-screen="${id}"><span class="tab-label">${label}${dot ? '<span class="dot" aria-label="needs you"></span>' : ""}</span></button>`).join("")}</nav>` : "";
  return `<div class="phone-app">${top}<div class="pscreen${scr === "listing" ? " with-peek" : ""}" data-pane="phone" data-scroll="phone-${scr}">${body}</div>${tabs}${dialogHtml()}</div>`;
}
function phoneCard(l) {
  const n = shownIntros(l).length, open = ui.openMatches[l.id] !== undefined ? ui.openMatches[l.id] : pendingOf(l) > 0;
  return `<div class="card md listing-card${statusOf(l) === "paused" ? " paused" : ""}">
    <button class="listing-open" id="lc-${esc(l.id)}" ${hasProfile(l) ? `data-act="phone-go" data-screen="listing"` : `data-act="continue-draft"`} data-lid="${esc(l.id)}" aria-label="Open ${esc(titleOf(l))}">
      <span class="row"><span class="heading-m grow">${esc(titleOf(l))}</span>${statusBadge(l)}</span>
      <span class="row" style="margin-top: var(--space-1)"><span class="caption secondary grow">${esc(summary(l))}</span><span class="caption text-accent">Edit</span></span></button>
    ${statusOf(l) !== "draft" && n ? `<details class="matches" ${open ? "open" : ""} data-lid="${esc(l.id)}"><summary id="ms-${esc(l.id)}">Matches (${n})</summary>
      <div class="stack" style="margin-top: var(--space-3)">${shownIntros(l).map(i => introCard(l, i, "p")).join("")}</div></details>` : ""}</div>`;
}

// ---------- render ----------
const logCounts = {};
let renderHeld = false, filePicking = false;
// A file field's picker opened (a tap on it): redraws wait until a file is picked (its change), it is cancelled, or the
// page has its focus back without one, so the field the picked photo lands on is still the one on the page.
function filePickDone() { if (!filePicking) return; filePicking = false; if (renderHeld) render(); }
function render() {
  const app = $("app");
  if (!app) return;
  if (!P) { app.innerHTML = `<div class="loading" role="status">Loading</div>`; return; }
  const ae = document.activeElement;
  // A drop-down list in use (its list may be open) is never replaced under the person: the redraw waits until they
  // pick or leave it (renderHeld, run on focusout), so the list neither closes nor jumps while they scroll it.
  if (ae && ae.tagName === "SELECT" && app.contains && app.contains(ae) && !ui.focusNext) { renderHeld = true; return; }
  // Nor is a file field whose picker is open: the photo they pick must land on the field still on the page.
  if (filePicking) { renderHeld = true; return; }
  renderHeld = false;
  const fid = ae && ae.id && app.contains && app.contains(ae) ? ae.id : null;
  // A tap on a card in the chat that takes the card (or its buttons) away hands focus to the chat's composer, never to
  // the page itself.
  const inCard = !!(ae && app.contains && app.contains(ae) && ae.closest && ae.closest(".chat-item, .chat-card"));
  // So does a suggestion or a notification the side panel has taken the place of (promptsHtml).
  const inPrompts = !!(ae && app.contains && app.contains(ae) && ae.closest && ae.closest("#chat-aside, #chat-notes"));
  let sel = null;
  if (fid && (ae.tagName === "INPUT" || ae.tagName === "TEXTAREA")) { try { sel = [ae.selectionStart, ae.selectionEnd]; } catch (e) { sel = null; } }
  const scrolls = {};
  if (app.querySelectorAll) app.querySelectorAll("[data-scroll]").forEach(el => { scrolls[el.dataset.scroll] = { top: el.scrollTop, bottom: el.scrollHeight - el.scrollTop - el.clientHeight < 24 }; });
  if (!ui.drafting && (!ui.selected || !L(ui.selected) || !hasProfile(L(ui.selected)))) { const v = visibleListings().filter(hasProfile); ui.selected = v.length ? v[0].id : null; }
  if (conciergeVisible()) ui.cSeen = agentLines();
  // A chat is read only while it is on screen: never while the tab is hidden (back on it, the redraw marks it read).
  const away = typeof document.hidden === "boolean" && document.hidden;
  if (!away && isDesk() && ui.nav === "found" && !ui.page) markSeen(ui.thread && F(ui.thread));
  if (!away && !isDesk() && ui.phone.screen === "chat") markSeen(F(ui.phone.chat));
  if (!away && POP) markSeen(F(POP));
  if (logObserver) logObserver.disconnect();   // (the logs about to be replaced; keepBottom watches the new ones)
  app.innerHTML = POP ? popHtml() : chatFirst() ? chatHtml() : isDesk() ? deskHtml() : phoneHtml();
  // A chat on screen in its card in the main chat is read, as one open on Found is.
  if (!away && chatFirst() && app.querySelectorAll) app.querySelectorAll("[data-chat-thread]").forEach(el => markSeen(F(el.dataset.chatThread)));
  applyWidths();
  if (app.querySelectorAll) app.querySelectorAll("[data-scroll]").forEach(el => {
    const k = el.dataset.scroll, was = scrolls[k];
    if (ui.resetScroll === k) { el.scrollTop = 0; return; }
    if (el.hasAttribute && el.hasAttribute("data-log")) {
      // Something new pulls the log down only for someone already at its end, or for their own message just sent:
      // someone reading further up stays where they are.
      const n = el.childElementCount, grew = was && n > (logCounts[k] || 0); logCounts[k] = n;
      el.scrollTop = !was || was.bottom || (grew && ui.toBottom) ? el.scrollHeight : was.top; keepBottom(el);
    } else if (was) el.scrollTop = was.top;
  });
  ui.resetScroll = null; ui.justShown = null; ui.toBottom = false;
  let target = ui.focusNext ? $(ui.focusNext) : fid ? $(fid) : null;
  if (!target && !ui.focusNext && (inCard || inPrompts) && chatFirst() && !ui.page) target = $("comp-main");
  ui.focusNext = null;
  if (target && target.focus) {
    target.focus({ preventScroll: true });
    // The caret at the end of what was just put in the box wins over where it was (a click that left focus there).
    if (ui.caretEnd) { try { const n = target.value.length; target.setSelectionRange(n, n); } catch (e) { /* not a text field */ } }
    else if (sel && target.id === fid) { try { target.setSelectionRange(sel[0], sel[1]); } catch (e) { /* not a text field */ } }
  }
  ui.caretEnd = false;
  applyPrimary();
  markInflight();
  if (window.BelongTour && window.BelongTour.afterRender) window.BelongTour.afterRender();
}
const logObserver = typeof ResizeObserver === "function" ? new ResizeObserver(entries => entries.forEach(e => { const el = e.target; if (el.dataset.atBottom === "1") el.scrollTop = el.scrollHeight; })) : null;
function keepBottom(el) {
  const mark = () => { el.dataset.atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 24 ? "1" : "0"; };
  mark(); if (el.addEventListener) el.addEventListener("scroll", mark, { passive: true }); if (logObserver) logObserver.observe(el);
}
// One coral button per screen: the first primary action in the focused pane (on the phone, the screen).
function applyPrimary() {
  if (!document.querySelectorAll) return;
  document.querySelectorAll("[data-primary]").forEach(b => b.classList.add("secondary"));
  if (tourOn) return;  // the tour's own controls carry the screen's one coral button
  const scope = isDesk() ? document.querySelector(`[data-pane="${ui.focusPane}"]`) : document.querySelector('[data-pane="phone"]');
  if (!scope) return;
  const pick = Array.from(scope.querySelectorAll("[data-primary]")).find(b => !b.disabled && b.getClientRects().length);
  if (pick) pick.classList.remove("secondary");
}
function fitWidths() {
  const w = Object.assign({}, layout.widths), c = layout.collapsed;
  const keys = ui.nav === "found" && !ui.page ? ["listings", "person"] : ui.page ? ["listings"] : ["listings", "profile"];
  const avail = Math.min(window.innerWidth || 1440, 1920) - 44 - 16;
  let over = keys.reduce((s, k) => s + (c[k] ? 44 : w[k]), 0) + 320 - avail;
  for (const [k, min] of [["person", 240], ["profile", 300], ["listings", 220]]) {
    if (over <= 0) break;
    if (!keys.includes(k) || c[k]) continue;
    const cut = Math.min(over, w[k] - min);
    if (cut > 0) { w[k] -= cut; over -= cut; }
  }
  return { w, keys };
}
function applyWidths() {
  if (!isDesk()) return;
  const { w, keys } = fitWidths();
  for (const k of keys) {
    const el = $("pane-" + k);
    if (el && el.style && !layout.collapsed[k]) el.style.width = w[k] + "px";
    const sp = $("sep-" + k);
    if (sp && sp.setAttribute) sp.setAttribute("aria-valuenow", layout.collapsed[k] ? 0 : w[k]);
  }
}

// ---------- actions ----------
function closeAll() { ui.menu = false; ui.gear = false; ui.gearConfirm = false; ui.reactOpen = null; ui.chatDel = null; }
function select(id) { if (begunDraft(L(id))) return continueDraft(id); ui.selected = id; ui.page = null; ui.editing = null; ui.drafting = null; ui.parked = null; closeAll(); ui.resetScroll = "listing-body"; render(); }
// Say yes: green at once, and the choice goes straight away. Not now: the card blinks red and fades, and only then does the
// choice go (and the card leave). Pressing again while that plays does nothing.
const DECLINE_MS = 1000, YES_MS = 900;
// Each card on its own (two answered in a row both play); a page put back meanwhile (the tour's checkpoints) or a switch
// to another transport (the tour left for the real account, or the other way) drops any Not now still waiting to go.
// A page closed while a Not now plays sends it on the way out (sendDeclines), so the red blink is never a choice lost.
function decide(id, yes) {
  if (ui.deciding[id]) return;
  const mine = ui.deciding[id] = { yes, at: now() }, ep = epoch;
  if (yes) ui.chatKept[id] = true;
  render();
  const clear = () => { if (ui.deciding[id] === mine) { delete ui.deciding[id]; render(); } };
  if (yes) { act("decide", { intro_id: id, yes: true }); setTimeout(clear, YES_MS); }
  else setTimeout(async () => {
    if (ui.deciding[id] !== mine || epoch !== ep) return;
    if (mine.sent) { clear(); return; }
    mine.sent = true;
    const before = cardTops();
    await act("decide", { intro_id: id, yes: false }); clear();
    slideUp(before);
  }, DECLINE_MS);
}
// The page is going away (closed, reloaded, another address): each Not now still playing goes now, kept alive past the
// page by the browser (keepalive), and only on the real account's transport.
function sendDeclines() {
  if (tourOn) return;
  for (const [id, d] of Object.entries(ui.deciding)) {
    if (d.yes || d.sent) continue;
    d.sent = true;
    transport.act("decide", { intro_id: id, yes: false }, { keepalive: true }).catch(() => {});
  }
}
// Where each match card is on screen, so that when one leaves, the ones below it slide up into its place instead of
// jumping there.
function cardTops() {
  const out = {};
  for (const el of document.querySelectorAll(".intro[data-intro]")) {
    const r = el.getBoundingClientRect && el.getBoundingClientRect();
    if (r) out[el.getAttribute("data-intro") + "|" + (el.closest && el.closest("[data-pane]") ? el.closest("[data-pane]").getAttribute("data-pane") : "")] = r.top;
  }
  return out;
}
function slideUp(before) {
  if (typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  for (const el of document.querySelectorAll(".intro[data-intro]")) {
    const key = el.getAttribute("data-intro") + "|" + (el.closest && el.closest("[data-pane]") ? el.closest("[data-pane]").getAttribute("data-pane") : "");
    const r = el.getBoundingClientRect && el.getBoundingClientRect();
    if (!r || !(key in before)) continue;
    const dy = before[key] - r.top;
    if (Math.abs(dy) < 1) continue;
    el.style.transition = "none"; el.style.transform = `translateY(${dy}px)`;
    void el.offsetHeight;   // start from there
    el.style.transition = "transform 320ms var(--ease-standard)"; el.style.transform = "";
    el.addEventListener("transitionend", () => { el.style.transition = ""; }, { once: true });
  }
}
function newListing() {
  closeAll();
  ui.drafting = { lid: null }; ui.parked = null; ui.selected = null; ui.page = null; ui.editing = null; ui.nav = "belong";
  ui.concierge.open = true;
  // the Concierge offers its help (once: pressing New listing again before answering doesn't ask twice)
  const mine = mineCount(conciergeLog()), last = ui.greets[ui.greets.length - 1];
  if (!last || last.mine !== mine) { ui.greets.push({ mine, t: now() }); setTimeout(render, GREET_MS + 20); }
  if (isDesk()) { ui.focusPane = "concierge"; ui.focusNext = "comp-main"; } else ui.phone = { screen: "chat", chat: "main", back: { screen: "belong" } };
  render();
}
function openChat(id) {
  const i = F(id); if (!i) return;
  closeAll(); ui.page = null;
  if (isDesk()) { ui.nav = "found"; ui.thread = id; ui.focusPane = "chats"; ui.focusNext = "comp-" + id; }
  else ui.phone = { screen: "chat", chat: id, back: ui.phone.screen === "chat" ? ui.phone.back : Object.assign({}, ui.phone) };
  markSeen(i); render();
}
function openConcierge() {
  closeAll(); if (!isDesk()) unpark();
  if (isDesk()) { ui.concierge.open = true; ui.focusNext = "comp-main"; }
  else ui.phone = { screen: "chat", chat: "main", back: ui.phone.screen === "chat" ? ui.phone.back : Object.assign({}, ui.phone) };
  ui.cSeen = agentLines(); render();
}
async function sendConcierge() {
  const text = (ui.drafts.main || "").trim();
  if (!text || mainHeld()) { const el = $("comp-main"); if (el && el.focus) el.focus(); return; }
  const ctx = cContext(), before = ((P && P.main_chat) || []).length;
  // (this message's own: a later one may be on its way by the time this one's answer comes, and keeps its own)
  const sending = { text, mine: mineInConcierge(), count: mineInConcierge };
  ui.drafts.main = ""; ui.filledPrompt = null; ui.cSending = sending; ui.focusNext = "comp-main"; ui.toBottom = true; render();
  const mine = epoch;
  // A detail hidden on a profile and not on the draft yet goes first, so the agent never works from a part shown that
  // they hid; if one doesn't go, the message isn't sent and comes back in the box.
  if (!await sendHides()) {
    if (mine !== epoch) return;
    if (ui.cSending === sending) ui.cSending = null;
    ui.drafts.main = joinTyped(text, ui.drafts.main); render(); return;
  }
  if (mine !== epoch) return;
  const out = await act("main_message", { text, context: ctx ? ctx.id : null }, { turn: true });
  if (mine !== epoch) return;
  if (ui.cSending === sending) ui.cSending = null;
  // A listing with no profile yet is on screen only while it is being drafted: whenever this reply started one
  // (whatever was open, nothing included), the page follows it, unless it is already drafting another.
  if (out && !chatFirst() && !(ui.drafting && ui.drafting.lid)) {
    const started = ((P && P.main_chat) || []).slice(before).flatMap(m => Array.isArray(m.listings) ? m.listings : [])
      .filter(id => { const l = L(id); return l && !hasProfile(l); });
    if (started.length) {
      if (!ui.drafting) { closeAll(); ui.page = null; ui.editing = null; ui.selected = null; ui.nav = "belong"; }
      ui.drafting = { lid: started[started.length - 1] };
    }
  }
  // Nothing typed is ever lost: a message that didn't go comes back above what was typed meanwhile, and words held aside
  // for a suggestion (fillPrompt) come back once it is sent, after anything typed meanwhile.
  // (one Belong already has, which a read brought back, went: it never comes back in the box)
  if (!out) { if (stillSending(sending)) ui.drafts.main = joinTyped(text, ui.drafts.main); }
  else if (ui.heldMain) { ui.drafts.main = joinTyped(ui.drafts.main, ui.heldMain); ui.caretEnd = true; ui.heldMain = null; }
  checkDrafting(); ui.focusNext = "comp-main"; render();
}
// Two pieces of what someone wrote, one above the other (either may be empty).
const joinTyped = (a, b) => [a, b].filter(x => x && String(x).trim()).join("\n");
async function sendThread(id) {
  const text = (ui.drafts[id] || "").trim();
  if (!text || ui.tSending[id]) return;
  ui.drafts[id] = ""; ui.tSending[id] = { text, mine: mineInThread(id), count: () => mineInThread(id) }; ui.focusNext = "comp-" + id; ui.toBottom = true; render();
  const mine = epoch;
  const ok = await act("message", { intro_id: id, text });
  if (mine !== epoch) return;
  delete ui.tSending[id];
  if (!ok) ui.drafts[id] = joinTyped(text, ui.drafts[id]);
  markSeen(F(id)); ui.focusNext = "comp-" + id; render();
}
function startEdit(lid, key) {
  const l = L(lid), f = l && l.draft && l.draft.fields.find(x => x.key === key);
  if (!f || f.locked || f.fixed) return;
  ui.editing = { lid, key, value: editorValue(f), hidden: f.visibility === "hidden" };
  ui.focusNext = "edit-input"; render();
}
function startInfoEdit(id) {
  const i = ((P && P.info) || []).find(x => `${x.key}|${x.visibility}` === id);
  if (!i) return;
  ui.editing = { lid: "me", key: id, value: (i.values || []).join(", "), hidden: i.visibility === "hidden", info: i };
  ui.focusNext = "edit-input"; render();
}
function cancelEdit() {
  const e = ui.editing; ui.editing = null;
  ui.focusNext = e ? (e.lid === "me" ? `fact-me-${e.key}` : `fact-${e.lid}-${e.key}`) : null;
  render();
  if (e && !$(ui.focusNext || "")) { const w = $(`w-${e.lid}-${e.key}`); if (w && w.focus) w.focus(); }
}
// ---------- changes held on a listing's profile until Save (TRUST.md #34) ----------
// ui.edits[lid] = { key: { value?, vis?, confirmed? } }: what the person changed on that listing's profile (a detail's
// sheet closed, the editor done) since they last saved it, any number of parts, held on this page for this visit (a
// reload or leaving the page asks first: beforeunload) and drawn at once as edited: everything that reads the draft
// (canSave, the checklist, the agent's questions, the words and facts) reads it as edited (applyEdits). Save changes, or
// Start matching for a draft, sends them all in one save (save_profile: one Warden-checked update that carries their
// agent's bringing the other parts in line); Discard changes lets them go. Two never wait: a detail they hide goes onto
// the draft at once (sendHides, and again before each message to the agent), so nothing else that reads or makes live
// the draft has it shown; and a change of the kind of match is kept on its own (keepKinds), so the new kind's details are
// on screen before they save. A shown choice waits for Save with the rest.
const serverDrafts = new WeakMap();   // each listing's draft as Belong last sent it
const savedDraft = l => serverDrafts.has(l) ? serverDrafts.get(l) : l.draft;
const hasEdits = l => !!(l && savedDraft(l) && Object.keys(ui.edits[l.id] || {}).length);
const heldKind = l => !!(l && ui.edits[l.id] && ui.edits[l.id].kind && ui.edits[l.id].kind.value !== undefined);
// Changes on their way to Belong, per listing: until they're answered, a part is compared with what it will say once they
// land (landed), so a part changed back meanwhile is held, never taken for no change.
const flying = {};
const hidSince = {};   // listings with a detail hidden onto the draft since they last saved
function landed(l, key) {
  const f = Object.assign({}, ((savedDraft(l) || {}).fields || []).find(x => x.key === key) || {});
  for (const sent of flying[l.id] || []) {
    const c = sent[key]; if (!c) continue;
    if (c.value !== undefined) { f.value = c.value; f.enabled = true; }
    if (c.vis) f.visibility = c.vis;
  }
  return f;
}
// A held change that says what Belong has, or will have once what's on its way lands, holds nothing.
function prune(lid) {
  const l = L(lid), ed = ui.edits[lid]; if (!l || !ed) return;
  for (const [k, c] of Object.entries(ed)) {
    const b = landed(l, k), r = Object.assign({}, c);
    if (r.value !== undefined && b.enabled && JSON.stringify(r.value) === JSON.stringify(b.value)) delete r.value;
    if (r.vis && r.vis === b.visibility) { delete r.vis; delete r.confirmed; }
    if (!Object.keys(r).length) delete ed[k]; else if (Object.keys(r).length !== Object.keys(c).length) ed[k] = r;
  }
}
async function flown(lid, sent, send) {
  (flying[lid] = flying[lid] || []).push(sent);
  try { return await send(); }
  finally {
    flying[lid] = (flying[lid] || []).filter(s => s !== sent);
    if (!flying[lid].length) delete flying[lid];
    prune(lid); applyEdits(); render();
  }
}
function applyEdits() {
  if (!P) return;
  for (const id of Object.keys(ui.edits)) if (!L(id) || !Object.keys(ui.edits[id]).length) delete ui.edits[id];
  for (const l of listings()) {
    const base = savedDraft(l), ed = ui.edits[l.id];
    serverDrafts.set(l, base);
    if (!ed || !base || !Array.isArray(base.fields)) { l.draft = base; continue; }
    const d = clone(base);
    for (const [k, c] of Object.entries(ed)) {
      const f = d.fields.find(x => x.key === k); if (!f) continue;
      if (c.value !== undefined) { f.value = clone(c.value); f.enabled = true; }
      if (c.vis) { f.visibility = c.vis; if (c.confirmed) f.confirmed = true; }
      if (k === "kind" && c.value !== undefined) d.kind = c.value;   // (canSave reads it, until Belong rebuilds the draft)
    }
    l.draft = d;
  }
}
// A change the person makes on a listing's profile: held on this page on that listing's draft only (never their main
// profile) until they save. Shown or hidden is asked about here, as on the phone: showing a sensitive detail needs their
// confirmation. A part changed back to what Belong has (or will have, once what's on its way lands) holds nothing.
async function doneEdit() {
  const e = ui.editing; if (!e) return;
  if (e.lid === "me") return doneInfoEdit(e);
  const l = L(e.lid), f = l && l.draft && l.draft.fields.find(x => x.key === e.key);
  if (!f) { ui.editing = null; render(); return; }
  const parse = v => Array.isArray(v) ? v : f.multi || Array.isArray(f.value) ? String(v).split(",").map(s => s.trim()).filter(Boolean) : String(v).trim();
  const value = parse(e.value), vis = e.hidden ? "hidden" : "shown";
  const visChanged = !ALWAYS_SHOWN(f) && !f.locked && vis !== f.visibility;
  if (visChanged && vis === "shown" && f.sensitive && typeof window.confirm === "function"
      && !window.confirm(`Show your ${low(f.label)} to matches? Sensitive details are safest hidden: hidden, they can still improve a match.`)) return;
  const valChanged = hasValue(value) && JSON.stringify(value) !== JSON.stringify(f.value);
  ui.editing = null;
  if (valChanged || visChanged) {
    const base = landed(l, f.key);
    const ed = ui.edits[l.id] = ui.edits[l.id] || {}, c = Object.assign({}, ed[f.key]);
    if (valChanged) { if (JSON.stringify(value) === JSON.stringify(base.value) && base.enabled) delete c.value; else c.value = value; }
    if (visChanged) { if (vis === base.visibility) { delete c.vis; delete c.confirmed; } else { c.vis = vis; c.confirmed = vis === "shown" && !!f.sensitive; } }
    if (Object.keys(c).length) ed[f.key] = c; else delete ed[f.key];
    applyEdits();
  }
  ui.focusNext = `w-${l.id}-${f.key}`; render();
  if (!$(ui.focusNext)) { const b = $(`fact-${l.id}-${f.key}`); if (b && b.focus) b.focus(); }
  if (visChanged && vis === "hidden") sendHides(l.id);
  if (valChanged && f.key === "kind") keepKinds();
}
function discardEdits(lid) {
  const first = Object.keys(ui.edits[lid] || {})[0];
  delete ui.edits[lid]; applyEdits();
  // (a detail hidden meanwhile is on the draft already, and stays hidden)
  toast(hidSince[lid] ? "Your changes were discarded. What you hid stays hidden." : "Your changes were discarded.");
  // The button goes with the changes: the keyboard stays where they were, on the first part they had changed.
  render();
  const to = (first && ($(`w-${lid}-${first}`) || $(`fact-${lid}-${first}`))) || $("h-profile") || $("h-phone");
  if (to && to.focus) to.focus();
}
// The hidden choices held on a profile (one listing's, or all), sent onto the draft (set_visibility: nothing goes live
// until Save), one send at a time; false if one didn't go. A hide stays held until Belong's copy says it, so the save
// carries it too.
let hideChain = Promise.resolve(true), hiding = 0;
const hidesSent = new WeakSet();   // held hides Belong has taken (sent once; they come off once its copy says them)
function sendHides(only) {
  hiding++;
  const run = hideChain.then(() => sendHidesNow(only)).finally(() => { hiding--; });
  hideChain = run.catch(() => false);
  return run;
}
async function sendHidesNow(only) {
  for (const lid of only ? [only] : Object.keys(ui.edits)) {
    const sent = Object.entries(ui.edits[lid] || {}).filter(([, c]) => c.vis === "hidden" && !hidesSent.has(c));
    if (!sent.length || !L(lid)) continue;
    const visibility = Object.fromEntries(sent.map(([k]) => [k, "hidden"]));
    const going = Object.fromEntries(sent.map(([k]) => [k, { vis: "hidden" }]));
    if (!await flown(lid, going, () => act("visibility", { listing_id: lid, visibility, confirmed: [] }))) return false;
    hidSince[lid] = true;   // (each comes off the held changes once Belong's copy says it: prune)
    for (const [, c] of sent) hidesSent.add(c);
  }
  return true;
}
// A change of the kind of match, kept on the draft on its own (save_draft, as a change was kept before Save): Belong
// rebuilds the draft with the new kind's details, which the person then sees and fills in before they save. One at a
// time, once their agent has finished; if Belong refuses it, it comes off (the reason is shown) rather than trying again.
let keepingKind = false;
async function keepKinds() {
  if (keepingKind || pending) return;
  const l = listings().find(x => heldKind(x) && !x.agent_busy); if (!l) return;
  const c = ui.edits[l.id].kind, d = clone(savedDraft(l)), f = (d.fields || []).find(x => x.key === "kind");
  const drop = () => { const ed = ui.edits[l.id]; if (ed && ed.kind === c) { delete ed.kind; applyEdits(); } };
  if (!f) { drop(); render(); return; }
  f.value = c.value; f.enabled = true;
  keepingKind = true;
  let ok = false;
  try { ok = await flown(l.id, { kind: { value: c.value } }, () => act("save_draft", { listing_id: l.id, draft: draftBody(d) }, { turn: true })); }
  finally { keepingKind = false; }
  drop(); render();
  if (ok) keepKinds();   // (another listing's, if one waits)
}
async function doneInfoEdit(e) {
  const i = e.info, values = String(e.value).split(",").map(s => s.trim()).filter(Boolean);
  const vis = i.sensitive ? "hidden" : e.hidden ? "hidden" : "shown";
  ui.editing = null; render();
  if (!values.length) { await act("info_remove", { key: i.key, visibility: i.visibility }); return; }
  if (JSON.stringify(values) !== JSON.stringify(i.values)) { if (!await act("info_edit", { key: i.key, visibility: i.visibility, values })) return; }
  if (vis !== i.visibility) await act("info_visibility", { key: i.key, visibility: vis });
}
// Start matching, or Save changes: with changes held on the profile, all of them in one save (save_profile: kept on the
// draft, and the listing as it then is to the Warden's entry check, once their agent has brought the other parts in line
// when it has some: "updating", the profile says it's saving until then); without, the listing as it is (submit). A
// hide on its way lands first. Held changes come off once Belong has them; one made while the save was on its way
// stays held, and so do all of them if the Warden refuses the save ("refused": nothing changed).
async function submitListing(lid) {
  if (!L(lid) || heldKind(L(lid))) return;
  if (hiding) await hideChain;
  const l = L(lid); if (!l || !l.draft) return;
  const d = l.draft, wasListed = l.listed;
  let out;
  if (hasEdits(l)) {
    const sent = Object.assign({}, ui.edits[lid]), visibility = {}, confirmed = [];
    for (const [k, c] of Object.entries(sent)) if (c.vis) { visibility[k] = c.vis; if (c.confirmed) confirmed.push(k); }
    const body = { listing_id: lid, draft: { ...draftBody(d), base: draftBody(savedDraft(l)) }, visibility, confirmed };
    out = await flown(lid, sent, () => act("save_profile", body));
    if (out && !out.held && out.result !== "refused") {
      const now2 = ui.edits[lid] || {};
      for (const [k, c] of Object.entries(sent)) if (now2[k] === c) delete now2[k];
      delete hidSince[lid];
      applyEdits(); render();
    }
  } else {
    const listing = { intent_text: d.intent_text, exactness: d.exactness,
      fields: d.fields.filter(f => f.enabled && hasValue(f.value)).map(f => ({ key: f.key, value: f.value, visibility: f.visibility, confirmed: !!f.confirmed, ...definition(f) })) };
    out = await act("submit", { listing_id: lid, listing });
    if (out && !out.held) delete hidSince[lid];
  }
  if (out && out.result !== "updating") {
    const now2 = L(lid);
    if (now2 && now2.entry && !now2.entry.accepted) { toast((now2.entry.problems || []).join(" ") || "That change wasn't accepted."); return; }
    if (now2 && now2.listed && !(out && out.result === "unchanged")) toast(wasListed ? "Your changes are live." : "Your listing is live.");
  }
}
function toggleTheme() {
  const next = isDark() ? "light" : "dark";
  document.documentElement.dataset.theme = next; store.set("belong.theme", next);
  ui.focusNext = "theme-btn"; render();
}
// Signed out only when Belong says so (or they already were): a refusal keeps them on the page, signed in, and says why.
async function logout() {
  ui.dialog = null; render();
  try {
    const r = await fetch("/me/logout", { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: "{}" });
    const data = await r.json().catch(() => ({}));
    if (!r.ok && r.status !== 401) { toast(data.error || "That didn't work. Try again."); return; }
    store.del(LAYOUT_KEY); store.del(notesReadKey());
    location.replace(data.next || data.signin || "/");
  } catch (e) { toast("Belong couldn't be reached. Try again."); }
}
function openPage(p) {
  closeAll(); ui.editing = null;
  if (p === "account") { location.assign("/account"); return; }
  if (p === "tour") { if (window.BelongTour) window.BelongTour.start(); return; }
  if (p === "dashboard" || p === "chat") { goMode(p); return; }
  if (chatFirst()) { ui.page = p; ui.focusNext = "h-page"; ui.resetScroll = "chat-page"; render(); return; }
  if (isDesk()) { ui.page = p; ui.focusPane = "listing"; ui.focusNext = "h-listing"; ui.resetScroll = "page-body"; render(); }
  else phoneGo({ screen: "page", page: p });
}
// The chat and the dashboard are two views of the one account: switching keeps everything as it is.
function goMode(m, lid) {
  closeAll(); ui.editing = null; ui.page = null;
  ui.mode = m === "chat" ? "chat" : "dashboard";
  // (a phone's dashboard opens on their listings: a draft being described waits there, and in the Concierge)
  if (ui.mode === "chat" || !isDesk()) park();
  if (ui.mode === "chat") ui.focusNext = "comp-main";
  else if (lid && L(lid)) { ui.nav = "belong"; ui.selected = lid; if (!isDesk()) ui.phone = { screen: "listing", lid }; }
  else if (!isDesk()) ui.phone = { screen: "belong" };
  render();
}
// A begun draft with no profile opens its chat again, as it was when they left it (begunDraft).
function continueDraft(lid) {
  if (!begunDraft(L(lid))) return;
  closeAll(); ui.page = null; ui.editing = null; ui.parked = null; ui.selected = null; ui.nav = "belong"; ui.mode = "dashboard";
  ui.drafting = { lid }; ui.concierge.open = true;
  if (isDesk()) { ui.focusPane = "concierge"; ui.focusNext = "comp-main"; } else ui.phone = { screen: "chat", chat: "main", back: { screen: "belong" } };
  act("open_listing", { listing_id: lid });
  checkDrafting(); render();
}
// Finish later: the draft stays as it is, its chat closes, and they're on their listings, where it is a draft they can
// open again (onList, continueDraft).
function finishLater(lid) {
  if (!L(lid)) return;
  if (ui.drafting && ui.drafting.lid === lid) ui.drafting = null;
  if (ui.parked && ui.parked.lid === lid) ui.parked = null;
  closeAll(); ui.page = null; ui.editing = null; ui.mode = "dashboard"; ui.nav = "belong"; ui.filter = "all";
  if (isDesk()) { ui.concierge.open = false; saveLayout(); ui.selected = hasProfile(L(lid)) ? lid : null; ui.focusNext = "h-listings"; ui.focusPane = "listings"; }
  else { ui.phone = { screen: "belong" }; ui.focusNext = "h-phone"; }
  render();
}
function phoneGo(to) {
  closeAll(); ui.editing = null;
  if (to.screen !== "chat") park();
  ui.phone = Object.assign({ back: ui.phone.screen === to.screen ? ui.phone.back : Object.assign({}, ui.phone) }, to);
  if (to.screen === "listing") ui.selected = to.lid;
  ui.focusNext = "h-phone"; ui.resetScroll = "phone-" + to.screen; render();
}
function phoneBack() { const b = ui.phone.back || { screen: "belong" }; ui.phone = Object.assign({}, b); if (ui.phone.screen !== "chat") park(); ui.focusNext = "h-phone"; render(); }
// A draft being described, set aside while they look elsewhere: it comes back with the Concierge (or the Belong tab).
function park() { if (ui.drafting && ui.drafting.lid) ui.parked = { lid: ui.drafting.lid }; ui.drafting = null; }
function unpark() { if (!ui.drafting && ui.parked && L(ui.parked.lid) && !hasProfile(L(ui.parked.lid))) ui.drafting = { lid: ui.parked.lid }; ui.parked = null; }
function toggleCollapse(k) {
  layout.collapsed[k] = !layout.collapsed[k]; saveLayout();
  ui.focusNext = layout.collapsed[k] ? "exp-" + k : "col-" + k; render();
}

// Every click a control can make: its data-act names one of these, with its data-* as arguments.
const ACTS = {
  "send-proof": el => sendProof(el.dataset.ref),
  // Their own profile code, copied for them to paste on their profile (shown only on their own card).
  "copy-code": el => {
    const b = (((P && P.badges) || {}).applications || []).find(a => a.ref === el.dataset.ref);
    if (!b || typeof b.code !== "string") return;
    try { navigator.clipboard.writeText(b.code).then(() => toast("Copied."), () => toast("Couldn't copy. Select the code instead.")); }
    catch (e) { toast("Couldn't copy. Select the code instead."); }
  },
  "badge-choice": el => pickBadge(el.dataset.name),
  "leave-public-ask": el => { ui.leaveAsk = el.dataset.ref; ui.focusNext = "bcancel-" + el.dataset.ref; render(); },
  "leave-public-cancel": () => { const ref = ui.leaveAsk; ui.leaveAsk = null; ui.focusNext = "bleave-" + ref; render(); },
  "leave-public": el => { ui.leaveAsk = null; act("badge_public_leave", { ref: el.dataset.ref }); },
  // Where they hold a badge: the country picked (or the one the card started on), then a region from its list.
  "set-place": el => {
    const ref = el.dataset.ref, b = (((P && P.badges) || {}).applications || []).find(a => a.ref === ref);
    if (!b) return;
    const pick = (ui.placePick || {})[ref] || {}, place = b.place || null;
    if (b.place_ask === "region" && place && ui.placeEdit !== ref) {
      if (!pick.region) { toast("Choose one first."); return; }
      act("badge_public_place", { ref, country: place.country, region: pick.region });
    } else {
      const country = pick.country || (place ? place.country : b.place_hint);
      if (!country) { toast("Choose a country first."); return; }
      act("badge_public_place", { ref, country, region: null });
    }
    if (ui.placePick) delete ui.placePick[ref];
    ui.placeEdit = null;
  },
  "place-change": el => { const ref = el.dataset.ref; ui.placeEdit = ref; if (ui.placePick) delete ui.placePick[ref];
    ui.focusNext = "place-country-" + ref; render(); },
  // A draft being described goes aside while they look at Found, and comes back with the Belong tab.
  "nav": el => { if (el.dataset.to === "belong") unpark(); else park();
    ui.mode = "dashboard"; ui.nav = el.dataset.to; closeAll(); ui.page = null; ui.editing = null; if (layout.collapsed.listings) { layout.collapsed.listings = false; saveLayout(); } ui.focusNext = "h-listings"; ui.focusPane = "listings"; render(); },
  "new-listing": () => newListing(),
  "select": el => select(el.dataset.id),
  "menu-toggle": () => { ui.menu = !ui.menu; ui.focusNext = ui.menu ? "mi-profile" : (isDesk() && !chatFirst() ? "user-chip" : "menu-btn"); render(); },
  "menu-item": el => openPage(el.dataset.page),
  // A link out of the page (Account, in a new tab): the browser opens it; the menu closes after.
  "menu-out": () => { setTimeout(() => { ui.menu = false; render(); }, 0); },
  // The profile icon's style (set_avatar takes only one of AVATARS).
  "set-avatar": el => chooseAvatar(el.dataset.style, 0),
  // The chat's look (CHAT_STYLES): kept in this browser alone.
  "set-chat-style": el => chooseChatStyle(el.dataset.style),
  // The button opens the tiles and, open (by a click or by hover), closes them; closed this way, hover doesn't reopen
  // them until the pointer has left (ui.csShut).
  "cs-toggle": el => { let hovered = false; try { hovered = el.closest(".rail-cs-wrap").matches(":hover:not(.shut)"); } catch (e) { /* no :hover here */ }
    const shown = ui.csOpen || hovered;
    ui.csOpen = !shown; ui.csShut = shown; if (ui.csOpen) ui.focusNext = "cs-" + chatStyle; render(); },
  // The Belong mark goes back to the chat from anywhere: a page (settings, profile, receipts) or the dashboard.
  "logo-home": () => goMode("chat"),
  "logout-ask": () => { closeAll(); ui.dialog = "logout"; ui.focusNext = "dlg-cancel"; render(); },
  "logout": () => logout(),
  "dlg-cancel": () => { ui.dialog = null; render(); },
  "dlg-scrim": (el, ev) => { if (ev.target === el) { ui.dialog = null; render(); } },
  "theme": () => toggleTheme(),
  "gear": () => { ui.gear = !ui.gear; ui.gearConfirm = false; ui.focusNext = ui.gear ? "gear-active" : "gear-btn"; render(); },
  "gear-del": () => { ui.gearConfirm = true; ui.focusNext = "del-cancel"; render(); },
  "del-cancel": () => { ui.gearConfirm = false; ui.focusNext = "gear-del"; render(); },
  "save-birthday": async () => { const v = $("me-birthday") && $("me-birthday").value; if (!v) { toast("Please enter your birthday."); return; } if (await act("set_birthday", { birthday: v })) { ui.birthday = ""; toast("Birthday saved"); } },
  "del-go": async el => { const lid = el.dataset.lid, inChat = chatFirst(); if (!inChat) { closeAll(); render(); }
    if (await act("delete_listing", { listing_id: lid })) { toast("Listing deleted"); closeAll(); if (inChat) ui.focusNext = "comp-main"; else if (!isDesk()) ui.phone = { screen: "belong" }; ui.selected = null; render(); } },
  "decide": el => decide(el.dataset.id, el.dataset.yes === "1"),
  "answer": el => act("answer", { listing_id: el.dataset.lid, question_id: el.dataset.q, answer: { yes: el.dataset.yes === "1" } }),
  "answer-ages": el => { const k = `${el.dataset.lid}-${el.dataset.q}`, lo = $("fu-min-" + k), hi = $("fu-max-" + k);
    return act("answer", { listing_id: el.dataset.lid, question_id: el.dataset.q, answer: { min: +(lo && lo.value), max: +(hi && hi.value) } })
      .then(ok => { if (ok) delete ui.ages[k]; }); },
  // From the chat, a chat with a match opens on the dashboard's Found (the chat has no threads of its own yet).
  // A window sized for a chat, from the click itself; if a blocker stops it, the link opens the chat as links do.
  "pop-chat": (el, e) => {
    const w = window.open ? window.open(popUrl(el.dataset.id), "belong-chat-" + el.dataset.id, "popup,width=440,height=680") : null;
    if (w) { if (e && e.preventDefault) e.preventDefault(); try { w.focus(); } catch (err) { /* fine unfocused */ } }
  },
  "open-chat": el => { const id = el.dataset.id; if (!F(id)) return; if (chatFirst()) goMode("dashboard"); openChat(id); },
  "open-concierge": () => openConcierge(),
  "edit": el => startEdit(el.dataset.lid, el.dataset.key),
  "edit-info": el => startInfoEdit(el.dataset.id),
  "edit-vis": el => { if (!ui.editing) return; ui.editing.hidden = el.dataset.h === "1"; ui.focusNext = ui.editing.hidden ? "vis-hidden" : "vis-shown"; render(); },
  "edit-step": el => { const e = ui.editing, l = e && L(e.lid), f = l && l.draft.fields.find(x => x.key === e.key); if (!f) return;
    const o = f.steps[+el.dataset.n], about = (detailParts(f.key) || {}).about, cur = [].concat(e.value || []);
    e.value = about === "them" ? (cur.includes(o) ? cur.filter(x => x !== o) : f.steps.filter(x => cur.includes(x) || x === o)) : [o]; ui.focusNext = el.id; render(); },
  "edit-chip": el => { const e = ui.editing, l = e && L(e.lid), f = l && l.draft.fields.find(x => x.key === e.key); if (!f) return;
    const o = f.options[+el.dataset.n], s = new Set([].concat(e.value || [])); s.has(o) ? s.delete(o) : s.add(o); e.value = [...s]; ui.focusNext = el.id; render(); },
  "edit-cancel": () => cancelEdit(),
  "edit-done": () => doneEdit(),
  "edit-remove": async () => { const e = ui.editing; if (!e || !e.info) return; ui.editing = null; render(); await act("info_remove", { key: e.info.key, visibility: e.info.visibility }); },
  "ask": el => { const l = L(el.dataset.lid), it = l && checklist({ draft: l.draft }, l)[+el.dataset.n]; if (!it) return;
    ui.drafts.main = it.ask; ui.concierge.open = true;
    if (!isDesk()) ui.phone = { screen: "chat", chat: "main", back: Object.assign({}, ui.phone) };
    ui.focusNext = "comp-main"; render(); },
  "submit": el => submitListing(el.dataset.lid),
  "discard-edits": el => discardEdits(el.dataset.lid),
  "offers": el => { const l = L(el.dataset.lid); if (!l) return; const k = el.dataset.keys;
    act("offers", { listing_id: l.id, keys: k === "*" ? (l.offers || []).map(o => o.key) : k ? [k] : [], live: true }); },
  "finish-later": el => finishLater(el.dataset.lid),
  "continue-draft": el => continueDraft(el.dataset.lid),
  // Another day's matches for a live listing, offered only once it shows a day's worth (the listing's more_matches).
  "more-matches": async el => { if (await act("more_matches", { listing_id: el.dataset.lid })) toast("Asked for more matches"); },
  "confirm-shown": el => act("confirm_shown", { listing_id: el.dataset.lid, key: el.dataset.key, yes: el.dataset.yes === "1" }),
  "send": el => el.dataset.id === "main" ? sendConcierge() : sendThread(el.dataset.id),
  "react-open": el => { const k = el.dataset.key; ui.reactOpen = ui.reactOpen === k ? null : k; const [cid, n] = k.split(":"); ui.focusNext = ui.reactOpen ? `rp-${cid}-${n}-0` : `rb-${cid}-${n}`; render(); },
  "react": el => { ui.reactOpen = null; act("react", { intro_id: el.dataset.id, index: +el.dataset.n, emoji: REACTIONS[+el.dataset.e] }); },
  "c-pin": () => { const C = ui.concierge; C.pinned = !C.pinned; C.open = true; C.x = C.y = null; saveLayout(); ui.focusNext = "c-pin"; render(); },
  "c-min": () => { const C = ui.concierge; C.open = !C.open; saveLayout(); ui.focusNext = C.open ? "comp-main" : "c-min"; render(); },
  "collapse": el => toggleCollapse(el.dataset.k),
  "c-history": () => { ui.cRelevant = !ui.cRelevant; render(); },
  "suggest": () => { ui.concierge.open = true; act("suggest_ask", {}); if (!isDesk() && !chatFirst()) ui.phone = { screen: "chat", chat: "main", back: { screen: "belong" } }; },
  // Beside the chat: a line's control opens what it refers to in the panel (focus to its heading); Close empties the panel
  // and hands focus back to the control that opened it, else to the composer.
  "side-open": el => { ui.side.pick = el.dataset.key; ui.side.closed = false; ui.side.held = false; ui.side.from = el.id; ui.focusNext = "h-side"; render(); },
  "prompt-fill": el => fillPrompt(el.dataset.key),
  "notes-read": () => markNotesRead(),
  "side-close": () => { const from = ui.side.from; ui.side.pick = null; ui.side.closed = true; ui.side.held = false; ui.side.from = null;
    ui.focusNext = from && $(from) ? from : "comp-main"; render(); },
  "page-back": () => { if (ui.page === "receipts") { ui.page = "settings"; ui.focusNext = "set-receipts"; render(); return; } ui.page = null; ui.editing = null; ui.focusNext = chatFirst() ? "comp-main" : "h-listing"; render(); },
  "lc-open": el => { const lid = el.dataset.lid; ui.chatPicked[lid] = true; ui.chatOpen[lid] = true; ui.focusNext = "cl-open-" + lid; render(); },
  "cl-toggle": el => {
    const lid = el.dataset.lid, folding = !!ui.chatOpen[lid], picked = folding && !!ui.chatPicked[lid] && overviewNow.has(lid);
    ui.chatOpen[lid] = !ui.chatOpen[lid]; if (ui.chatDel === lid) ui.chatDel = null;
    // Closed inside the listings card, it folds back to its row there.
    if (picked) { delete ui.chatPicked[lid]; ui.focusNext = "lc-open-" + lid; } else ui.focusNext = el.id;
    render();
  },
  "cl-del": el => { ui.chatDel = el.dataset.lid; ui.focusNext = "cl-del-cancel-" + el.dataset.lid; render(); },
  "cl-del-cancel": el => { ui.chatDel = null; ui.focusNext = "cl-del-" + el.dataset.lid; render(); },
  "opp-ask": el => act("opportunity_ask", { yes: el.dataset.yes === "1" }),
  "opp-pick": el => { const o = ((P && P.opportunities) || []).find(x => x.id === el.dataset.id), a = o && oppAsks(o)[+el.dataset.k];
    if (!a || a.opts[+el.dataset.n] === undefined) return;
    ui.oppPicks[o.id] = { ...(ui.oppPicks[o.id] || {}), [a.name]: a.opts[+el.dataset.n] }; ui.focusNext = el.id; render(); },
  "opp-take": async el => { const id = el.dataset.id, had = new Set(listings().map(l => l.id));
    if (await act("take_opportunity", { id, answers: ui.oppPicks[id] || {} })) {
      delete ui.oppPicks[id];
      // Said only when its match really went out (the phone's rule): the new listing is live with a match waiting.
      const made = listings().find(l => !had.has(l.id));
      toast(made && made.listed && shownIntros(made).some(i => i.status === "waiting" || i.status === "connected")
        ? "Match sent with your yes. You're connected if they say yes too." : "Listing made from your info.");
    } },
  // A suggestion's buttons carry its key and value, never its place in a list that may have changed since.
  "info-accept": el => { const x = sugOf(el); if (x) act("info_accept", { key: x.key, value: x.value }); },
  "info-dismiss": el => { const x = sugOf(el); if (x) act("info_dismiss", { key: x.key, value: x.value }); },
  "opp-dismiss": el => { delete ui.oppPicks[el.dataset.id]; act("dismiss_opportunity", { id: el.dataset.id }); },
  "suggest-dismiss": () => act("dismiss_suggestion", {}),
  "phone-go": el => phoneGo({ screen: el.dataset.screen, lid: el.dataset.lid }),
  "phone-back": () => phoneBack(),
  "toast-act": () => { const fn = toastFn; hideToast(); if (fn) fn(); },
  "toast-x": () => hideToast(),
};
// What a field does as it's typed into or changed.
const INPUTS = {
  "proof-text": el => { (ui.proofText = ui.proofText || {})[el.dataset.ref] = el.value; },
  "proof-link": el => { (ui.proofLink = ui.proofLink || {})[el.dataset.ref] = el.value; },
  "draft": el => { ui.drafts[el.dataset.id] = el.value; },
  "age-typed": el => { (ui.ages[el.dataset.k] = ui.ages[el.dataset.k] || {})[el.dataset.end] = el.value; },
  "edit-value": el => { if (ui.editing) ui.editing.value = el.value; },
  "search": el => { ui.search = el.value; render(); },
  "birthday": el => { ui.birthday = el.value; },
};
const CHANGES = {
  "place-country": el => { ((ui.placePick = ui.placePick || {})[el.dataset.ref] = ui.placePick[el.dataset.ref] || {}).country = el.value; },
  "place-region": el => { ((ui.placePick = ui.placePick || {})[el.dataset.ref] = ui.placePick[el.dataset.ref] || {}).region = el.value; },
  "proof-photo": async el => {
    const ref = el.dataset.ref, file = el.files && el.files[0];
    const photo = file ? await shrinkPhoto(file) : null;
    if (file && !photo) { toast("That photo couldn't be read."); return; }
    (ui.proofPhoto = ui.proofPhoto || {})[ref] = photo;
    render();
  },
  "proof-id-photo": async el => {
    const ref = el.dataset.ref, file = el.files && el.files[0];
    const photo = file ? await shrinkPhoto(file) : null;
    if (file && !photo) { toast("That photo couldn't be read."); return; }
    (ui.proofIdPhoto = ui.proofIdPhoto || {})[ref] = photo;
    render();
  },
  "filter": el => { ui.filter = el.value; render(); },
  "sort": el => { ui.sort = el.value; render(); },
  "birthday": el => { ui.birthday = el.value; },
  "edit-value": el => { if (ui.editing) ui.editing.value = el.value; },
  "set-active": el => { ui.focusNext = el.id; act("set_active", { listing_id: el.dataset.lid, active: el.checked }); },
  // A held badge on or off its profile: refused (more than 3 on), the toast says why and the switch goes back.
  "badge-active": async el => { ui.focusNext = el.id; if (!(await act("badge_public_active", { ref: el.dataset.ref, active: el.checked }))) render(); },
  "set-close": el => { ui.focusNext = el.id; act("set_prefs", { listing_id: el.dataset.lid, close: el.checked }); },
  // set_settings replaces every setting from what it is sent: the others go as they are.
  "set-always-close": el => { ui.focusNext = "set-close"; act("settings", { settings: Object.assign({}, (P && P.settings) || {}, { always_close: el.checked, always_questions: el.checked }) }); },
  // Only the switch tapped: Belong keeps a key not sent as it was, so a second tap before the first is answered never
  // sends the first one's older value back (an opportunities turned off coming back on).
  "set-suggestions": el => { ui.focusNext = "set-suggest"; act("tab_settings", { settings: { suggestions: el.checked } }); },
  "set-opportunities": el => { ui.focusNext = "set-opps"; act("tab_settings", { settings: { opportunities: el.checked } }); },
};
const KEYS = {
  "comp-key": (el, e) => { if (e.key === "Enter" && !e.shiftKey && !composing(e)) { e.preventDefault(); el.dataset.id === "main" ? sendConcierge() : sendThread(el.dataset.id); } },
  "edit-key": (el, e) => { if (composing(e)) return; if (e.key === "Enter") { e.preventDefault(); doneEdit(); } else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); cancelEdit(); } },
  // The profile icon's swatches, a radio group: arrows move the choice (shown at once, kept once it rests), wrapping round.
  "av-key": (el, e) => { const step = { ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1 }[e.key]; if (!step) return;
    e.preventDefault(); const i = AVATARS.findIndex(([k]) => k === el.dataset.style);
    chooseAvatar(AVATARS[(i + step + AVATARS.length) % AVATARS.length][0], 600); },
  // The chat's looks, a radio group the same way: arrows move the choice, wrapping round.
  "cs-key": (el, e) => { const step = { ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1 }[e.key]; if (!step) return;
    e.preventDefault(); const i = CHAT_STYLES.findIndex(([k]) => k === el.dataset.style);
    chooseChatStyle(CHAT_STYLES[(i + step + CHAT_STYLES.length) % CHAT_STYLES.length][0]); },
  "part-key": (el, e) => { if (!composing(e) && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); el.click(); } },
  "sep-key": (el, e) => { const k = el.dataset.k;
    if (e.key === "Enter") { e.preventDefault(); toggleCollapse(k); return; }
    const step = { ArrowLeft: -16, ArrowRight: 16 }[e.key]; if (!step || layout.collapsed[k]) return;
    e.preventDefault(); layout.widths[k] = clampW(k, layout.widths[k] + (k === "listings" ? step : -step)); saveLayout(); applyWidths(); },
  "c-grip-key": (el, e) => { const step = { ArrowUp: 24, ArrowDown: -24 }[e.key]; if (!step) return; e.preventDefault();
    const c = $("concierge"), h = Math.round(Math.max(160, Math.min(window.innerHeight - 220, c.getBoundingClientRect().height + step)));
    ui.concierge.h = h; c.style.height = h + "px"; saveLayout(); },
};
const DOWNS = {
  "sep": (el, e) => {
    const k = el.dataset.k;
    if (layout.collapsed[k] || e.button !== 0) return;
    e.preventDefault();
    const pane = $("pane-" + k); if (!pane) return;
    const x0 = e.clientX, w0 = pane.getBoundingClientRect().width, dir = k === "listings" ? 1 : -1;
    el.setPointerCapture(e.pointerId); el.classList.add("drag"); document.body.classList.add("dragging");
    const move = ev => { const w = clampW(k, w0 + dir * (ev.clientX - x0)); layout.widths[k] = w; pane.style.width = w + "px"; el.setAttribute("aria-valuenow", w); };
    const up = () => { el.removeEventListener("pointermove", move); el.removeEventListener("pointerup", up); el.removeEventListener("pointercancel", up);
      el.classList.remove("drag"); document.body.classList.remove("dragging"); saveLayout(); };
    el.addEventListener("pointermove", move); el.addEventListener("pointerup", up); el.addEventListener("pointercancel", up);
  },
  "c-grip": (el, e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    const c = $("concierge"), y0 = e.clientY, h0 = c.getBoundingClientRect().height;
    el.setPointerCapture(e.pointerId); document.body.classList.add("dragging-y");
    const move = ev => { const h = Math.round(Math.max(160, Math.min(window.innerHeight - 220, h0 + (y0 - ev.clientY)))); ui.concierge.h = h; c.style.height = h + "px"; };
    const up = () => { el.removeEventListener("pointermove", move); el.removeEventListener("pointerup", up); el.removeEventListener("pointercancel", up); document.body.classList.remove("dragging-y"); saveLayout(); };
    el.addEventListener("pointermove", move); el.addEventListener("pointerup", up); el.addEventListener("pointercancel", up);
  },
  "c-drag": (el, e) => {
    if (e.button !== 0 || (e.target.closest && e.target.closest("button"))) return;
    const c = $("concierge"); if (!c) return;
    e.preventDefault();
    const r0 = c.getBoundingClientRect(), dx = e.clientX - r0.left, dy = e.clientY - r0.top;
    el.setPointerCapture(e.pointerId);
    const move = ev => {
      const x = Math.max(8, Math.min(window.innerWidth - r0.width - 8, ev.clientX - dx)), y = Math.max(8, Math.min(window.innerHeight - 56, ev.clientY - dy));
      ui.concierge.x = Math.round(x); ui.concierge.y = Math.round(y);
      c.style.left = x + "px"; c.style.top = y + "px"; c.style.right = "auto"; c.style.bottom = "auto";
    };
    const up = () => { el.removeEventListener("pointermove", move); el.removeEventListener("pointerup", up); el.removeEventListener("pointercancel", up); saveLayout(); };
    el.addEventListener("pointermove", move); el.addEventListener("pointerup", up); el.addEventListener("pointercancel", up);
  },
};
const within = el => !!(el && el.closest && el.closest("#app, #toast"));
// A tap that sends something to Belong (an action that starts a request, act) leaves its button disabled and busy until
// Belong answers, through every redraw meanwhile: more taps on it send nothing. Keyed by what the button does and to
// what, so the same button drawn again is still the busy one.
const inflight = new Set();
const actKey = el => ["act", "lid", "id", "key", "n"].map(k => el.dataset[k] || "").join("|");
const isInflight = (name, lid) => [...inflight].some(k => k.startsWith(`${name}|${lid || ""}|`));
function markInflight() {
  if (!inflight.size || !document.querySelectorAll) return;
  document.querySelectorAll("[data-act]").forEach(el => { if (inflight.has(actKey(el))) { el.setAttribute("disabled", ""); el.setAttribute("aria-busy", "true"); } });
}
function runAct(el, e) {
  const k = actKey(el);
  if (inflight.has(k)) return;
  const before = pending, out = ACTS[el.dataset.act](el, e);
  if (pending <= before || !out || typeof out.then !== "function") return;
  inflight.add(k); render();
  out.then(() => {}, () => {}).then(() => { inflight.delete(k); render(); });
}
document.addEventListener("click", e => {
  touched();
  const t = e.target, el = t && t.closest ? t.closest("[data-act]") : null;
  let again = false;
  if (ui.reactOpen && !(t.closest && t.closest(".react-picker, .react-btn, .reaction"))) { ui.reactOpen = null; again = true; }
  if (ui.menu && !(t.closest && t.closest(".menu, .menu-btn, .rail-me, .user-chip"))) { ui.menu = false; again = true; }
  if (ui.csOpen && !(t.closest && t.closest(".rail-cs-wrap"))) { ui.csOpen = false; again = true; }
  if (ui.gear && !(t.closest && t.closest(".gear-pop, .gear"))) { ui.gear = false; ui.gearConfirm = false; again = true; }
  if (el && within(el) && ACTS[el.dataset.act]) { runAct(el, e); return; }
  if (again && document.body.contains(t)) render();
});
document.addEventListener("mouseover", e => { if (ui.csShut && !(e.target.closest && e.target.closest(".rail-cs-wrap"))) { ui.csShut = false; const w = document.querySelector(".rail-cs-wrap.shut"); if (w) w.classList.remove("shut"); } });
document.addEventListener("input", e => { const el = e.target; if (el && el.dataset && INPUTS[el.dataset.onInput] && within(el)) INPUTS[el.dataset.onInput](el, e); });
// A redraw held while a drop-down list was in use runs once the person leaves it: a moment later, so a tap that left it
// (Continue) lands on the button it was aimed at before anything is redrawn; that tap's own redraw makes this one moot.
document.addEventListener("focusout", e => { if (renderHeld && e.target && e.target.tagName === "SELECT") setTimeout(() => { if (renderHeld && !(document.activeElement && document.activeElement.tagName === "SELECT")) render(); }, 300); });
document.addEventListener("click", e => { const el = e.target; if (el && el.tagName === "INPUT" && el.type === "file") filePicking = true; }, true);
document.addEventListener("cancel", e => { if (e.target && e.target.type === "file") filePickDone(); }, true);
window.addEventListener("focus", () => { if (filePicking) setTimeout(filePickDone, 1500); });
document.addEventListener("change", e => { if (e.target && e.target.type === "file") filePicking = false; }, true);
document.addEventListener("change", e => { const el = e.target; if (el && el.dataset && CHANGES[el.dataset.onChange] && within(el)) CHANGES[el.dataset.onChange](el, e); });
document.addEventListener("toggle", e => { const el = e.target; if (el && el.tagName === "DETAILS" && el.dataset && el.dataset.lid) ui.openMatches[el.dataset.lid] = el.open; }, true);
document.addEventListener("pointerdown", e => { const el = e.target && e.target.closest ? e.target.closest("[data-down]") : null; if (el && within(el) && DOWNS[el.dataset.down]) DOWNS[el.dataset.down](el, e); });
document.addEventListener("pointerup", () => {
  const c = $("concierge"); if (!c || !c.classList || !c.classList.contains("c-float") || !c.classList.contains("open")) return;
  const r = c.getBoundingClientRect(); if (Math.round(r.width) !== ui.concierge.fw || Math.round(r.height) !== ui.concierge.fh) { ui.concierge.fw = Math.round(r.width); ui.concierge.fh = Math.round(r.height); saveLayout(); }
});
document.addEventListener("keydown", e => {
  touched();
  const el = e.target;
  if (el && el.dataset && KEYS[el.dataset.onKey] && within(el)) { KEYS[el.dataset.onKey](el, e); if (e.defaultPrevented) return; }
  const inText = el && el.matches && el.matches("input, textarea, select, [contenteditable]");
  if (e.key === "F6" && isDesk()) { e.preventDefault(); cyclePane(e.shiftKey ? -1 : 1); return; }
  if (e.key === "Escape") {
    if (ui.dialog) { ui.dialog = null; render(); return; }
    if (ui.reactOpen) { const k = ui.reactOpen.split(":"); ui.reactOpen = null; ui.focusNext = `rb-${k[0]}-${k[1]}`; render(); return; }
    if (ui.csOpen) { ui.csOpen = false; ui.focusNext = "cs-btn"; render(); return; }
    if (ui.menu) { ui.menu = false; ui.focusNext = isDesk() && !chatFirst() ? "user-chip" : "menu-btn"; render(); return; }
    if (ui.chatDel) { const lid = ui.chatDel; ui.chatDel = null; ui.focusNext = "cl-del-" + lid; render(); return; }
    if (ui.gear) { if (ui.gearConfirm) { ui.gearConfirm = false; ui.focusNext = "gear-del"; } else { ui.gear = false; ui.focusNext = "gear-btn"; } render(); return; }
    if (ui.editing) { cancelEdit(); return; }
  }
  if (ui.dialog && e.key === "Tab") { const a = $("dlg-cancel"), b = $("dlg-go"); if (e.shiftKey && document.activeElement === a) { e.preventDefault(); b.focus(); } else if (!e.shiftKey && document.activeElement === b) { e.preventDefault(); a.focus(); } }
  if (inText) return;
  // Lists and menus: arrows move between their items (Left and Right on a row of them), Home and End to either end.
  const list = el && el.closest && el.closest("[data-list]");
  if (list && el.hasAttribute("data-item")) {
    const items = Array.from(list.querySelectorAll("[data-item]")), i = items.indexOf(el);
    const row = list.getAttribute("aria-orientation") === "horizontal", fwd = row ? "ArrowRight" : "ArrowDown", back = row ? "ArrowLeft" : "ArrowUp";
    let j = null;
    if (e.key === fwd) j = Math.min(items.length - 1, i + 1); else if (e.key === back) j = Math.max(0, i - 1);
    else if (e.key === "Home") j = 0; else if (e.key === "End") j = items.length - 1;
    if (j !== null) { e.preventDefault(); items[j].focus(); }
  }
});
function cyclePane(dir) {
  const PANES = ui.page ? ["listings", "listing", "concierge"] : ui.nav === "found" ? ["listings", "chats", "person"] : ["listings", "listing", "profile", "concierge"];
  const i = PANES.indexOf(ui.focusPane), next = PANES[(i + dir + PANES.length) % PANES.length];
  ui.focusPane = next;
  const el = next === "concierge" ? ($("comp-main") || $("c-min")) : next === "listing" ? ($("h-matches") || $("h-listing")) : next === "chats" ? $("comp-" + ui.thread) : ($("h-" + next) || $("exp-" + next));
  if (el && el.focus) el.focus();
  applyPrimary();
}
document.addEventListener("focusin", e => {
  const p = e.target && e.target.closest && e.target.closest("[data-pane]");
  if (p && p.dataset.pane !== "phone" && p.dataset.pane !== ui.focusPane) { ui.focusPane = p.dataset.pane; applyPrimary(); }
});

// ---------- toast ----------
let toastTimer = 0, toastFn = null;
function toast(text, action) {
  const el = $("toast"); if (!el) return;
  toastFn = action ? action.fn : null;
  el.innerHTML = `<div class="toast-card"><span>${esc(text)}</span>${action ? `<button class="text-btn" id="toast-act" data-act="toast-act">${esc(action.label)}</button>` : ""}
    <button class="x-btn" id="toast-x" aria-label="Dismiss" data-act="toast-x">${X_ICON}</button></div>`;
  clearTimeout(toastTimer); toastTimer = setTimeout(hideToast, 5000);
}
function hideToast() { const el = $("toast"); if (el) el.innerHTML = ""; toastFn = null; }

// ---------- start ----------
const theme = store.get("belong.theme");
document.documentElement.dataset.theme = theme === "dark" ? "dark" : "light";
let lastDesk = isDesk(), lastWide = isWide(), raf = 0;
window.addEventListener("resize", () => {
  cancelAnimationFrame(raf);
  raf = requestAnimationFrame(() => {
    const d = isDesk(), w = isWide();
    if (d !== lastDesk) { lastDesk = d; lastWide = w; closeAll(); if (!d) ui.phone = ui.drafting ? { screen: "chat", chat: "main", back: { screen: "belong" } } : { screen: "belong" }; render(); }
    else if (w !== lastWide) { lastWide = w; render(); }   // cards move between the panel beside the chat and the chat
    else applyWidths();
  });
});
document.addEventListener("visibilitychange", () => { if (!document.hidden) { render(); wake(); } else schedule(); });
window.addEventListener("focus", wake);
window.addEventListener("pagehide", sendDeclines);
// Changes held on a listing's profile live on this page alone (heldEdits): leaving or reloading with some asks first,
// in the browser's own words, so none is lost without the person choosing to.
window.addEventListener("beforeunload", e => { if (!tourOn && listings().some(hasEdits)) { e.preventDefault(); e.returnValue = ""; } });
// Back from another page out of the browser's memory: nothing from before is kept on screen; it is read again.
window.addEventListener("pageshow", e => { if (e.persisted && !tourOn) { P = null; version = null; render(); if (!tourOn) wake(); } });

// The real account: its own view, matching while the page is open, and the first-visit greeting (app_opened).
async function startReal(opened = true, first = null) {
  tourOn = false; transport = realTransport; newEpoch();
  // (greets too: a greeting belongs to the chat it was offered in, and the tour's sample chat isn't this account's)
  P = null; version = null; Object.assign(ui, { deciding: {}, edits: {}, nav: "belong", selected: null, page: null, editing: null, drafting: null, parked: null, cSending: null, tSending: {}, drafts: {}, thread: null, seen: {}, oppSeen: {}, notesRead: notesReadLoad(), cSeen: null, greets: [], phone: { screen: "belong" }, mode: "chat", side: { pick: null, closed: false, known: {}, held: false, from: null } });
  closeAll(); render();
  try { take(first || await realTransport.get(false)); lastPoll = now(); } catch (e) { toast("Belong couldn't be reached. Try again."); }
  ui.lastAgentLines = agentLines();
  if (opened) await act("app_opened", {});
  // A draft they were describing to the Concierge when the page was last open, with no profile yet: carry on with it.
  const cur = L(P && P.current);
  if (cur && !POP && !hasProfile(cur) && (cur.chat || []).some(m => m.from === "me" || m.from === "main")) ui.drafting = { lid: cur.id };
  render(); schedule();
  realTransport.account().then(a => { account = a; render(); }).catch(() => {});
}
realTransport.account = async () => {
  const r = await fetch("/me/state", { credentials: "same-origin", cache: "no-store" });
  const data = await r.json().catch(() => ({}));
  return r.ok && data.account ? { username: data.account.username || null } : null;
};
async function mount() {
  render();
  // /tour-preview (on this computer only, server.tour_preview_on): the tour alone, with no account behind it.
  if (location.pathname === "/tour-preview") {
    await new Promise(r => setTimeout(r, 0));  // tour.js loads after this file
    if (window.BelongTour) window.BelongTour.start();
    return;
  }
  // The first view: read again every few seconds until it comes (a refused or unreachable one never leaves the page
  // empty for good).
  let data = null;
  for (;;) {
    try { data = await realTransport.get(false); lastPoll = now(); } catch (e) {
      if (e && e.status === 500) heldView(); else toast("Belong couldn't be reached. Try again.");
    }
    if (data || signingIn) break;
    await new Promise(r => setTimeout(r, 5000));
  }
  if (!data) return;
  heldSaid = false;
  take(data);
  ui.lastAgentLines = agentLines();
  // The tour link (/#tour) starts the tour at once, for anyone signed in; the name leaves the address so a reload
  // opens their own Belong. The tour is never offered by itself for now (the owner's choice: a new tour showing the way to the dashboard comes
  // later); Settings' Tour row and the tour link start it, on the dashboard's layout alone.
  // The chat's own window is only that chat: no tour, and opening it isn't opening the app.
  if (POP) { await startReal(false, data); return; }
  const linked = location.hash === "#tour";
  if (linked) history.replaceState(null, "", location.pathname + location.search);
  if (linked && window.BelongTour && isDesk()) { window.BelongTour.start(); return; }
  await startReal(true, data);
}

// What the tour (tour/tour.js) uses: it draws its own sample view with this page's code and a transport of its own
// that changes only its copy in this browser. Leaving it starts the real account's page again.
window.BelongApp = {
  ui, render, act, toast, startReal,
  get view() { return P; },
  useTour(view, t) { tourOn = true; clearTimeout(pollTimer); transport = t; newEpoch(); ui.deciding = {}; ui.edits = {}; P = view; version = null; account = null; ui.cSeen = agentLines(); ui.lastAgentLines = ui.cSeen; render(); },
  setView(view) { P = view; applyEdits(); afterChange(); },
  get transport() { return transport; },
  isDesk, assembling,
  get busy() { return pending > 0 || !!ui.cSending || assembling() || Object.keys(ui.deciding).length > 0; },   // (a match decision still playing out counts)
  snapshot() { return clone({ nav: ui.nav, selected: ui.selected, page: ui.page, drafting: ui.drafting && { lid: ui.drafting.lid }, thread: ui.thread, phone: ui.phone, filter: ui.filter, sort: ui.sort, seen: ui.seen, cSeen: ui.cSeen, search: ui.search, greets: ui.greets.map(g => ({ mine: g.mine, t: -1e9 })), edits: ui.edits }); },
  restore(s, view) { if (view) P = view; closeAll(); Object.assign(ui, clone(s), { editing: null, dialog: null, cSending: null, tSending: {}, drafts: {}, parked: null, deciding: {} }); if (!ui.edits) ui.edits = {}; applyEdits(); ui.lastAgentLines = agentLines(); render(); },
  // Whether the screen is already what restore(s) would draw: the same places and changes held on a profile, and nothing
  // restore closes left open (a menu, a sheet, a dialog, words typed but not sent, a profile being put together).
  rests(s) {
    if (JSON.stringify(this.snapshot()) !== JSON.stringify(s)) return false;
    if (ui.menu || ui.gear || ui.gearConfirm || ui.reactOpen != null || ui.editing != null || ui.dialog != null) return false;
    if (ui.cSending || ui.parked != null || Object.keys(ui.tSending).length) return false;
    if (Object.values(ui.drafts).some(Boolean)) return false;
    return !(ui.drafting && Object.keys(ui.drafting).some(k => k !== "lid"));
  },
  pingConcierge,
};

if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", mount); else mount();
// The tour link followed on a page already open (the address changes without a reload): the same start.
window.addEventListener("hashchange", () => {
  if (location.hash !== "#tour" || !window.BelongTour) return;
  history.replaceState(null, "", location.pathname + location.search);
  if (!tourOn && isDesk()) window.BelongTour.start();
});
})();
