// Belong's sign-in and consent page for a person's own AI (authorize.html; server.flow_step). Every value that came
// from the AI or the server is written with textContent, never as markup. Nothing submits by itself: Connect needs the
// person's click, and the page goes back to the AI only to the address the server returned.
(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const app = $("app");
  const request = app.dataset.request || "";
  const MADE_UP = "A made-up number, like +44 7700 900123";
  const ANY_NUMBER = "Starting with + and your country code";
  const STOPPED = "The passkey step was cancelled or timed out.";
  let gender = null, sent = false, busy = false, viaGoogle = false;
  // Text messages off (the server's switch): no phone number on the page, and Create account solves the server's
  // compute puzzle here (only its answer is sent) in place of a code.
  const texts = () => !!$("number");

  const b64u = buf => btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  const unb64u = s => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((s.length + 3) % 4)), c => c.charCodeAt(0));

  function show(id, on) { $(id).hidden = !on; }
  function error(where, text) {
    const el = $(where);
    el.textContent = text || "";
    el.hidden = !text;
  }

  async function step(name, body = {}, where = "signin-err") {
    if (busy) return null;
    busy = true;
    try {
      const r = await fetch("/oauth/flow/" + name, {
        method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ request, ...body }) });
      let data = {};
      try { data = await r.json(); } catch (_) { data = {}; }
      if (!r.ok) {
        if (r.status === 400 && data.error && /expired/.test(data.error)) { fatal(data.error); return null; }
        error(where, data.error || "Something went wrong. Try again.");
        return null;
      }
      error(where, "");
      return data;
    } catch (_) {
      error(where, "Belong couldn't be reached. Try again.");
      return null;
    } finally {
      busy = false;
    }
  }

  function fatal(text) {
    show("signin", false);
    show("consent", false);
    error("fatal", text);
  }

  function renderSignin(state) {
    const list = $("accounts");
    list.textContent = "";
    for (const a of state.accounts || []) {
      const li = document.createElement("li");
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn secondary block";
      const name = document.createElement("span");
      name.textContent = "Continue as " + a.first_name;
      btn.appendChild(name);
      if (a.username) {
        const who = document.createElement("span");
        who.className = "who";
        who.textContent = a.username;
        btn.appendChild(who);
      }
      btn.addEventListener("click", async () => { if (await step("continue", { label: a.label })) start(); });
      li.appendChild(btn);
      list.appendChild(li);
    }
    const signin = state.signin || {};
    const passkeys = !!(signin.available && signin.rp_ok);
    show("passkey", passkeys);
    for (const b of document.querySelectorAll(".google")) b.hidden = !state.google;
    // Back from Google with an account still to make: its details only (no email or password), on New user?.
    viaGoogle = !!state.pending_google;
    for (const r of document.querySelectorAll(".with-email")) r.hidden = viaGoogle;
    // No empty box of other ways, and no "or" with nothing before it, when email is the only way.
    show("in-others", passkeys || !!state.google);
    show("in-or", passkeys || !!state.google);
    show("up-others", !viaGoogle && !!state.google);
    show("up-or", !viaGoogle && !!state.google);
    if (viaGoogle) pickTab($("tab-up"));
    if (texts()) $("number").placeholder = signin.made_up_only ? MADE_UP : ANY_NUMBER;
    show("signin", true);
    show("consent", false);
  }

  function renderConsent(consent) {
    const known = !!consent.maker;
    const name = consent.this_computer && !known ? "a program on this computer" : consent.who;
    $("consent-title").textContent = "Connect " + name + " to Belong?";
    $("who").textContent = known ? consent.who + ", by " + consent.maker : consent.who;
    const self = $("self-named");
    self.textContent = consent.self_named ? "Calls itself " + consent.self_named : "";
    self.hidden = !consent.self_named;
    $("returns").textContent = consent.this_computer ? "" : "Signs in through " + consent.returns_to;
    show("returns", !consent.this_computer);
    const can = $("can");
    can.textContent = "";
    for (const line of consent.can || []) {
      const li = document.createElement("li");
      li.textContent = line;
      can.appendChild(li);
    }
    $("consent-line").textContent = consent.this_computer
      ? "Only connect if you started this on this computer just now."
      : "Only connect if you started this from your own AI just now.";
    show("signin", false);
    show("consent", true);
  }

  async function start() {
    const state = await step("start");
    if (!state) return;
    if (state.signed_in) renderConsent(state.consent);
    else renderSignin(state);
  }

  async function passkey() {
    const o = await step("passkey/options");
    if (!o || !o.passkey) return;
    const pk = o.passkey;
    let cred;
    try {
      cred = await navigator.credentials.get({ publicKey: { challenge: unb64u(pk.challenge), rpId: pk.rpId,
        timeout: pk.timeout, userVerification: "required", allowCredentials: [] } });
    } catch (_) { error("signin-err", STOPPED); return; }
    if (!cred) return;
    const r = cred.response;
    const done = await step("passkey/finish", { rawId: b64u(cred.rawId), response: {
      clientDataJSON: b64u(r.clientDataJSON), authenticatorData: b64u(r.authenticatorData),
      signature: b64u(r.signature), userHandle: r.userHandle ? b64u(r.userHandle) : "" } });
    if (done) start();
  }

  async function sendCode() {
    const out = await step("sms_start", { number: $("number").value.trim() });
    if (!out) return;
    sent = true;
    $("sent").textContent = out.code;
    show("code-row", true);
    $("signup").textContent = "Create account";
    $("code").focus();
  }

  function zeroBits(bytes) {
    let n = 0;
    for (const b of bytes) { if (b === 0) { n += 8; continue; } return n + Math.clz32(b) - 24; }
    return n;
  }

  async function solve(c) {
    const enc = new TextEncoder();
    for (let n = 0; ; n++) {
      const d = new Uint8Array(await crypto.subtle.digest("SHA-256", enc.encode(c.challenge + ":" + n)));
      if (zeroBits(d) >= c.bits) return String(n);
      if (n % 2000 === 1999) await new Promise(r => setTimeout(r, 0));
    }
  }

  async function signUp(e) {
    if (e) e.preventDefault();
    const typed = { name: $("name").value.trim(), birthday: $("birthday").value, gender,
                    username: $("uname").value.trim() || null };
    if (viaGoogle) typed.via = "google";
    else {
      if ($("up-email").value.trim() !== $("up-email-2").value.trim()) return error("signin-err", "The two email addresses aren't the same.");
      Object.assign(typed, { email: $("up-email").value.trim(), password: $("up-password").value,
                             password_again: $("up-password-2").value });
    }
    if (!texts()) {
      const p = await step("puzzle");
      if (!p || !p.puzzle) return;
      $("signup").disabled = true;
      let counter;
      try { counter = await solve(p.puzzle); } finally { $("signup").disabled = false; }
      const out = await step("sign_up", { ...typed, proof: { challenge: p.puzzle.challenge, counter } });
      if (out) start();
      return;
    }
    if (!sent) return sendCode();
    const out = await step("sign_up", { ...typed, number: $("number").value.trim(), code: $("code").value.trim() });
    if (out) start();
  }

  async function signIn(e) {
    e.preventDefault();
    if (!$("in-person").checked) return error("signin-err", "Confirm you're a person first.");
    const p = await step("signin_puzzle");
    if (!p || !p.puzzle) return;
    $("in-go").disabled = true;
    let counter;
    try { counter = await solve(p.puzzle); } finally { $("in-go").disabled = false; }
    const out = await step("signin", { email: $("in-email").value.trim(), password: $("in-password").value,
                                       proof: { challenge: p.puzzle.challenge, counter } });
    if (out) start();
  }

  async function google() {
    const out = await step("google", { back: location.pathname + location.search });
    if (out && typeof out.redirect === "string" && out.redirect.startsWith("/auth/google/start?")) location.assign(out.redirect);
  }

  const tabs = [...document.querySelectorAll('[role="tab"]')];
  function pickTab(t) {
    for (const b of tabs) {
      const on = b === t;
      b.classList.toggle("on", on); b.setAttribute("aria-selected", String(on)); b.tabIndex = on ? 0 : -1;
      $(b.getAttribute("aria-controls")).hidden = !on;
    }
  }

  function pick(button) {
    gender = button.dataset.gender;
    for (const b of $("gender").querySelectorAll("button")) {
      const on = b === button;
      b.classList.toggle("on", on);
      b.setAttribute("aria-checked", String(on));
    }
  }

  async function finish(name) {
    const out = await step(name, {}, "consent-err");
    if (out && typeof out.redirect === "string") location.assign(out.redirect);
  }

  if (!request) return;  // a refusal shown on the page itself
  $("passkey").addEventListener("click", passkey);
  $("up-form").addEventListener("submit", signUp);
  $("in-form").addEventListener("submit", signIn);
  for (const b of document.querySelectorAll(".google")) b.addEventListener("click", google);
  for (const t of tabs) t.addEventListener("click", () => pickTab(t));
  if (texts()) {
    $("resend").addEventListener("click", sendCode);
    $("number").addEventListener("input", () => { if (sent) { sent = false; show("code-row", false); $("signup").textContent = "Send code"; } });
  }
  for (const b of $("gender").querySelectorAll("button")) b.addEventListener("click", () => pick(b));
  $("approve").addEventListener("click", () => finish("approve"));
  $("deny").addEventListener("click", () => finish("deny"));
  start();
})();
