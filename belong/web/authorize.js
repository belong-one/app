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
  let gender = null, sent = false, busy = false;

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
    show("or", passkeys || (state.accounts || []).length > 0);
    $("number").placeholder = signin.made_up_only ? MADE_UP : ANY_NUMBER;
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

  async function signUp() {
    if (!sent) return sendCode();
    const out = await step("sign_up", { name: $("name").value.trim(), age: $("age").value.trim(), gender,
      username: $("uname").value.trim() || null, number: $("number").value.trim(), code: $("code").value.trim() });
    if (out) start();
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
  $("signup").addEventListener("click", signUp);
  $("resend").addEventListener("click", sendCode);
  $("number").addEventListener("input", () => { if (sent) { sent = false; show("code-row", false); $("signup").textContent = "Send code"; } });
  for (const b of $("gender").querySelectorAll("button")) b.addEventListener("click", () => pick(b));
  $("approve").addEventListener("click", () => finish("approve"));
  $("deny").addEventListener("click", () => finish("deny"));
  start();
})();
