"use strict";
/* Painel do Robô Tutor (checklist 1.6) — vanilla, sem build.
   store: token no localStorage | api: fetch mesma-origem c/ Bearer | views: login/lista/editor.
   PUT envia só os campos alterados (diff), como manda o contrato do DeviceConfigUpdate parcial. */

// ── Constantes ──────────────────────────────────────────────────────────────
const TOKEN_KEY = "robot_admin_token";
const THEME_KEY = "robot_theme"; // "light" | "dark" | ausente(=auto)
const CUSTOM = "__custom__";
// Vozes comuns de cada engine (o servidor aceita string livre; "Outra…" cobre novas).
// discrete/realtime usam o catálogo da OpenAI. local usa o Kokoro no PC: o servidor
// reconhece o padrão `^[a-z][fm]_nome$` (engine.py) e troca outra voz por LOCAL_TTS_VOICE.
const OPENAI_VOICES = ["marin", "alloy", "ash", "ballad", "coral", "echo", "sage", "shimmer", "verse"];
const VOICES_BY_ENGINE = {
  discrete: OPENAI_VOICES,
  realtime: OPENAI_VOICES,
  local: ["pf_dora", "pm_alex", "pm_santa"],
};
// Hint e placeholder do campo de voz, por catálogo.
const VOICE_TEXTS = {
  openai: {
    hint: "Vozes do catálogo da OpenAI. Use “Outra…” para uma voz nova.",
    placeholder: "Nome da voz (catálogo OpenAI)",
  },
  local: {
    hint: "Vozes do Kokoro (rodando no PC). Use “Outra…” para outra voz do Kokoro.",
    placeholder: "Nome da voz (Kokoro, ex.: pf_dora)",
  },
};
// Modelos realtime, espelhando a allowlist REALTIME_MODELS do servidor (config.py) —
// como VOICES_BY_ENGINE espelha as vozes. Valor inválido é rejeitado no PUT (422).
const REALTIME_MODELS = [
  { value: "gpt-realtime-2.1-mini", label: "Mini (rápido, mais barato)" },
  { value: "gpt-realtime-2.1", label: "Completo" },
];
// Tetos espelhando o firmware (item 1.2) — defesa em profundidade de UX.
const CAP = { voice: 32, moderation_level: 16, persona: 2000 };
const VOL_SEGMENTS = 20;
const CARD_SEGMENTS = 12;

// ── Estado ──────────────────────────────────────────────────────────────────
let loadedConfig = null;   // snapshot do DeviceConfig carregado (base do diff)
let currentDeviceId = null;
let currentOnline = false; // conexão vista ao abrir o editor, para voltar do resumo
let voiceListEngine = null; // engine cujo catálogo de vozes está no select agora

// ── Atalhos DOM ──────────────────────────────────────────────────────────────
const $ = (id) => document.getElementById(id);

// ── Token store ──────────────────────────────────────────────────────────────
const store = {
  get: () => localStorage.getItem(TOKEN_KEY),
  set: (t) => localStorage.setItem(TOKEN_KEY, t),
  clear: () => localStorage.removeItem(TOKEN_KEY),
};

// ── Tema ─────────────────────────────────────────────────────────────────────
function applyTheme() {
  const t = localStorage.getItem(THEME_KEY);
  document.documentElement.setAttribute("data-theme", t || "");
}
function toggleTheme() {
  const cur = localStorage.getItem(THEME_KEY);
  // auto → dark → light → auto
  const next = cur === "dark" ? "light" : cur === "light" ? "" : "dark";
  if (next) localStorage.setItem(THEME_KEY, next);
  else localStorage.removeItem(THEME_KEY);
  applyTheme();
}

// ── Toast ────────────────────────────────────────────────────────────────────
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

// ── Erro tipado de API ───────────────────────────────────────────────────────
class ApiError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}

// ── Camada de API (mesma origem, sob /app/ → paths absolutos p/ a raiz) ──────
const api = {
  async request(path, { method = "GET", body, auth = true } = {}) {
    const headers = {};
    if (body !== undefined) headers["Content-Type"] = "application/json";
    if (auth) {
      const tok = store.get();
      if (!tok) { logout(); throw new ApiError(401, "Sessão expirada."); }
      headers["Authorization"] = "Bearer " + tok;
    }
    let res;
    try {
      res = await fetch(path, { method, headers, body: body !== undefined ? JSON.stringify(body) : undefined });
    } catch {
      throw new ApiError(0, "Sem conexão com o servidor.");
    }
    if (res.status === 401 && auth) {
      // Token vencido/ inválido em qualquer chamada autenticada → volta ao login.
      logout("Sua sessão expirou. Entre novamente.");
      throw new ApiError(401, "Sessão expirada.");
    }
    let data = null;
    const text = await res.text();
    if (text) { try { data = JSON.parse(text); } catch { /* corpo não-JSON */ } }
    if (!res.ok) {
      const detail = (data && data.detail) ? data.detail : `Erro ${res.status}.`;
      throw new ApiError(res.status, typeof detail === "string" ? detail : `Erro ${res.status}.`);
    }
    return data;
  },
  login: (password) => api.request("/admin/login", { method: "POST", body: { password }, auth: false }),
  listDevices: () => api.request("/devices"),
  getConfig: (id) => api.request(`/devices/${encodeURIComponent(id)}/config`),
  putConfig: (id, partial) => api.request(`/devices/${encodeURIComponent(id)}/config`, { method: "PUT", body: partial }),
  getResumo: (id, dias) => api.request(`/devices/${encodeURIComponent(id)}/resumo?dias=${dias}`),
  deleteResumos: (id) => api.request(`/devices/${encodeURIComponent(id)}/resumos`, { method: "DELETE" }),
};

// ── Controle de telas ────────────────────────────────────────────────────────
function showView(name) {
  if (name !== "list") stopListTimer();  // não vaza requisições fora da lista
  for (const v of ["login", "list", "editor", "resumo"]) $("view-" + v).hidden = v !== name;
}

// ── Medidores ────────────────────────────────────────────────────────────────
function renderMeter(container, value, count, hotFrom = 0.8) {
  container.textContent = "";
  const lit = Math.round((value / 100) * count);
  const hotStart = Math.ceil(count * hotFrom);
  for (let i = 0; i < count; i++) {
    const seg = document.createElement("div");
    seg.className = "seg";
    if (i < lit) seg.classList.add(i >= hotStart ? "hot" : "on");
    container.appendChild(seg);
  }
}

// ── Bateria ──────────────────────────────────────────────────────────────────
// `battery` vem null tanto para device que nunca reportou quanto para leitura
// obsoleta (>180 s) — o servidor decide, o JS só formata. Ver
// app/devices/telemetry.py.
function batteryLabel(battery) {
  if (!battery) return "Bateria: —";
  const volts = battery.volts.toFixed(2).replace(".", ",");
  // O símbolo não é decoração: em bat-low a cor sozinha não informa quem não
  // distingue vermelho.
  return (battery.is_low ? "⚠ " : "") + `Bateria: ${volts} V`;
}

function batteryAria(battery) {
  if (!battery) return "Bateria sem leitura recente.";
  const volts = battery.volts.toFixed(2).replace(".", ",");
  return battery.is_low ? `Bateria baixa: ${volts} volts.` : `Bateria: ${volts} volts.`;
}

// ── Estado de conexão ────────────────────────────────────────────────────────
// Selo com TEXTO + ÍCONE (não só cor) — mesma disciplina do símbolo de bateria
// baixa: quem não distingue verde/cinza ainda lê "Conectado"/"Offline".
function onlineLabel(online) {
  return online ? "🟢 Conectado" : "⚪ Offline";
}
function onlineAria(online) {
  return online ? "Robô conectado." : "Robô offline.";
}

// ── LOGIN ────────────────────────────────────────────────────────────────────
async function onLogin(e) {
  e.preventDefault();
  const err = $("login-error");
  err.hidden = true;
  const btn = $("login-submit");
  const password = $("login-password").value;
  btn.disabled = true; btn.textContent = "Entrando…";
  try {
    const { access_token } = await api.login(password);
    store.set(access_token);
    $("login-password").value = "";
    await openList();
  } catch (ex) {
    if (ex.status === 401) { err.textContent = "Senha incorreta."; err.hidden = false; }
    else { err.textContent = ex.message; err.hidden = false; }
  } finally {
    btn.disabled = false; btn.textContent = "Entrar";
  }
}

function logout(msg) {
  store.clear();
  currentDeviceId = null; loadedConfig = null;
  showView("login");
  if (msg) toast(msg, true);
  const err = $("login-error");
  if (err) err.hidden = true;
  const pw = $("login-password");
  if (pw) pw.focus();
}

// ── LISTA ────────────────────────────────────────────────────────────────────
function skeletons(grid) {
  grid.setAttribute("aria-busy", "true");
  grid.textContent = "";
  for (let i = 0; i < 3; i++) {
    const s = document.createElement("div");
    s.className = "skeleton";
    grid.appendChild(s);
  }
}

// ── Auto-refresh da lista (design 2026-07-21) ────────────────────────────────
// Enquanto a lista está aberta, re-consulta GET /devices a cada 5 s e re-renderiza
// SEM skeleton (só o primeiro load pisca). Requisição em voo bloqueia a próxima
// (sem sobreposição). Timer criado ao entrar na lista, limpo ao sair (showView).
const REFRESH_MS = 5000;
let listTimer = null;
let listInFlight = false;

function startListTimer() {
  stopListTimer();
  listTimer = setInterval(refreshDevices, REFRESH_MS);
}
function stopListTimer() {
  if (listTimer) { clearInterval(listTimer); listTimer = null; }
}

async function refreshDevices() {
  if (listInFlight) return;              // evita requisições sobrepostas
  listInFlight = true;
  try {
    const devices = await api.listDevices();
    renderDevices(devices);              // sem skeleton: atualização silenciosa
  } catch (ex) {
    // 401 numa re-consulta cai no logout já existente (tratado no api.request).
    // Outros erros: mantém a lista atual em vez de piscar um erro transitório.
  } finally {
    listInFlight = false;
  }
}

async function openList() {
  showView("list");
  startListTimer();          // (re)arma o timer periódico ao entrar na lista
  const grid = $("device-grid");
  skeletons(grid);           // skeleton SÓ no primeiro load / refresh manual
  try {
    const devices = await api.listDevices();
    renderDevices(devices);
  } catch (ex) {
    if (ex.status === 401) return; // logout já tratou
    grid.setAttribute("aria-busy", "false");
    grid.textContent = "";
    const msg = document.createElement("p");
    msg.className = "list-msg";
    msg.textContent = ex.message || "Não foi possível carregar os robôs.";
    grid.appendChild(msg);
  }
}

function moderationLabel(level) {
  return { kids: "Crianças", teen: "Adolescentes", adult: "Adultos", off: "Sem moderação" }[level] || level;
}

function renderDevices(devices) {
  const grid = $("device-grid");
  grid.setAttribute("aria-busy", "false");
  grid.textContent = "";
  if (!devices || devices.length === 0) {
    const msg = document.createElement("p");
    msg.className = "list-msg";
    msg.textContent = "Nenhum robô pareado ainda.";
    grid.appendChild(msg);
    return;
  }
  for (const d of devices) {
    const cfg = d.config || {};
    const card = document.createElement("button");
    card.type = "button";
    card.className = "device-card";
    card.setAttribute("aria-label", `Configurar ${d.device_id}. ${onlineAria(d.online)} ${batteryAria(d.battery)}`);

    const top = document.createElement("div");
    top.className = "card-top";
    const id = document.createElement("span");
    id.className = "card-id mono";
    id.textContent = d.device_id;
    const badge = document.createElement("span");
    const off = cfg.moderation_level === "off";
    badge.className = "badge" + (off ? " badge-off" : "");
    badge.textContent = moderationLabel(cfg.moderation_level);
    top.append(id, badge);

    const meta = document.createElement("div");
    meta.className = "card-meta";
    const voice = document.createElement("span");
    voice.textContent = "Voz: " + (cfg.voice || "—");
    const sep = document.createElement("span");
    sep.className = "dot";
    sep.setAttribute("aria-hidden", "true");
    const bat = document.createElement("span");
    // Deliberadamente NÃO usa renderMeter: o medidor de 5 segmentos do card é o
    // volume, que é config editável. Bateria é medição — mesmo desenho sugeriria
    // a mesma affordance.
    bat.className = "card-bat" + (d.battery && d.battery.is_low ? " bat-low" : "");
    bat.textContent = batteryLabel(d.battery);
    meta.append(voice, sep, bat);

    // Selo de conexão em linha própria (não disputa espaço com voz/bateria).
    const connRow = document.createElement("div");
    connRow.className = "card-conn-row";
    const conn = document.createElement("span");
    conn.className = "card-conn" + (d.online ? " on" : "");
    conn.textContent = onlineLabel(d.online);
    connRow.append(conn);

    const bottom = document.createElement("div");
    bottom.className = "card-bottom";
    const meter = document.createElement("div");
    meter.className = "card-meter";
    renderMeter(meter, cfg.volume ?? 0, CARD_SEGMENTS);
    const vol = document.createElement("span");
    vol.className = "card-vol mono";
    vol.textContent = (cfg.volume ?? 0) + "%";
    bottom.append(meter, vol);

    card.append(top, meta, connRow, bottom);
    card.addEventListener("click", () => openEditor(d.device_id, d.online));
    grid.appendChild(card);
  }
}

// ── EDITOR ───────────────────────────────────────────────────────────────────
function voicesFor(engine) {
  return VOICES_BY_ENGINE[engine] || OPENAI_VOICES;
}

function buildVoiceOptions(engine) {
  const sel = $("voice-select");
  sel.textContent = "";
  for (const v of voicesFor(engine)) {
    const o = document.createElement("option");
    o.value = v; o.textContent = v;
    sel.appendChild(o);
  }
  const other = document.createElement("option");
  other.value = CUSTOM; other.textContent = "Outra…";
  sel.appendChild(other);
}

function setVoiceFields(voice) {
  const sel = $("voice-select");
  const custom = $("voice-custom");
  if (voicesFor($("voice-engine").value).includes(voice)) {
    sel.value = voice;
    custom.hidden = true; custom.value = "";
  } else {
    sel.value = CUSTOM;
    custom.hidden = false; custom.value = voice || "";
  }
}

function currentVoice() {
  const sel = $("voice-select");
  return sel.value === CUSTOM ? $("voice-custom").value.trim() : sel.value;
}

// ── Modo de voz / modelo realtime ─────────────────────────────────────────────
function buildRealtimeModelOptions() {
  const sel = $("realtime-model");
  sel.textContent = "";
  for (const m of REALTIME_MODELS) {
    const o = document.createElement("option");
    o.value = m.value; o.textContent = m.label;
    sel.appendChild(o);
  }
}

// Campos que dependem do modo de voz:
// - "Modelo realtime" segue o mesmo padrão condicional do voice-custom: só aparece
//   quando o modo é Realtime (senão o modelo é ignorado pelo servidor);
// - a lista de vozes, o hint e o placeholder seguem o catálogo do engine.
// Preserva a voz digitada/selecionada; quem decide trocá-la é onVoiceEngineChange.
function updateVoiceEngineFields() {
  const engine = $("voice-engine").value;
  $("realtime-model-field").hidden = engine !== "realtime";
  const voice = currentVoice();
  buildVoiceOptions(engine);
  voiceListEngine = engine;
  setVoiceFields(voice);
  const texts = engine === "local" ? VOICE_TEXTS.local : VOICE_TEXTS.openai;
  $("voice-hint").textContent = texts.hint;
  $("voice-custom").placeholder = texts.placeholder;
}

// Troca de modo pelo usuário: só quando o catálogo muda (OpenAI ↔ Kokoro), uma voz
// que não existe no novo catálogo (ex.: "marin" → local) vira a 1ª voz dele.
// discrete ↔ realtime usam o mesmo catálogo: a voz, mesmo uma de "Outra…", fica.
// Ao carregar/salvar não troca nada: a voz salva fica em "Outra…", para não perder o dado.
function onVoiceEngineChange() {
  const engine = $("voice-engine").value;
  const catalogChanged = voicesFor(voiceListEngine) !== voicesFor(engine);
  const voice = currentVoice();
  updateVoiceEngineFields();
  if (catalogChanged && !voicesFor(engine).includes(voice)) setVoiceFields(voicesFor(engine)[0]);
}

// Garante uma opção para um modelo fora do catálogo (não perde o dado carregado).
function ensureRealtimeModelOption(model) {
  const sel = $("realtime-model");
  if (model && ![...sel.options].some((o) => o.value === model)) {
    const o = document.createElement("option");
    o.value = model; o.textContent = model;
    sel.appendChild(o);
  }
}

function updatePersonaCount() {
  const el = $("persona");
  $("persona-count").textContent = `${el.value.length} / ${CAP.persona}`;
}

async function openEditor(id, online = false) {
  currentDeviceId = id;
  showView("editor");
  currentOnline = online;
  $("editor-id").textContent = id;
  // Selo de conexão no cabeçalho — snapshot de quando a lista foi carregada (o
  // auto-refresh de 5 s só roda na lista; no editor o Salvar já revela o estado
  // real via apply_status). Texto + ícone, como no card.
  const conn = $("editor-conn");
  conn.textContent = onlineLabel(online);
  conn.className = "editor-conn" + (online ? " on" : "");
  $("editor-status").textContent = "";
  $("editor-status").className = "editor-status";
  // limpa erros
  $("voice-error").hidden = true; $("persona-error").hidden = true;
  try {
    const cfg = await api.getConfig(id);
    loadedConfig = cfg;
    // Volume
    $("volume").value = cfg.volume;
    onVolumeInput();
    // Moderação (se vier um valor fora do catálogo, adiciona pra não perder o dado)
    ensureModerationOption(cfg.moderation_level);
    $("moderation").value = cfg.moderation_level;
    // Modo de voz + modelo realtime (condicional)
    $("voice-engine").value = cfg.voice_engine || "discrete";
    ensureRealtimeModelOption(cfg.realtime_model);
    $("realtime-model").value = cfg.realtime_model || REALTIME_MODELS[0].value;
    updateVoiceEngineFields();
    // Voz (depois do modo: o catálogo de vozes depende do engine)
    setVoiceFields(cfg.voice);
    // Persona
    $("persona").value = cfg.persona || "";
    updatePersonaCount();
  } catch (ex) {
    if (ex.status === 401) return;
    toast(ex.message || "Não foi possível carregar a configuração.", true);
    openList();
  }
}

function ensureModerationOption(level) {
  const sel = $("moderation");
  if (![...sel.options].some((o) => o.value === level)) {
    const o = document.createElement("option");
    o.value = level; o.textContent = level;
    sel.appendChild(o);
  }
}

function onVolumeInput() {
  const v = parseInt($("volume").value, 10);
  $("volume-value").textContent = v;
  $("volume").setAttribute("aria-valuetext", v + " por cento");
  renderMeter($("volume-meter"), v, VOL_SEGMENTS);
}

function validateEditor() {
  let ok = true;
  const voice = currentVoice();
  const ve = $("voice-error");
  if (!voice) { ve.textContent = "Informe uma voz."; ve.hidden = false; ok = false; }
  else if (voice.length > CAP.voice) { ve.textContent = `Voz excede ${CAP.voice} caracteres.`; ve.hidden = false; ok = false; }
  else ve.hidden = true;

  const persona = $("persona").value;
  const pe = $("persona-error");
  if (!persona.trim()) { pe.textContent = "A personalidade não pode ficar vazia."; pe.hidden = false; ok = false; }
  else if (persona.length > CAP.persona) { pe.textContent = `Personalidade excede ${CAP.persona} caracteres.`; pe.hidden = false; ok = false; }
  else pe.hidden = true;

  return ok;
}

// Monta o PUT parcial só com o que mudou em relação ao carregado.
function buildDiff() {
  const diff = {};
  const volume = parseInt($("volume").value, 10);
  const voice = currentVoice();
  const moderation_level = $("moderation").value;
  const persona = $("persona").value;
  const voice_engine = $("voice-engine").value;
  const realtime_model = $("realtime-model").value;
  if (volume !== loadedConfig.volume) diff.volume = volume;
  if (voice !== loadedConfig.voice) diff.voice = voice;
  if (moderation_level !== loadedConfig.moderation_level) diff.moderation_level = moderation_level;
  if (persona !== loadedConfig.persona) diff.persona = persona;
  if (voice_engine !== loadedConfig.voice_engine) diff.voice_engine = voice_engine;
  // Só envia o modelo realtime quando o modo é Realtime — no discreto ele é
  // ignorado pelo servidor, e mandá-lo à toa só suja o diff.
  if (voice_engine === "realtime" && realtime_model !== loadedConfig.realtime_model) {
    diff.realtime_model = realtime_model;
  }
  return diff;
}

async function onSave(e) {
  e.preventDefault();
  if (!validateEditor()) return;
  const status = $("editor-status");
  const diff = buildDiff();
  if (Object.keys(diff).length === 0) {
    status.textContent = "Nenhuma alteração."; status.className = "editor-status";
    return;
  }
  const btn = $("config-save");
  btn.disabled = true; btn.textContent = "Enviando ao robô…";
  status.textContent = ""; status.className = "editor-status";
  try {
    const resp = await api.putConfig(currentDeviceId, diff);
    const merged = resp.config;            // envelope {config, apply_status}
    loadedConfig = merged; // reidrata o snapshot com o que o servidor mesclou
    // reflete o estado salvo (ex.: voz normalizada) de volta no form
    $("volume").value = merged.volume; onVolumeInput();
    ensureModerationOption(merged.moderation_level);
    $("moderation").value = merged.moderation_level;
    $("voice-engine").value = merged.voice_engine || "discrete";
    ensureRealtimeModelOption(merged.realtime_model);
    $("realtime-model").value = merged.realtime_model || REALTIME_MODELS[0].value;
    updateVoiceEngineFields();
    setVoiceFields(merged.voice);
    $("persona").value = merged.persona || ""; updatePersonaCount();
    // Estado de aplicação no robô (design 2026-07-21).
    if (resp.apply_status === "applied") {
      status.textContent = "✓ Aplicado no robô"; status.className = "editor-status ok";
      toast("Aplicado no robô.");
    } else if (resp.apply_status === "offline") {
      status.textContent = "Salvo. Robô offline — aplica quando reconectar";
      status.className = "editor-status";
      toast("Salvo. O robô está offline.");
    } else { // no_ack
      status.textContent = "⚠ Salvo, mas o robô não confirmou";
      status.className = "editor-status err";
      toast("Salvo, mas o robô não confirmou.", true);
    }
  } catch (ex) {
    if (ex.status === 401) return;
    status.textContent = ex.message || "Falha ao salvar."; status.className = "editor-status err";
    toast(ex.message || "Falha ao salvar.", true);
  } finally {
    btn.disabled = false; btn.textContent = "Salvar";
  }
}

// ── RESUMO DA TURMA ──────────────────────────────────────────────────────────
function vezes(n) {
  return n === 1 ? "1 vez" : `${n} vezes`;
}

function resumoBloco(titulo, itens, vazio) {
  const bloco = document.createElement("section");
  bloco.className = "resumo-bloco";
  const h = document.createElement("h3");
  h.className = "section-title";
  h.textContent = titulo;
  bloco.append(h);
  if (itens.length === 0) {
    const p = document.createElement("p");
    p.className = "field-hint";
    p.textContent = vazio;
    bloco.append(p);
    return bloco;
  }
  const lista = document.createElement("ol");
  lista.className = "resumo-lista";
  for (const { texto, detalhe, n } of itens) {
    const li = document.createElement("li");
    const esquerda = document.createElement("div");
    esquerda.className = "resumo-texto";
    esquerda.textContent = texto;
    if (detalhe) {
      const d = document.createElement("p");
      d.className = "field-hint";
      d.textContent = detalhe;
      esquerda.append(d);
    }
    const conta = document.createElement("span");
    conta.className = "resumo-vezes mono";
    conta.textContent = vezes(n);
    li.append(esquerda, conta);
    lista.append(li);
  }
  bloco.append(lista);
  return bloco;
}

function resumoMensagem(texto) {
  const msg = document.createElement("p");
  msg.className = "list-msg";
  msg.textContent = texto;
  $("resumo-corpo").replaceChildren(msg);
}

function renderResumo(r) {
  $("resumo-apagar").disabled = false; // pode haver perguntas fora do período escolhido
  if (r.total === 0) {
    resumoMensagem("Nenhuma pergunta neste período.");
    return;
  }
  const temas = (lista) => lista.map((t) => ({ texto: t.tema, n: t.vezes }));
  $("resumo-corpo").replaceChildren(
    resumoBloco("Perguntas mais feitas", r.perguntas.map((p) => ({
      texto: p.pergunta,
      detalhe: p.tema + (p.travou ? ` · travou ${vezes(p.travou)}` : ""),
      n: p.vezes,
    }))),
    resumoBloco("Temas", temas(r.temas)),
    resumoBloco("Onde travaram", temas(r.travaram), "Ninguém travou neste período."),
  );
}

let resumoPedido = 0; // só a resposta do último pedido vai para a tela
async function loadResumo() {
  const pedido = ++resumoPedido;
  const corpo = $("resumo-corpo");
  $("resumo-apagar").disabled = true;
  skeletons(corpo);
  try {
    const r = await api.getResumo(currentDeviceId, $("resumo-dias").value);
    if (pedido === resumoPedido) renderResumo(r);
  } catch (ex) {
    if (ex.status === 401 || pedido !== resumoPedido) return;
    resumoMensagem(ex.message || "Não foi possível carregar o resumo.");
  } finally {
    if (pedido === resumoPedido) corpo.setAttribute("aria-busy", "false");
  }
}

function openResumo() {
  showView("resumo");
  $("resumo-id").textContent = currentDeviceId;
  $("resumo-dias").value = "7";
  loadResumo();
}

async function onApagarTudo() {
  const btn = $("apagar-confirmar");
  btn.disabled = true; btn.textContent = "Apagando…";
  try {
    await api.deleteResumos(currentDeviceId);
    toast("Tudo apagado.");
    loadResumo();
  } catch (ex) {
    if (ex.status !== 401) toast(ex.message || "Não foi possível apagar.", true);
  } finally {
    btn.disabled = false; btn.textContent = "Apagar tudo";
    $("apagar-dialog").close();
  }
}

// ── Wiring ───────────────────────────────────────────────────────────────────
function wire() {
  $("login-form").addEventListener("submit", onLogin);
  $("logout").addEventListener("click", () => logout());
  $("refresh").addEventListener("click", openList);
  $("editor-back").addEventListener("click", openList);
  $("theme-toggle").addEventListener("click", toggleTheme);
  $("theme-toggle-2").addEventListener("click", toggleTheme);
  $("theme-toggle-3").addEventListener("click", toggleTheme);
  $("open-resumo").addEventListener("click", openResumo);
  $("resumo-back").addEventListener("click", () => openEditor(currentDeviceId, currentOnline));
  $("resumo-dias").addEventListener("change", loadResumo);
  $("resumo-apagar").addEventListener("click", () => {
    $("apagar-id").textContent = currentDeviceId;
    $("apagar-dialog").showModal();
  });
  $("apagar-cancelar").addEventListener("click", () => $("apagar-dialog").close());
  $("apagar-confirmar").addEventListener("click", onApagarTudo);
  $("volume").addEventListener("input", onVolumeInput);
  $("voice-select").addEventListener("change", () => {
    const custom = $("voice-custom");
    if ($("voice-select").value === CUSTOM) { custom.hidden = false; custom.focus(); }
    else { custom.hidden = true; }
  });
  $("voice-engine").addEventListener("change", onVoiceEngineChange);
  $("persona").addEventListener("input", updatePersonaCount);
  $("config-form").addEventListener("submit", onSave);
  buildVoiceOptions($("voice-engine").value);
  voiceListEngine = $("voice-engine").value;
  buildRealtimeModelOptions();
}

// ── Boot ─────────────────────────────────────────────────────────────────────
async function boot() {
  applyTheme();
  wire();
  if (store.get()) {
    // valida o token de fato listando os devices; 401 → login (tratado no api)
    await openList();
  } else {
    showView("login");
    $("login-password").focus();
  }
  // Service worker (PWA). Escopo /app/ pelo caminho do arquivo.
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => {
      navigator.serviceWorker.register("sw.js").catch(() => { /* PWA offline é bônus */ });
    });
  }
}

boot();
