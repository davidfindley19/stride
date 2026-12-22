/* Ask Stride: a chat about your own training, in the panel on the right.
   Desktop only (opened from the sidebar). Data: POST /api/ask, one JSON object
   per line. The chat stays while this page is open; the server forgets it after
   a few hours or a restart. */
import { $, h, api, icon, clear, openSheet } from "./core.js";

const STARTERS = [
  "How is my week going against the plan?",
  "Why was my last run harder or easier than the one before?",
  "Am I on track for my race?",
  "What should I change about my sleep?",
];
const chat = { id: null, log: h("div.ask__log", { role: "log", "aria-live": "polite" }), busy: false, abort: null };
const money = (v) => (v < 0.01 ? "under 1¢" : v < 1 ? `${Math.round(v * 100)}¢` : `$${v.toFixed(2)}`);

/** **bold**, "- " lists and paragraphs. Everything else stays text, so nothing can inject HTML. */
export function rich(text) {
  const inline = (s) => s.split(/(\*\*[^*]+\*\*)/g).map((p) => (/^\*\*[^*]+\*\*$/.test(p) ? h("strong", p.slice(2, -2)) : p));
  const out = [];
  let list = null;
  for (const line of text.split("\n")) {
    const item = /^\s*[-*•]\s+(.*)$/.exec(line);
    if (item) {
      if (!list) out.push(list = h("ul"));
      list.appendChild(h("li", inline(item[1])));
    } else {
      list = null;
      if (line.trim()) out.push(h("p", inline(line.replace(/^#+\s*/, ""))));
    }
  }
  return out;
}

function spendLine(s) {
  const el = $(".ask__spend");
  if (el && s) el.textContent = `Claude has cost ${money(s.today)} today, ${money(s.month)} this month. Daily limit ${money(s.cap)}.`;
}

function toEnd() {
  const box = chat.log.closest(".sheet__body");
  if (box) box.scrollTop = box.scrollHeight;
}

function starters() {
  return h("div.ask__start",
    h("p.sub", "Claude looks through your workouts, sleep, plan, food totals and goals to answer. It can't change anything."),
    STARTERS.map((q) => h("button.ask__chip", { type: "button", onclick: () => send(q) }, q)));
}

async function send(question) {
  question = question.trim();
  if (!question || chat.busy) return;
  setBusy(true);
  const start = $(".ask__start", chat.log);
  if (start) start.remove();
  const status = h("p.ask__status", h("span.ask__dot"), h("span", "Thinking"));
  const words = h("div.ask__words"), foot = h("div.ask__foot");
  chat.log.append(h("div.ask__q", question), h("div.ask__a", status, words, foot));
  toEnd();
  let text = "", ended = false;
  const fail = (msg) => {
    ended = true;
    status.remove();
    clear(foot, h("p.ask__error", msg), h("button.btn.btn--quiet.btn--small", { type: "button", onclick: () => send(question) }, "Try again"));
  };
  const on = (e) => {
    if (e.t === "text") { text += e.d; status.hidden = true; clear(words, rich(text)); }
    else if (e.t === "clear") { text = ""; clear(words); status.hidden = false; }
    else if (e.t === "look") { status.hidden = false; status.lastChild.textContent = e.d.join(", "); }
    else if (e.t === "forgot") clear(foot, h("span.faint", "Stride no longer has the earlier part of this chat, so this answer starts fresh."));
    else if (e.t === "done") {
      ended = true; chat.id = e.chat; status.remove();
      foot.append(h("span.faint", `${e.cut ? "Cut off for length. " : ""}${money(e.cost)}`));
      spendLine(e);
    } else if (e.t === "error") fail(e.error);
    toEnd();
  };
  chat.abort = new AbortController();
  try {
    const r = await fetch("/api/ask", { method: "POST", credentials: "same-origin", signal: chat.abort.signal,
      headers: { "Content-Type": "application/json" }, body: JSON.stringify({ question, chat: chat.id }) });
    if (!r.ok) {
      const j = await r.json().catch(() => null);
      throw new Error((j && j.error) || "Stride couldn't answer right now.");
    }
    const reader = r.body.getReader(), dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      const lines = buf.split("\n");
      buf = lines.pop();
      for (const line of lines) if (line) on(JSON.parse(line));
    }
    if (!ended) fail("The answer stopped partway.");
  } catch (e) {
    if (e.name === "AbortError") { status.remove(); clear(foot, h("span.faint", "Stopped.")); }
    else fail(e.message === "Failed to fetch" ? "Couldn't reach Stride." : e.message);
  } finally {
    chat.abort = null;
    setBusy(false);
  }
}

function setBusy(on) {
  chat.busy = on;
  const btn = $(".ask__send"), box = $(".ask__box");
  if (btn) { btn.setAttribute("aria-label", on ? "Stop" : "Send"); clear(btn, icon(on ? "x" : "chevron")); }
  if (!on && box) box.focus();
}

function newChat() {
  if (chat.abort) chat.abort.abort();
  chat.id = null;
  chat.log = h("div.ask__log", { role: "log", "aria-live": "polite" }, starters());
  const old = $(".ask .ask__log");
  if (old) old.replaceWith(chat.log);
}

export function openAsk() {
  if ($(".ask")) return;
  if (!chat.log.childNodes.length) chat.log.append(starters());
  const box = h("textarea.ask__box", { rows: 2, maxLength: 2000, placeholder: "Ask about your training…", "aria-label": "Your question" });
  const submit = () => {
    if (chat.busy) { if (chat.abort) chat.abort.abort(); return; }
    const q = box.value;
    if (q.trim()) { box.value = ""; send(q); }
  };
  box.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); if (!chat.busy) submit(); }
  });
  const sheet = openSheet({ title: "Ask Stride", wide: true, body: chat.log });
  sheet.el.classList.add("ask");
  $(".sheet__head", sheet.el).lastChild.before(h("button.link-btn", { type: "button", onclick: newChat }, icon("plus"), "New chat"));
  sheet.el.append(h("form.ask__form", { onsubmit: (e) => { e.preventDefault(); submit(); } },
    h("div.ask__row", box, h("button.ask__send", { type: "submit" })),
    h("p.ask__spend", "")));
  setBusy(chat.busy);
  box.focus();
  toEnd();
  api("/api/ai/usage", { fresh: true }).then(spendLine).catch(() => {});
}
