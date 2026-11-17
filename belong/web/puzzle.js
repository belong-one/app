// The compute puzzle for one new listing from an AI Belong doesn't know (puzzle.html; server._puzzle_solve). The
// person's own browser finds a counter whose SHA-256 of "challenge:counter" starts with enough zero bits, in short
// chunks so the page stays responsive, then sends it once. Nothing else is sent, and nothing names the person.
(() => {
  "use strict";
  const app = document.getElementById("app");
  const ticket = app.dataset.ticket || "";
  const challenge = app.dataset.challenge || "";
  if (!ticket || !challenge) return;
  const bits = parseInt(challenge.split(".")[2], 10) || 20;
  const fill = document.getElementById("fill");
  const bar = document.getElementById("bar");
  const enc = new TextEncoder();
  const CHUNK = 2000;

  function zeroBits(bytes) {
    let n = 0;
    for (const b of bytes) {
      if (b === 0) { n += 8; continue; }
      return n + Math.clz32(b) - 24;
    }
    return n;
  }

  function progress(tries) {
    const expected = Math.pow(2, bits);
    const pct = Math.min(95, Math.round(100 * (1 - Math.exp(-tries / expected))));
    fill.style.width = pct + "%";
    bar.setAttribute("aria-valuenow", String(pct));
  }

  function fail(text) {
    const err = document.getElementById("err");
    err.textContent = text;
    err.hidden = false;
  }

  async function send(counter) {
    try {
      const r = await fetch("/puzzle/solve", {
        method: "POST", credentials: "omit", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ t: ticket, challenge, counter: String(counter) }) });
      if (!r.ok) {
        let data = {};
        try { data = await r.json(); } catch (_) { data = {}; }
        fail(data.error || "Something went wrong. Ask your AI to try again.");
        return;
      }
      fill.style.width = "100%";
      bar.setAttribute("aria-valuenow", "100");
      document.getElementById("done").hidden = false;
    } catch (_) {
      fail("Something went wrong. Ask your AI to try again.");
    }
  }

  let counter = 0;
  async function work() {
    const end = counter + CHUNK;
    for (; counter < end; counter++) {
      const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", enc.encode(challenge + ":" + counter)));
      if (zeroBits(digest) >= bits) { send(counter); return; }
    }
    progress(counter);
    setTimeout(work, 0);
  }
  work();
})();
