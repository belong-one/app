// The account page (account.html; server.account_page and /me/...). Every value from the server is written with
// textContent, never as markup. Signed out, the page goes to the website's sign-in page.
(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  let state = null;

  const b64u = buf => btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  const unb64u = s => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((s.length + 3) % 4)), c => c.charCodeAt(0));
  const day = d => { if (!d) return ""; const t = new Date(d + "T12:00:00Z"); return t.toLocaleDateString(undefined, { year: "numeric", month: "long", day: "numeric" }); };

  function say(where, text) { const el = $(where); el.textContent = text || ""; el.hidden = !text; }

  async function call(path, body, where) {
    let r, data = {};
    try {
      r = await fetch(path, { method: body === undefined ? "GET" : "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
      try { data = await r.json(); } catch (_) { data = {}; }
    } catch (_) { say(where || "page-err", "Belong couldn't be reached. Try again."); return null; }
    if (r.status === 401) { location.replace(data.signin || "https://belong.one/signin.html"); return null; }
    if (!r.ok) { say(where || "page-err", data.error || "That didn't work. Try again."); return null; }
    if (where) say(where, "");
    if (typeof data.next === "string" && data.account === null) { location.replace(data.next); return null; }
    if (data.account) render(data.account);
    return data;
  }

  function row(text, small, button) {
    const r = document.createElement("div"); r.className = "row wide";
    const v = document.createElement("span"); v.className = "v";
    const b = document.createElement("b"); b.textContent = text; v.append(b);
    if (small) { const s = document.createElement("small"); s.textContent = small; v.append(s); }
    r.append(v, button || document.createElement("span"));
    return r;
  }

  function trash(label) {
    const b = document.createElement("button"); b.type = "button"; b.className = "icon"; b.setAttribute("aria-label", label);
    b.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16"/><path d="M10 11v6M14 11v6"/><path d="M6 7l1 13h10l1-13"/><path d="M9 7V4h6v3"/></svg>';
    return b;
  }

  function render(a) {
    state = a;
    $("who").textContent = "Signed in as " + a.first_name;
    $("v-name").textContent = a.first_name;
    $("v-username").textContent = a.username || "";
    $("v-email").textContent = a.login_email || "";
    $("v-password").textContent = a.password_set ? (a.password_on ? "Changed " + day(a.password_on) : "Set") : "None";
    $("google-row").hidden = !a.google;
    const needs = !a.password_set && !a.google;
    // No password yet: a small "Add" on the Password row opens the form in place.
    $("addpw-open").hidden = !needs;
    $("pw-change").hidden = needs;
    if (!needs) $("addpw").hidden = true;
    $("addpw-email-row").hidden = !!a.login_email;
    // Passkeys
    $("passkeys-part").hidden = !a.passkeys_here && !a.passkeys.length;
    $("passkey-add").hidden = !a.passkeys_here;
    const pk = $("passkeys"); pk.textContent = "";
    for (const k of a.passkeys) {
      const b = trash("Remove");
      b.addEventListener("click", () => ask("passkey", k.label, () => removePasskey(k.id)));
      pk.append(row(k.label, "Added " + day(k.added) + (k.last_used ? " · last used " + day(k.last_used) : ""), b));
    }
    $("passkeys-empty").hidden = a.passkeys.length > 0;
    // Connected AIs
    const ai = $("ai-list"); ai.textContent = "";
    for (const c of a.connected_ais) {
      const b = document.createElement("button"); b.type = "button"; b.className = "btn secondary sm"; b.textContent = "Disconnect";
      b.addEventListener("click", () => ask("ai", c.label, () => call("/me/disconnect_ai", { id: c.id })));
      ai.append(row(c.label, "Connected " + day(c.connected_on), b));
    }
    $("ai-empty").hidden = a.connected_ais.length > 0;
    $("connector").textContent = a.connector || "";
    // Plan
    const monthly = a.plan === "monthly";
    $("plan-free").classList.toggle("now", !monthly); $("free-now").hidden = monthly;
    $("plan-monthly").classList.toggle("now", monthly); $("monthly-now").hidden = !monthly;
    $("monthly-price").textContent = a.prices && a.prices.monthly_usd != null ? "$" + a.prices.monthly_usd + " a month" : "";
    $("subscribe").hidden = monthly; $("end-plan").hidden = !monthly;
    $("subscribe").classList.remove("secondary");
    if ($("verify-row")) $("verify-row").hidden = !!a.verified;  // one coral button: Add a password comes first
    const u = a.usage || { used: 0, allowance: 1 };
    const pct = Math.min(100, Math.round(100 * (u.used || 0) / Math.max(1, u.allowance || 1)));
    $("use-text").textContent = pct + "% used";
    $("meter").setAttribute("aria-valuenow", String(pct));
    $("meter-bar").style.width = pct + "%";
    // Badges
    const held = $("held-list"); held.textContent = "";
    const badges = a.badges || { held: [] };
    for (const h of badges.held) {
      const b = trash("Leave");
      b.addEventListener("click", () => ask("badge", h.name, () => call("/me/badge/leave", { number: h.number }, "held-err")));
      held.append(row(h.name + " · " + h.issuer_name, h.description || "", b));
    }
    $("held-empty").hidden = badges.held.length > 0;
    $("badge-code").hidden = !badges.can_hold;
    const offer = badges.offer;
    $("badge-offer").hidden = !offer;
    if (offer) $("badge-offer-text").textContent = (offer.name || "") + " · " + (offer.issuer_name || "");
  }

  // A change opens in place: the value becomes a field with Save and Cancel. A new password is typed twice, after the
  // current one.
  document.querySelectorAll("[data-edit]").forEach(r => {
    const kind = r.dataset.edit, v = r.querySelector(".v"), change = r.querySelector("button");
    change.addEventListener("click", () => {
      const box = document.createElement("form"); box.className = "edit"; box.noValidate = true;
      const field = (label, type, value, auto) => {
        const f = document.createElement("input"); f.className = "input"; f.type = type; f.setAttribute("aria-label", label);
        f.placeholder = label; f.value = value || ""; if (auto) f.autocomplete = auto; box.append(f); return f;
      };
      let fields;
      if (kind === "password") fields = [field("Current password", "password", "", "current-password"),
        field("New password", "password", "", "new-password"), field("Confirm password", "password", "", "new-password")];
      else fields = [field(kind === "name" ? "Name" : "Username", "text", v.textContent)];
      const save = document.createElement("button"); save.className = "btn secondary sm"; save.textContent = "Save";
      const cancel = document.createElement("button"); cancel.type = "button"; cancel.className = "btn secondary sm"; cancel.textContent = "Cancel";
      box.append(save, cancel);
      const done = () => { box.replaceWith(v); change.hidden = false; };
      box.addEventListener("submit", async e => {
        e.preventDefault();
        const body = kind === "password" ? { current: fields[0].value, new: fields[1].value, again: fields[2].value }
          : { [kind]: fields[0].value.trim() };
        if (await call("/me/" + kind, body, "details-err")) done();
      });
      cancel.addEventListener("click", () => { say("details-err", ""); done(); });
      v.replaceWith(box); change.hidden = true; fields[0].focus();
    });
  });

  $("addpw-open").addEventListener("click", () => { $("addpw").hidden = false; $("addpw-open").hidden = true; ($("addpw-email-row").hidden ? $("addpw-new") : $("addpw-email")).focus(); });
  $("addpw-cancel").addEventListener("click", () => { $("addpw").hidden = true; $("addpw-open").hidden = false; $("addpw-open").focus(); });
  $("addpw-form").addEventListener("submit", async e => {
    e.preventDefault();
    await call("/me/password", { email: $("addpw-email").value.trim(), new: $("addpw-new").value,
                                 again: $("addpw-again").value }, "addpw-err");
  });

  // Asking first.
  const dlg = $("ask");
  const words = {
    passkey: n => [`Remove the passkey ${n}?`, "You won't be able to sign in with it any more.", "Remove"],
    ai: n => [`Disconnect ${n}?`, `${n} won't be able to use Belong for you until you connect it again.`, "Disconnect"],
    badge: n => [`Leave the ${n} badge?`, "Its issuer would have to offer it to you again.", "Leave"],
    logout_all: () => ["Log out everywhere?", "You'll be signed out on every phone, computer and browser, this one too.", "Log out everywhere"],
    delete: () => ["Delete your account?", "Your account, listings, matches and chats will be deleted. This can't be undone.", "Delete account"],
  };
  function ask(kind, name, then) {
    const [title, text, yes] = words[kind](name);
    $("ask-title").textContent = title; $("ask-text").textContent = text; $("ask-yes").textContent = yes;
    dlg.onclose = () => { if (dlg.returnValue === "yes") then(); };
    dlg.returnValue = ""; dlg.showModal();
  }
  document.querySelectorAll("[data-ask]").forEach(b => b.addEventListener("click", () => {
    const kind = b.dataset.ask;
    ask(kind, "", () => call("/me/" + kind, kind === "delete" ? { confirm: true } : {}, "details-err"));
  }));
  $("logout").addEventListener("click", () => call("/me/logout", {}, "details-err"));

  // Passkeys: added after a confirmation with one already held; removed after one too.
  async function confirmWithPasskey() {
    const o = await call("/me/passkey/confirm/options", {}, "details-err");
    if (!o || !o.passkey) return false;
    const pk = o.passkey;
    let cred;
    try {
      cred = await navigator.credentials.get({ publicKey: { challenge: unb64u(pk.challenge), rpId: pk.rpId, timeout: pk.timeout,
        userVerification: "required", allowCredentials: pk.allowCredentials.map(c => ({ type: "public-key", id: unb64u(c.id) })) } });
    } catch (_) { return false; }
    const r = cred.response;
    return !!(await call("/me/passkey/confirm/finish", { rawId: b64u(cred.rawId), response: {
      clientDataJSON: b64u(r.clientDataJSON), authenticatorData: b64u(r.authenticatorData), signature: b64u(r.signature),
      userHandle: r.userHandle ? b64u(r.userHandle) : "" } }, "details-err"));
  }
  async function removePasskey(id) {
    if (!(await confirmWithPasskey())) return;
    await call("/me/passkey/remove", { id }, "details-err");
  }
  $("passkey-add").addEventListener("click", async () => {
    if (state && state.passkeys.length && !(await confirmWithPasskey())) return;
    const o = await call("/me/passkey/register/options", {}, "details-err");
    if (!o || !o.passkey) return;
    const pk = o.passkey;
    let cred;
    try {
      cred = await navigator.credentials.create({ publicKey: { ...pk, challenge: unb64u(pk.challenge),
        user: { ...pk.user, id: unb64u(pk.user.id) },
        excludeCredentials: pk.excludeCredentials.map(c => ({ type: "public-key", id: unb64u(c.id) })) } });
    } catch (_) { return; }
    const r = cred.response;
    await call("/me/passkey/register/finish", { rawId: b64u(cred.rawId), response: {
      clientDataJSON: b64u(r.clientDataJSON), attestationObject: b64u(r.attestationObject) } }, "details-err");
  });

  // The plan: Stripe's Checkout, as the phone does, and back.
  async function pay(path) {
    const out = await call(path, {}, "plan-err");
    const p = out && out.payment;
    if (p && typeof p.redirect === "string") location.assign(p.redirect);
    else if (p && p.error) say("plan-err", p.error);
  }
  $("subscribe").addEventListener("click", () => pay("/me/plan/subscribe"));
  $("end-plan").addEventListener("click", () => pay("/me/plan/end"));
  if ($("get-verified")) $("get-verified").addEventListener("click", () => pay("/me/plan/verify"));

  // Badges: an invite code, then accept or not.
  $("badge-code").addEventListener("submit", async e => {
    e.preventDefault();
    await call("/me/badge/preview", { code: $("badge-code-text").value.trim() }, "held-err");
  });
  $("badge-accept").addEventListener("click", () => call("/me/badge/accept", { code: $("badge-code-text").value.trim() }, "held-err"));
  $("badge-decline").addEventListener("click", () => call("/me/badge/decline", {}, "held-err"));

  // The list of parts marks the one on screen.
  const links = [...document.querySelectorAll(".parts a")];
  const parts = [...document.querySelectorAll(".layout .part")];
  const show = id => links.forEach(a => a.classList.toggle("on", a.hash === "#" + id));
  const mark = () => show((parts.filter(p => p.getBoundingClientRect().top <= innerHeight * 0.3).at(-1) || parts[0]).id);
  addEventListener("scroll", mark, { passive: true });

  (async () => {
    // Back from Stripe (payments.Payments: the address it was sent with, and "pay"): the page asks for it here, from
    // its own origin, and nothing changes before that.
    const q = new URLSearchParams(location.search);
    if (q.has("pay") || location.pathname === "/pay/return") {
      await call("/me/plan/return", q.get("pay") ? { ref: q.get("pay"), cancel: q.get("cancel") === "1" } : {}, "plan-err");
      history.replaceState(null, "", "/account");
    }
    await call("/me/state");
    // An invite link (the badge dashboard's: this page's address with #badge=<code>): its code in the field and its
    // badge shown to accept or not; the code leaves the address at once.
    if (location.hash.startsWith("#badge=")) {
      const code = decodeURIComponent(location.hash.slice(7)).trim();
      history.replaceState(null, "", location.pathname + location.search);
      if (code) {
        $("badge-code-text").value = code;
        await call("/me/badge/preview", { code }, "held-err");
        $("held").scrollIntoView();
      }
    }
    mark();
  })();
})();
