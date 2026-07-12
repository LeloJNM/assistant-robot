# ✅ Checklist de implementação do PRD

Rastreia o progresso de implementação da arquitetura-alvo descrita em `prd.md`
(servidor greenfield 100% OpenAI + firmware cliente + app de config). Atualize a
cada sessão. Convenção: `[x]` feito · `[~]` parcial/em andamento · `[ ]` pendente.

> **Contexto:** `prd.md` (raiz) é o **plano/análise**. `v2` = thin client + servidor
> WebSocket (servidor não está no repo). `v3` = MVP serverless (ESP fala direto com a
> OpenAI). `v4` = **novo** cliente do servidor greenfield (início nesta sessão).

---

## 📅 Sessão 2026-07-12 — início da v4 (firmware cliente)

Decisão do usuário: começar por **"Firmware v4 (fala com servidor)"**. A v4 foi criada como
evolução da v2 (que já é cliente WebSocket) com as mudanças que o PRD exige no lado do device.

### Feito nesta sessão
- [x] Pasta `robot_voice_assistant_v4/` criada; libs de HW copiadas da v2 (es8311, es7210,
      TCA9555, I2C_Driver) — **inalteradas**.
- [x] `secrets.h.example` + `secrets.h` (gitignored) — bootstrap de Wi-Fi, URL e
      `BOOT_DEVICE_SECRET`.
- [x] `robot_voice_assistant_v4.ino` — evolução da v2 com:
  - [x] **Config persistida em NVS** (`Preferences`, namespace `robot`): serverUrl, wifi,
        volume, VAD, voice/persona/moderation. `loadConfig`/`saveConfig`/`saveVolume`.
  - [x] **Identidade de device** `robot-XXXXXX` derivada do eFuse MAC (`computeDeviceId`).
  - [x] **Auth por pareamento** limpa: `POST /auth/device` JSON `device_id/device_secret`
        (resolve a divergência username/password ↔ email/password da v1/v2).
  - [x] **Config fetch no boot**: `GET /devices/{id}/config` → aplica volume/VAD/voz/persona.
  - [x] **Push de config ao vivo** via WS `{"type":"config",...}` (`applyConfigJson`).
  - [x] **VAD parametrizável** pela config remota (silence_ms/threshold).
  - [x] Volume persiste no NVS ao mexer nos botões.
  - [x] `device_id` enviado no path do WebSocket.
  - [x] Boot em 6 estágios (novo estágio de config-fetch).
- [x] `robot_voice_assistant_v4/README.md` — documenta o **contrato-alvo** com o servidor
      (auth, config, protocolo WS) e o modelo de config persistida.

### ⚠️ Não verificado / pendências da v4
- [ ] **Compilar** a v4 (arduino-cli/IDE) — nenhuma compilação foi feita nesta sessão.
- [ ] **Validação ponta-a-ponta** — bloqueada: o **servidor greenfield ainda não existe**.
      O firmware está escrito contra o contrato do README, não testado contra um servidor real.
- [ ] Wi-Fi provisioning real (BLE/SoftAP) — hoje o bootstrap ainda vem de `secrets.h`.
      O PRD pede BLE (padrão "AI Robot"/Tuya) com SoftAP/captive-portal como alternativa.
- [ ] Segurança TLS: ainda usa `setInsecure()` (dev). Faltam pin/validação de cert p/ prod.
- [ ] Reconexão: `loop()` ainda re-autentica a cada queda de Wi-Fi (dívida herdada da v2).

---

## 📅 Sessão 2026-07-12 (cont.) — servidor greenfield (`server/`)

Criado o backend FastAPI que implementa o contrato que a v4 espera.

### Feito nesta sessão
- [x] Scaffold FastAPI + Uvicorn, 12-factor (`app/config.py` via pydantic-settings, `.env.example`).
- [x] Pipeline discreto (`app/pipeline/`): `stt.py` → moderação → contexto → `llm.py` (stream)
      → `tts.py` → `transcode.py` (24k→16k, scipy polifásico) → PCM16; orquestrado em
      `orchestrator.py` como gerador de eventos; `sentences.py` fatia por frase (streaming).
- [x] WS `/esp32/voice` (`app/ws/voice.py`) implementando o protocolo (WAV up / eventos +
      PCM16 down por frase) + `ConnectionHub` para push de config.
- [x] `POST /auth/device` (pareamento) → JWT; `GET/PUT /devices/{id}/config` (`app/router.py`).
- [x] Push de config via WS `{"type":"config"}` no PUT (`hub.push_config`).
- [x] Pontos de extensão como interfaces: `ContextProvider`+`NoOpContextProvider` (RAG),
      `ModerationPolicy`+`OpenAIModerationPolicy`/`NoOp` (guardrails, nível por device).
- [x] `DeviceStore` (abstração) + `JSONDeviceStore` (dev, escrita atômica).
- [x] `server/README.md`, `.gitignore` (.env/.venv/data/__pycache__).
- [x] Sintaxe validada (`py_compile` em todos os módulos); `sentences.py` testado (split + merge).

### ⚠️ Não verificado / pendências do servidor
- [ ] **Executar** o servidor — ambiente sem `pip`/`venv`/`uv`; **imports de fastapi/openai/scipy
      não foram testados ao vivo**, só `py_compile`. Instalar deps + `OPENAI_API_KEY` e subir.
- [ ] **Validação ponta-a-ponta** ESP↔servidor↔OpenAI (precisa de deps + chave + a placa).
- [ ] Confirmar assinatura exata da API OpenAI usada (transcriptions `file=`, speech
      `with_streaming_response` + `response_format="pcm"`, moderations `omni-moderation-latest`).
- [ ] Auth do **app** de config (identidade separada do device) para o `PUT` — hoje só self-config.
- [ ] Store de produção (SQLite/Postgres) implementando `DeviceStore`; storage de arquivos p/ RAG.
- [ ] TLS/WSS estável em prod (hoje dev usa ngrok + `setInsecure()` no firmware).

## 🗺️ Backlog do PRD (visão geral — futuras sessões)

### A. Servidor greenfield — **iniciado nesta sessão** (ver acima); falta rodar/validar.

### B. Firmware v4 (cliente) — **iniciado nesta sessão**
- [~] Ver seção da sessão acima. Falta compilar + validar contra o servidor + provisioning.

### C. App mobile de configuração (**não iniciado**)
- [ ] Wi-Fi provisioning (BLE/SoftAP), pareamento do device.
- [ ] Editar persona, trocar voz, nível de moderação, upload de arquivos p/ RAG, chat de texto.
- [ ] Consumir a REST de config do servidor.

### D. Divergências de HW/doc a resolver (Fase 2 do `prd.md`)
- [ ] BAT_ADC: usar **GPIO1** (datasheet), não GPIO8 (MIGRATION_PLAN).
- [ ] Conferir nº real de WS2812B populados (firmware assume 5; esquemático mostra 6–7).
- [ ] Nomenclatura do módulo: **N16R8** (não "N8R16").
- [ ] Conferir quantos mics do ES7210 (1–4) estão populados (firmware faz média de 2 canais).

---

## 📝 Notas para a próxima sessão
- Firmware v4 e servidor greenfield estão **escritos** e cabeados ao mesmo contrato, mas
  **nenhum dos dois foi executado** (sem toolchain Arduino; sem pip/venv no ambiente).
- Próximos passos naturais:
  1. **Rodar o servidor**: `cd server`, criar venv, `pip install -r requirements.txt`,
     preencher `.env` (OPENAI_API_KEY, JWT_SECRET, DEVICE_SHARED_SECRET), `python -m app.main`.
     Testar `/health`, `POST /auth/device`, `GET /devices/{id}/config` (curl) e o WS com um WAV.
  2. **Compilar a v4** (arduino-cli/IDE, core ESP32-S3, PSRAM OPI) e flashar.
  3. Validar ponta-a-ponta na LAN (ngrok p/ WSS) e ajustar o que divergir do contrato.
- Contrato fixado em `robot_voice_assistant_v4/README.md` e `server/README.md` (devem casar).
- Manter `prd.md` como fonte da arquitetura; esta checklist como estado de execução.
