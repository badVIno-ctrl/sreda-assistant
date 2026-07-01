"use strict";
const $ = (s) => document.querySelector(s);
const ASSISTANT = document.body.dataset.assistant || "Среда";
const socket = io({ transports: ["websocket", "polling"] });

const chat = $("#chat"), statusEl = $("#status"), reactor = $("#reactor"),
      brainchip = $("#brainchip"), input = $("#input");
let liveBubble = null;     // активный «живой» ответ (стриминг)
let liveText = "";

function atBottom() { return chat.scrollHeight - chat.scrollTop - chat.clientHeight < 120; }
function scroll() { chat.scrollTop = chat.scrollHeight; }

function bubble(cls, html) {
  const d = document.createElement("div");
  d.className = "msg " + cls;
  d.innerHTML = html;
  chat.appendChild(d);
  scroll();
  return d;
}
function esc(t) { return (t || "").replace(/[&<>]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c])); }

function setStatus(txt, thinking) {
  statusEl.textContent = txt;
  reactor.classList.toggle("think", !!thinking);
}

function ensureLive() {
  if (!liveBubble) {
    liveText = "";
    liveBubble = bubble("bot live", '<span class="typing"><i></i><i></i><i></i></span>');
  }
  return liveBubble;
}
function finalizeLive(text, meta) {
  const b = ensureLive();
  b.classList.remove("live");
  b.innerHTML = esc(text || liveText || "…");
  if (meta) { const m = document.createElement("span"); m.className = "meta"; m.textContent = meta; b.appendChild(m); }
  liveBubble = null; liveText = "";
  if (atBottom()) scroll();
}

// ── Socket события (имена точно как в app.py) ──
socket.on("connect", () => setStatus("на связи", false));
socket.on("disconnect", () => setStatus("переподключение…", false));

socket.on("chat_history", (d) => {
  const items = (d && d.messages) || [];
  items.forEach(m => {
    const role = m.role === "user" ? "user" : "bot";
    bubble(role, esc(m.content || m.text || ""));
  });
});

socket.on("msg_status", (d) => {
  const s = d && d.status;
  if (s === "typing") { setStatus(ASSISTANT + " думает…", true); ensureLive(); }
  else if (s === "still_thinking") setStatus(`думает… ${d.elapsed || ""}с`, true);
  else if (s === "idle") setStatus("на связи", false);
});

socket.on("msg_chunk", (d) => {
  const b = ensureLive();
  if (liveText === "") b.innerHTML = "";
  liveText += (d && d.chunk) || "";
  b.innerHTML = esc(liveText);
  if (atBottom()) scroll();
});

socket.on("assistant_message", (d) => {
  const text = (d && (d.text || d.reply)) || "";
  let meta = "";
  if (d) {
    const loc = d.brain_location, eng = d.engine;
    if (loc) brainchip.textContent = loc;
    meta = [eng, loc].filter(Boolean).join(" · ");
    if (d.task_id) meta = (meta ? meta + " · " : "") + "задача " + d.task_id;
  }
  finalizeLive(text, meta);
  setStatus("на связи", false);
});

socket.on("proactive_message", (d) => {
  bubble("bot", "💡 " + esc((d && d.text) || ""));
});

socket.on("cortex_trace", (d) => {
  const body = $("#traceBody");
  if (!body || !d) return;
  const s = document.createElement("div");
  s.className = "tstep";
  s.innerHTML = `<b>${esc(d.phase || "")}</b> ${esc(d.text || "")}`;
  body.appendChild(s);
  body.scrollTop = body.scrollHeight;
});

// ── Отправка ──
function send() {
  const text = input.value.trim();
  if (!text) return;
  bubble("user", esc(text));
  socket.emit("user_message", { message: text });
  input.value = ""; auto(); setStatus(ASSISTANT + " думает…", true);
}
$("#composer").addEventListener("submit", (e) => { e.preventDefault(); send(); });
input.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); }
});
function auto() { input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight, 140) + "px"; }
input.addEventListener("input", auto);

// ── Панель мыслей ──
const trace = $("#trace");
$("#traceToggle").addEventListener("click", () => trace.classList.toggle("hidden"));
$("#traceClose").addEventListener("click", () => trace.classList.add("hidden"));

// ── Голос (Web Speech API, если есть) ──
const micBtn = $("#micBtn");
const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
if (SR) {
  const rec = new SR(); rec.lang = "ru-RU"; rec.interimResults = false;
  let on = false;
  micBtn.addEventListener("click", () => { on ? rec.stop() : rec.start(); });
  rec.onstart = () => { on = true; micBtn.style.color = "var(--accent)"; };
  rec.onend = () => { on = false; micBtn.style.color = ""; };
  rec.onresult = (e) => { input.value = e.results[0][0].transcript; auto(); send(); };
} else { micBtn.style.display = "none"; }

// PWA
if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
setStatus("подключение…", true);
