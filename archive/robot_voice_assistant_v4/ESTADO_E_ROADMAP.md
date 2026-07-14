# 📌 Estado & Roadmap — Robô Tutor (v4 + servidor greenfield)

Documento de handoff da implementação do `../prd.md`. Explica **tudo que foi feito**,
**o que falta** e **o que pode melhorar**. Estado de execução granular fica em
`../IMPLEMENTATION_CHECKLIST.md`; a arquitetura-alvo fica em `../prd.md`.

> **TL;DR:** o firmware **v4** (cliente) e o **servidor greenfield** (`../server/`) foram
> escritos e cabeados ao **mesmo contrato**. Nenhum dos dois foi **executado ainda** — o
> ambiente de desenvolvimento não tinha toolchain Arduino nem `pip`/`venv`. É código
> pronto para a primeira subida, não código validado ponta-a-ponta.

---

## 1. Contexto: as versões do projeto

| Versão | O que é | Backend? |
|---|---|---|
| **v1** (`robot_voice_assistant/`) | Firmware original (INMP441 + MAX98357A) + docs do servidor | sim (não no repo) |
| **v2** (`robot_voice_assistant_v2/`) | Thin client WebSocket, Waveshare board (Whisper + Kokoro) | sim (não no repo) |
| **v3** (`robot_voice_assistant_v3/`) | MVP serverless — ESP fala **direto** com a OpenAI (chave no binário) | não |
| **v4** (esta pasta) | Thin client do **servidor greenfield** (pipeline 100% OpenAI discreto) | **sim** (`../server/`) |
| **servidor** (`../server/`) | Backend FastAPI que a v4 consome | — |

A v4 nasceu da **v2** (que já era cliente WebSocket) — as libs de hardware são idênticas;
o que mudou está do lado de config/identidade/auth, não do áudio.

---

## 2. O que foi feito

### 2.1 Firmware v4 (`robot_voice_assistant_v4/`)
Evolução da v2, com as mudanças que o PRD exige no device:

- **Config persistida em NVS** (`Preferences`, namespace `robot`) em vez de `#define` — resolve
  a dívida técnica nº 3 do PRD. Persiste: URL do servidor, Wi-Fi, volume, parâmetros de VAD,
  e cache de voz/persona/nível de moderação. Funções `loadConfig`/`saveConfig`/`saveVolume`.
- **Identidade de device** `robot-XXXXXX` derivada do eFuse MAC (estável, não-secreta).
- **Auth por pareamento** limpa e consistente: `POST /auth/device` com JSON
  `{device_id, device_secret}` → JWT. Elimina a divergência histórica
  `username/password` (firmware v2) ↔ `email/password` (docs) da v1.
- **Config fetch no boot**: `GET /devices/{id}/config` aplica volume/VAD e cacheia o resto.
- **Push de config ao vivo** via WS `{"type":"config",...}` (`applyConfigJson`) — base para o app.
- **VAD parametrizável** pela config remota (silêncio/limiar), não mais `#define` fixo.
- **Segredos de bootstrap** em `secrets.h` (gitignored) + `secrets.h.example`.
- Boot em **6 estágios** com feedback de LED (novo estágio de config-fetch).
- Libs de HW (ES8311, ES7210, TCA9555, I2C_Driver) copiadas **idênticas** da v2.

**Inalterado da v2:** todo o áudio (I2S 16 kHz estéreo compartilhado, downmix L+R, fila
mono→estéreo do speaker), botões, LEDs, deep sleep, e o protocolo WS de voz.

### 2.2 Servidor greenfield (`../server/`)
Backend FastAPI que implementa o contrato acima.

- **Pipeline discreto** (`app/pipeline/`): STT → moderação → contexto/RAG → LLM (stream) → TTS
  → transcode 24k→16k → PCM16. Orquestrado em `orchestrator.py` como **gerador de eventos**
  (desacoplado do transporte). `sentences.py` fatia por frase → a 1ª frase toca enquanto a
  LLM ainda gera as próximas.
- **transcode 24k→16k** com `scipy.signal.resample_poly` (polifásico; o ESP toca PCM raw).
- **WS `/esp32/voice`** (`app/ws/voice.py`): WAV up / eventos + PCM16 down; `ConnectionHub`
  device_id→websockets para o push de config.
- **REST** (`app/router.py`): `POST /auth/device`, `GET/PUT /devices/{id}/config`, `/health`.
  O `PUT` persiste e faz **push ao vivo** para o device conectado.
- **Pontos de extensão do PRD, cabeados como interfaces** (sem implementar agora):
  - RAG → `ContextProvider` (`NoOpContextProvider` por padrão).
  - Guardrails → `ModerationPolicy` (`OpenAIModerationPolicy`; nível por device `kids/teen/off`),
    aplicada **antes** do LLM, com caminho de recusa → TTS.
  - App/config → `DeviceStore` (abstração) + `JSONDeviceStore` (dev, escrita atômica).
- **12-factor** (`config.py` + `.env.example`): única credencial secreta = `OPENAI_API_KEY`.

### 2.3 O que foi verificado
- Firmware: revisão manual contra os padrões da v2 (não compilado — ver §3).
- Servidor: `py_compile` em todos os módulos; teste unitário do `sentences.py`
  (fatiamento e mescla de fragmentos curtos passam).

---

## 3. O que falta (bloqueios e pendências)

### 🔴 Bloqueadores para funcionar (nada rodou ainda)
1. **Compilar e flashar a v4** — não havia `arduino-cli`/IDE no ambiente. Precisa de
   Arduino Core ESP32-S3 3.x, PSRAM **OPI**, partição "Huge APP", libs `arduinoWebSockets`,
   `ArduinoJson` v7, `FastLED`.
2. **Rodar o servidor** — não havia `pip`/`venv`/`uv`. Os imports de fastapi/openai/scipy
   **não foram testados ao vivo**, só `py_compile`. Instalar deps, preencher `.env`
   (`OPENAI_API_KEY`, `JWT_SECRET`, `DEVICE_SHARED_SECRET`), `python -m app.main`.
3. **Validação ponta-a-ponta** ESP↔servidor↔OpenAI — depende de (1) e (2) + a placa.
4. **Reconferir a API OpenAI** ao rodar: `audio.transcriptions.create(file=...)`,
   `audio.speech.with_streaming_response(... response_format="pcm")`,
   `moderations.create(model="omni-moderation-latest")`. Ajustar nomes de modelos/preços vigentes.

### 🟡 Requisitos do PRD ainda não implementados
5. **Wi-Fi provisioning real** (BLE padrão "AI Robot"/Tuya, ou SoftAP/captive-portal). Hoje o
   bootstrap de Wi-Fi ainda vem do `secrets.h`; o app não consegue provisionar do zero.
6. **App mobile de configuração** — nada feito. Precisa de auth própria (identidade separada do
   device) para o `PUT /devices/{id}/config`; hoje só o próprio device faz self-config.
7. **RAG de verdade** — só o ponto de extensão existe. Falta storage de arquivos + vector store
   + `ContextProvider` concreto.
8. **Store de produção** — `JSONDeviceStore` é dev-only (não concorrente entre processos).
   Implementar `DeviceStore` sobre SQLite/Postgres para nuvem.

### 🟡 Divergências de HW/doc a resolver (Fase 2 do PRD)
9. **BAT_ADC = GPIO1** (datasheet), não GPIO8 — corrigir antes de fazer monitor de bateria.
10. **Nº de WS2812B** realmente populados (firmware assume 5; esquemático mostra 6–7).
11. Nomenclatura do módulo: **N16R8** (não "N8R16" no DESCRITIVO_TECNICO).
12. Conferir quantos mics do ES7210 (1–4) estão populados (firmware faz média de 2 canais).

---

## 4. O que pode melhorar (dívidas/qualidade — não bloqueiam)

**Firmware**
- **Segurança TLS**: ainda usa `setInsecure()` (aceita qualquer cert). Fazer pinning/validação
  em produção. O `BOOT_DEVICE_SECRET` fica no binário — mitigar com pareamento por-device no servidor.
- **Reconexão** re-autentica a cada queda de Wi-Fi (herdado da v2) — poderia reusar JWT válido
  e só re-logar em 401.
- **Upload não-streamado**: envia o WAV inteiro só no fim da fala → latência ≈ duração da gravação
  antes do 1º token. Streaming de upload em chunks reduziria o time-to-first-token (dívida nº 1 do PRD).
- **Sem barge-in**: I2S half-duplex (barramento único) impede interromper o TTS falando.
- **Rollback de config**: um push WS com URL/Wi-Fi inválidos pode "trancar" o device no próximo
  boot — falta validação + fallback para os defaults de `secrets.h`.

**Servidor**
- **Robustez**: adicionar timeouts/retries nas chamadas OpenAI, limite de tamanho do WAV, e
  cancelamento do pipeline se o device desconectar no meio.
- **Observabilidade**: trocar `print` por logging estruturado + métricas de latência por etapa.
- **Testes**: só `sentences.py` tem teste. Faltam testes de `transcode`, do orquestrador (com
  cliente OpenAI mockado) e dos endpoints (TestClient).
- **Auth do app** e rate-limiting no `/auth/device`.
- **Streaming de TTS**: hoje sintetiza a frase inteira antes de enviar; poderia streamar o PCM
  por chunks (cuidando de artefatos de fronteira no resample).

---

## 5. Próximos passos sugeridos (ordem)
1. Subir o **servidor** local, testar `/health` + `POST /auth/device` + `GET /config` via curl,
   e o WS mandando um WAV de teste (validar a API OpenAI de verdade).
2. **Compilar/flashar a v4**, apontar `BOOT_SERVER_URL` para o servidor (ngrok p/ WSS em dev).
3. Rodar o ciclo completo de voz na placa; ajustar o que divergir do contrato.
4. Só então partir para **provisioning BLE** e o **app de configuração**.

Contrato de referência (devem casar): `robot_voice_assistant_v4/README.md` e `../server/README.md`.
