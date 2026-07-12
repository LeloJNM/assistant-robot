# 🧠 Servidor Greenfield — Robô Tutor (pipeline 100% OpenAI)

Backend do robô tutor descrito em `../prd.md`. Recebe o áudio do ESP32 (firmware
`../robot_voice_assistant_v4/`) por WebSocket e roda o **pipeline discreto**:

```
WAV 16k ─▶ STT ─▶ moderação ─▶ contexto/RAG ─▶ LLM (stream) ─▶ TTS ─▶ transcode 24k→16k ─▶ PCM16 16k ─▶ ESP
          (OpenAI)  (OpenAI, grátis) (no-op)     (OpenAI)      (OpenAI)   (scipy)
```

A resposta é **fatiada por frase**: o TTS da 1ª frase começa a tocar enquanto a LLM
ainda gera as próximas (menor time-to-first-audio).

> ⚠️ **Estado:** escrito e com sintaxe validada; a lógica pura (fatiador de frases) tem
> teste. **Ainda não foi executado** — o ambiente não tinha `pip`/`venv`. Falta instalar
> as deps, pôr `OPENAI_API_KEY` e rodar ponta-a-ponta. Ver `../IMPLEMENTATION_CHECKLIST.md`.

---

## 🗂️ Estrutura

```
app/
├── main.py               # monta FastAPI, lifespan (deps), REST + WS
├── config.py             # settings 12-factor (.env)
├── models.py             # schemas (DeviceConfig, auth) — contrato com o firmware
├── auth.py               # JWT + pareamento de device
├── router.py             # /auth/device, GET/PUT /devices/{id}/config
├── devices/store.py      # DeviceStore (abstração) + JSONDeviceStore (dev)
├── context/provider.py   # ContextProvider (RAG) — NoOp por padrão   ← ponto de extensão
├── moderation/policy.py  # ModerationPolicy — OpenAI Moderation       ← ponto de extensão
├── pipeline/
│   ├── orchestrator.py   # STT→moderação→contexto→LLM→TTS (gera eventos)
│   ├── stt.py · llm.py · tts.py · transcode.py · sentences.py
└── ws/voice.py           # WebSocket /esp32/voice + ConnectionHub (push de config)
```

**Pontos de extensão** (exigidos pelo PRD, já cabeados, sem implementar agora):
- **RAG** — implemente `ContextProvider.get_context()` (ex.: consulta a um vector store por
  device) e injete no lugar do `NoOpContextProvider` em `main.py`. Nada mais muda.
- **Guardrails** — `ModerationPolicy.check()` roda antes do LLM; o nível vem da config do
  device (`kids`/`teen`/`off`). Troque a política sem tocar no orquestrador.
- **App de config** — a config por device é persistida (`DeviceStore`) e exposta via REST;
  o `PUT` faz **push ao vivo** para o device conectado via WS.

---

## ▶️ Como rodar (local / dev)

```bash
cd server
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # preencha OPENAI_API_KEY, JWT_SECRET, DEVICE_SHARED_SECRET
python -m app.main          # sobe em http://0.0.0.0:8000
```

Para o ESP alcançar por HTTPS/WSS em dev, exponha com `ngrok http 8000` e aponte
`BOOT_SERVER_URL` do firmware para a URL do ngrok.

---

## 🔌 Contrato (idêntico ao esperado pelo firmware v4)

| Método | Rota | Descrição |
|---|---|---|
| `POST` | `/auth/device` | `{device_id, device_secret}` → `{access_token, token_type}` |
| `GET`  | `/devices/{id}/config` | Bearer JWT → `DeviceConfig` |
| `PUT`  | `/devices/{id}/config` | update parcial → persiste + push WS |
| `WS`   | `/esp32/voice?token=<JWT>&device_id=<id>` | WAV up / eventos + PCM16 16 kHz down |
| `GET`  | `/health` | liveness |

**Pareamento (dev):** com `AUTH_ALLOW_AUTO_PAIR=true`, um device novo que apresenta o
`DEVICE_SHARED_SECRET` é auto-cadastrado (bate com o `BOOT_DEVICE_SECRET` do firmware).
Em produção, ponha `false` e cadastre os devices previamente no store.

---

## ☁️ Hospedagem (local → nuvem)

12-factor: toda config em env, única credencial secreta = `OPENAI_API_KEY`, sem estado no
disco além do `DeviceStore` (trocável por DB). Migrar local→nuvem é basicamente **trocar a
URL** no device — sem reflashar, sem mover estado. O custo OpenAI é o mesmo local ou nuvem
(dominado por STT+TTS, ~R$0,04–0,07 por interação — confira preços vigentes na OpenAI).
