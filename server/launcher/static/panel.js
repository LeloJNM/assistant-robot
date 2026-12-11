// Painel de serviços (item 2.7, PARTE 6). Consulta GET /api/services a cada 1 s e
// atualiza os cards no lugar (sem recriar), para não fechar o log aberto.
"use strict";

const $ = (id) => document.getElementById(id);
const THEME_KEY = "robot_theme"; // mesma chave da PWA
const REFRESH_MS = 1000;

// ── Tema (como na PWA) ───────────────────────────────────────────────────────
function applyTheme() {
  document.documentElement.setAttribute("data-theme", localStorage.getItem(THEME_KEY) || "");
}
function toggleTheme() {
  const cur = localStorage.getItem(THEME_KEY);
  const next = cur === "dark" ? "light" : cur === "light" ? "" : "dark"; // auto → dark → light → auto
  if (next) localStorage.setItem(THEME_KEY, next);
  else localStorage.removeItem(THEME_KEY);
  applyTheme();
}

// ── Toast (como na PWA) ──────────────────────────────────────────────────────
let toastTimer = null;
function toast(msg, danger = false) {
  const el = $("toast");
  el.textContent = msg;
  el.classList.toggle("danger", danger);
  el.hidden = false;
  requestAnimationFrame(() => el.classList.add("show"));
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    el.classList.remove("show");
    setTimeout(() => { el.hidden = true; }, 220);
  }, 2600);
}

// ── API ──────────────────────────────────────────────────────────────────────
async function request(path, method = "GET") {
  let res;
  try {
    // X-Panel: o painel recusa POSTs sem ele (proteção contra CSRF; ver app.py).
    res = await fetch(path, { method, headers: { "X-Panel": "1" } });
  } catch {
    throw new Error("Sem conexão com o painel.");
  }
  let data = null;
  const text = await res.text();
  if (text) { try { data = JSON.parse(text); } catch { /* corpo não-JSON */ } }
  if (!res.ok) throw new Error((data && typeof data.detail === "string") ? data.detail : `Erro ${res.status}.`);
  return data;
}

// ── Estados ──────────────────────────────────────────────────────────────────
// Texto + símbolo (não só cor), como o selo de conexão da PWA.
const STATES = {
  "no ar":   { text: "● No ar", cls: "badge-ok" },
  "externo": { text: "● Externo", cls: "badge-ok" },
  "subindo": { text: "◐ Subindo", cls: "" },
  "caiu":    { text: "✕ Caiu", cls: "badge-danger" },
  "parado":  { text: "○ Parado", cls: "badge-off" },
};

function uptimeLabel(s) {
  if (s == null) return null;
  if (s < 60) return `há ${s} s`;
  if (s < 3600) return `há ${Math.floor(s / 60)} min`;
  return `há ${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`;
}

// ── Cards ────────────────────────────────────────────────────────────────────
const cards = new Map(); // nome → { root, refs }
const busy = new Set();  // serviços com uma ação em voo

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

function buildCard(svc) {
  const root = el("article", "svc-card");
  root.setAttribute("aria-label", svc.label);

  const top = el("div", "card-top");
  const name = el("span", "card-id", svc.label);
  const badge = el("span", "badge");
  top.append(name, badge);

  const meta = el("div", "card-meta");
  const msg = el("p", "form-error svc-msg");
  msg.setAttribute("role", "alert");
  msg.hidden = true;
  const note = el("p", "svc-note");
  note.hidden = true;

  const actions = el("div", "svc-actions");
  const mk = (action, label) => {
    const b = el("button", "btn btn-ghost btn-sm", label);
    b.type = "button";
    b.dataset.label = label;
    b.addEventListener("click", () => act(svc.name, action, b));
    actions.append(b);
    return b;
  };
  const restart = mk("restart", "Reiniciar");
  const stop = mk("stop", "Parar");
  const start = mk("start", "Iniciar");

  const log = el("details", "svc-log");
  const sum = el("summary", null, "Log");
  const pre = el("pre", "mono");
  pre.textContent = "Carregando…";
  log.append(sum, pre);
  log.addEventListener("toggle", () => { if (log.open) loadLog(svc.name); });

  root.append(top, meta, msg, note, actions, log);
  return { root, refs: { badge, meta, msg, note, restart, stop, start, log, pre } };
}

function updateCard(card, svc) {
  const { badge, meta, msg, note, restart, stop, start } = card.refs;
  const st = STATES[svc.state] || { text: svc.state, cls: "badge-off" };
  badge.className = "badge" + (st.cls ? " " + st.cls : "");
  badge.textContent = st.text;
  card.root.classList.toggle("is-down", svc.state === "caiu");

  const parts = [`:${svc.port}`];
  if (svc.pid) parts.push(`PID ${svc.pid}`);
  const up = uptimeLabel(svc.uptime_s);
  if (up) parts.push(`no ar ${up}`);
  meta.textContent = "";
  parts.forEach((p, i) => {
    if (i) { const d = el("span", "dot"); d.setAttribute("aria-hidden", "true"); meta.append(d); }
    meta.append(el("span", i === 0 ? "mono" : null, p));
  });

  // role="alert": só regrava quando o texto muda, para não reanunciar a cada 1 s.
  if (msg.textContent !== (svc.error || "")) msg.textContent = svc.error || "";
  msg.hidden = !svc.error;
  const noteText = svc.note || (svc.state === "externo" ? "Aberto fora do painel: ele não é fechado por aqui."
    : svc.detached ? "App de bandeja: continua aberto quando o painel fecha." : "");
  note.hidden = !noteText;
  note.textContent = noteText;

  if (!busy.has(svc.name)) {
    const up_ = svc.state === "no ar" || svc.state === "externo";
    restart.disabled = svc.state === "externo";
    restart.title = restart.disabled ? "Aberto fora do painel" : "";
    stop.disabled = !svc.own;
    stop.title = stop.disabled ? "Só para o que o painel abriu" : "";
    start.disabled = up_ || svc.state === "subindo";
  }
}

function listMsg(text) {
  const grid = $("svc-grid");
  grid.setAttribute("aria-busy", "false");
  grid.textContent = "";
  cards.clear();
  grid.append(el("p", "list-msg", text));
}

function renderServices(list) {
  const grid = $("svc-grid");
  if (!list || list.length === 0) { listMsg("Nenhum serviço configurado."); return; }
  if (cards.size === 0) {
    grid.textContent = "";            // tira os skeletons ou a mensagem
    grid.setAttribute("aria-busy", "false");
  }
  for (const svc of list) {
    let card = cards.get(svc.name);
    if (!card) {
      card = buildCard(svc);
      cards.set(svc.name, card);
      grid.append(card.root);
    }
    updateCard(card, svc);
    if (card.refs.log.open) loadLog(svc.name);
  }
}

const VERBS = { restart: "Reiniciando…", stop: "Parando…", start: "Iniciando…" };

async function act(name, action, btn) {
  const card = cards.get(name);
  const { restart, stop, start } = card.refs;
  busy.add(name);
  for (const b of [restart, stop, start]) b.disabled = true;
  btn.textContent = VERBS[action];
  try {
    await request(`/api/services/${encodeURIComponent(name)}/${action}`, "POST");
  } catch (ex) {
    toast(ex.message || "Falha na ação.", true);
  } finally {
    btn.textContent = btn.dataset.label;
    busy.delete(name);
    refresh();
  }
}

const logInFlight = new Set();
async function loadLog(name) {
  if (logInFlight.has(name)) return;
  logInFlight.add(name);
  const { pre } = cards.get(name).refs;
  try {
    const { lines } = await request(`/api/services/${encodeURIComponent(name)}/logs?tail=200`);
    const atBottom = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 8;
    pre.textContent = lines.length ? lines.join("\n") : "Sem linhas ainda.";
    if (atBottom) pre.scrollTop = pre.scrollHeight;
  } catch {
    /* mantém o log atual; a próxima atualização tenta de novo */
  } finally {
    logInFlight.delete(name);
  }
}

// ── Atualização periódica ────────────────────────────────────────────────────
let timer = null;
let infoTimer = null;
let inFlight = false;
let failures = 0;

async function refresh() {
  if (inFlight) return;
  inFlight = true;
  try {
    renderServices(await request("/api/services"));
    failures = 0;
  } catch (ex) {
    failures += 1;
    if (cards.size === 0) {
      // 1ª carga falhou: troca os skeletons pela mensagem, como a lista da PWA.
      listMsg(ex.message || "Não foi possível ler os serviços.");
    } else if (failures === 3) {
      // Re-consulta: silenciosa, como na PWA. Mas com o painel fechado os cards
      // ficariam verdes para sempre, então avisa uma vez depois de 3 falhas seguidas.
      toast(ex.message || "Sem conexão com o painel.", true);
    }
  } finally {
    inFlight = false;
  }
}

function skeletons(grid) {
  grid.setAttribute("aria-busy", "true");
  grid.textContent = "";
  for (let i = 0; i < 4; i++) grid.append(el("div", "skeleton"));
}

let infoLoaded = false;
async function loadInfo() {
  try {
    const i = await request("/api/info");
    $("info-esp").textContent = i.server_url || "sem IP de rede";
    const a = $("info-admin");
    a.textContent = i.admin_url || "—";
    if (i.admin_url) a.href = i.admin_url; else a.removeAttribute("href");
    $("info-stt").textContent = i.stt_backend ? `${i.stt_backend} (${i.stt_model})` : `${i.stt_model} (fora do ar)`;
    $("info-llm").textContent = i.llm_model || "—";
    $("info-mod").textContent = i.moderation_model || "—";
    $("info-voice").textContent = i.tts_voice || "—";
    infoLoaded = true;
  } catch (ex) {
    // Só avisa na 1ª carga; as re-consultas de 15 s são silenciosas.
    if (!infoLoaded) toast(ex.message || "Não foi possível ler o endereço.", true);
  } finally {
    $("info").setAttribute("aria-busy", "false");
  }
}

async function exitPanel() {
  if (!confirm("Encerrar o painel? Os serviços que ele abriu serão fechados.")) return;
  const btn = $("panel-exit");
  btn.disabled = true;
  btn.textContent = "Encerrando…";
  clearInterval(timer);
  clearInterval(infoTimer);
  try {
    await request("/api/shutdown", "POST");
  } catch { /* o painel pode cair antes de responder */ }
  const grid = $("svc-grid");
  grid.textContent = "";
  grid.append(el("p", "list-msg", "Painel encerrado. Pode fechar esta aba."));
}

function boot() {
  applyTheme();
  $("theme-toggle").addEventListener("click", toggleTheme);
  $("panel-exit").addEventListener("click", exitPanel);
  skeletons($("svc-grid"));
  loadInfo();
  refresh();
  timer = setInterval(refresh, REFRESH_MS);
  // O IP e o backend do STT podem mudar depois do boot dos serviços.
  infoTimer = setInterval(loadInfo, 15000);
}

boot();
