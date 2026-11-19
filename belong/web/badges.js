// The badge dashboard's script (badges.html), served from the server alone, so the page runs no inline script. Two places
// serve it: the account site's /badges, for the signed-in account (its session, /me/badges), and the demo's
// /demo/badges, for one of this browser's demo phones (?phone=, through the server's own check of that phone's
// session). Either way it shows what the Warden let out (exit_badge_counts): the badges, their invites, and counts only
// as floored once a day. A new invite's code comes back once and is shown once; the server keeps only its keyed hash.
const PRODUCT = location.pathname === "/badges";
const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const LABEL = /^[A-Za-z0-9]{1,16}$/;
let phone = new URLSearchParams(location.search).get("phone");
if (phone && !LABEL.test(phone)) phone = null;
let data = null, fresh = null, editing = null, ending = null, removing = null, inviting = null, status = ["", false];

function say(text, error) { status = [text, !!error]; draw(); }
async function call(body) {
  const res = body
    ? await fetch(PRODUCT ? "/me/badges" : "/api/badges", {method: "POST", headers: {"Content-Type": "application/json"},
                                                         body: JSON.stringify(PRODUCT ? body : {...body, phone})})
    : await fetch(PRODUCT ? "/me/badges" : "/api/badges" + (phone ? `?phone=${encodeURIComponent(phone)}` : ""));
  const out = await res.json().catch(() => ({error: "Couldn't reach the badge dashboard."}));
  return [res.status, out];
}

// A small "?" whose note shows on hover, focus or tap (one open at a time; a tap elsewhere or Escape closes it).
function tip(id, about, text) {
  return `<span class="tip-wrap"><button type="button" class="tip" aria-label="${esc(about)}" aria-describedby="${id}-hint" data-act="tip">?</button><span class="tip-text" role="tooltip" id="${id}-hint">${esc(text)}</span></span>`;
}
function tipLabel(id, label, text) {
  return `<div class="label-row"><label class="field-label" for="${id}">${esc(label)}</label>${tip(id, `About ${label}`, text)}</div>`;
}
function tipToggle(btn) {
  const wrap = btn.parentElement, open = !wrap.classList.contains("open");
  document.querySelectorAll(".tip-wrap.open").forEach(w => w.classList.remove("open"));
  wrap.classList.toggle("open", open);
}
document.addEventListener("click", e => { if (!e.target.closest(".tip-wrap")) document.querySelectorAll(".tip-wrap.open").forEach(w => w.classList.remove("open")); });
document.addEventListener("keydown", e => { if (e.key === "Escape") document.querySelectorAll(".tip-wrap.open").forEach(w => w.classList.remove("open")); });

// Where an account can't issue badges yet, say what to do, in the server's words.
function blocked(text) {
  $("app").innerHTML = `<div class="card" style="max-width: 560px"><h2 class="heading-s" style="margin-top:0">You can't issue badges yet</h2>
    <p class="body-s secondary">${esc(text)}</p>
    <div class="actions">${PRODUCT ? '<a class="btn secondary sm" href="/">Open your account</a>'
      : `<a class="btn secondary sm" href="/demo${phone ? `?phone=${encodeURIComponent(phone)}` : ""}">Open your phone</a>`}</div></div>`;
}
function choose(labels) {
  $("app").innerHTML = `<div class="card" style="max-width: 560px"><h2 class="heading-s" style="margin-top:0">Which account?</h2>
    <p class="body-s secondary">This browser is signed in to more than one account. Pick the one that issues these badges.</p>
    <div class="actions">${labels.map(l => `<a class="btn secondary sm" href="/demo/badges?phone=${encodeURIComponent(l)}">Phone ${esc(l)}</a>`).join("")}</div></div>`;
}

async function load() {
  if (!PRODUCT && !phone) {
    const [code, out] = await call();
    if (code !== 200) return blocked(out.error || "Couldn't reach the badge dashboard.");
    const labels = (out.phones || []).filter(l => LABEL.test(l));
    if (!labels.length) return blocked("Sign in on your phone first.");
    if (labels.length > 1) return choose(labels);
    phone = labels[0];
  }
  const [code, out] = await call();
  if (code !== 200) return blocked(out.error || "Couldn't reach the badge dashboard.");
  data = out;
  draw();
}

async function act(body, done) {
  const [code, out] = await call(body);
  if (code === 401 || code === 403 || code === 503) return blocked(out.error);
  if (out.badges) data = {badges: out.badges};
  if (code !== 200) { say(out.error || "That didn't work.", true); return false; }
  if (done) done(out);
  status = ["", false];
  draw();
  return true;
}

const terms = i => [i.single_use ? "Single use" : i.use_limit ? `Up to ${i.use_limit} uses` : "Any number of uses",
                    i.expires_on ? `until ${i.expires_on}` : "no expiry"].join(", ");

// Whether a badge still takes changes, and its label. An end date still ahead leaves it live; one today or earlier
// (Ending a badge sets it to today) means it ends at the next daily update. Dates are UTC days, as the server's.
function badgeState(b, today) {
  const over = !!b.ends_on && b.ends_on <= today;
  const live = b.status === "live" && !over;
  const state = b.status === "live" ? (over ? `Ends ${b.ends_on}` : b.ends_on ? `Live until ${b.ends_on}` : "Live")
    : b.status === "ended" ? "Ended" : "Revoked";
  return {live, state};
}

function badgeCard(b) {
  const {live, state} = badgeState(b, new Date().toISOString().slice(0, 10));
  const edit = editing === b.number ? `<form class="panel" data-submit="edit" data-n="${b.number}">
      <p class="heading-s">Change its wording</p>
      <p>Saving new wording pauses this badge for every holder until each one keeps it on their phone, from the next daily update. At most 3 edits a month.</p>
      <div class="form-row" style="margin-top: var(--space-3)"><label class="field-label" for="e-name">Name</label><input class="input" id="e-name" maxlength="40" value="${esc(b.name)}"></div>
      <div class="form-row"><label class="field-label" for="e-issuer">Issuer name</label><input class="input" id="e-issuer" maxlength="60" value="${esc(b.issuer_name)}"></div>
      <div class="form-row"><label class="field-label" for="e-desc">Description</label><textarea class="textarea" id="e-desc" maxlength="200" rows="3">${esc(b.description)}</textarea></div>
      <div class="actions"><button class="btn ghost sm" type="button" data-act="edit-cancel">Cancel</button><button class="btn secondary sm" type="submit">Save wording</button></div></form>` : "";
  const end = ending === b.number ? `<div class="panel" role="alertdialog" aria-labelledby="end-${b.number}">
      <p class="heading-s" id="end-${b.number}">End ${esc(b.name)}?</p>
      <p>Its invites stop working now. Every holder loses it at the next daily update, and listings that ask for it stop matching. Holders keep their accounts. This can't be undone.</p>
      <div class="actions"><button class="btn secondary sm" type="button" data-act="end-cancel">Cancel</button><button class="btn destructive sm" type="button" data-act="end" data-n="${b.number}">End badge</button></div></div>` : "";
  const shown = fresh && fresh.number === b.number ? `<div class="panel" role="status">
      <p class="heading-s">${esc(fresh.label)}: share this link or code</p>
      <p>It's shown only now. Belong keeps no copy of it, only a way to check it.</p>
      <p class="code" style="margin-top: var(--space-2)">${esc(fresh.code)}</p>
      <p class="link">${esc(fresh.link)}</p>
      <div class="actions"><button class="btn secondary sm" type="button" data-act="copy-link">Copy link</button><button class="btn ghost sm" type="button" data-act="copy-code">Copy code</button><button class="btn ghost sm" type="button" data-act="fresh-done">Done</button></div></div>` : "";
  const invites = b.invites.map(i => {
    const ask = removing && removing.invite === i.id && removing.number === b.number;
    return `<li><div class="row"><span class="grow"><span class="invite-label">${esc(i.label)}</span><br><span class="terms">${esc(terms(i))} · ${esc(i.uses)}</span></span>
      ${live ? `<label class="switch"><input type="checkbox" ${i.enabled ? "checked" : ""} data-change="invite" data-n="${b.number}" data-i="${esc(i.id)}" aria-label="${esc(i.label)} works"><span class="track"></span>${i.enabled ? "On" : "Off"}</label>` : ""}</div>
      ${live ? `<div class="actions" style="margin-top: var(--space-2)"><button class="btn ghost sm" type="button" data-act="replace" data-n="${b.number}" data-i="${esc(i.id)}">Replace code</button>
        <button class="btn ghost sm" type="button" data-act="remove-ask" data-n="${b.number}" data-i="${esc(i.id)}">Remove holders</button></div>` : ""}
      ${ask ? `<div class="panel" role="alertdialog" aria-labelledby="rm-${esc(i.id)}"><p class="heading-s" id="rm-${esc(i.id)}">Remove whoever holds it through ${esc(i.label)}?</p>
        <p>${i.single_use ? "A single-use invite stands for the one person who used it." : "Everyone who accepted through this invite loses the badge."} It takes effect at the next daily update. Belong never tells you who that was.</p>
        <div class="actions"><button class="btn secondary sm" type="button" data-act="remove-cancel">Cancel</button><button class="btn destructive sm" type="button" data-act="remove" data-n="${b.number}" data-i="${esc(i.id)}">Remove</button></div></div>` : ""}</li>`;
  }).join("");
  const newInvite = inviting === b.number ? `<form class="panel" data-submit="invite" data-n="${b.number}">
      <p class="heading-s">New invite</p>
      <div class="form-row" style="margin-top: var(--space-3)"><label class="field-label" for="i-label">Memo (optional)</label><input class="input" id="i-label" maxlength="40"></div>
      <fieldset class="form-row"><legend>How many times it works</legend>
        <label class="choice"><input type="radio" name="i-uses" value="any" checked> Any number of times</label>
        <label class="choice"><input type="radio" name="i-uses" value="single"> Once (single use: it stands for one person)</label>
        <label class="choice"><input type="radio" name="i-uses" value="limit"> Up to <input class="input" id="i-limit" type="number" min="1" step="1" inputmode="numeric" aria-label="Use limit"> times</label></fieldset>
      <div class="form-row"><label class="field-label" for="i-expires">Works until (optional)</label><input class="input" id="i-expires" type="date"></div>
      <div class="actions"><button class="btn ghost sm" type="button" data-act="invite-cancel">Cancel</button><button class="btn secondary sm" type="submit">Make invite</button></div></form>` : "";
  return `<article class="card" aria-labelledby="b-${b.number}">
    <div class="row badge-head"><h2 class="heading-m grow" id="b-${b.number}">${esc(b.name)}</h2><span class="badge">${esc(state)}</span></div>
    <p class="caption secondary" style="margin: var(--space-1) 0 0">No. <span class="number">${esc(b.number)}</span> · issued by ${esc(b.issuer_name)}</p>
    ${b.description ? `<p class="desc">${esc(b.description)}</p>` : ""}
    <dl class="facts"><dt>Holders</dt><dd>${esc(b.holders)}${b.counts_day ? ` <span class="terms">(counted ${esc(b.counts_day)})</span>` : ` <span class="terms">(first counted at the next daily update)</span>`}</dd></dl>
    ${live ? `<div class="actions"><button class="btn secondary sm" type="button" data-act="invite-open" data-n="${b.number}">New invite</button>
      <button class="btn ghost sm" type="button" data-act="edit-open" data-n="${b.number}">Edit wording</button><button class="btn ghost sm" type="button" data-act="end-open" data-n="${b.number}">End badge</button></div>` : ""}
    ${edit}${end}${newInvite}${shown}
    <h3 class="heading-s section-title">Invites</h3>
    ${invites ? `<ul class="invites">${invites}</ul>` : '<p class="note">No invites yet.</p>'}</article>`;
}

// What was typed in the page's forms survives a redraw (an answer, an error), except fields an action just used.
let cleared = new Set();
function draw() {
  if (!data) return;
  const [text, error] = status;
  const typed = {};
  for (const el of $("app").querySelectorAll("input[id], textarea[id]")) {
    if (el.type === "radio" || el.type === "checkbox" || cleared.has(el.id)) continue;
    typed[el.id] = el.value;
  }
  cleared = new Set();
  $("app").innerHTML = `<div class="layout">
    <form class="card" id="create" novalidate data-submit="create">
      <h2 class="heading-s" style="margin-top:0">New badge</h2>
      <div class="form-row">${tipLabel("c-name", "Name", "Names aren't unique: its number tells it apart.")}<input class="input" id="c-name" maxlength="40" placeholder="e.g. Oakwood Member" aria-describedby="c-name-hint"></div>
      <div class="form-row">${tipLabel("c-issuer", "Issuer name", "Shown when someone accepts it, such as your club or company. Never your own name.")}<input class="input" id="c-issuer" maxlength="60" placeholder="e.g. Oakwood Community Center" aria-describedby="c-issuer-hint"></div>
      <div class="form-row">${tipLabel("c-desc", "Description", "A sentence or two shown when someone accepts it.")}<textarea class="textarea" id="c-desc" maxlength="200" rows="3" aria-describedby="c-desc-hint"></textarea></div>
      <div class="form-row"><label class="field-label" for="c-ends">Ends on (optional)</label><input class="input" id="c-ends" type="date"></div>
      <div class="actions"><button class="btn" type="submit">Create badge</button></div>
      <p class="${error ? "err" : "ok"}" role="status" style="margin-top: var(--space-3)">${esc(text)}</p>
    </form>
    <div class="stack">${data.badges.length ? data.badges.slice().reverse().map(badgeCard).join("") : `<div class="card"><p class="body-s" style="margin:0; text-align:center; color: var(--text-tertiary)">No badges yet.</p></div>`}</div></div>`;
  for (const [id, value] of Object.entries(typed)) if ($(id)) $(id).value = value;
}

const val = id => ($(id) ? $(id).value.trim() : "");
async function create() {
  const body = {action: "create", name: val("c-name"), issuer_name: val("c-issuer"), description: val("c-desc"), ends_on: val("c-ends") || null};
  if (!body.name || !body.issuer_name || !body.description) return say("Give the badge a name, an issuer name and a description.", true);
  await act(body, out => { status = [`Created No. ${out.number}.`, false]; ["c-name", "c-issuer", "c-desc", "c-ends"].forEach(id => cleared.add(id)); });
}
async function saveEdit(number) {
  await act({action: "edit", number, name: val("e-name"), issuer_name: val("e-issuer"), description: val("e-desc")}, () => { editing = null; });
}
async function endBadge(number) { await act({action: "end", number, confirm: true}, () => { ending = null; }); }
async function toggleInvite(number, invite, on) { await act({action: "invite_enable", number, invite, on}); }
async function replaceInvite(number, invite) {
  const label = ((data.badges.find(b => b.number === number) || {invites: []}).invites.find(i => i.id === invite) || {}).label || "";
  await act({action: "invite_replace", number, invite}, out => { fresh = {number, label, code: out.code, link: out.link}; });
}
async function removeHolders(number, invite) {
  await act({action: "remove_by_invite", number, invite, confirm: true}, () => { removing = null; });
  say("Done. It takes effect at the next daily update.");
}
async function newInvite(number) {
  const uses = (document.querySelector('input[name="i-uses"]:checked') || {}).value;
  const limit = Number(val("i-limit"));
  if (uses === "limit" && !(Number.isInteger(limit) && limit >= 1)) return say("A use limit is a whole number from 1.", true);
  const label = val("i-label");
  await act({action: "invite_new", number, label, single_use: uses === "single", use_limit: uses === "limit" ? limit : null,
             expires_on: val("i-expires") || null}, out => { inviting = null; fresh = {number, label: label || "New invite", code: out.code, link: out.link}; });
}
async function copy(text) {
  try { await navigator.clipboard.writeText(text); say("Copied."); } catch (_) { say("Couldn't copy: select it and copy it yourself.", true); }
}

// Every control is wired here, by what it says it does (data-act, data-submit, data-change), never by inline handlers.
const num = el => Number(el.dataset.n);
$("app").addEventListener("click", e => {
  const el = e.target.closest("[data-act]");
  if (!el) return;
  const act = el.dataset.act;
  if (act === "tip") return tipToggle(el);
  if (act === "edit-open") { editing = num(el); return draw(); }
  if (act === "edit-cancel") { editing = null; return draw(); }
  if (act === "end-open") { ending = num(el); return draw(); }
  if (act === "end-cancel") { ending = null; return draw(); }
  if (act === "end") return endBadge(num(el));
  if (act === "invite-open") { inviting = num(el); fresh = null; return draw(); }
  if (act === "invite-cancel") { inviting = null; return draw(); }
  if (act === "copy-link") return copy(fresh.link);
  if (act === "copy-code") return copy(fresh.code);
  if (act === "fresh-done") { fresh = null; return draw(); }
  if (act === "replace") return replaceInvite(num(el), el.dataset.i);
  if (act === "remove-ask") { removing = {number: num(el), invite: el.dataset.i}; return draw(); }
  if (act === "remove-cancel") { removing = null; return draw(); }
  if (act === "remove") return removeHolders(num(el), el.dataset.i);
});
$("app").addEventListener("submit", e => {
  const form = e.target.closest("[data-submit]");
  if (!form) return;
  e.preventDefault();
  const kind = form.dataset.submit;
  if (kind === "create") return create();
  if (kind === "edit") return saveEdit(num(form));
  if (kind === "invite") return newInvite(num(form));
});
$("app").addEventListener("change", e => {
  const el = e.target.closest("[data-change]");
  if (el && el.dataset.change === "invite") toggleInvite(num(el), el.dataset.i, el.checked);
});

load();
