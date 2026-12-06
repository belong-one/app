// The admin panel's script (belong/web/admin.html), served from this server alone: the page allows no inline script
// (server.py, ADMIN_CSP), so even a value drawn by mistake as markup can't run with the staff session's cookie.
// It is Belong staff's page on the account site (/staff: real accounts' numbers, badges, words and the person tools, for
// a staff account's own session).
const API = {state: "/staff/api/numbers", numbers: "/staff/api/numbers", badges: "/staff/api/badges",
             banned: "/staff/api/banned", people: "/staff/api/people/"};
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
  ["Public badges", [["public_badge_interest", "People who ask before a badge is reviewed"]]],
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
  $("matchmaker").textContent = state.matchmaker || "";
  $("matching-health").replaceChildren(...(state.matching ? matchingRows(state.matching) : []));
}

// How matching is doing (DemoSession.admin_matching): whether it is stopped and why, the last run, how pairs were
// decided, and each model's state. The server sends only counts, model names, fixed words and times; every value is
// set as text, never as markup.
const STOPPED_LABELS = {"board not real: listings with no account here": "Stopped: listings on the board have no account here",
                        "board not real: synthetic people on the board": "Stopped: synthetic people are on the board",
                        "board not real: a simulated person is taken over": "Stopped: a simulated person is taken over",
                        "no listing to match": "Nothing to match: no listing yet", "matching off": "Off: no Matchmaker AI",
                        "judge resting": "Waiting: the judge is resting after an error",
                        "embedder resting": "Waiting: the embedder is resting after an error"};
const when = t => t ? new Date(t.endsWith("Z") ? t : t + "Z").toLocaleString("en-US") : "Not yet";
const label = k => { const t = k.replace(/_/g, " "); return t.charAt(0).toUpperCase() + t.slice(1); };
function matchingRows(m) {
  const el = (tag, text, cls) => { const e = document.createElement(tag); e.textContent = text; if (cls) e.className = cls; return e; };
  const row = (k, v) => [el("dt", k), el("dd", fmt(v))];
  const head = t => [el("dt", t, "head")];
  const counts = (title, obj) => {
    const items = Object.entries(obj || {}).filter(([, n]) => typeof n === "number");
    return items.length ? [...head(title), ...items.flatMap(([k, n]) => row(label(k), n))] : [];
  };
  const model = (title, c) => !c ? [] : [...head(title), ...(c.model ? row("Model", c.model) : []),
    ...row("Requests out", c.requests_out ?? 0), ...row("Refused by the Warden", c.refused ?? 0),
    ...row("Resting", c.resting ? "Yes" : "No"),
    ...(c.last_error ? row("Last error", label(c.last_error) + (c.last_status ? ` (status ${c.last_status})` : "")) : []),
    ...counts("Tokens and calls", c.usage).slice(1)];
  const judge = m.judge ? {...m.judge, requests_out: m.requests_out, refused: m.refused} : null;
  return [...head("Status"), ...row("Matching", m.stopped ? (STOPPED_LABELS[m.stopped] || m.stopped) : "Running"),
    ...(m.stopped_at ? row("Stopped at", when(m.stopped_at)) : []), ...row("Last run", when(m.last_run_at)),
    ...counts("Last run's counts", m.last_run), ...counts("Dropped from answers", (m.last_run || {}).dropped),
    ...counts("Pairs by how decided", m.decided), ...model("Judge", judge), ...model("Embedder", m.embedder)];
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
  if (data.public) renderPublic(data.public);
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

// Public badges (badges.py, "Public badges"): counts by state, and each proposal's name, state and interest (floored),
// never who asked. One in review gets Approve (its proof kinds and whether it lapses) and Refuse (a reason); a made one
// Remove, a refused or removed one Clear, each confirmed first. Everything from the store is set as text. Every
// refusal code a row can carry (badges.REFUSALS: the fixed rule's and the review's) has its label.
const PUBLIC_STATES = {waiting: "Waiting for interest", reviewing: "In review", made: "Made", refused: "Refused", removed: "Removed"};
const SEVERITY_LABELS = {light: "Light", standard: "Standard", serious: "Serious", critical: "High stakes"};
const PROOF_LABELS = {identity_document: "Identity document", email_code: "Email code", public_register: "Public register",
                      issuer_confirms: "The issuer confirms", profile_code: "A code on a public profile"};
const REASON_LABELS = {official: "Looks official", look_alike: "A look-alike", wording: "Wording not allowed",
                       impersonation: "Impersonation", singles_out: "Singles out one person",
                       small_group: "One group: a private badge", unchecked: "Can't be checked",
                       illegal: "Against the law", harmful: "Harmful",
                       trust: "Looks like Belong speaks for it", contact: "Contact details",
                       shape: "Not 1 to 5 plain words", proof: "Proof Belong can't check",
                       not_opened: "Too few asked in time", too_broad: "Too broad",
                       unverifiable: "Can't be verified"};
// Applications (badges.py, "Applying"): counts by state only, floored, never who and never a proof. Belong's proof-check
// AI decides each one; there is nothing here to approve or refuse an application.
const APP_LABELS = {proof: "Waiting for proof", checking: "Being checked", held: "Held", closed: "Closed"};
const appLine = a => a ? Object.entries(APP_LABELS).map(([k, label]) => `${label.toLowerCase()} ${fmt(a[k])}`).join(" · ") : "";
let publicData = null, publicOpen = null, publicConfirm = null;
function publicSay(text, error) {
  $("public-status").className = error ? "err" : "ok";
  $("public-status").textContent = text || "";
}
function renderPublic(p) {
  publicData = p;
  $("public-counts").replaceChildren(...Object.entries(p.counts).flatMap(([k, n]) => [el("dt", "", PUBLIC_STATES[k] || k), el("dd", "", fmt(n))]));
  $("public-review").textContent = (p.reviewer ? "Belong's review agent reviews each one." : "No review agent runs here: review each one by hand.") +
    " Applications are decided by Belong's proof-check AI" + (p.checker ? "" : ", which isn't on here") + ".";
  $("public-apps").replaceChildren(...Object.entries(APP_LABELS).flatMap(([k, label]) => [el("dt", "", label), el("dd", "", fmt((p.applications || {})[k]))]));
  const list = $("public-list");
  list.replaceChildren(...p.rows.map(r => {
    const li = el("li", "found");
    li.append(el("p", "heading-s", r.name));
    li.append(el("p", "", `${PUBLIC_STATES[r.state] || r.state} · asked by ${fmt(r.asks)} · since ${r.proposed_on}` +
      (!r.proof && r.asked && r.state !== "refused" ? ` · proposed: ${r.asked.kinds.map(k => PROOF_LABELS[k] || k).join(", ")}` : "") +
      (r.proof ? ` · ${r.proof.kinds.map(k => PROOF_LABELS[k] || k).join(", ")} · ${r.proof.lapses ? "lapses" : "doesn't lapse"}` : "") +
      (r.severity ? ` · ${SEVERITY_LABELS[r.severity] || r.severity}` : "") +
      (r.why ? ` · ${REASON_LABELS[r.why] || r.why}` : "")));
    if (r.applications && (r.state === "made" || r.state === "removed")) li.append(el("p", "caption secondary", "Applications: " + appLine(r.applications)));
    const actions = el("div", "row-actions");
    const button = (label, cls, act) => { const b = el("button", `btn ${cls} sm`, label); b.type = "button"; b.dataset.public = act; b.dataset.ref = r.ref; actions.append(b); };
    if (r.state === "reviewing") {
      button("Approve", "secondary", "open-approve");
      button("Refuse", "secondary", "open-refuse");
    } else if (r.state === "made") {
      button(publicConfirm === r.ref ? "Remove for everyone" : "Remove", publicConfirm === r.ref ? "destructive" : "secondary", publicConfirm === r.ref ? "remove" : "ask");
    } else if (r.state === "refused" || r.state === "removed") {
      button(publicConfirm === r.ref ? "Clear the name" : "Clear", publicConfirm === r.ref ? "destructive" : "ghost", publicConfirm === r.ref ? "clear" : "ask");
    }
    if (publicConfirm === r.ref) button("Cancel", "ghost", "cancel");
    li.append(actions);
    if (publicOpen && publicOpen.ref === r.ref) li.append(publicSheet(r, publicOpen.kind));
    return li;
  }));
}
function publicSheet(r, kind) {
  const form = el("form", "");
  form.noValidate = true;
  form.dataset.ref = r.ref;
  form.dataset.kind = kind;
  if (kind === "approve") {
    const set = el("fieldset", "");
    set.append(el("legend", "field-label", "What proof shows it"));
    for (const k of publicData.kinds) {
      const label = el("label", "body-s");
      const box = el("input", "");
      box.type = "checkbox"; box.name = "proof"; box.value = k;
      box.checked = !!(r.asked && r.asked.kinds.includes(k));  // what the asker's agent proposed, to keep or correct
      label.append(box, " ", PROOF_LABELS[k] || k);
      set.append(label, el("br"));
    }
    const lapse = el("label", "body-s");
    const sw = el("input", "");
    sw.type = "checkbox"; sw.name = "lapses"; sw.checked = r.asked ? r.asked.lapses : true;
    lapse.append(sw, " Lasts until the proof expires or a year passes");
    // How serious it is (badges.SEVERITIES): what the setup and the checks are told, so how hard proving it is.
    const severity = el("select", "select");
    severity.name = "severity";
    severity.setAttribute("aria-label", "How serious it is");
    for (const [v, label] of Object.entries(SEVERITY_LABELS)) { const o = el("option", "", label); o.value = v; severity.append(o); }
    severity.value = "standard";
    // Whether every kind picked is needed together as one proof, or any one is enough (badges.py: Belong's choice).
    const both = el("label", "body-s");
    const tg = el("input", "");
    tg.type = "checkbox"; tg.name = "together"; tg.checked = false;
    both.append(tg, " All of these together");
    form.append(set, both, el("br"), lapse, severity);
  } else {
    const select = el("select", "select");
    select.name = "reason";
    select.setAttribute("aria-label", "Why");
    for (const c of publicData.reasons) { const o = el("option", "", REASON_LABELS[c] || c); o.value = c; select.append(o); }
    form.append(select);
  }
  const go = el("button", "btn secondary sm", kind === "approve" ? "Approve" : "Refuse");
  go.type = "submit";
  const row = el("div", "row-actions");
  row.append(go);
  form.append(row);
  return form;
}
async function publicCall(body, done) {
  const data = await badgeCall(body);
  if (!data) return;
  publicOpen = null; publicConfirm = null;
  renderBadges(data);
  publicSay(done);
}
// The page's script policy allows no inline handlers (server.py, ADMIN_CSP): the public badges' buttons are found here.
$("public-list").addEventListener("click", ev => {
  const b = ev.target.closest("[data-public]");
  if (!b) return;
  const act = b.dataset.public, ref = b.dataset.ref;
  if (act === "open-approve" || act === "open-refuse") { publicOpen = {ref, kind: act.slice(5)}; publicConfirm = null; }
  else if (act === "ask") { publicConfirm = ref; publicOpen = null; }
  else if (act === "cancel") publicConfirm = null;
  else if (act === "remove") return publicCall({public: "remove", ref, confirm: true}, "Removed.");
  else if (act === "clear") return publicCall({public: "clear", ref}, "Cleared.");
  renderPublic(publicData);
});
$("public-list").addEventListener("submit", ev => {
  ev.preventDefault();
  const form = ev.target, ref = form.dataset.ref;
  if (form.dataset.kind === "approve") {
    const proof = [...form.querySelectorAll('input[name="proof"]:checked')].map(i => i.value);
    if (!proof.length) return publicSay("Pick the proof that shows it.", true);
    publicCall({public: "approve", ref, proof, together: form.querySelector('input[name="together"]').checked,
      lapses: form.querySelector('input[name="lapses"]').checked,
      severity: form.querySelector('select[name="severity"]').value}, "Approved.");
  } else {
    publicCall({public: "refuse", ref, reason: form.querySelector("select").value}, "Refused.");
  }
});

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
  // Staff are signed in with their own account.
  $("people").hidden = false;
  $("words-title").closest("section").hidden = false;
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
