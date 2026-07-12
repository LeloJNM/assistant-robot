# 🤖 Robot Voice Assistant — ESP32-S3 (v4 · cliente do servidor greenfield)

Firmware de assistente/tutor de voz para a **Waveshare ESP32-S3-AUDIO-Board v1.1**
(N16R8 — 16 MB Flash, 8 MB PSRAM). A v4 é o **thin client** do **servidor greenfield**
descrito no `prd.md` da raiz: pipeline **100% OpenAI, discreto**
(STT → moderação → contexto/RAG → LLM → TTS → transcode → **PCM16 16 kHz**).

> A inteligência (STT/LLM/TTS), a moderação, o RAG e a config por dispositivo vivem no
> **servidor**. O ESP32 só grava, envia WAV, e reproduz o PCM que volta — mais a nova
> camada de **configuração persistida** e **identidade/pareamento** que a v4 acrescenta.

> ⚠️ **Estado:** o firmware v4 está escrito contra o **contrato-alvo** definido abaixo.
> O servidor greenfield ainda **não existe** — a validação ponta-a-ponta depende dele.
> Ver `../IMPLEMENTATION_CHECKLIST.md`.

---

## 🔀 O que muda em relação à v2

| | v2 (thin client) | v4 (cliente do servidor greenfield) |
|---|---|---|
| Config (Wi-Fi, URL, volume, voz…) | `#define` no `.ino` | **persistida em NVS**, trocável sem reflashar |
| Identidade do device | nenhuma | **`robot-XXXXXX`** derivado do eFuse MAC |
| Autenticação | `POST /auth/login` form `username/password` (inconsistente com docs) | **`POST /auth/device`** JSON `device_id/device_secret` (pareamento) |
| Config remota | nenhuma | **`GET /devices/{id}/config`** no boot + **push WS** `{"type":"config"}` |
| Segredos | hardcoded no `.ino` | **`secrets.h`** (gitignored) só para bootstrap |
| VAD (silêncio/limiar) | `#define` fixo | **ajustável pela config remota** |

**Inalterado da v2:** todo o hardware/áudio (ES8311, ES7210, I2S 16 kHz estéreo compartilhado),
captura por VAD com downmix L+R, fila do alto-falante mono→estéreo, botões (BOOT/KEY1-3/IO3/IO4),
LEDs WS2812B, controle de volume, deep sleep, e o **protocolo WS de voz** (WAV up / eventos +
PCM16 16 kHz down por frase).

---

## ⚙️ Configuração persistida (NVS)

Na **primeira** inicialização o firmware usa os `#define BOOT_*` de `secrets.h`. A partir daí a
config vive em **NVS** (namespace `robot`) e é atualizada por (a) config-fetch no boot e (b) push
WS. O app de configuração (futuro) grava nesses mesmos campos via API REST do servidor.

| Campo NVS | Origem | Aplicado onde |
|---|---|---|
| `serverUrl` | boot / app | parseado no boot → host/porta/TLS |
| `wifiSsid`, `wifiPass` | boot / app | conexão Wi-Fi |
| `volume` | boot / botões / config remota | ES8311 (imediato) |
| `vadSil`, `vadThr` | config remota | task do microfone (VAD) |
| `voice`, `persona`, `modLevel` | config remota | **cache** (o servidor é a fonte da verdade) |

---

## 📡 Contrato com o servidor greenfield (alvo)

### 1) Auth por pareamento — `POST /auth/device`
```http
POST /auth/device
Content-Type: application/json

{ "device_id": "robot-1a2b3c", "device_secret": "<segredo de secrets.h>" }
```
```json
{ "access_token": "<JWT>", "token_type": "bearer" }
```
O `device_id` é estável e não-secreto (derivado do MAC). O par `(device_id, device_secret)`
é cadastrado no servidor.

### 2) Config do device — `GET /devices/{device_id}/config`
`Authorization: Bearer <JWT>`. Todos os campos são opcionais (o firmware mantém o cache
para os ausentes):
```json
{
  "volume": 70,
  "voice": "verse",
  "persona": "tutor-sala-maker",
  "moderation_level": "kids",
  "vad": { "silence_ms": 1500, "threshold": 500 }
}
```

### 3) Voz — WebSocket `ws(s)://host/esp32/voice?token=<JWT>&device_id=<id>`
Sobe: **uma mensagem BINARY = WAV completo** (16 kHz, mono, 16-bit PCM).
Desce (mesmo protocolo da v2 + `config`):

| Tipo | JSON | Descrição |
|---|---|---|
| TEXT | `{"type":"status","text":"..."}` | etapa do pipeline |
| TEXT | `{"type":"transcription","text":"..."}` | STT |
| TEXT | `{"type":"token","token":"..."}` | token da LLM (display) |
| TEXT | `{"type":"tts_start","text":"..."}` | início do áudio da frase |
| **BINARY** | PCM16 16 kHz LE | áudio da frase → I2S |
| TEXT | `{"type":"tts_done"}` | fim do áudio da frase |
| TEXT | `{"type":"config", ...}` | **v4:** push de config ao vivo (mesmos campos do §2) |
| TEXT | `{"type":"done"}` | ciclo completo → pode gravar |
| TEXT | `{"type":"error","text":"..."}` | erro |

---

## 🔧 Como compilar

1. Arduino IDE / arduino-cli, **ESP32 Arduino Core 3.x**, placa **ESP32-S3** com **PSRAM OPI** e
   partição com espaço p/ o sketch (ex.: "Huge APP").
2. Libs: `arduinoWebSockets` (Links2004), `ArduinoJson` v7, `FastLED`. `Preferences` e `ESP_I2S`
   vêm com o core.
3. Copie `secrets.h.example` → `secrets.h` e preencha Wi-Fi, URL do servidor e `BOOT_DEVICE_SECRET`.
4. Compile/flash a pasta `robot_voice_assistant_v4/`.

---

## 🎨 Feedback de LED (boot em 6 estágios)

Laranja (config+memória) → Azul (áudio) → Ciano (Wi-Fi) → Amarelo (auth/pareamento) →
Branco (config fetch) → Roxo→Verde (WS + tasks). Vermelho piscando = falha no estágio.
Em operação: verde=idle, azul=escutando, laranja piscando=processando, verde-claro=respondendo.
