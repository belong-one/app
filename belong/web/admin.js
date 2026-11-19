// The admin panel's script (belong/web/admin.html), served from this server alone: the page allows no inline script
// (server.py, ADMIN_CSP), so even a value drawn by mistake as markup can't run with the staff session's cookie.
// Two places serve it: Belong staff's page on the account site (/staff: real accounts' numbers, badges, words and the
// person tools, for a staff account's own session) and the demo's (/demo/admin: the demo's numbers and badges alone).
const STAFF_PAGE = location.pathname === "/staff";
const API = STAFF_PAGE
  ? {state: "/staff/api/numbers", numbers: "/staff/api/numbers", badges: "/staff/api/badges", banned: "/staff/api/banned",
     people: "/staff/api/people/"}
  : {state: "/api/admin", numbers: "/api/admin", badges: "/api/admin/badges", banned: null, people: null};
// Each number in belong/plans.py, under the heading it belongs to, with what it means. The server holds the ranges
// and checks every change (plans.validated); the page only shows them.
const GROUPS = [
  ["Free", [["free_tokens_per_day", "Tokens a day for the agents"],
            ["warn_at_percent", "Notice at this percent of the day's allowance"]]],
  ["Monthly", [["monthly_price_usd", "Price a month, in dollars"],
               ["monthly_tokens_per_day", "Tokens a day, a cap for extreme cases"]]],
  ["Verification", [["verification_fee_usd", "ID check on Free, in dollars"], ["id_check_tries", "Failed tries per paid ID check"]]],
  ["Compute puzzle", [["pow_bits", "Difficulty, in leading zero bits"],
                      ["pow_minutes", "Minutes a puzzle can be used"]]],
  ["Text messages", [["sms_sends_per_number_per_day", "Codes sent to one number a day, whoever asks (more than one sign-up may ask for)"],
                     ["sms_wrong_codes_per_number", "Wrong codes before a number's code is dropped"],
                     ["sms_starts_per_account_per_day", "Codes one sign-up may ask for a day"],
                     ["sms_wrong_codes_per_account_per_day", "Wrong codes one sign-up may type a day"],
                     ["sms_code_minutes", "Minutes a code works"]]],
  ["Signing in", [["session_days", "Days a browser stays signed in after its last visit"],
                  ["session_max_days", "Days a sign-in lasts at most"],
                  ["accounts_per_hour", "New accounts an hour"],
                  ["accounts_max", "Accounts in all"],
                  ["ai_accounts_per_hour", "New accounts an hour from an AI's sign-in"],
                  ["ai_accounts_max", "Accounts from an AI's sign-in in all"]]],
];
const DOOR_LABELS = {known_client: "Registered AI client", proof_of_work: "Compute puzzle", sms: "Text message",
                     id_check: "ID check at sign-up"};
const PLAN_LABELS = {free: "Free", monthly: "Monthly"};
const ID_CHECK_DOOR = "ID check";  // a person card's door for an account opened through the ID check (DemoSession.ADMIN_DOORS)
const $ = id => document.getElementById(id);
const esc = s => String(s).replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const fmt = n => typeof n === "number" ? n.toLocaleString("en-US") : String(n);  // "fewer than 20" as it is
let shown = {};
// Text messages and the ID check (the server's switch): while they're off, the state says "verify": false and holds
// none of their numbers or counts, and the person card offers no verification.
let verifyShown = true;

// Belong staff's added words, masked: every value set as text, never as markup.
const MODE_LABELS = {t: "whole word", s: "inside words"};
const CAT_LABELS = {slur: "slur", abuse: "abuse", hate: "hate symbol or number"};
function renderWords(rows) {
  const list = $("words-list");
  list.replaceChildren(...(rows || []).map(r => {
    const li = document.createElement("li");
    li.className = "find-row";
    const text = document.createElement("span");
    text.className = "body-s";
    text.style.flex = "1";
    text.textContent = `${r.first}…, ${r.letters} letters, ${MODE_LABELS[r.mode] || r.mode}, ${CAT_LABELS[r.cat] || r.cat}${r.added ? `, added ${r.added}` : ""}`;
    const remove = document.createElement("button");
    remove.className = "btn ghost sm";
    remove.type = "button";
    remove.textContent = "Remove";
    remove.addEventListener("click", () => wordCall({remove: r.id}, "Removed."));
    li.append(text, remove);
    return li;
  }));
}
function wordSay(text, error) {
  $("words-status").className = error ? "err" : "ok";
  $("words-status").textContent = text;
}
async function wordCall(body, done) {
  const res = await fetch(API.banned, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
  const data = await res.json();
  if (!res.ok) return wordSay(data.error || "Couldn't change the list.", true);
  renderWords(data.banned_extra);
  wordSay(done);
}
$("words-form").addEventListener("submit", async ev => {
  ev.preventDefault();
  const word = $("word").value.trim();
  if (!word) return wordSay("Type a word first.", true);
  await wordCall({add: word, mode: $("word-mode").value, category: $("word-cat").value}, "Added.");
  $("word").value = "";
});

function render(state) {
  renderWords(state.banned_extra);
  shown = state.numbers;
  verifyShown = state.verify !== false;
  const groups = GROUPS.map(([title, rows]) => [title, rows.filter(([name]) => name in state.numbers)]).filter(([, rows]) => rows.length);
  $("groups").innerHTML = groups.map(([title, rows], g) => `<section class="group" aria-labelledby="g-${g}">
      <h2 class="heading-s" id="g-${g}">${esc(title)}</h2>
      <div class="numbers">${rows.map(([name, label]) => {
        const r = state.ranges[name];
        return `<div class="number">
          <label class="field-label" for="n-${name}">${esc(label)}</label>
          <input class="input" id="n-${name}" name="${name}" type="number" inputmode="numeric" step="1"
                 min="${r.min}" max="${r.max}" value="${state.numbers[name]}" aria-describedby="r-${name}">
          <p class="range" id="r-${name}">From ${fmt(r.min)} to ${fmt(r.max)}. Default ${fmt(r.default)}.</p>
        </div>`;
      }).join("")}</div></section>`).join("");
  const rows = (head, obj, labels) => `<dt class="head">${esc(head)}</dt>` +
    Object.entries(obj).map(([k, n]) => `<dt>${esc(labels[k] || k)}</dt><dd>${esc(fmt(n))}</dd>`).join("");
  const block = (title, c) => `<dt class="head">${esc(title)}</dt><dd></dd><dt>All accounts</dt><dd>${esc(fmt(c.accounts))}</dd>` +
    rows("By way in", c.by_door, DOOR_LABELS) + rows("By plan", c.by_plan, PLAN_LABELS) +
    (c.verified === undefined ? "" : `<dt class="head">Verification</dt><dt>Verified</dt><dd>${esc(fmt(c.verified))}</dd>` +
    `<dt>Not verified</dt><dd>${esc(fmt(c.not_verified))}</dd>`);
  // With kept accounts, those are counted from the database (each count under 20 said only as "fewer than 20"),
  // and the simulated people, which nothing keeps, separately.
  const paid = state.payments ? `<dt class="head">Payments</dt><dd></dd>` +
    (state.payments.fees_paid === undefined ? "" : `<dt>Fees paid</dt><dd>${esc(fmt(state.payments.fees_paid))}</dd>`) +
    `<dt>Live Monthly subscriptions</dt><dd>${esc(fmt(state.payments.monthly_live))}</dd>` : "";
  $("counts").innerHTML = state.stored
    ? block("Kept accounts", state.stored) + paid + block("Simulated people", state.counts)
    : block("Accounts", state.counts);
}

function say(text, error) {
  $("status").className = error ? "err" : "ok";
  $("status").textContent = text;
}

async function load() {
  const res = await fetch(API.state);
  const data = await res.json();
  if (!res.ok) return say(data.error || "Couldn't load the admin panel.", true);
  render(data);
  people(data.people || {});
}

$("numbers-form").addEventListener("submit", async ev => {
  ev.preventDefault();
  const changes = {};
  for (const input of $("groups").querySelectorAll("input")) {
    const value = Number(input.value);
    if (input.value.trim() === "" || !Number.isInteger(value)) {
      input.focus();
      return say("Each number must be a whole number.", true);
    }
    if (value !== shown[input.name]) changes[input.name] = value;
  }
  if (!Object.keys(changes).length) return say("Nothing changed.");
  $("save").disabled = true;
  try {
    const res = await fetch(API.numbers, {method: "POST", headers: {"Content-Type": "application/json"},
                                           body: JSON.stringify({numbers: changes})});
    const data = await res.json();
    // The server names a number by its key: say it as the page labels it.
    const labels = Object.fromEntries(GROUPS.flatMap(([, rows]) => rows));
    if (!res.ok) return say((data.error || "Couldn't save.").replace(/\b[a-z_]+_[a-z_]+\b/g, k => labels[k] ? `“${labels[k]}”` : k), true);
    render(data);
    say(data.changed.length === 1 ? "Saved 1 change." : `Saved ${data.changed.length} changes.`);
  } finally {
    $("save").disabled = false;
  }
});

// Private badges: counts, and finding and revoking one by its number.
const BADGE_LABELS = {live: "Live", ended: "Ended", revoked: "Revoked", holdings: "Holdings"};
let found = null, asking = false;
function badgeSay(text, error) {
  $("badge-status").className = error ? "err" : "ok";
  $("badge-status").textContent = text;
}
function renderBadges(data) {
  $("badge-counts").innerHTML = Object.entries(data.badges).map(([k, n]) => `<dt>${esc(BADGE_LABELS[k] || k)}</dt><dd>${esc(fmt(n))}</dd>`).join("");
  if (!found) { $("badge-found").innerHTML = ""; return; }
  $("badge-found").innerHTML = `<div class="found"${asking ? ' role="alertdialog" aria-labelledby="revoke-title"' : ""}>
    <p class="heading-s" id="revoke-title">${asking ? `Revoke ${esc(found.name)}?` : esc(found.name)}</p>
    <p>No. ${esc(found.number)} · issued by ${esc(found.issuer_name)}${found.status === "seeded" ? " · the demo's seeded badge" : ""}</p>
    ${asking ? "<p>It ends for every holder at once, and listings that ask for it stop matching. Holders keep their accounts. This can't be undone.</p>" : ""}
    <div class="row-actions">${asking
      ? `<button class="btn secondary sm" type="button" data-badge="cancel">Cancel</button><button class="btn destructive sm" type="button" data-badge="revoke">Revoke</button>`
      : `<button class="btn secondary sm" type="button" data-badge="ask">Revoke</button>`}</div></div>`;
}
async function badgeCall(body) {
  const res = await fetch(API.badges, body ? {method: "POST", headers: {"Content-Type": "application/json"},
                                                         body: JSON.stringify(body)} : undefined);
  const data = await res.json();
  if (!res.ok) { badgeSay(data.error || "Couldn't reach the badges.", true); return null; }
  return data;
}
async function loadBadges() {
  const data = await badgeCall();
  if (data) renderBadges(data);
}
$("badge-form").addEventListener("submit", async ev => {
  ev.preventDefault();
  const number = Number($("badge-number").value.trim());
  if (!Number.isInteger(number) || number <= 0) return badgeSay("A badge's number is a whole number.", true);
  const data = await badgeCall({find: number});
  if (!data) return;
  found = data.found; asking = false;
  badgeSay(found ? "" : "No live badge has that number.", !found);
  renderBadges(data);
});
// The page's script policy allows no inline handlers (server.py, ADMIN_CSP): the badge's buttons are found here.
$("badge-found").addEventListener("click", ev => {
  const act = ev.target.closest("[data-badge]")?.dataset.badge;
  if (act === "ask" || act === "cancel") { asking = act === "ask"; loadBadges(); }
  else if (act === "revoke") revokeBadge();
});
async function revokeBadge() {
  const data = await badgeCall({revoke: found.number, confirm: true});
  if (!data) return;
  badgeSay(data.revoked ? `Revoked No. ${found.number}.` : "That badge had already ended.");
  found = null; asking = false;
  renderBadges(data);
}

// Belong staff's person tools (admin_people.py): for a staff account's own session, a search by part of a username,
// and one account's card with its three actions. Everything that came from a person or the store is set with
// textContent on elements made here, never as markup.
const GENDER_WORDS = {woman: "Female", man: "Male", nonbinary: "Other"};
let person = null, removing = false;
function peopleSay(text, error) {
  $("people-status").className = error ? "err" : "ok";
  $("people-status").textContent = text || "";
}
function people(state) {
  // On the account site staff are signed in with their own account; the demo has no person tools and no word list.
  $("people").hidden = !STAFF_PAGE;
  $("words-title").closest("section").hidden = !STAFF_PAGE;
  $("people-off").hidden = !!state.on;
  $("people-tools").hidden = !state.on || !state.signed_in;
}
async function staffCall(path, body) {
  const res = await fetch(path, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body || {})});
  let data = {};
  try { data = await res.json(); } catch (e) { data = {}; }
  if (res.status === 404 || res.status === 401) { location.reload(); return null; }
  if (!res.ok) { peopleSay(data.error || "That didn't work.", true); return null; }
  return data;
}
function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = String(text);
  return node;
}
$("people-search").addEventListener("submit", async ev => {
  ev.preventDefault();
  const q = $("people-q").value.trim();
  if (!/^[A-Za-z0-9_]{2,20}$/.test(q)) return peopleSay("Type at least 2 letters, digits or _.", true);
  const data = await staffCall(API.people + "search", {q});
  if (!data) return;
  peopleSay(data.usernames.length ? "" : "No username has that in it.");
  $("people-results").replaceChildren(...data.usernames.map(name => {
    const li = el("li");
    const b = el("button", "btn ghost sm", name);
    b.type = "button";
    b.addEventListener("click", () => openPerson(name));
    li.append(b);
    return li;
  }));
  $("people-more").hidden = !data.more;
});
async function openPerson(name) {
  const data = await staffCall(API.people + "open", {username: name});
  if (!data) return;
  person = data.card; removing = false;
  peopleSay("");
  drawPerson();
}
async function act(path, body, done) {
  const data = await staffCall(path, {username: person.username, ...body});
  if (!data) return;
  person = data.card; removing = false;
  drawPerson();
  peopleSay(data.said || done);
}
function drawPerson() {
  const box = $("person");
  if (!person) return box.replaceChildren();
  const c = person, lim = c.daily_limit;
  const dl = el("dl", "counts");
  const row = (label, value, how) => {
    const dd = el("dd", "", value);
    if (how) dd.append(" ", el("span", "how", how));
    dl.append(el("dt", "", label), dd);
  };
  row("Username", c.username);
  row("First name", c.first_name);
  row("Way in", c.door);
  row("Plan", c.plan === "monthly" ? "Monthly" : "Free");
  if (verifyShown) row("Verified", c.verified ? "Yes" : "No", c.verified ? (c.verified_by === "staff" ? "by Belong staff" : "by the ID check") : "");
  row("Age band", c.age_band, verifyShown ? c.facts : "");
  row("Gender", GENDER_WORDS[c.gender] || c.gender, verifyShown ? c.gender_facts || c.facts : "");
  row("Tokens today", c.tokens_today.toLocaleString("en-US"), c.tokens_today_note);
  row("Daily allowance", (lim.own ?? lim.default).toLocaleString("en-US"), lim.own === null ? "Free's default" : "set by Belong");
  const card = el("div", "found");
  card.append(el("p", "heading-s", c.username), dl);
  if (!lim.applies) card.append(el("p", "", "On Monthly: its own daily allowance applies on Free only."));
  const actions = el("div", "row-actions");
  if (!verifyShown) {
    // nothing to verify or remove while the ID check is off
  } else if (!c.verified) {
    const v = el("button", "btn secondary sm", "Verify by hand");
    v.type = "button";
    v.addEventListener("click", () => act(API.people + "verify", {confirm: true}, "Verified."));
    actions.append(v);
  } else if (c.door === ID_CHECK_DOOR) {
    // opened through the ID check itself: the server never removes it (DemoSession.unverify_problem), so no button
    actions.append(el("p", "range", "Opened through the ID check, so its verification can't be removed. Set its daily allowance to 0 instead."));
  } else if (!removing) {
    const r = el("button", "btn secondary sm", "Remove verification");
    r.type = "button";
    r.addEventListener("click", () => { removing = true; drawPerson(); });
    actions.append(r);
  }
  card.append(actions);
  if (verifyShown && c.verified && removing) {
    const sheet = el("div", "");
    sheet.setAttribute("role", "alertdialog");
    sheet.setAttribute("aria-label", "Remove verification");
    sheet.append(el("p", "", "Their matches will see that they're not verified, and matches for verified people only stop connecting. They're told in their receipts and their chat."));
    if (c.verified_by === "id_check") sheet.append(el("p", "warn", "This account passed the ID check. Removing it can't be undone by Belong; they would need to pay for the check again."));
    const row2 = el("div", "row-actions");
    const cancel = el("button", "btn secondary sm", "Cancel");
    cancel.type = "button";
    cancel.addEventListener("click", () => { removing = false; drawPerson(); });
    const go = el("button", "btn destructive sm", "Remove verification");
    go.type = "button";
    go.addEventListener("click", () => act(API.people + "unverify", {confirm: true, id_check_confirmed: c.verified_by === "id_check"}, "Verification removed."));
    row2.append(cancel, go);
    sheet.append(row2);
    card.append(sheet);
  }
  const form = el("form", "");
  form.noValidate = true;
  form.style.marginTop = "var(--space-4)";
  const label = el("label", "field-label", "Daily allowance on Free, in tokens");
  label.htmlFor = "own-limit";
  const input = el("input", "input");
  input.id = "own-limit"; input.type = "number"; input.min = "0"; input.step = "1"; input.inputMode = "numeric";
  input.value = lim.own ?? "";
  input.placeholder = String(lim.default);
  const save = el("button", "btn secondary sm", "Save");
  save.type = "submit";
  const back = el("button", "btn ghost sm", "Back to the Free default");
  back.type = "button";
  back.disabled = lim.own === null;
  back.addEventListener("click", () => act(API.people + "limit", {tokens: null}, "Back to the Free default."));
  const line = el("div", "limit-row");
  line.append(input, save, back);
  form.append(label, line, el("p", "range", "0 pauses their agents until it changes. On Monthly its own cap applies, so subscribing lifts a 0."));
  form.addEventListener("submit", ev => {
    ev.preventDefault();
    const n = Number(input.value);
    if (input.value.trim() === "" || !Number.isInteger(n) || n < 0) return peopleSay("A daily allowance is a whole number, 0 or more.", true);
    act(API.people + "limit", {tokens: n}, "Saved.");
  });
  card.append(form);
  box.replaceChildren(card);
}

load();
loadBadges();
