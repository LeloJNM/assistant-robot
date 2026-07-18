/**
 * ============================================================================
 *  Robot Voice Assistant v3 · REALTIME — Waveshare ESP32-S3-AUDIO-Board v1.1
 * ============================================================================
 *
 *  SERVERLESS / firmware-cloud-based, mas SEM o pipeline REST STT->LLM->TTS.
 *  Em vez disso, o ESP32 abre UM WebSocket persistente com a OpenAI Realtime API
 *  (gpt-realtime-mini) e conversa fala<->fala:
 *
 *    - Mic  -> input_audio_buffer.append  (áudio base64)
 *    - Server VAD segmenta o turno e gera a resposta sozinho
 *    - Resposta -> response.output_audio.delta  (áudio base64) -> speaker
 *
 *  Formato do fio via toggle AUDIO_FORMAT_PCM24 (abaixo):
 *    - Ligado (default): PCM16 24 kHz cru, sem resample (qualidade cheia). Frames
 *      RX grandes -> EXIGE o patch #ifndef em WebSockets.h (ver README).
 *    - Desligado: G.711 mu-law 8 kHz (som "de telefone", frames pequenos) com
 *      resample 3:1 em software. O I2S e os codecs rodam sempre a 24 kHz.
 *
 *  Meia-duplex (sem AEC): o mic->WS é silenciado enquanto o robô fala
 *  (state == RESPONDING) para o próprio TTS não re-disparar o server_vad
 *  (auto-eco). O botão PTT vira: toggle de mute (IDLE) / barge-in (RESPONDING).
 *
 *  Board : Waveshare ESP32-S3-AUDIO-Board v1.1 (N16R8, Arduino Core 3.x)
 *  Audio : ES8311 (DAC/speaker) + ES7210 (ADC/mic) on shared I2S bus @ 24 kHz
 *  I/O   : TCA9555 GPIO expander (buttons + PA enable)
 *  LEDs  : 5x WS2812B RGB chain on GPIO38 (FastLED)
 *  Libs  : WebSocketsClient (Links2004/arduinoWebSockets), ArduinoJson v7,
 *          ESP_I2S, FastLED, mbedTLS base64 (no core)
 *
 *  ATENÇÃO (MVP): a OPENAI_API_KEY fica embutida no binário e é extraível.
 *  Aceito por ser protótipo. O caminho de correção é o servidor descrito no PRD.
 *
 *  Portado de robot_voice_assistant_v3.ino (REST direto) para a Realtime API.
 * ============================================================================
 */

#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <ArduinoJson.h>
#include "ESP_I2S.h"
#include <math.h>
#include <string.h>
#include <Wire.h>
#include <FastLED.h>
#include "esp_sleep.h"
#include "esp_heap_caps.h"
#include "freertos/queue.h"
#include "driver/rtc_io.h"
#include "es8311.h"
#include "es7210.h"
#include "TCA9555PWR.h"
#include "mbedtls/base64.h"
#include "lwip/dns.h"

// Teto do frame WS de RX. A GA manda deltas de áudio (base64) em frames grandes
// (dezenas de KB, > o default de 15KB da lib). ATENÇÃO: este #define NÃO basta —
// a checagem (payloadLen > MAX_DATA_SIZE) fica em WebSockets.cpp, outra
// translation unit, que não enxerga este #define do .ino. O teto real precisa
// ser subido no próprio WebSockets.h (patch de 15KB -> 256KB; ver README). Este
// #define fica só por consistência dentro deste .ino.
#ifndef WEBSOCKETS_MAX_DATA_SIZE
#define WEBSOCKETS_MAX_DATA_SIZE (256 * 1024)
#endif
#include <WebSocketsClient.h>

/* ======================= CONFIGURATION ======================= */

// --- Secrets (WiFi + OpenAI key) ---
// Vêm de secrets.h (gitignored). Copie secrets.h.example -> secrets.h e
// preencha WIFI_SSID / WIFI_PASSWORD / OPENAI_API_KEY.
#include "secrets.h"

// --- Formato de áudio no fio ---
// PCM24 = qualidade cheia (PCM16 24kHz cru, sem resample). Frames RX ~6x maiores
// -> EXIGE o patch #ifndef em WebSockets.h (ver README). Comente esta linha p/
// voltar ao G.711 mu-law 8kHz (frames pequenos, som "de telefone") conhecido-bom.
#define AUDIO_FORMAT_PCM24

// --- OpenAI Realtime (cloud-direct; NO server) ---
#define OPENAI_HOST        "api.openai.com"
#define REALTIME_MODEL     "gpt-realtime-mini"
#define REALTIME_VOICE     "coral"
#define REALTIME_PATH      "/v1/realtime?model=" REALTIME_MODEL

// Persona do tutor (instructions da sessão). Mantido curto — respostas faladas curtas.
#define SYSTEM_PROMPT \
  "Você é o Tuti, um robô-tutor amigável e paciente de uma sala maker infantil. " \
  "Fale em português do Brasil, com respostas curtas (2 a 3 frases), tom animado " \
  "e encorajador. Explique eletrônica, robótica e programação com analogias " \
  "simples do dia a dia. Faça uma pergunta de volta para estimular a curiosidade. " \
  "Se não souber, admita e proponha descobrir junto."

// --- I2C (ES8311, ES7210, TCA9555) ---
#define I2C_SCL_PIN        10
#define I2C_SDA_PIN        11

// --- I2S Shared Bus ---
#define I2S_MCLK_PIN       12
#define I2S_SCLK_PIN       13
#define I2S_LCLK_PIN       14
#define I2S_DOUT_PIN       16   // DAC → speaker (ES8311)
#define I2S_DIN_PIN        15   // ADC ← mic (ES7210)
// Realtime usa PCM16 24 kHz nos dois sentidos → barramento a 24 kHz, sem resampling.
#define I2S_SAMPLE_RATE    24000
#define I2S_BIT_WIDTH      I2S_DATA_BIT_WIDTH_16BIT

// --- ES8311 Codec (Speaker DAC via I2C) ---
#define ES8311_I2C_ADDR    0x18
#define ES8311_MCLK_HZ     (I2S_SAMPLE_RATE * 256)  // 6.144 MHz @ 24 kHz
#define ES8311_VOLUME_INIT 70

// --- ES7210 Mic ADC (via I2C) ---
#define ES7210_I2C_ADDR_VAL 0x40

// --- TCA9555 GPIO Expander ---
#define EXIO_PA_EN         8    // Speaker power amplifier enable
#define EXIO_KEY1          9    // KEY1 — Volume UP
#define EXIO_KEY2          10   // KEY2 — PTT (mute toggle / barge-in)
#define EXIO_KEY3          11   // KEY3 — Volume DOWN

// --- External Buttons (direct GPIO, active LOW with pull-up) ---
#define EXT_PTT_PIN        3    // IO3 — External Push-to-Talk button
#define EXT_SLEEP_PIN      4    // IO4 — External Deep Sleep button

// --- WS2812B Onboard RGB LEDs ---
#define WS2812_PIN         38
#define WS2812_COUNT       5

// --- BOOT button (direct GPIO, active LOW) ---
#define BUTTON_PIN         0
#define DEBOUNCE_MS        80

// --- Deep Sleep ---
#define DEEP_SLEEP_LONG_PRESS_MS  3000   // Hold BOOT 3s → deep sleep
#define WAKEUP_MASK  ((1ULL << GPIO_NUM_0) | (1ULL << GPIO_NUM_4))

// --- Volume ---
#define VOLUME_DEFAULT     70
#define VOLUME_STEP        10
#define VOLUME_MIN         0
#define VOLUME_MAX         100

// --- Microphone I2S read ---
#define MIC_CHUNK_SAMPLES  512
#define MIC_CHUNK_BYTES    (MIC_CHUNK_SAMPLES * sizeof(int16_t))
#define MIC_STEREO_BYTES   (MIC_CHUNK_BYTES * 2)

// --- Realtime mic streaming (mic task -> WS task) ---
#define RT_MIC_CHUNK_MS      100
#define RT_MIC_CHUNK_SAMPLES ((I2S_SAMPLE_RATE * RT_MIC_CHUNK_MS) / 1000)  // 2400 @ 24 kHz
#define RT_MIC_QUEUE_LEN     4

// Buffers de (de)codificação base64. Estáticos em RAM interna.
//   rtDecodeBuf: recebe o PCM de um response.audio.delta (decoded ~ 3/4 do base64).
//   rtTxBuf: monta o frame input_audio_buffer.append (envelope + base64 do mic).
#define RT_DECODE_CAP      (256 * 1024)  // PCM decodificado de 1 delta (base64 ~4/3). PSRAM.
#define RT_TX_CAP          (10 * 1024)

// --- Speaker buffer ---
#define AUDIO_BLOCK_SIZE   2048
#define SPK_QUEUE_LEN      48    // ~96KB buffer

// --- Task config ---
#define TASK_RT_STACK      16384  // realtime: WS/TLS + JSON + base64
#define TASK_MIC_STACK     8192
#define TASK_SPK_STACK     8192
#define TASK_BTN_STACK     4096
#define TASK_RT_PRIO       4
#define TASK_MIC_PRIO      3
#define TASK_SPK_PRIO      5
#define TASK_BTN_PRIO      3

/* ======================= STATE MACHINE ======================= */

enum SystemState {
  STATE_SETUP,
  STATE_IDLE,       // WS pronto, mic ouvindo (server_vad decide o turno)
  STATE_LISTENING,  // server detectou fala do usuário
  STATE_PROCESSING, // (não usado no Realtime — server_vad é dono das bordas)
  STATE_RESPONDING  // robô falando; mic->WS silenciado (meia-duplex)
};

static volatile SystemState currentState = STATE_SETUP;

static const char* stateNames[] = {
  "SETUP", "IDLE", "LISTENING", "PROCESSING", "RESPONDING"
};

static void setState(SystemState newState) {
  SystemState old = currentState;
  currentState = newState;
  Serial.printf("[STATE] %s -> %s\n", stateNames[old], stateNames[newState]);
}

/* ======================= GLOBALS ======================= */

// I2S instance (single shared bus for ES8311 + ES7210)
static I2SClass i2s;

// Codec handles (global for runtime volume control)
static es8311_handle_t es8311Handle = NULL;
static es7210_dev_handle_t es7210Handle = NULL;

// Volume
static uint8_t currentVolume = VOLUME_DEFAULT;

// Realtime WebSocket (dono exclusivo: taskRealtime — a lib NÃO é thread-safe)
static WebSocketsClient ws;

// FreeRTOS queues
static QueueHandle_t spkQueue = NULL;   // WS/decode -> speaker task
static QueueHandle_t micQueue = NULL;   // mic task  -> WS task (PCM chunks)

// Task handles
static TaskHandle_t taskRtHandle  = NULL;
static TaskHandle_t taskMicHandle = NULL;
static TaskHandle_t taskSpkHandle = NULL;

// Flags
static volatile bool responseComplete = false; // WS signals: last audio delta enqueued
static volatile bool netReady         = false; // WiFi up
static volatile bool wsConnected      = false; // Realtime WS handshaked
static volatile bool firstAudioChunk  = true;  // transition to RESPONDING on 1st chunk
static volatile bool micStreamingEnabled = true; // PTT toggle (mute the always-on mic)
static volatile bool cancelRequested  = false; // button barge-in -> taskRealtime sends response.cancel

// Button — PTT trigger flag
static volatile bool buttonFlag = false;

// GPIO0 press/release tracking (long-press = sleep)
static volatile unsigned long lastButtonMs = 0;
static volatile unsigned long btnPressStartMs = 0;
static volatile bool btnIsHeld = false;
static volatile bool btnWasReleased = false;
static bool btnLongPressHandled = false;

// LED blink tracking
static unsigned long lastBlinkMs = 0;
static bool blinkState = false;

/* ===================== AUDIO BLOCK STRUCT ===================== */

typedef struct {
  uint8_t  data[AUDIO_BLOCK_SIZE];
  uint16_t len;
} AudioBlock_t;

// Bloco parcial acumulado ao enfileirar PCM (tocado só por taskRealtime).
static AudioBlock_t g_fillBlock;
static size_t       g_fillBytes = 0;

// Chunk de mic (mono PCM16 24 kHz) passado por micQueue.
typedef struct {
  int16_t  pcm[RT_MIC_CHUNK_SAMPLES];
  uint16_t samples;
} MicChunk_t;

// Buffers base64 alocados em PSRAM no setup (NÃO em RAM interna — a interna é
// escassa e disputada por spkQueue ~98KB + WiFi/TLS/WS). Usados só em taskRealtime.
static uint8_t* rtDecodeBuf = NULL;
static char*    rtTxBuf     = NULL;

/* ===================== BEEP GENERATOR ===================== */

static void enqueueBeep() {
  const int durationMs   = 300;
  const int freq         = 1000;
  const int totalSamples = (I2S_SAMPLE_RATE * durationMs) / 1000;
  const float amplitude  = 8000.0f;

  int samplesLeft = totalSamples;

  while (samplesLeft > 0) {
    AudioBlock_t block;
    int samplesToGen = samplesLeft;
    int maxSamples   = AUDIO_BLOCK_SIZE / sizeof(int16_t);
    if (samplesToGen > maxSamples) samplesToGen = maxSamples;

    int16_t* buf = (int16_t*)block.data;
    int sampleIdx = totalSamples - samplesLeft;
    for (int i = 0; i < samplesToGen; i++) {
      float t = (float)(sampleIdx + i) / (float)I2S_SAMPLE_RATE;
      buf[i] = (int16_t)(amplitude * sinf(2.0f * M_PI * freq * t));
    }
    block.len = samplesToGen * sizeof(int16_t);

    if (xQueueSend(spkQueue, &block, pdMS_TO_TICKS(50)) != pdTRUE) {
      Serial.println("[BEEP] Speaker queue full, beep truncated");
      break;
    }
    samplesLeft -= samplesToGen;
  }
}

/* ======================= LED MANAGEMENT ======================= */

static CRGB leds[WS2812_COUNT];

static void setAllLEDs(CRGB color) {
  fill_solid(leds, WS2812_COUNT, color);
  FastLED.show();
}

static void showBootStage(CRGB color, int litCount = WS2812_COUNT) {
  for (int i = 0; i < WS2812_COUNT; i++) {
    leds[i] = (i < litCount) ? color : CRGB::Black;
  }
  FastLED.show();
}

static void showErrorLEDs(int blinkCount = 5) {
  for (int i = 0; i < blinkCount; i++) {
    setAllLEDs(CRGB::Red);
    delay(300);
    setAllLEDs(CRGB::Black);
    delay(200);
  }
}

static void updateLEDs() {
  unsigned long now = millis();
  switch (currentState) {
    case STATE_SETUP:
      if (now - lastBlinkMs >= 500) {
        lastBlinkMs = now; blinkState = !blinkState;
        setAllLEDs(blinkState ? CRGB(0, 68, 0) : CRGB::Black);
      }
      break;
    case STATE_IDLE:
      // Verde = ouvindo; Vermelho fraco = mic mutado (PTT off).
      setAllLEDs(micStreamingEnabled ? CRGB::Green : CRGB(40, 0, 0));
      break;
    case STATE_LISTENING: setAllLEDs(CRGB::Blue);          break;
    case STATE_PROCESSING:
      if (now - lastBlinkMs >= 250) {
        lastBlinkMs = now; blinkState = !blinkState;
        setAllLEDs(blinkState ? CRGB(255, 136, 0) : CRGB::Black);
      }
      break;
    case STATE_RESPONDING: setAllLEDs(CRGB(0, 255, 68));   break;
  }
}

/* ======================= VOLUME CONTROL ======================= */

static void showVolumeFeedback() {
  uint8_t litCount = (currentVolume * WS2812_COUNT + 50) / 100;
  for (int i = 0; i < WS2812_COUNT; i++) {
    leds[i] = (i < litCount) ? CRGB::White : CRGB::Black;
  }
  FastLED.show();
  vTaskDelay(pdMS_TO_TICKS(400));
}

static void adjustVolume(int8_t delta) {
  int16_t newVol = (int16_t)currentVolume + delta;
  if (newVol < VOLUME_MIN) newVol = VOLUME_MIN;
  if (newVol > VOLUME_MAX) newVol = VOLUME_MAX;
  currentVolume = (uint8_t)newVol;
  esp_err_t err = es8311_voice_volume_set(es8311Handle, currentVolume, NULL);
  if (err == ESP_OK) {
    Serial.printf("[VOL] Volume: %d%%\n", currentVolume);
    showVolumeFeedback();
  } else {
    Serial.printf("[VOL] Failed to set volume: %d\n", err);
  }
}

/* ======================= DEEP SLEEP ======================= */

static void enterDeepSleep() {
  Serial.println("[SLEEP] Entering deep sleep...");

  for (int b = 80; b >= 0; b -= 4) {
    FastLED.setBrightness(b);
    setAllLEDs(CRGB::Purple);
    delay(30);
  }
  setAllLEDs(CRGB::Black);

  ws.disconnect();
  Set_EXIO(EXIO_PA_EN, 0);

  WiFi.disconnect(true);
  WiFi.mode(WIFI_OFF);

  // RTC pull-ups obrigatórios: sem eles, GPIO4 (botão sem pull externo) flutua
  // LOW e acorda o chip instantaneamente (ver histórico do v2).
  rtc_gpio_pullup_en(GPIO_NUM_0);
  rtc_gpio_pulldown_dis(GPIO_NUM_0);
  rtc_gpio_pullup_en(GPIO_NUM_4);
  rtc_gpio_pulldown_dis(GPIO_NUM_4);

  esp_sleep_enable_ext1_wakeup(WAKEUP_MASK, ESP_EXT1_WAKEUP_ANY_LOW);

  Serial.println("[SLEEP] Goodnight!");
  Serial.flush();
  delay(100);

  esp_deep_sleep_start();
  // Never reached — chip resets on wake
}

/* ======================= BUTTON HANDLING ======================= */

static void IRAM_ATTR buttonISR() {
  unsigned long now = millis();
  if (now - lastButtonMs < DEBOUNCE_MS) return;
  lastButtonMs = now;

  if (digitalRead(BUTTON_PIN) == LOW) {
    btnPressStartMs = now;
    btnIsHeld = true;
    btnWasReleased = false;
    btnLongPressHandled = false;
  } else {
    if (btnIsHeld) {
      btnIsHeld = false;
      btnWasReleased = true;
    }
  }
}

static void handleGPIO0Button() {
  if (btnIsHeld && !btnLongPressHandled) {
    if (millis() - btnPressStartMs >= DEEP_SLEEP_LONG_PRESS_MS) {
      btnLongPressHandled = true;
      btnIsHeld = false;
      enterDeepSleep();  // never returns
    }
  }
  if (btnWasReleased && !btnLongPressHandled) {
    btnWasReleased = false;
    buttonFlag = true;
  }
}

// Diagnóstico: testa TLS + auth para o OpenAI de forma isolada (fora da lib WS).
// Mostra se o problema é rede/TLS, chave de API, ou só a camada WebSocket.
static void probeOpenAI() {
  // 1) Info de rede
  Serial.printf("[PROBE] IP=%s GW=%s DNS1=%s DNS2=%s\n",
                WiFi.localIP().toString().c_str(),
                WiFi.gatewayIP().toString().c_str(),
                WiFi.dnsIP(0).toString().c_str(),
                WiFi.dnsIP(1).toString().c_str());

  // 2) DNS: resolver o hostname isoladamente
  IPAddress ip;
  Serial.println("[PROBE] DNS resolve api.openai.com ...");
  unsigned long t0 = millis();
  if (!WiFi.hostByName("api.openai.com", ip)) {
    Serial.printf("[PROBE] DNS FAILED after %lums -> problema de DNS/rede\n", millis() - t0);
    return;
  }
  Serial.printf("[PROBE] DNS OK (%lums): %s\n", millis() - t0, ip.toString().c_str());

  // 3) TLS
  WiFiClientSecure c;
  c.setInsecure();
  c.setTimeout(8000);
  Serial.println("[PROBE] TLS connect :443 (SNI por hostname) ...");
  t0 = millis();
  if (!c.connect("api.openai.com", 443)) {
    Serial.printf("[PROBE] TLS connect FAILED after %lums (443 bloqueada/sem internet/TLS)\n", millis() - t0);
    return;
  }
  Serial.printf("[PROBE] TLS OK (%lums). GET /v1/models ...\n", millis() - t0);
  c.print("GET /v1/models HTTP/1.1\r\n"
          "Host: api.openai.com\r\n"
          "Authorization: Bearer " OPENAI_API_KEY "\r\n"
          "Connection: close\r\n\r\n");
  t0 = millis();
  while (c.connected() && !c.available() && millis() - t0 < 8000) delay(10);
  String status = c.readStringUntil('\n');
  status.trim();
  Serial.printf("[PROBE] HTTP status: %s\n", status.c_str());
  c.stop();
}

// PTT no Realtime não "inicia" a escuta (o server_vad já ouve continuamente).
// Ele serve para: (RESPONDING) interromper o robô [barge-in]; (senão) mutar/
// desmutar o mic->WS. A ação de WS é feita por taskRealtime (thread safety).
static void handleButton() {
  if (!buttonFlag) return;
  buttonFlag = false;

  Serial.printf("[BTN] Press registered (net=%d ws=%d state=%s mic=%d)\n",
                (int)netReady, (int)wsConnected, stateNames[currentState],
                (int)micStreamingEnabled);

  if (!netReady || !wsConnected) {
    Serial.println("[BTN] Ignored: WiFi/WebSocket not connected yet");
    return;
  }

  if (currentState == STATE_RESPONDING) {
    Serial.println("[BTN] Barge-in requested");
    cancelRequested = true;   // taskRealtime corta o áudio e envia response.cancel
  } else {
    micStreamingEnabled = !micStreamingEnabled;
    Serial.printf("[BTN] Mic streaming %s\n", micStreamingEnabled ? "ON" : "OFF");
  }
}

/* ======================= WIFI ======================= */

static bool connectWiFi() {
  Serial.printf("[WIFI] Connecting to %s", WIFI_SSID);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);

  int attempts = 0;
  while (WiFi.status() != WL_CONNECTED && attempts < 40) {
    delay(500);
    Serial.print(".");
    attempts++;
  }
  Serial.println();

  if (WiFi.status() == WL_CONNECTED) {
    Serial.printf("[WIFI] Connected! IP: %s\n", WiFi.localIP().toString().c_str());
    // Este roteador entrega apenas DNS IPv6 (resolve para 0.0.0.0 no ESP32).
    // Força DNS IPv4 público via lwIP, mantendo o IP via DHCP.
    ip_addr_t d0, d1;
    IP_ADDR4(&d0, 8, 8, 8, 8);
    IP_ADDR4(&d1, 1, 1, 1, 1);
    dns_setserver(0, &d0);
    dns_setserver(1, &d1);
    Serial.println("[WIFI] DNS forcado para 8.8.8.8 / 1.1.1.1 (IPv4)");
    return true;
  }
  Serial.println("[WIFI] Connection FAILED!");
  return false;
}

/* ======================= SPEAKER ENQUEUE ======================= */

// Empurra o bloco parcial atual para a fila do speaker.
static void flushFillBlock() {
  if (g_fillBytes == 0) return;
  g_fillBlock.len = (uint16_t)g_fillBytes;
  if (firstAudioChunk) {
    firstAudioChunk = false;
    if (currentState != STATE_RESPONDING) setState(STATE_RESPONDING);
  }
  if (xQueueSend(spkQueue, &g_fillBlock, pdMS_TO_TICKS(500)) != pdTRUE) {
    Serial.println("[SPK] Queue full after 500ms, dropping block");
  }
  g_fillBytes = 0;
}

// Acumula amostras PCM16 mono (24 kHz) em blocos de AUDIO_BLOCK_SIZE e enfileira.
static void enqueueSamples(const int16_t* s, size_t count) {
  const uint8_t* src = (const uint8_t*)s;
  size_t bytes = count * sizeof(int16_t);
  while (bytes > 0) {
    size_t space = AUDIO_BLOCK_SIZE - g_fillBytes;
    size_t n = (bytes < space) ? bytes : space;
    memcpy(g_fillBlock.data + g_fillBytes, src, n);
    g_fillBytes += n;
    src += n;
    bytes -= n;
    if (g_fillBytes == AUDIO_BLOCK_SIZE) flushFillBlock();
  }
}

/* ======================= REALTIME: JSON HELPERS ======================= */

// Extrai o valor string de "key":"value" de um JSON plano. Os nomes de evento
// do Realtime e o base64 de áudio não contêm aspas/escapes, então a busca
// textual é segura e evita parsear (heap) cada delta grande.
static bool jsonStr(const char* json, const char* key, const char** val, size_t* vlen) {
  char token[40];
  int n = snprintf(token, sizeof(token), "\"%s\":\"", key);
  const char* p = strstr(json, token);
  if (!p) return false;
  p += n;
  const char* end = strchr(p, '"');
  if (!end) return false;
  *val  = p;
  *vlen = (size_t)(end - p);
  return true;
}

static inline bool eqStr(const char* s, size_t n, const char* lit) {
  return strlen(lit) == n && memcmp(s, lit, n) == 0;
}

/* ======================= REALTIME: SEND ======================= */

// Configura a sessão logo após o handshake. Áudio pcm16 nos dois sentidos,
// server_vad para segmentar o turno do usuário automaticamente.
static void sendSessionUpdate() {
  // Schema GA (nao-beta): session.type="realtime", audio aninhado em
  // session.audio.input/output, format como objeto {type:"audio/pcm",rate},
  // e output_modalities no lugar de modalities.
  JsonDocument doc;
  doc["type"] = "session.update";
  JsonObject s = doc["session"].to<JsonObject>();
  s["type"]         = "realtime";
  s["instructions"] = SYSTEM_PROMPT;
  JsonArray mods = s["output_modalities"].to<JsonArray>();
  mods.add("audio");

  JsonObject audio = s["audio"].to<JsonObject>();

  // Formato do áudio no fio. Com AUDIO_FORMAT_PCM24: PCM16 24kHz cru (qualidade
  // cheia, frames grandes -> precisa do patch em WebSockets.h). Sem: G.711 mu-law
  // 8kHz (frames ~6x menores, som de telefone) com resample 3:1 em software.
  JsonObject in = audio["input"].to<JsonObject>();
  JsonObject inFmt = in["format"].to<JsonObject>();
  JsonObject outp = audio["output"].to<JsonObject>();
  JsonObject outFmt = outp["format"].to<JsonObject>();
#ifdef AUDIO_FORMAT_PCM24
  inFmt["type"]  = "audio/pcm";  inFmt["rate"]  = 24000;
  outFmt["type"] = "audio/pcm";  outFmt["rate"] = 24000;
#else
  inFmt["type"]  = "audio/pcmu";
  outFmt["type"] = "audio/pcmu";
#endif
  JsonObject td = in["turn_detection"].to<JsonObject>();
  td["type"] = "server_vad";
  outp["voice"] = REALTIME_VOICE;

  String out;
  serializeJson(doc, out);
  ws.sendTXT(out);
  Serial.println("[WS] session.update sent (GA schema)");
}

/* ============ G.711 mu-law + resample 24kHz <-> 8kHz (3:1) ============ */
// Só compilado no modo mu-law (sem AUDIO_FORMAT_PCM24). No modo PCM24 o áudio
// vai/vem cru, sem companding nem resample.
#ifndef AUDIO_FORMAT_PCM24

// PCM16 -> mu-law (1 byte). G.711 padrão.
static inline uint8_t pcm_to_ulaw(int16_t pcm) {
  const int16_t CLIP = 32635;
  int sign = (pcm >> 8) & 0x80;
  int32_t s = pcm;
  if (sign) s = -s;
  if (s > CLIP) s = CLIP;
  s += 0x84;  // BIAS
  int exponent = 7;
  for (int32_t mask = 0x4000; (s & mask) == 0 && exponent > 0; exponent--, mask >>= 1) {}
  int mantissa = (s >> (exponent + 3)) & 0x0F;
  return (uint8_t)~(sign | (exponent << 4) | mantissa);
}

// mu-law (1 byte) -> PCM16. G.711 padrão.
static inline int16_t ulaw_to_pcm(uint8_t u) {
  u = ~u;
  int sign = u & 0x80;
  int exponent = (u >> 4) & 0x07;
  int mantissa = u & 0x0F;
  int32_t s = ((mantissa << 3) + 0x84) << exponent;
  return (int16_t)(sign ? (0x84 - s) : (s - 0x84));
}

// Estado de continuidade do upsampler (última amostra 8kHz do delta anterior).
static int16_t g_upPrev = 0;

// Recebe mu-law 8kHz, expande p/ PCM16 e faz upsample x3 -> 24kHz -> speaker.
// Interpolação linear entre amostras (leve, evita o "buzz" do sample-and-hold).
static void ulawUpsampleEnqueue(const uint8_t* ulaw, size_t n) {
  static int16_t pcm[3 * 256];
  size_t i = 0;
  while (i < n) {
    size_t m = 0, cnt = 0;
    while (cnt < 256 && i < n) {
      int16_t cur = ulaw_to_pcm(ulaw[i++]);
      int32_t d = (int32_t)cur - g_upPrev;
      pcm[m++] = (int16_t)(g_upPrev + d / 3);
      pcm[m++] = (int16_t)(g_upPrev + (2 * d) / 3);
      pcm[m++] = cur;
      g_upPrev = cur;
      cnt++;
    }
    enqueueSamples(pcm, m);
  }
}

#endif  // !AUDIO_FORMAT_PCM24

// Envia um chunk de mic como input_audio_buffer.append. No modo PCM24: bytes
// PCM16 24kHz crus -> base64. No modo mu-law: downsample 24k->8k (média de 3) ->
// mu-law -> base64. Em ambos, resultado no rtTxBuf estático (PSRAM).
static void sendMicAppend(const int16_t* pcm, size_t samples) {
  static const char* pre  = "{\"type\":\"input_audio_buffer.append\",\"audio\":\"";
  const size_t preLen = strlen(pre);

#ifdef AUDIO_FORMAT_PCM24
  const uint8_t* src = (const uint8_t*)pcm;
  size_t srcLen = samples * sizeof(int16_t);   // 2400*2 = 4800 B -> b64 ~6.4KB
#else
  static uint8_t ulawBuf[RT_MIC_CHUNK_SAMPLES / 3 + 4];
  size_t ulawN = 0;
  for (size_t i = 0; i + 3 <= samples; i += 3) {
    int32_t avg = ((int32_t)pcm[i] + pcm[i + 1] + pcm[i + 2]) / 3;
    ulawBuf[ulawN++] = pcm_to_ulaw((int16_t)avg);
  }
  const uint8_t* src = ulawBuf;
  size_t srcLen = ulawN;
#endif

  memcpy(rtTxBuf, pre, preLen);
  size_t b64len = 0;
  int rc = mbedtls_base64_encode((uint8_t*)rtTxBuf + preLen, RT_TX_CAP - preLen - 3,
                                 &b64len, src, srcLen);
  if (rc != 0) {
    Serial.printf("[WS] base64 encode err %d (%d bytes)\n", rc, (int)srcLen);
    return;
  }
  size_t pos = preLen + b64len;
  rtTxBuf[pos++] = '"';
  rtTxBuf[pos++] = '}';
  ws.sendTXT((uint8_t*)rtTxBuf, pos);
}

/* ======================= REALTIME: RECEIVE ======================= */

// response.output_audio.delta -> base64 decode -> speaker.
// Modo PCM24: rtDecodeBuf já é PCM16 24kHz cru -> enfileira direto (sem resample).
// Modo mu-law: rtDecodeBuf é mu-law 8kHz -> decode + upsample x3 -> PCM16 24kHz.
static void handleAudioDelta(const char* json) {
  const char* b64; size_t b64len;
  if (!jsonStr(json, "delta", &b64, &b64len)) return;

  size_t olen = 0;
  int rc = mbedtls_base64_decode(rtDecodeBuf, RT_DECODE_CAP, &olen,
                                 (const uint8_t*)b64, b64len);
  if (rc != 0) {
    Serial.printf("[WS] base64 decode err %d (b64=%d, cap=%d)\n",
                  rc, (int)b64len, RT_DECODE_CAP);
    return;
  }
#ifdef AUDIO_FORMAT_PCM24
  // PCM16 little-endian (mesma endianness do ESP32-S3) -> cast direto.
  enqueueSamples((const int16_t*)rtDecodeBuf, olen / sizeof(int16_t));
#else
  ulawUpsampleEnqueue(rtDecodeBuf, olen);
#endif
}

// Server VAD detectou início de fala do usuário.
static void handleSpeechStarted() {
  if (currentState == STATE_RESPONDING) {
    // Barge-in por voz (só ocorre se o mic estiver aberto durante a resposta —
    // não acontece no modo meia-duplex, mas tratamos por segurança).
    Serial.println("[WS] speech_started during RESPONDING -> barge-in");
    ws.sendTXT("{\"type\":\"response.cancel\"}");
    xQueueReset(spkQueue);
    g_fillBytes = 0;
    responseComplete = false;
    firstAudioChunk = true;
    setState(STATE_LISTENING);
  } else if (currentState == STATE_IDLE) {
    setState(STATE_LISTENING);
  }
}

// Fim da resposta do robô: fecha o bloco parcial e deixa o speaker drenar->IDLE.
static void handleResponseDone() {
  flushFillBlock();
  responseComplete = true;
#ifndef AUDIO_FORMAT_PCM24
  g_upPrev = 0;  // zera continuidade do upsampler p/ o próximo turno
#endif
}

static void handleResponseDoneEvent(const char* json) {
  handleResponseDone();

  JsonDocument doc;
  DeserializationError err = deserializeJson(doc, json);
  if (!err) {
    JsonObject response = doc["response"].as<JsonObject>();
    if (response) {
      JsonObject usage = response["usage"].as<JsonObject>();
      if (usage) {
        int inputTokens = usage["input_tokens"] | 0;
        int outputTokens = usage["output_tokens"] | 0;
        
        JsonObject inputDetails = usage["input_token_details"].as<JsonObject>();
        JsonObject outputDetails = usage["output_token_details"].as<JsonObject>();
        
        int inputAudioTokens = 0;
        int outputAudioTokens = 0;
        int inputCachedTokens = 0;
        int inputTextTokens = 0;
        int outputTextTokens = 0;
        
        if (inputDetails) {
          inputAudioTokens = inputDetails["audio_tokens"] | 0;
          inputCachedTokens = inputDetails["cached_tokens"] | 0;
          inputTextTokens = inputDetails["text_tokens"] | 0;
        } else {
          inputTextTokens = inputTokens - inputAudioTokens;
        }
        
        if (outputDetails) {
          outputAudioTokens = outputDetails["audio_tokens"] | 0;
          outputTextTokens = outputDetails["text_tokens"] | 0;
        } else {
          outputTextTokens = outputTokens - outputAudioTokens;
        }
        
        const char* model = response["model"] | REALTIME_MODEL;
        
        bool isMini = (strstr(model, "mini") != NULL);
        bool isV2 = (strstr(model, "realtime-2") != NULL || strstr(model, "realtime-2.1") != NULL);
        
        double audioInputRate = 40.0;
        double audioOutputRate = 80.0;
        double textInputRate = 5.0;
        double textOutputRate = 20.0;
        double cachedInputRate = 2.50;
        
        if (isMini) {
          audioInputRate = 10.0;
          audioOutputRate = 20.0;
          textInputRate = 0.60;
          textOutputRate = 2.40;
          cachedInputRate = 0.30;
        } else if (isV2) {
          audioInputRate = 32.0;
          audioOutputRate = 64.0;
          textInputRate = 4.0;
          textOutputRate = 24.0;
          cachedInputRate = 0.40;
        } else if (strstr(model, "realtime-1.5") != NULL) {
          audioInputRate = 32.0;
          audioOutputRate = 64.0;
          textInputRate = 4.0;
          textOutputRate = 16.0;
          cachedInputRate = 0.40;
        }
        
        int stdInputAudio = inputAudioTokens;
        int stdInputText = inputTokens - inputCachedTokens - stdInputAudio;
        if (stdInputText < 0) {
          stdInputAudio += stdInputText;
          stdInputText = 0;
        }
        if (stdInputAudio < 0) stdInputAudio = 0;
        
        double costUsd = 0.0;
        costUsd += (inputCachedTokens / 1000000.0) * cachedInputRate;
        costUsd += (stdInputAudio / 1000000.0) * audioInputRate;
        costUsd += (stdInputText / 1000000.0) * textInputRate;
        costUsd += (outputAudioTokens / 1000000.0) * audioOutputRate;
        costUsd += (outputTextTokens / 1000000.0) * textOutputRate;
        
        double costBrl = costUsd * 5.12;
        
        Serial.println("\n==================================================");
        Serial.println("           RESUMO DE CUSTOS DA CHAMADA (ESP32)");
        Serial.println("==================================================");
        Serial.printf("Modelo: %s\n", model);
        Serial.printf("Tokens Entrada: %d (Cached: %d)\n", inputTokens, inputCachedTokens);
        Serial.printf("  - Audio: %d | Texto: %d\n", inputAudioTokens, inputTextTokens);
        Serial.printf("Tokens Saida: %d\n", outputTokens);
        Serial.printf("  - Audio: %d | Texto: %d\n", outputAudioTokens, outputTextTokens);
        Serial.printf("Custo Estimado: $%f USD\n", costUsd);
        Serial.printf("Custo em Real (cotacao 5.12): R$ %f BRL\n", costBrl);
        Serial.println("==================================================\n");
      }
    }
  }
}

static void handleRealtimeEvent(const char* json) {
  const char* t; size_t tl;
  if (!jsonStr(json, "type", &t, &tl)) return;

  // DEBUG: loga o tipo de TODO evento recebido (menos os deltas de áudio, que
  // são muitos). Remover depois de estabilizar.
  if (!eqStr(t, tl, "response.audio.delta") &&
      !eqStr(t, tl, "response.output_audio.delta")) {
    Serial.printf("[EV] %.*s\n", (int)tl, t);
  }

  if (eqStr(t, tl, "response.audio.delta") ||
      eqStr(t, tl, "response.output_audio.delta")) {
    handleAudioDelta(json);
  } else if (eqStr(t, tl, "input_audio_buffer.speech_started")) {
    handleSpeechStarted();
  } else if (eqStr(t, tl, "input_audio_buffer.speech_stopped")) {
    Serial.println("[WS] speech_stopped (server generating response)");
    // Para o mic imediatamente: nada de append durante a resposta ativa.
    if (currentState == STATE_LISTENING) setState(STATE_PROCESSING);
  } else if (eqStr(t, tl, "response.done")) {
    handleResponseDoneEvent(json);
  } else if (eqStr(t, tl, "response.audio.done") ||
             eqStr(t, tl, "response.output_audio.done")) {
    handleResponseDone();
  } else if (eqStr(t, tl, "session.updated")) {
    Serial.println("[WS] session.updated (config accepted)");
  } else if (eqStr(t, tl, "error")) {
    const char* m; size_t ml;
    if (jsonStr(json, "message", &m, &ml))
      Serial.printf("[WS] API error: %.*s\n", (int)ml, m);
    else
      Serial.println("[WS] API error (no message)");
  }
}

static void onWsEvent(WStype_t type, uint8_t* payload, size_t length) {
  switch (type) {
    case WStype_CONNECTED:
      Serial.println("[WS] Connected to OpenAI Realtime");
      wsConnected = true;
      sendSessionUpdate();
      enqueueBeep();  // chime "pronto"
      break;
    case WStype_DISCONNECTED:
      Serial.printf("[WS] Disconnected (freeHeap=%d largestInt=%d)\n",
                    ESP.getFreeHeap(),
                    (int)heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL));
      wsConnected = false;
      // Não deixa o estado preso em PROCESSING/RESPONDING se cair no meio.
      responseComplete = false;
      firstAudioChunk = true;
      if (currentState != STATE_IDLE) setState(STATE_IDLE);
      break;
    case WStype_TEXT:
      if (length > 8192) Serial.printf("[WS] RX text frame %u bytes\n", (unsigned)length);
      handleRealtimeEvent((const char*)payload);
      break;
    case WStype_ERROR:
      Serial.printf("[WS] Transport error (len=%u)\n", (unsigned)length);
      break;
    case WStype_FRAGMENT_TEXT_START:
    case WStype_FRAGMENT:
    case WStype_FRAGMENT_FIN:
      Serial.printf("[WS] FRAGMENT type=%d len=%u (frame > MAX_DATA_SIZE!)\n",
                    (int)type, (unsigned)length);
      break;
    default:
      break;
  }
}

/* ======================= AUDIO INIT ======================= */

static bool initAudio() {
  Serial.println("[AUDIO] Initializing I2C bus...");
  Wire.begin(I2C_SDA_PIN, I2C_SCL_PIN);

  Serial.println("[AUDIO] Initializing TCA9555...");
  TCA9555PWR_Init(0xFE00);
  Set_EXIO(TCA9555_EXIO7, 1);  // Keep USB enabled (CRITICAL)
  Set_EXIO(EXIO_PA_EN, 1);     // Enable speaker PA
  delay(50);

  Serial.println("[AUDIO] Initializing ES8311 codec...");
  es8311Handle = es8311_create(I2C_NUM_0, ES8311_I2C_ADDR);
  if (!es8311Handle) {
    Serial.println("[AUDIO] ES8311 create FAILED!");
    return false;
  }
  const es8311_clock_config_t es_clk = {
    .mclk_inverted = false,
    .sclk_inverted = false,
    .mclk_from_mclk_pin = true,
    .mclk_frequency = ES8311_MCLK_HZ,
    .sample_frequency = I2S_SAMPLE_RATE
  };
  if (es8311_init(es8311Handle, &es_clk, ES8311_RESOLUTION_16, ES8311_RESOLUTION_16) != ESP_OK) {
    Serial.println("[AUDIO] ES8311 init FAILED!");
    return false;
  }
  es8311_voice_volume_set(es8311Handle, currentVolume, NULL);
  es8311_microphone_config(es8311Handle, false);
  Serial.printf("[AUDIO] ES8311 ready (vol=%d%%)\n", currentVolume);

  Serial.println("[AUDIO] Initializing ES7210 mic ADC...");
  es7210_i2c_config_t es7210_i2c = {
    .i2c_port = I2C_NUM_0,
    .i2c_addr = ES7210_I2C_ADDR_VAL
  };
  if (es7210_new_codec(&es7210_i2c, &es7210Handle) != ESP_OK) {
    Serial.println("[AUDIO] ES7210 create FAILED!");
    return false;
  }
  es7210_codec_config_t mic_conf = {
    .sample_rate_hz = I2S_SAMPLE_RATE,
    .mclk_ratio = 256,
    .i2s_format = ES7210_I2S_FMT_I2S,
    .bit_width = ES7210_I2S_BITS_16B,
    .mic_bias = ES7210_MIC_BIAS_2V87,
    .mic_gain = ES7210_MIC_GAIN_30DB,
    .flags = { .tdm_enable = 1 }
  };
  if (es7210_config_codec(es7210Handle, &mic_conf) != ESP_OK) {
    Serial.println("[AUDIO] ES7210 config FAILED!");
    return false;
  }
  Serial.println("[AUDIO] ES7210 ready (TDM stereo, 30dB gain)");

  Serial.println("[AUDIO] Initializing shared I2S bus...");
  i2s.setPins(I2S_SCLK_PIN, I2S_LCLK_PIN, I2S_DOUT_PIN, I2S_DIN_PIN, I2S_MCLK_PIN);
  i2s.setTimeout(1000);
  if (!i2s.begin(I2S_MODE_STD, I2S_SAMPLE_RATE, I2S_BIT_WIDTH, I2S_SLOT_MODE_STEREO)) {
    Serial.println("[AUDIO] I2S init FAILED!");
    return false;
  }
  Serial.println("[AUDIO] Shared I2S bus ready (24kHz, 16-bit, stereo)");
  return true;
}

/* ======================= FREERTOS TASKS ======================= */

/**
 * Task Realtime — Core 0 (DONA ÚNICA do WebSocket)
 * arduinoWebSockets NÃO é thread-safe: ws.loop() (RX/ping) e ws.sendTXT() (TX
 * do mic) precisam vir da MESMA task. Esta task alterna entre bombear o WS e
 * drenar micQueue (PCM produzido por taskMicrophone no core 1).
 */
static void taskRealtime(void* param) {
  Serial.println("[TASK] Realtime WS started on core 0");
  static MicChunk_t chunk;

  for (;;) {
    ws.loop();  // RX de eventos (áudio delta etc.) + ping/pong

    // Barge-in pedido pelo botão (feito aqui p/ manter WS single-task).
    if (cancelRequested) {
      cancelRequested = false;
      Serial.println("[WS] Barge-in -> response.cancel");
      ws.sendTXT("{\"type\":\"response.cancel\"}");
      xQueueReset(spkQueue);
      g_fillBytes = 0;
      responseComplete = false;
      firstAudioChunk = true;
      if (currentState == STATE_RESPONDING) setState(STATE_IDLE);
    }

    // Só envia mic em IDLE/LISTENING. Durante PROCESSING/RESPONDING (servidor
    // gerando / robô falando) NÃO se envia append — a GA fecha a conexão se
    // receber áudio de entrada durante uma resposta ativa.
    bool micTxAllowed = wsConnected &&
                        (currentState == STATE_IDLE || currentState == STATE_LISTENING);
    if (micTxAllowed) {
      // Envia todos os chunks de mic pendentes; ws.loop() entre eles mantém RX vivo.
      while (xQueueReceive(micQueue, &chunk, 0) == pdTRUE) {
        sendMicAppend(chunk.pcm, chunk.samples);
        ws.loop();
      }
    } else {
      xQueueReset(micQueue);  // descarta backlog (desconectado ou resposta ativa)
    }

    vTaskDelay(pdMS_TO_TICKS(2));
  }
}

/**
 * Task Microfone — Core 1
 * Lê o I2S, faz o mix estéreo->mono e acumula chunks de RT_MIC_CHUNK_MS que
 * empurra para micQueue. Meia-duplex: só captura quando NÃO está RESPONDING
 * (evita o auto-eco do próprio TTS) e quando o mic não está mutado (PTT).
 */
static void taskMicrophone(void* param) {
  Serial.println("[TASK] Microphone started on core 1");

  int16_t stereoChunk[MIC_CHUNK_SAMPLES * 2];
  static MicChunk_t acc;
  acc.samples = 0;

  for (;;) {
    // Meia-duplex: captura só em IDLE/LISTENING. Assim que o servidor começa a
    // gerar (PROCESSING) ou o robô fala (RESPONDING), o mic para — evita enviar
    // input_audio_buffer.append durante uma resposta ativa (a GA fecha a conexão)
    // e evita o auto-eco do próprio TTS.
    bool streaming = wsConnected && micStreamingEnabled &&
                     (currentState == STATE_IDLE || currentState == STATE_LISTENING);
    if (!streaming) {
      acc.samples = 0;  // não acumula fala velha entre turnos
      vTaskDelay(pdMS_TO_TICKS(20));
      continue;
    }

    size_t bytesRead = i2s.readBytes((char*)stereoChunk, MIC_STEREO_BYTES);
    if (bytesRead > 0) {
      size_t stereoSamples = bytesRead / sizeof(int16_t);
      size_t monoSamples = stereoSamples / 2;

      for (size_t i = 0; i < monoSamples; i++) {
        int32_t avg = ((int32_t)stereoChunk[i * 2] + (int32_t)stereoChunk[i * 2 + 1]) / 2;
        acc.pcm[acc.samples++] = (int16_t)avg;
        if (acc.samples >= RT_MIC_CHUNK_SAMPLES) {
          acc.samples = RT_MIC_CHUNK_SAMPLES;
          if (xQueueSend(micQueue, &acc, 0) != pdTRUE) {
            // fila cheia (WS lento): descarta este chunk — melhor perder áudio
            // do que travar o mic. Log esporádico.
          }
          acc.samples = 0;
        }
      }
    }

    vTaskDelay(pdMS_TO_TICKS(1));
  }
}

/**
 * Task Speaker — Core 1 (mono->estéreo, drena a fila)
 */
static void taskSpeaker(void* param) {
  Serial.println("[TASK] Speaker started on core 1");

  static int16_t stereoOut[AUDIO_BLOCK_SIZE];

  for (;;) {
    AudioBlock_t block;

    if (xQueueReceive(spkQueue, &block, pdMS_TO_TICKS(100)) == pdTRUE) {
      int16_t* mono = (int16_t*)block.data;
      size_t monoSamples = block.len / sizeof(int16_t);

      for (size_t i = 0; i < monoSamples; i++) {
        stereoOut[i * 2]     = mono[i];
        stereoOut[i * 2 + 1] = mono[i];
      }

      size_t remaining = monoSamples * 2 * sizeof(int16_t);
      uint8_t* ptr = (uint8_t*)stereoOut;

      while (remaining > 0) {
        size_t w = i2s.write(ptr, remaining);
        if (w > 0) {
          ptr += w;
          remaining -= w;
        } else {
          vTaskDelay(pdMS_TO_TICKS(1));
        }
      }
    } else {
      if (responseComplete && uxQueueMessagesWaiting(spkQueue) == 0) {
        if (currentState == STATE_RESPONDING || currentState == STATE_PROCESSING) {
          Serial.println("[SPK] All audio played, done");
          responseComplete = false;
          firstAudioChunk = true;
          setState(STATE_IDLE);
        }
      }
    }
  }
}

/* ======================= BUTTON POLLING (TCA9555 Keys) ======================= */

static void taskButtons(void* param) {
  Serial.println("[TASK] Button polling started on core 0");

  for (;;) {
    if (Read_EXIO(EXIO_KEY1) == 0) {
      vTaskDelay(pdMS_TO_TICKS(10));
      if (Read_EXIO(EXIO_KEY1) == 0) {
        adjustVolume(+VOLUME_STEP);
        while (Read_EXIO(EXIO_KEY1) == 0) vTaskDelay(pdMS_TO_TICKS(50));
      }
    }

    if (Read_EXIO(EXIO_KEY2) == 0) {
      vTaskDelay(pdMS_TO_TICKS(10));
      if (Read_EXIO(EXIO_KEY2) == 0) {
        buttonFlag = true;
        while (Read_EXIO(EXIO_KEY2) == 0) vTaskDelay(pdMS_TO_TICKS(50));
      }
    }

    if (Read_EXIO(EXIO_KEY3) == 0) {
      vTaskDelay(pdMS_TO_TICKS(10));
      if (Read_EXIO(EXIO_KEY3) == 0) {
        adjustVolume(-VOLUME_STEP);
        while (Read_EXIO(EXIO_KEY3) == 0) vTaskDelay(pdMS_TO_TICKS(50));
      }
    }

    if (digitalRead(EXT_PTT_PIN) == LOW) {
      vTaskDelay(pdMS_TO_TICKS(10));
      if (digitalRead(EXT_PTT_PIN) == LOW) {
        buttonFlag = true;
        while (digitalRead(EXT_PTT_PIN) == LOW) vTaskDelay(pdMS_TO_TICKS(50));
      }
    }

    if (digitalRead(EXT_SLEEP_PIN) == LOW) {
      vTaskDelay(pdMS_TO_TICKS(10));
      if (digitalRead(EXT_SLEEP_PIN) == LOW) {
        Serial.println("[BTN] IO4 sleep button -> DEEP SLEEP");
        while (digitalRead(EXT_SLEEP_PIN) == LOW) vTaskDelay(pdMS_TO_TICKS(50));
        enterDeepSleep();
      }
    }

    vTaskDelay(pdMS_TO_TICKS(50));
  }
}

/* ======================= SETUP ======================= */

void setup() {
  FastLED.addLeds<WS2812B, WS2812_PIN, RGB>(leds, WS2812_COUNT)
         .setCorrection(TypicalLEDStrip);
  FastLED.setBrightness(80);
  setAllLEDs(CRGB(255, 100, 0));  // BRIGHT ORANGE = booting

  Serial.begin(115200);
  delay(500);
  Serial.println("\n\n========================================");
  Serial.println("  Robot Voice Assistant v3 · REALTIME — OpenAI WS");
  Serial.println("========================================\n");

  esp_sleep_wakeup_cause_t wakeReason = esp_sleep_get_wakeup_cause();
  if (wakeReason == ESP_SLEEP_WAKEUP_EXT1) {
    Serial.println("[BOOT] Woke from deep sleep via button!");
  } else {
    Serial.println("[BOOT] Normal power-on boot");
  }

  pinMode(BUTTON_PIN, INPUT_PULLUP);
  pinMode(EXT_PTT_PIN, INPUT_PULLUP);
  pinMode(EXT_SLEEP_PIN, INPUT_PULLUP);

  setState(STATE_SETUP);

  // Roteia alocações grandes (>=16KB) para a PSRAM. A arduinoWebSockets usa
  // malloc() para o buffer de RX de cada frame; os deltas de áudio da OpenAI são
  // grandes (>64KB) e não cabem na RAM interna fragmentada (~126KB) -> a conexão
  // caía sem log. Com isso, esses frames são alocados na PSRAM (8MB livres).
  heap_caps_malloc_extmem_enable(16 * 1024);
  {
    // Teste decisivo: um malloc grande (como o buffer de RX da arduinoWebSockets)
    // cai na PSRAM ou na RAM interna? PSRAM no ESP32-S3 mapeia em 0x3C00_0000+.
    void* _t = malloc(80 * 1024);
    bool inPsram = _t && ((uint32_t)_t >= 0x3C000000UL && (uint32_t)_t < 0x3E000000UL);
    Serial.printf("[BOOT] extmem: malloc(80KB) -> %s (ptr=%p)\n",
                  inPsram ? "PSRAM (ok)" : "INTERNAL (extmem NAO ativo!)", _t);
    free(_t);
  }

  // ====== STAGE 1/4: Buffers + Queues (em PSRAM) ======
  showBootStage(CRGB(255, 100, 0), 1);
  Serial.printf("[BOOT] Stage 1/4: buffers+queues | heap=%d largestInternal=%d PSRAM=%d\n",
                ESP.getFreeHeap(),
                (int)heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL),
                ESP.getFreePsram());
  Serial.flush();

  // Buffers grandes de base64 -> PSRAM (poupa RAM interna p/ WiFi/TLS/WS).
  rtDecodeBuf = (uint8_t*)heap_caps_malloc(RT_DECODE_CAP, MALLOC_CAP_SPIRAM);
  rtTxBuf     = (char*)heap_caps_malloc(RT_TX_CAP, MALLOC_CAP_SPIRAM);
  if (!rtDecodeBuf || !rtTxBuf) {
    Serial.println("[FATAL] Failed to alloc base64 buffers in PSRAM!");
    setAllLEDs(CRGB::Red);
    while (1) delay(1000);
  }
  Serial.println("[BOOT] base64 buffers OK (PSRAM). Creating spkQueue...");
  Serial.flush();

  // Filas em PSRAM (xQueueCreateWithCaps): a spkQueue pede ~98KB contíguos —
  // grande demais p/ a RAM interna aqui. Nenhuma delas é usada de ISR, então
  // PSRAM é seguro (só task<->task via memcpy).
  spkQueue = xQueueCreateWithCaps(SPK_QUEUE_LEN, sizeof(AudioBlock_t), MALLOC_CAP_SPIRAM);
  if (!spkQueue) {
    Serial.printf("[FATAL] spkQueue create failed (need %d B in PSRAM)\n",
                  SPK_QUEUE_LEN * (int)sizeof(AudioBlock_t));
    setAllLEDs(CRGB::Red);
    while (1) delay(1000);
  }
  Serial.println("[BOOT] spkQueue OK. Creating micQueue...");
  Serial.flush();

  micQueue = xQueueCreateWithCaps(RT_MIC_QUEUE_LEN, sizeof(MicChunk_t), MALLOC_CAP_SPIRAM);
  if (!micQueue) {
    Serial.println("[FATAL] micQueue create failed!");
    setAllLEDs(CRGB::Red);
    while (1) delay(1000);
  }
  Serial.printf("[QUEUE] spkQueue: %d x %d B | micQueue: %d x %d B (ambas PSRAM)\n",
                SPK_QUEUE_LEN, (int)sizeof(AudioBlock_t),
                RT_MIC_QUEUE_LEN, (int)sizeof(MicChunk_t));
  Serial.flush();

  // ====== STAGE 2/4: Audio hardware ======
  showBootStage(CRGB::Blue, 2);
  Serial.println("[BOOT] Stage 2/4: Initializing audio hardware...");

  if (!initAudio()) {
    Serial.println("[FATAL] Audio init failed!");
    setAllLEDs(CRGB::Red);
    while (1) { showErrorLEDs(3); delay(2000); }
  }

  // ====== STAGE 3/4: WiFi ======
  showBootStage(CRGB::Cyan, 3);
  Serial.println("[BOOT] Stage 3/4: Connecting to WiFi...");

  {
    int wifiRetries = 0;
    while (!connectWiFi()) {
      wifiRetries++;
      Serial.printf("[WIFI] Retry %d/5...\n", wifiRetries);
      showErrorLEDs(3);
      if (wifiRetries >= 5) {
        Serial.println("[FATAL] WiFi failed after 5 retries. Restarting...");
        for (int i = 0; i < 10; i++) {
          setAllLEDs(CRGB::Red); delay(100);
          setAllLEDs(CRGB::Black); delay(100);
        }
        ESP.restart();
      }
      showBootStage(CRGB::Cyan, 3);
      delay(2000);
    }
  }
  netReady = true;

  // ====== STAGE 4/4: Realtime WS + Tasks ======
  showBootStage(CRGB::Purple, 4);
  Serial.println("[BOOT] Stage 4/4: Opening Realtime WS + starting tasks...");

  probeOpenAI();  // diagnóstico: TLS + auth antes do WS

  // Auth. GA API: SEM o header "OpenAI-Beta: realtime=v1" (foi descontinuado).
  {
    String hdr = String("Authorization: Bearer ") + OPENAI_API_KEY;
    ws.setExtraHeaders(hdr.c_str());
  }
  ws.onEvent(onWsEvent);
  ws.setReconnectInterval(3000);
  ws.enableHeartbeat(15000, 3000, 2);  // ping 15s, timeout 3s, 2 falhas -> reconnect
  ws.beginSSL(OPENAI_HOST, 443, REALTIME_PATH);

  attachInterrupt(digitalPinToInterrupt(BUTTON_PIN), buttonISR, CHANGE);

  xTaskCreatePinnedToCore(taskRealtime,   "rt",  TASK_RT_STACK,  NULL, TASK_RT_PRIO,  &taskRtHandle,  0);
  xTaskCreatePinnedToCore(taskMicrophone, "mic", TASK_MIC_STACK, NULL, TASK_MIC_PRIO, &taskMicHandle, 1);
  xTaskCreatePinnedToCore(taskSpeaker,    "spk", TASK_SPK_STACK, NULL, TASK_SPK_PRIO, &taskSpkHandle, 1);
  xTaskCreatePinnedToCore(taskButtons,    "btn", TASK_BTN_STACK, NULL, TASK_BTN_PRIO, NULL,           0);

  for (int i = 0; i < 3; i++) {
    setAllLEDs(CRGB::Green); delay(200);
    setAllLEDs(CRGB::Black); delay(150);
  }
  setState(STATE_IDLE);

  Serial.println("\n[SETUP] Ready. Just talk — server_vad handles turns.");
  Serial.println("[SETUP] PTT: mute/unmute mic (IDLE) or interrupt (RESPONDING).");
  Serial.printf("[MEM] Free heap: %d bytes | PSRAM: %d bytes\n",
                ESP.getFreeHeap(), ESP.getFreePsram());
}

/* ======================= LOOP ======================= */

void loop() {
  updateLEDs();
  handleGPIO0Button();
  handleButton();

  static unsigned long lastHeapLog = 0;
  if (millis() - lastHeapLog > 10000) {
    lastHeapLog = millis();
    Serial.printf("[MEM] Heap: %d | PSRAM: %d | SpkQ: %d/%d | MicQ: %d/%d | State: %s | Vol: %d%% | WS: %d | Mic: %d\n",
                  ESP.getFreeHeap(), ESP.getFreePsram(),
                  (int)uxQueueMessagesWaiting(spkQueue), SPK_QUEUE_LEN,
                  (int)uxQueueMessagesWaiting(micQueue), RT_MIC_QUEUE_LEN,
                  stateNames[currentState], currentVolume,
                  (int)wsConnected, (int)micStreamingEnabled);
  }

  // WiFi reconnection (o WS reconecta sozinho via setReconnectInterval).
  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("[WIFI] Connection lost, reconnecting...");
    netReady = false;
    if (connectWiFi()) {
      netReady = true;
    }
  }

  vTaskDelay(pdMS_TO_TICKS(10));
}
