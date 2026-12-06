// A chat link's window (talk.html; TRUST.md #166). At /talk/<secret> it shows only Open chat: the person's click
// opens the link (POST /talk/open), which gives the chat's window its own id and cookie, and the chat goes on to
// /talk/w/<id> in a small window of its own (or this tab, where the browser won't open one), so the secret leaves the
// address bar. There it shows that one chat, from GET /talk/w/<id>/state, and
// its Send (POST /talk/w/<id>/send), checking in every few seconds while open; a link that has ended says so and
// stops. Text is only ever set as text, never as markup.
(function () {
  "use strict";
  const $ = id => document.getElementById(id);
  const EVERY = 3000;
  let name = "", timer = null, sending = false, count = -1;
  const at = location.pathname.match(/^\/talk\/w\/([A-Za-z0-9_-]{16})$/), wid = at ? at[1] : null;
  const link = wid ? null : (location.pathname.match(/^\/talk\/([A-Za-z0-9_-]{43})$/) || [])[1];

  function ended() {
    clearTimeout(timer); timer = null;
    $("log").hidden = true; $("form").hidden = true; $("opening").hidden = true; $("ended").hidden = false;
    $("who").textContent = "";
    document.title = "Belong chat";
  }

  function draw(state) {
    name = state.name || "";
    $("who").textContent = name;
    document.title = name ? `${name} on Belong` : "Belong chat";
    const msgs = $("msgs"), log = $("log");
    const atEnd = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
    msgs.textContent = "";
    const t = state.thread || [];
    t.forEach((m, n) => {
      const row = document.createElement("div");
      row.className = "row " + (m.mine ? "me" : "them") + (!t[n - 1] || t[n - 1].mine !== m.mine ? " first" : "");
      const col = document.createElement("div"); col.className = "col";
      const b = document.createElement("div"); b.className = "bubble"; b.textContent = m.text || "";
      col.appendChild(b);
      if (m.agent) {
        const by = document.createElement("span"); by.className = "caption tertiary by";
        by.textContent = m.mine ? "Sent by your agent" : `Sent by ${name}'s agent`;
        col.appendChild(by);
      }
      row.appendChild(col); msgs.appendChild(row);
    });
    $("typing").hidden = !state.typing;
    $("typing").textContent = state.typing ? `${name} is writing` : "";
    $("log").hidden = false; $("form").hidden = false; $("ended").hidden = true;
    if (atEnd || t.length !== count) log.scrollTop = log.scrollHeight;
    count = t.length;
  }

  async function poll() {
    try {
      const r = await fetch(`/talk/w/${wid}/state`, { credentials: "same-origin", cache: "no-store" });
      if (r.status === 410 || r.status === 403) return ended();
      if (r.ok) draw(await r.json());
    } catch (e) { /* offline for a moment: try again */ }
    timer = setTimeout(poll, EVERY);
  }

  $("form").addEventListener("submit", async ev => {
    ev.preventDefault();
    const box = $("text"), text = box.value.trim();
    if (!text || sending) return;
    sending = true; $("send").disabled = true;
    try {
      const r = await fetch(`/talk/w/${wid}/send`, { method: "POST", credentials: "same-origin", cache: "no-store",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }) });
      if (r.status === 410) return ended();
      if (r.ok) { box.value = ""; draw(await r.json()); }
    } catch (e) { /* kept in the box to send again */ }
    finally { sending = false; $("send").disabled = false; box.focus(); }
  });
  $("text").addEventListener("keydown", ev => {
    if (ev.key === "Enter" && !ev.shiftKey && !ev.isComposing) { ev.preventDefault(); $("form").requestSubmit(); }
  });
  // Open chat opens the chat in a small window of its own (opened in the click itself, so a browser allows it); where
  // the browser blocks that, or ignores the size (a phone), it goes on in this tab as before.
  $("open").addEventListener("click", async () => {
    $("open").disabled = true;
    let pop = null;
    try { pop = window.open("", "belong-chat", "popup,width=420,height=720"); } catch (e) { pop = null; }
    try {
      const r = await fetch("/talk/open", { method: "POST", credentials: "same-origin", cache: "no-store",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify({ link }) });
      const out = r.ok ? await r.json() : null;
      if (out && typeof out.window === "string" && /^[A-Za-z0-9_-]{16}$/.test(out.window)) {
        const url = `/talk/w/${out.window}`;
        if (pop && !pop.closed) { pop.location.replace(url); $("opening").hidden = true; history.replaceState(null, "", "/talk"); }
        else location.replace(url);
      } else { if (pop) pop.close(); ended(); }
    } catch (e) { if (pop) pop.close(); $("open").disabled = false; }
  });
  if (wid) poll();
  else if (link) $("opening").hidden = false;
  else ended();
})();
