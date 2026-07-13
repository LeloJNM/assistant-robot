/**
 * ============================================================================
 *  Robot Voice Assistant v3 (MVP) — Waveshare ESP32-S3-AUDIO-Board v1.1
 * ============================================================================
 *
 *  SERVERLESS / firmware-cloud-based. O ESP32 chama DIRETAMENTE as 3 APIs da
 *  OpenAI por HTTPS — sem servidor intermediário:
 *
 *    1. STT  POST /v1/audio/transcriptions  (multipart, WAV 16 kHz) -> texto
 *    2. LLM  POST /v1/chat/completions       (JSON, persona + histórico) -> resposta
 *    3. TTS  POST /v1/audio/speech           (response_format:"pcm") -> áudio 24 kHz
 *
 *  O áudio TTS (24 kHz) é reamostrado 24k->16k no dispositivo e tocado no mesmo
 *  pipeline de fila/speaker do v2 (PCM16 mono 16 kHz). A resposta é fatiada em
 *  frases: a 1ª começa a tocar enquanto as próximas ainda estão em TTS.
 *  Histórico multi-turn é mantido em RAM (limpo no reboot/deep-sleep).
 *
 *  Board : Waveshare ESP32-S3-AUDIO-Board v1.1 (N16R8, Arduino Core 3.x)
 *  Audio : ES8311 (DAC/speaker) + ES7210 (ADC/mic) on shared I2S bus @ 16 kHz
 *  I/O   : TCA9555 GPIO expander (buttons + PA enable)
 *  LEDs  : 5x WS2812B RGB chain on GPIO38 (FastLED)
 *  Libs  : HTTPClient, WiFiClientSecure, ArduinoJson v7, ESP_I2S, FastLED
 *
 *  ATENÇÃO (MVP): a OPENAI_API_KEY fica embutida no binário e é extraível.
 *  Aceito por ser protótipo. O caminho de correção é o servidor descrito no PRD.
 *
 *  Portado de robot_voice_assistant_v2.ino (thin client WebSocket + servidor).
 * ============================================================================
 */

#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <ArduinoJson.h>
#include "ESP_I2S.h"
#include <math.h>
#include <Wire.h>
#include <FastLED.h>
#include "esp_sleep.h"
#include "driver/rtc_io.h"
#include "es8311.h"
#include "es7210.h"
#include "TCA9555PWR.h"

// Definido aqui no topo (antes de qualquer função) porque o Arduino IDE
// gera automaticamente protótipos das funções e os insere logo após os
// includes; se o struct fosse declarado só mais abaixo, o protótipo de
// downsample24to16(Resampler*, ...) apareceria antes do tipo existir.
// Decimação exata 3:2 por polifase (a cada 3 amostras de entrada, 2 de saída):
//   y0 = x0 ; y1 = (x1 + x2) / 2  (posição 1.5)
// A "carry" mantém 0..2 amostras que sobram entre blocos, garantindo fase
// contínua sem depender do alinhamento dos chunks de rede.
struct Resampler {
  int16_t carry[2];
  int     carryLen;
};

/* ======================= CONFIGURATION ======================= */

// --- Secrets (WiFi + OpenAI key) ---
// Vêm de secrets.h (gitignored). Copie secrets.h.example -> secrets.h e
// preencha WIFI_SSID / WIFI_PASSWORD / OPENAI_API_KEY.
// (A chave ainda é compilada no binário — extraível; secrets.h só a mantém
//  fora do git. Ver README do v3 para a opção LittleFS/NVS em runtime.)
#include "secrets.h"

// --- OpenAI (cloud-direct; NO server) ---
#define OPENAI_HOST        "api.openai.com"
#define STT_URL            "https://" OPENAI_HOST "/v1/audio/transcriptions"
#define LLM_URL            "https://" OPENAI_HOST "/v1/chat/completions"
#define TTS_URL            "https://" OPENAI_HOST "/v1/audio/speech"

#define STT_MODEL          "gpt-4o-mini-transcribe" // ou "gpt-4o-transcribe" / "whisper-1"
#define STT_LANGUAGE       "pt"                   // ISO-639-1 (melhora precisão)
#define LLM_MODEL          "gpt-5-mini"           // reasoning model: NÃO aceita "temperature"
#define LLM_REASONING      "minimal"              // minimal|low|medium|high — "minimal" = baixa latência p/ voz
#define TTS_MODEL          "gpt-4o-mini-tts"
#define TTS_VOICE          "coral"

// --- Plano A: streaming da LLM (SSE) + TTS incremental por frase ---
// 1 = streamar a LLM e disparar o TTS frase-a-frase (menor time-to-first-audio).
// 0 = caminho bufferizado clássico (llmComplete + speakResponse).
#define LLM_STREAMING          1
// Sem bytes SSE por esta janela -> aborta o stream (espelha a guarda de 5 s do TTS).
#define LLM_STREAM_STALL_MS    5000
// Heap mínimo p/ arriscar 2 sessões TLS; abaixo disso cai no caminho bufferizado.
#define LLM_MIN_HEAP_STREAM    40000

// Persona do tutor (system prompt). Mantido curto — respostas faladas curtas.
#define SYSTEM_PROMPT \
  "Você é o Tuti, um robô-tutor amigável e paciente de uma sala maker infantil. " \
  "Fale em português do Brasil, com respostas curtas (2 a 3 frases), tom animado " \
  "e encorajador. Explique eletrônica, robótica e programação com analogias " \
  "simples do dia a dia. Faça uma pergunta de volta para estimular a curiosidade. " \
  "Se não souber, admita e proponha descobrir junto."

// Multi-turn: nº máximo de TROCAS (user+assistant) guardadas em RAM.
#define HISTORY_MAX_TURNS  6
#define HISTORY_MAX_MSGS   (HISTORY_MAX_TURNS * 2)

// --- I2C (ES8311, ES7210, TCA9555) ---
#define I2C_SCL_PIN        10
#define I2C_SDA_PIN        11

// --- I2S Shared Bus ---
#define I2S_MCLK_PIN       12
#define I2S_SCLK_PIN       13
#define I2S_LCLK_PIN       14
#define I2S_DOUT_PIN       16   // DAC → speaker (ES8311)
#define I2S_DIN_PIN        15   // ADC ← mic (ES7210)
#define I2S_SAMPLE_RATE    16000
#define I2S_BIT_WIDTH      I2S_DATA_BIT_WIDTH_16BIT

// OpenAI TTS pcm é sempre 24 kHz, 16-bit LE mono (sem header)
#define TTS_PCM_RATE       24000

// --- ES8311 Codec (Speaker DAC via I2C) ---
#define ES8311_I2C_ADDR    0x18
#define ES8311_MCLK_HZ     (I2S_SAMPLE_RATE * 256)  // 4.096 MHz
#define ES8311_VOLUME_INIT 70

// --- ES7210 Mic ADC (via I2C) ---
#define ES7210_I2C_ADDR_VAL 0x40

// --- TCA9555 GPIO Expander ---
#define EXIO_PA_EN         8    // Speaker power amplifier enable
#define EXIO_KEY1          9    // KEY1 — Volume UP
#define EXIO_KEY2          10   // KEY2 — Listen (alternate)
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

// --- Audio buffer (PSRAM) ---
#define MIC_CHUNK_SAMPLES  512
#define MIC_CHUNK_BYTES    (MIC_CHUNK_SAMPLES * sizeof(int16_t))
#define MIC_STEREO_BYTES   (MIC_CHUNK_BYTES * 2)
#define MAX_RECORD_SECS    15
#define MAX_RECORD_SAMPLES (I2S_SAMPLE_RATE * MAX_RECORD_SECS)
#define MAX_RECORD_BYTES   (MAX_RECORD_SAMPLES * sizeof(int16_t))
#define WAV_HEADER_SIZE    44

// --- Speaker buffer ---
#define AUDIO_BLOCK_SIZE   2048
#define SPK_QUEUE_LEN      48    // ~96KB buffer

// --- Task config ---
#define TASK_PIPE_STACK    16384  // pipeline: TLS + JSON + Strings
#define TASK_MIC_STACK     8192
#define TASK_SPK_STACK     8192
#define TASK_BTN_STACK     4096
#define TASK_PIPE_PRIO     4
#define TASK_MIC_PRIO      3
#define TASK_SPK_PRIO      5
#define TASK_BTN_PRIO      3

// --- Safety ---
#define LISTEN_TIMEOUT_MS  30000
#define HTTP_TIMEOUT_MS    30000

// --- VAD (Voice Activity Detection) ---
#define VAD_SILENCE_MS       1500
#define VAD_ENERGY_THRESHOLD 500
#define VAD_GRACE_PERIOD_MS  800

/* ======================= STATE MACHINE ======================= */

enum SystemState {
  STATE_SETUP,
  STATE_IDLE,
  STATE_LISTENING,
  STATE_PROCESSING,
  STATE_RESPONDING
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

// TLS client reused across all OpenAI calls (one connection at a time)
static WiFiClientSecure secureClient;

// Segundo cliente TLS (Plano A): usado pelo TTS por frase ENQUANTO o socket SSE
// da LLM (secureClient) fica aberto. Nunca há I/O simultâneo — a task alterna:
// lê a LLM até fechar uma frase -> TTS bloqueante dessa frase aqui -> volta a ler.
static WiFiClientSecure secureClient2;

// FreeRTOS
static QueueHandle_t spkQueue = NULL;   // pipeline -> speaker task

// Task handles
static TaskHandle_t taskPipeHandle = NULL;
static TaskHandle_t taskMicHandle  = NULL;
static TaskHandle_t taskSpkHandle  = NULL;

// Recording buffer in PSRAM
static int16_t* recordBuffer = NULL;
static volatile size_t recordSampleCount = 0;
static volatile bool recordingReady = false;   // mic task signals: WAV ready
static volatile bool micDone = false;

// Flags
static volatile bool responseComplete = false; // pipeline signals: last audio enqueued
static volatile bool netReady         = false; // WiFi up
static volatile bool firstAudioChunk  = true;  // transition to RESPONDING on 1st chunk
static volatile unsigned long listenStartMs = 0;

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

// VAD state
static volatile unsigned long lastVoiceMs = 0;
static volatile bool voiceDetected = false;

/* ===================== CONVERSATION HISTORY ===================== */

struct Msg {
  String role;      // "user" | "assistant"
  String content;
};
static Msg    history[HISTORY_MAX_MSGS];
static int    historyCount = 0;

// Adiciona uma mensagem ao histórico; descarta a mais antiga quando cheio.
static void historyPush(const char* role, const String& content) {
  if (historyCount < HISTORY_MAX_MSGS) {
    history[historyCount].role = role;
    history[historyCount].content = content;
    historyCount++;
  } else {
    for (int i = 1; i < HISTORY_MAX_MSGS; i++) history[i - 1] = history[i];
    history[HISTORY_MAX_MSGS - 1].role = role;
    history[HISTORY_MAX_MSGS - 1].content = content;
  }
}

/* ===================== AUDIO BLOCK STRUCT ===================== */

typedef struct {
  uint8_t  data[AUDIO_BLOCK_SIZE];
  uint16_t len;
} AudioBlock_t;

// Bloco parcial acumulado ao enfileirar PCM (compartilhado dentro do pipeline)
static AudioBlock_t g_fillBlock;
static size_t       g_fillBytes = 0;

/* ===================== WAV HEADER ===================== */

static void writeWavHeader(uint8_t* buf, uint32_t sampleRate, uint16_t bitsPerSample,
                           uint16_t numChannels, uint32_t numSamples) {
  uint32_t dataSize  = numSamples * numChannels * (bitsPerSample / 8);
  uint32_t chunkSize = 36 + dataSize;
  uint32_t byteRate  = sampleRate * numChannels * (bitsPerSample / 8);
  uint16_t blockAlign = numChannels * (bitsPerSample / 8);

  memcpy(buf +  0, "RIFF", 4);
  memcpy(buf +  4, &chunkSize, 4);
  memcpy(buf +  8, "WAVE", 4);
  memcpy(buf + 12, "fmt ", 4);
  uint32_t fmtSize = 16;
  memcpy(buf + 16, &fmtSize, 4);
  uint16_t audioFormat = 1; // PCM
  memcpy(buf + 20, &audioFormat, 2);
  memcpy(buf + 22, &numChannels, 2);
  memcpy(buf + 24, &sampleRate, 4);
  memcpy(buf + 28, &byteRate, 4);
  memcpy(buf + 32, &blockAlign, 2);
  memcpy(buf + 34, &bitsPerSample, 2);
  memcpy(buf + 36, "data", 4);
  memcpy(buf + 40, &dataSize, 4);
}

/* ===================== BEEP GENERATOR ===================== */

static void enqueueBeep() {
  const int durationMs   = 500;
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
  Serial.printf("[BEEP] Enqueued %d samples (%d ms)\n", totalSamples, durationMs);
}

/* ===================== VAD ===================== */

static uint32_t computeRMS(const int16_t* samples, size_t count) {
  if (count == 0) return 0;
  uint64_t sumSq = 0;
  for (size_t i = 0; i < count; i++) {
    int32_t s = (int32_t)samples[i];
    sumSq += (uint64_t)(s * s);
  }
  return (uint32_t)sqrtf((float)sumSq / (float)count);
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
    case STATE_IDLE:      setAllLEDs(CRGB::Green);         break;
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
  // Never reached — chip resets on wake (histórico em RAM é perdido)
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

static void handleButton() {
  if (!buttonFlag) return;
  buttonFlag = false;

  if (currentState == STATE_IDLE && netReady) {
    Serial.println("[BTN] Click -> start listening");
    enqueueBeep();

    recordSampleCount = 0;
    recordingReady = false;
    micDone = false;
    firstAudioChunk = true;
    responseComplete = false;
    listenStartMs = millis();
    lastVoiceMs   = millis();
    voiceDetected = false;
    setState(STATE_LISTENING);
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
    return true;
  }
  Serial.println("[WIFI] Connection FAILED!");
  return false;
}

/* ======================= OPENAI: STT ======================= */

/**
 * Envia o WAV para /v1/audio/transcriptions (multipart/form-data) e devolve
 * o texto transcrito (vazio em erro / silêncio).
 */
static String sttTranscribe(const uint8_t* wav, size_t wavLen) {
  static const char* boundary = "----esp32voiceassistantboundary";

  String head = String("--") + boundary + "\r\n"
    + "Content-Disposition: form-data; name=\"file\"; filename=\"audio.wav\"\r\n"
    + "Content-Type: audio/wav\r\n\r\n";

  String tail = String("\r\n--") + boundary + "\r\n"
    + "Content-Disposition: form-data; name=\"model\"\r\n\r\n" + STT_MODEL + "\r\n"
    + "--" + boundary + "\r\n"
    + "Content-Disposition: form-data; name=\"language\"\r\n\r\n" + STT_LANGUAGE + "\r\n"
    + "--" + boundary + "\r\n"
    + "Content-Disposition: form-data; name=\"response_format\"\r\n\r\n" + "json" + "\r\n"
    + "--" + boundary + "--\r\n";

  size_t total = head.length() + wavLen + tail.length();
  uint8_t* body = (uint8_t*)heap_caps_malloc(total, MALLOC_CAP_SPIRAM);
  if (!body) {
    Serial.printf("[STT] Failed to alloc multipart body (%d bytes)\n", (int)total);
    return String();
  }
  memcpy(body, head.c_str(), head.length());
  memcpy(body + head.length(), wav, wavLen);
  memcpy(body + head.length() + wavLen, tail.c_str(), tail.length());

  HTTPClient http;
  http.begin(secureClient, STT_URL);
  http.setReuse(true);
  http.setTimeout(HTTP_TIMEOUT_MS);
  http.addHeader("Authorization", "Bearer " OPENAI_API_KEY);
  http.addHeader("Content-Type", String("multipart/form-data; boundary=") + boundary);

  Serial.printf("[STT] POST %d bytes...\n", (int)total);
  int code = http.POST(body, total);
  heap_caps_free(body);

  String out;
  if (code == 200) {
    String resp = http.getString();
    JsonDocument doc;
    if (deserializeJson(doc, resp) == DeserializationError::Ok) {
      out = String((const char*)(doc["text"] | ""));
    } else {
      Serial.println("[STT] JSON parse error");
    }
    Serial.printf("[STT] Transcript: \"%s\"\n", out.c_str());
  } else {
    Serial.printf("[STT] HTTP %d: %s\n", code, http.getString().c_str());
  }
  http.end();
  out.trim();
  return out;
}

/* ======================= OPENAI: LLM ======================= */

/**
 * Chama /v1/chat/completions (não-streaming) com persona + histórico atual
 * (o último turno do usuário já deve estar em history). Devolve o texto da
 * resposta (vazio em erro).
 */
static String llmComplete() {
  JsonDocument req;
  req["model"] = LLM_MODEL;
  // gpt-5-mini é reasoning model: rejeita "temperature". Controlamos o custo/latência
  // via reasoning_effort ("minimal" = quase sem tokens de raciocínio, resposta rápida).
  req["reasoning_effort"] = LLM_REASONING;
  JsonArray msgs = req["messages"].to<JsonArray>();

  JsonObject sys = msgs.add<JsonObject>();
  sys["role"] = "system";
  sys["content"] = SYSTEM_PROMPT;

  for (int i = 0; i < historyCount; i++) {
    JsonObject m = msgs.add<JsonObject>();
    m["role"] = history[i].role;
    m["content"] = history[i].content;
  }

  String body;
  serializeJson(req, body);

  HTTPClient http;
  http.begin(secureClient, LLM_URL);
  http.setReuse(true);
  http.setTimeout(HTTP_TIMEOUT_MS);
  http.addHeader("Authorization", "Bearer " OPENAI_API_KEY);
  http.addHeader("Content-Type", "application/json");

  Serial.println("[LLM] POST chat/completions...");
  int code = http.POST(body);

  String out;
  if (code == 200) {
    String resp = http.getString();
    JsonDocument doc;
    if (deserializeJson(doc, resp) == DeserializationError::Ok) {
      out = String((const char*)(doc["choices"][0]["message"]["content"] | ""));
    } else {
      Serial.println("[LLM] JSON parse error");
    }
    Serial.printf("[LLM] Response: \"%s\"\n", out.c_str());
  } else {
    Serial.printf("[LLM] HTTP %d: %s\n", code, http.getString().c_str());
  }
  http.end();
  out.trim();
  return out;
}

/* ======================= RESAMPLER 24k -> 16k ======================= */

// (struct Resampler está definido no topo do arquivo — ver comentário lá.)
static size_t downsample24to16(Resampler* r, const int16_t* in, size_t n,
                               int16_t* out, size_t outCap) {
  size_t total  = (size_t)r->carryLen + n;
  size_t groups = total / 3;
  size_t oi = 0;

  auto vget = [&](size_t k) -> int16_t {
    return (k < (size_t)r->carryLen) ? r->carry[k] : in[k - r->carryLen];
  };

  for (size_t g = 0; g < groups && oi + 2 <= outCap; g++) {
    size_t base = g * 3;
    int16_t x0 = vget(base);
    int16_t x1 = vget(base + 1);
    int16_t x2 = vget(base + 2);
    out[oi++] = x0;
    out[oi++] = (int16_t)(((int32_t)x1 + (int32_t)x2) / 2);
  }

  size_t consumed = groups * 3;
  size_t rem = total - consumed;
  for (size_t k = 0; k < rem && k < 2; k++) r->carry[k] = vget(consumed + k);
  r->carryLen = (int)rem;
  return oi;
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

// Acumula amostras PCM16 mono (16 kHz) em blocos de AUDIO_BLOCK_SIZE e enfileira.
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

/* ======================= OPENAI: TTS ======================= */

// Buffers de conversão do stream TTS (file-scope p/ não estourar stack da task)
static int16_t s_in[520];
static int16_t s_out[520];

/**
 * Chama /v1/audio/speech (response_format:pcm) para UMA frase, lê o corpo PCM
 * 24 kHz incrementalmente, reamostra 24k->16k e enfileira no speaker.
 *
 * `client` permite escolher o socket TLS: o caminho bufferizado usa `secureClient`;
 * o caminho streaming (Plano A) usa `secureClient2`, pois `secureClient` está
 * ocupado com o socket SSE aberto da LLM.
 */
static bool ttsSpeak(const String& text, WiFiClientSecure& client) {
  JsonDocument req;
  req["model"] = TTS_MODEL;
  req["voice"] = TTS_VOICE;
  req["input"] = text;
  req["response_format"] = "pcm";
  String body;
  serializeJson(req, body);

  HTTPClient http;
  http.begin(client, TTS_URL);
  http.setReuse(true);
  http.setTimeout(HTTP_TIMEOUT_MS);
  http.addHeader("Authorization", "Bearer " OPENAI_API_KEY);
  http.addHeader("Content-Type", "application/json");

  Serial.printf("[TTS] POST: \"%s\"\n", text.c_str());
  int code = http.POST(body);
  if (code != 200) {
    Serial.printf("[TTS] HTTP %d: %s\n", code, http.getString().c_str());
    http.end();
    return false;
  }

  WiFiClient* stream = http.getStreamPtr();
  int len = http.getSize();  // -1 se desconhecido/chunked

  Resampler rs; rs.carryLen = 0;
  uint8_t buf[1024];
  bool oddByte = false; uint8_t oddVal = 0;
  unsigned long lastData = millis();

  while (true) {
    if (len == 0) break;
    int avail = stream->available();
    if (avail <= 0) {
      if (!stream->connected()) break;
      if (millis() - lastData > 5000) { Serial.println("[TTS] stream stall"); break; }
      vTaskDelay(pdMS_TO_TICKS(2));
      continue;
    }
    lastData = millis();
    int toRead = avail > (int)sizeof(buf) ? (int)sizeof(buf) : avail;
    if (len > 0 && toRead > len) toRead = len;
    int got = stream->readBytes(buf, toRead);
    if (got <= 0) { vTaskDelay(pdMS_TO_TICKS(2)); continue; }
    if (len > 0) len -= got;

    // bytes LE -> amostras int16
    size_t ninput = 0;
    int pos = 0;
    if (oddByte) {
      s_in[ninput++] = (int16_t)((uint16_t)oddVal | ((uint16_t)buf[0] << 8));
      pos = 1; oddByte = false;
    }
    while (got - pos >= 2) {
      s_in[ninput++] = (int16_t)((uint16_t)buf[pos] | ((uint16_t)buf[pos + 1] << 8));
      pos += 2;
    }
    if (got - pos == 1) { oddByte = true; oddVal = buf[pos]; }

    size_t nout = downsample24to16(&rs, s_in, ninput, s_out,
                                   sizeof(s_out) / sizeof(s_out[0]));
    enqueueSamples(s_out, nout);
  }

  http.end();
  return true;
}

/* ======================= SENTENCE SPLIT + SPEAK ======================= */

static bool isSentenceEnd(char c) {
  return c == '.' || c == '!' || c == '?' || c == '\n' || c == ';';
}

// Faz TTS de UMA frase (trim + guarda de vazio) no cliente TLS dado. Corpo
// extraído de speakResponse para ser reutilizado pelo caminho streaming.
static void speakSentence(const String& s, WiFiClientSecure& client) {
  String sent = s;
  sent.trim();
  if (sent.length() > 0) ttsSpeak(sent, client);
}

// Fatiar a resposta em frases e falar cada uma (a 1ª toca enquanto as próximas
// ainda estão em TTS, via a fila do speaker). Caminho bufferizado (fallback):
// usa secureClient, pois não há socket SSE aberto em paralelo.
static void speakResponse(const String& text) {
  g_fillBytes = 0;
  int start = 0;
  int n = text.length();
  for (int i = 0; i < n; i++) {
    if (isSentenceEnd(text[i])) {
      speakSentence(text.substring(start, i + 1), secureClient);
      start = i + 1;
    }
  }
  if (start < n) speakSentence(text.substring(start), secureClient);
  flushFillBlock();  // empurra qualquer bloco parcial final
}

/* ============ OPENAI: LLM STREAMING (SSE) + TTS POR FRASE ============ */
#if LLM_STREAMING
/**
 * Plano A: streama /v1/chat/completions (SSE) no secureClient e dispara o TTS
 * de cada frase (no secureClient2) assim que ela fecha — o áudio começa na 1ª
 * frase enquanto a LLM ainda gera o resto.
 *
 * Retorna a resposta completa (para o histórico). Retorna "" em falha ANTES de
 * qualquer áudio (sinaliza fallback bufferizado ao chamador). `spoke` fica true
 * se pelo menos uma frase foi falada (fallback não deve duplicar áudio).
 */
static String llmStreamAndSpeak(bool& spoke) {
  spoke = false;

  JsonDocument req;
  req["model"] = LLM_MODEL;
  req["reasoning_effort"] = LLM_REASONING;
  req["stream"] = true;  // <-- SSE
  JsonArray msgs = req["messages"].to<JsonArray>();
  JsonObject sys = msgs.add<JsonObject>();
  sys["role"] = "system";
  sys["content"] = SYSTEM_PROMPT;
  for (int i = 0; i < historyCount; i++) {
    JsonObject m = msgs.add<JsonObject>();
    m["role"] = history[i].role;
    m["content"] = history[i].content;
  }
  String body;
  serializeJson(req, body);

  HTTPClient http;
  http.begin(secureClient, LLM_URL);
  http.setReuse(true);
  http.setTimeout(HTTP_TIMEOUT_MS);
  http.addHeader("Authorization", "Bearer " OPENAI_API_KEY);
  http.addHeader("Content-Type", "application/json");
  http.addHeader("Accept", "text/event-stream");

  Serial.println("[LLM] POST chat/completions (stream)...");
  int code = http.POST(body);
  if (code != 200) {
    Serial.printf("[LLM] HTTP %d: %s\n", code, http.getString().c_str());
    http.end();
    return String();  // sinaliza fallback
  }

  WiFiClient* stream = http.getStreamPtr();
  String fullAnswer;      // resposta inteira (histórico)
  String pendingSentence; // acumulada até fechar uma frase
  String lineBuf;         // reassembly de linha SSE cruzando limites de chunk TCP
  lineBuf.reserve(256);
  pendingSentence.reserve(256);

  g_fillBytes = 0;
  bool done = false;
  unsigned long lastData = millis();

  while (!done) {
    int avail = stream->available();
    if (avail <= 0) {
      if (!stream->connected() && stream->available() <= 0) break;
      if (millis() - lastData > LLM_STREAM_STALL_MS) {
        Serial.println("[LLM] stream stall");
        break;
      }
      vTaskDelay(pdMS_TO_TICKS(2));
      continue;
    }
    lastData = millis();

    while (stream->available() > 0) {
      int ci = stream->read();
      if (ci < 0) break;
      char c = (char)ci;
      if (c != '\n') { lineBuf += c; continue; }

      // Linha SSE completa
      String line = lineBuf;
      lineBuf = "";
      line.trim();                       // remove '\r' e espaços
      if (line.length() == 0) continue;  // separador entre frames
      if (!line.startsWith("data:")) continue;
      String payload = line.substring(5);
      payload.trim();
      if (payload == "[DONE]") { done = true; break; }

      JsonDocument doc;  // pequeno, por frame
      if (deserializeJson(doc, payload) != DeserializationError::Ok) continue;
      const char* delta = doc["choices"][0]["delta"]["content"] | "";
      if (delta[0] == '\0') continue;

      fullAnswer += delta;
      pendingSentence += delta;

      // Corta e fala cada frase fechada dentro do que acumulou.
      int idx;
      do {
        idx = -1;
        for (int i = 0; i < (int)pendingSentence.length(); i++) {
          if (isSentenceEnd(pendingSentence[i])) { idx = i; break; }
        }
        if (idx >= 0) {
          String cut = pendingSentence.substring(0, idx + 1);
          pendingSentence = pendingSentence.substring(idx + 1);
          speakSentence(cut, secureClient2);
          spoke = true;
        }
      } while (idx >= 0);
    }
  }

  // Flush da frase final (sem terminador) + bloco parcial de áudio.
  pendingSentence.trim();
  if (pendingSentence.length() > 0) {
    speakSentence(pendingSentence, secureClient2);
    spoke = true;
  }
  flushFillBlock();

  http.end();
  fullAnswer.trim();
  return fullAnswer;
}
#endif  // LLM_STREAMING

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
  Serial.println("[AUDIO] Shared I2S bus ready (16kHz, 16-bit, stereo)");
  return true;
}

/* ======================= FREERTOS TASKS ======================= */

/**
 * Task Pipeline — Core 0
 * Quando o mic sinaliza recordingReady, executa STT -> LLM -> TTS diretamente
 * na OpenAI e alimenta a fila do speaker.
 */
static void taskPipeline(void* param) {
  Serial.println("[TASK] Pipeline started on core 0");

  for (;;) {
    if (recordingReady && netReady && currentState == STATE_LISTENING) {
      recordingReady = false;

      size_t numSamples = recordSampleCount;
      if (numSamples == 0) {
        Serial.println("[PIPE] No samples, back to IDLE");
        setState(STATE_IDLE);
        vTaskDelay(pdMS_TO_TICKS(5));
        continue;
      }

      setState(STATE_PROCESSING);

      // --- Monta WAV (header + PCM) em PSRAM ---
      size_t dataBytes = numSamples * sizeof(int16_t);
      size_t wavSize   = WAV_HEADER_SIZE + dataBytes;
      uint8_t* wavBuf  = (uint8_t*)heap_caps_malloc(wavSize, MALLOC_CAP_SPIRAM);
      if (!wavBuf) {
        Serial.printf("[PIPE] Failed to alloc WAV (%d bytes)\n", (int)wavSize);
        setState(STATE_IDLE);
        continue;
      }
      writeWavHeader(wavBuf, I2S_SAMPLE_RATE, 16, 1, numSamples);
      memcpy(wavBuf + WAV_HEADER_SIZE, recordBuffer, dataBytes);

      // --- 1) STT ---
      String transcript = sttTranscribe(wavBuf, wavSize);
      heap_caps_free(wavBuf);

      if (transcript.length() == 0) {
        Serial.println("[PIPE] Empty transcript, back to IDLE");
        setState(STATE_IDLE);
        continue;
      }

      // --- 2+3) LLM + TTS ---
      historyPush("user", transcript);
      firstAudioChunk = true;
      responseComplete = false;

      String answer;
#if LLM_STREAMING
      // Plano A: só arrisca 2 sessões TLS se houver folga de heap (>~40 KB).
      size_t freeHeap = ESP.getFreeHeap();
      Serial.printf("[PIPE] Free heap before stream: %d\n", (int)freeHeap);
      if (freeHeap > LLM_MIN_HEAP_STREAM) {
        bool spoke = false;
        answer = llmStreamAndSpeak(spoke);  // SSE + TTS por frase (secureClient2)
        // Falha antes de qualquer áudio -> fallback bufferizado.
        if (!spoke && answer.length() == 0) {
          Serial.println("[PIPE] Stream sem áudio, fallback bufferizado");
          answer = llmComplete();
          if (answer.length() > 0) speakResponse(answer);
        }
      } else {
        Serial.println("[PIPE] Heap baixo, usando caminho bufferizado");
        answer = llmComplete();
        if (answer.length() > 0) speakResponse(answer);
      }
#else
      answer = llmComplete();
      if (answer.length() > 0) speakResponse(answer);
#endif

      responseComplete = true;  // speaker volta a IDLE quando a fila drenar

      if (answer.length() == 0) {
        Serial.println("[PIPE] Empty LLM answer");
      } else {
        historyPush("assistant", answer);
      }

      // Se nada foi enfileirado (ex.: falha total de TTS), volta a IDLE aqui.
      if (firstAudioChunk && currentState == STATE_PROCESSING) {
        Serial.println("[PIPE] No audio produced, back to IDLE");
        setState(STATE_IDLE);
      }
    }

    // Safety: listen timeout
    if (currentState == STATE_LISTENING &&
        millis() - listenStartMs > LISTEN_TIMEOUT_MS) {
      Serial.println("[TIMEOUT] Listening timed out");
      setState(STATE_IDLE);
    }

    vTaskDelay(pdMS_TO_TICKS(5));
  }
}

/**
 * Task Microfone — Core 1 (idêntica ao v2: VAD + acumula em PSRAM)
 */
static void taskMicrophone(void* param) {
  Serial.println("[TASK] Microphone started on core 1");

  int16_t stereoChunk[MIC_CHUNK_SAMPLES * 2];
  int16_t micChunk[MIC_CHUNK_SAMPLES];

  for (;;) {
    if (currentState != STATE_LISTENING || micDone) {
      vTaskDelay(pdMS_TO_TICKS(50));
      continue;
    }

    size_t bytesRead = i2s.readBytes((char*)stereoChunk, MIC_STEREO_BYTES);

    if (bytesRead > 0) {
      size_t stereoSamples = bytesRead / sizeof(int16_t);
      size_t monoSamples = stereoSamples / 2;

      for (size_t i = 0; i < monoSamples; i++) {
        int32_t avg = ((int32_t)stereoChunk[i * 2] + (int32_t)stereoChunk[i * 2 + 1]) / 2;
        micChunk[i] = (int16_t)avg;
      }

      size_t spaceLeft = MAX_RECORD_SAMPLES - recordSampleCount;
      size_t toCopy = (monoSamples <= spaceLeft) ? monoSamples : spaceLeft;

      if (toCopy > 0) {
        memcpy(&recordBuffer[recordSampleCount], micChunk, toCopy * sizeof(int16_t));
        recordSampleCount += toCopy;
      }

      if (spaceLeft == 0) {
        Serial.println("[MIC] Record buffer full, stopping");
        micDone = true;
        recordingReady = true;
        continue;
      }

      uint32_t rms = computeRMS(micChunk, monoSamples);
      unsigned long now = millis();
      unsigned long elapsed = now - listenStartMs;

      if (rms >= VAD_ENERGY_THRESHOLD) {
        if (!voiceDetected) {
          voiceDetected = true;
          Serial.printf("[VAD] Voice detected (RMS=%lu)\n", (unsigned long)rms);
        }
        lastVoiceMs = now;
      } else {
        if (elapsed > VAD_GRACE_PERIOD_MS && voiceDetected) {
          unsigned long silenceMs = now - lastVoiceMs;
          if (silenceMs >= VAD_SILENCE_MS) {
            Serial.printf("[VAD] Silence for %lu ms -> stop (samples=%d)\n",
                          silenceMs, (int)recordSampleCount);
            micDone = true;
            recordingReady = true;
            continue;
          }
        }
      }
    }

    vTaskDelay(pdMS_TO_TICKS(1));
  }
}

/**
 * Task Speaker — Core 1 (idêntica ao v2: mono->estéreo, drena fila)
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
  Serial.println("  Robot Voice Assistant v3 (MVP) — OpenAI direct");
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

  // ====== STAGE 1/4: Memory ======
  showBootStage(CRGB(255, 100, 0), 1);
  Serial.println("[BOOT] Stage 1/4: Allocating memory...");

  recordBuffer = (int16_t*)heap_caps_malloc(MAX_RECORD_BYTES, MALLOC_CAP_SPIRAM);
  if (!recordBuffer) {
    Serial.println("[FATAL] Failed to allocate record buffer in PSRAM!");
    setAllLEDs(CRGB::Red);
    while (1) delay(1000);
  }
  Serial.printf("[MEM] Record buffer: %d bytes in PSRAM (max %d sec)\n",
                (int)MAX_RECORD_BYTES, MAX_RECORD_SECS);

  spkQueue = xQueueCreate(SPK_QUEUE_LEN, sizeof(AudioBlock_t));
  if (!spkQueue) {
    Serial.println("[FATAL] Failed to create speaker queue!");
    setAllLEDs(CRGB::Red);
    while (1) delay(1000);
  }
  Serial.printf("[QUEUE] spkQueue: %d slots, AudioBlock: %d bytes\n",
                SPK_QUEUE_LEN, (int)sizeof(AudioBlock_t));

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

  // TLS: MVP aceita qualquer certificado (igual v2). Hardening futuro = root CA.
  secureClient.setInsecure();
  secureClient2.setInsecure();  // Plano A: socket TLS do TTS por frase
  netReady = true;

  // ====== STAGE 4/4: Tasks ======
  showBootStage(CRGB::Purple, 4);
  Serial.println("[BOOT] Stage 4/4: Starting tasks...");

  attachInterrupt(digitalPinToInterrupt(BUTTON_PIN), buttonISR, CHANGE);

  xTaskCreatePinnedToCore(taskPipeline,   "pipe", TASK_PIPE_STACK, NULL, TASK_PIPE_PRIO, &taskPipeHandle, 0);
  xTaskCreatePinnedToCore(taskMicrophone, "mic",  TASK_MIC_STACK,  NULL, TASK_MIC_PRIO,  &taskMicHandle,  1);
  xTaskCreatePinnedToCore(taskSpeaker,    "spk",  TASK_SPK_STACK,  NULL, TASK_SPK_PRIO,  &taskSpkHandle,  1);
  xTaskCreatePinnedToCore(taskButtons,    "btn",  TASK_BTN_STACK,  NULL, TASK_BTN_PRIO,  NULL,            0);

  for (int i = 0; i < 3; i++) {
    setAllLEDs(CRGB::Green); delay(200);
    setAllLEDs(CRGB::Black); delay(150);
  }
  setState(STATE_IDLE);

  Serial.println("\n[SETUP] All systems initialized. Ready (press PTT to talk).");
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
    Serial.printf("[MEM] Heap: %d | PSRAM: %d | SpkQ: %d/%d | State: %s | Vol: %d%% | Hist: %d\n",
                  ESP.getFreeHeap(), ESP.getFreePsram(),
                  (int)uxQueueMessagesWaiting(spkQueue), SPK_QUEUE_LEN,
                  stateNames[currentState], currentVolume, historyCount);
  }

  // WiFi reconnection (sem auth/WS neste MVP)
  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("[WIFI] Connection lost, reconnecting...");
    netReady = false;
    if (currentState != STATE_SETUP) setState(STATE_SETUP);
    if (connectWiFi()) {
      netReady = true;
      setState(STATE_IDLE);
    }
  }

  vTaskDelay(pdMS_TO_TICKS(10));
}
