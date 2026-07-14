/**
 * ============================================================================
 *  Robot Voice Assistant v4 — Waveshare ESP32-S3-AUDIO-Board v1.1
 * ============================================================================
 *
 *  Thin-client de áudio para o SERVIDOR GREENFIELD (pipeline 100% OpenAI:
 *  STT → moderação → contexto/RAG → LLM → TTS → transcode → PCM16 16 kHz).
 *  Captura o microfone via ES7210 ADC, acumula em PSRAM, envia como WAV
 *  completo por WebSocket, e reproduz a resposta (PCM16 16 kHz) no ES8311.
 *
 *  O que muda em relação à v2 (ver README.md › "O que muda da v2"):
 *   - Configuração PERSISTIDA em NVS (flash), não em #define:
 *       URL do servidor, Wi-Fi, volume, voz/persona/moderação (cache).
 *   - IDENTIDADE de device derivada do MAC ("robot-XXXXXX") + PAREAMENTO.
 *   - AUTH limpa e consistente: POST /auth/device (JSON device_id/secret).
 *   - CONFIG FETCH no boot: GET /devices/{id}/config aplica volume/VAD.
 *   - PUSH de config ao vivo: mensagem WS {"type":"config",...} (p/ o app).
 *   - Segredos de bootstrap em secrets.h (gitignored), não no .ino.
 *
 *  INALTERADO da v2: todo o hardware/áudio (ES8311, ES7210, I2S 16 kHz),
 *  captura por VAD, fila do alto-falante, botões, LEDs, deep sleep, protocolo
 *  WS de voz (WAV up / eventos + PCM16 16 kHz down por frase).
 *
 *  Board : Waveshare ESP32-S3-AUDIO-Board v1.1 (N16R8, Arduino Core 3.x)
 *  Libs  : arduinoWebSockets, ArduinoJson v7, ESP_I2S, FastLED, Preferences
 * ============================================================================
 */

#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <ArduinoJson.h>
#include <WebSocketsClient.h>
#include <Preferences.h>
#include "ESP_I2S.h"
#include <math.h>
#include <Wire.h>
#include <FastLED.h>
#include "esp_sleep.h"
#include "driver/rtc_io.h"
#include "es8311.h"
#include "es7210.h"
#include "TCA9555PWR.h"
#include "secrets.h"   // BOOT_WIFI_SSID/PASSWORD, BOOT_SERVER_URL, BOOT_DEVICE_SECRET

/* ======================= HARDWARE PINOUT (fixo) ======================= */

// --- I2C (ES8311, ES7210, TCA9555, RTC) ---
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

// --- ES8311 Codec (Speaker DAC via I2C) ---
#define ES8311_I2C_ADDR    0x18
#define ES8311_MCLK_HZ     (I2S_SAMPLE_RATE * 256)  // 4.096 MHz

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
#define DEEP_SLEEP_LONG_PRESS_MS  3000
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
#define SPK_QUEUE_LEN      48

// --- Task config ---
#define TASK_NET_STACK     8192
#define TASK_MIC_STACK     8192
#define TASK_SPK_STACK     8192
#define TASK_BTN_STACK     4096
#define TASK_NET_PRIO      4
#define TASK_MIC_PRIO      3
#define TASK_SPK_PRIO      5
#define TASK_BTN_PRIO      3

// --- Safety ---
#define LISTEN_TIMEOUT_MS  30000

// --- VAD (Voice Activity Detection) — defaults; ajustáveis via config remota ---
#define VAD_SILENCE_MS_DEFAULT       1500   // ms de silêncio antes de auto-stop
#define VAD_ENERGY_THRESHOLD_DEFAULT 500    // RMS abaixo disto = silêncio
#define VAD_GRACE_PERIOD_MS          800    // ignora silêncio nos primeiros N ms (eco do beep)

/* ======================= CONFIGURAÇÃO PERSISTIDA (NVS) ======================= */
/**
 * v4: toda config mutável vive em NVS (namespace "robot"), carregada no boot e
 * atualizável (a) pelo config-fetch no boot, (b) por push WS {"type":"config"}.
 * Os #define BOOT_* de secrets.h são apenas o fallback de primeira inicialização.
 */
#define NVS_NAMESPACE "robot"

static Preferences prefs;

struct RobotConfig {
  // Rede / servidor
  String   serverUrl;      // ex.: "https://robot.exemplo.com"
  String   wifiSsid;
  String   wifiPass;
  // Local, aplicado no device
  uint8_t  volume;         // 0..100
  uint32_t vadSilenceMs;   // auto-stop após silêncio
  uint32_t vadThreshold;   // limiar RMS de voz
  // Cache do lado servidor (awareness/telemetria; o servidor é a fonte da verdade)
  String   voice;          // ex.: "verse", "alloy"
  String   persona;        // rótulo da persona ativa
  String   moderationLevel;// ex.: "kids", "teen", "off"
};

static RobotConfig cfg;

// Identidade estável do device, derivada do eFuse MAC: "robot-XXXXXX"
static char deviceId[24] = {0};

static void computeDeviceId() {
  uint64_t mac = ESP.getEfuseMac();
  // Usa os 3 bytes menos significativos → 6 hex, estável por placa
  uint32_t suffix = (uint32_t)(mac & 0xFFFFFF);
  snprintf(deviceId, sizeof(deviceId), "robot-%06x", suffix);
}

/** Carrega config do NVS; na primeira vez usa os defaults de secrets.h. */
static void loadConfig() {
  prefs.begin(NVS_NAMESPACE, /*readOnly=*/true);
  cfg.serverUrl       = prefs.getString("serverUrl", BOOT_SERVER_URL);
  cfg.wifiSsid        = prefs.getString("wifiSsid",  BOOT_WIFI_SSID);
  cfg.wifiPass        = prefs.getString("wifiPass",  BOOT_WIFI_PASSWORD);
  cfg.volume          = prefs.getUChar ("volume",    VOLUME_DEFAULT);
  cfg.vadSilenceMs    = prefs.getULong ("vadSil",    VAD_SILENCE_MS_DEFAULT);
  cfg.vadThreshold    = prefs.getULong ("vadThr",    VAD_ENERGY_THRESHOLD_DEFAULT);
  cfg.voice           = prefs.getString("voice",     "");
  cfg.persona         = prefs.getString("persona",   "");
  cfg.moderationLevel = prefs.getString("modLevel",  "");
  prefs.end();

  Serial.printf("[CFG] Loaded: server=%s wifi=%s vol=%d vad(sil=%lu,thr=%lu) voice=%s persona=%s mod=%s\n",
                cfg.serverUrl.c_str(), cfg.wifiSsid.c_str(), cfg.volume,
                (unsigned long)cfg.vadSilenceMs, (unsigned long)cfg.vadThreshold,
                cfg.voice.c_str(), cfg.persona.c_str(), cfg.moderationLevel.c_str());
}

/** Persiste toda a config atual no NVS. */
static void saveConfig() {
  prefs.begin(NVS_NAMESPACE, /*readOnly=*/false);
  prefs.putString("serverUrl", cfg.serverUrl);
  prefs.putString("wifiSsid",  cfg.wifiSsid);
  prefs.putString("wifiPass",  cfg.wifiPass);
  prefs.putUChar ("volume",    cfg.volume);
  prefs.putULong ("vadSil",    cfg.vadSilenceMs);
  prefs.putULong ("vadThr",    cfg.vadThreshold);
  prefs.putString("voice",     cfg.voice);
  prefs.putString("persona",   cfg.persona);
  prefs.putString("modLevel",  cfg.moderationLevel);
  prefs.end();
  Serial.println("[CFG] Saved to NVS");
}

/** Persiste só o volume (chamado com frequência pelos botões). */
static void saveVolume() {
  prefs.begin(NVS_NAMESPACE, /*readOnly=*/false);
  prefs.putUChar("volume", cfg.volume);
  prefs.end();
}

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

static I2SClass i2s;

static es8311_handle_t es8311Handle = NULL;
static es7210_dev_handle_t es7210Handle = NULL;

// Volume corrente (espelha cfg.volume; mantido separado p/ acesso rápido)
static uint8_t currentVolume = VOLUME_DEFAULT;

static WebSocketsClient webSocket;

static QueueHandle_t wsToSpkQueue = NULL;

static TaskHandle_t taskNetHandle = NULL;
static TaskHandle_t taskMicHandle = NULL;
static TaskHandle_t taskSpkHandle = NULL;

static char jwtToken[512] = {0};

static int16_t* recordBuffer = NULL;
static volatile size_t recordSampleCount = 0;
static volatile bool recordingReady = false;
static volatile bool micDone = false;

static volatile bool wsDoneReceived   = false;
static volatile bool wsConnected      = false;
static volatile bool firstBinaryChunk = true;
static volatile unsigned long listenStartMs = 0;

static volatile bool buttonFlag = false;

static volatile unsigned long lastButtonMs = 0;
static volatile unsigned long btnPressStartMs = 0;
static volatile bool btnIsHeld = false;
static volatile bool btnWasReleased = false;
static bool btnLongPressHandled = false;

static unsigned long lastBlinkMs = 0;
static bool blinkState = false;

static volatile unsigned long lastVoiceMs = 0;
static volatile bool voiceDetected = false;

// Parsed a partir de cfg.serverUrl no boot
static char    serverHost[128] = {0};
static uint16_t serverPort     = 80;
static bool    serverSSL       = false;

/* ===================== AUDIO BLOCK STRUCT ===================== */

typedef struct {
  uint8_t  data[AUDIO_BLOCK_SIZE];
  uint16_t len;
} AudioBlock_t;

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

    if (xQueueSend(wsToSpkQueue, &block, pdMS_TO_TICKS(50)) != pdTRUE) {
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

/* ======================= LED MANAGEMENT (WS2812B via FastLED) ======================= */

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
    cfg.volume = currentVolume;
    saveVolume();  // persiste a preferência do usuário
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

  webSocket.disconnect();
  WiFi.disconnect(true);
  WiFi.mode(WIFI_OFF);

  rtc_gpio_pullup_en(GPIO_NUM_0);
  rtc_gpio_pulldown_dis(GPIO_NUM_0);
  rtc_gpio_pullup_en(GPIO_NUM_4);
  rtc_gpio_pulldown_dis(GPIO_NUM_4);

  esp_sleep_enable_ext1_wakeup(WAKEUP_MASK, ESP_EXT1_WAKEUP_ANY_LOW);

  Serial.println("[SLEEP] Goodnight!");
  Serial.flush();
  delay(100);

  esp_deep_sleep_start();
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
      enterDeepSleep();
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

  if (currentState == STATE_IDLE && wsConnected) {
    Serial.println("[BTN] Click -> start listening");
    enqueueBeep();

    recordSampleCount = 0;
    recordingReady = false;
    micDone = false;
    firstBinaryChunk = true;
    wsDoneReceived = false;
    listenStartMs = millis();
    lastVoiceMs   = millis();
    voiceDetected = false;
    setState(STATE_LISTENING);
  }
}

/* ======================= URL PARSER ======================= */

/**
 * Parseia uma URL (cfg.serverUrl) em serverHost, serverPort, serverSSL.
 */
static void parseServerUrl(const char* input) {
  char tmp[256];
  strlcpy(tmp, input, sizeof(tmp));

  size_t len = strlen(tmp);
  while (len > 0 && (tmp[len - 1] == ' ' || tmp[len - 1] == '/')) {
    tmp[--len] = '\0';
  }

  const char* hostStart = tmp;

  if (strncmp(tmp, "https://", 8) == 0) {
    serverSSL  = true;
    serverPort = 443;
    hostStart  = tmp + 8;
  } else if (strncmp(tmp, "http://", 7) == 0) {
    serverSSL  = false;
    serverPort = 80;
    hostStart  = tmp + 7;
  } else {
    serverSSL  = true;
    serverPort = 443;
  }

  strlcpy(serverHost, hostStart, sizeof(serverHost));

  char* colon = strrchr(serverHost, ':');
  if (colon) {
    *colon = '\0';
    uint16_t p = (uint16_t)atoi(colon + 1);
    if (p > 0) serverPort = p;
  }
}

/** Monta uma URL absoluta "scheme://host[:port]path" a partir da config parseada. */
static void buildServerUrl(char* out, size_t outSize, const char* path) {
  uint16_t defaultPort = serverSSL ? 443 : 80;
  if (serverPort == defaultPort) {
    snprintf(out, outSize, "%s://%s%s", serverSSL ? "https" : "http", serverHost, path);
  } else {
    snprintf(out, outSize, "%s://%s:%d%s", serverSSL ? "https" : "http", serverHost, serverPort, path);
  }
}

/** HTTPClient helper: aplica cliente TLS inseguro em dev quando serverSSL. */
static void beginHttp(HTTPClient& http, const char* url) {
  if (serverSSL) {
    static WiFiClientSecure secureClient;
    secureClient.setInsecure();  // aceita qualquer cert (dev/ngrok). TODO: pin em prod.
    http.begin(secureClient, url);
  } else {
    http.begin(url);
  }
  http.setTimeout(15000);
}

/* ======================= WIFI ======================= */

static bool connectWiFi() {
  Serial.printf("[WIFI] Connecting to %s", cfg.wifiSsid.c_str());
  WiFi.begin(cfg.wifiSsid.c_str(), cfg.wifiPass.c_str());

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

/* ======================= AUTH (pareamento do device) ======================= */

/**
 * v4 — auth limpa e consistente (resolve a divergência da v1/v2):
 *   POST /auth/device
 *   Content-Type: application/json
 *   { "device_id": "robot-XXXXXX", "device_secret": "..." }
 *   -> 200 { "access_token": "<JWT>", "token_type": "bearer" }
 */
static bool authenticate() {
  char url[256];
  buildServerUrl(url, sizeof(url), "/auth/device");
  Serial.printf("[AUTH] POST %s (device=%s)\n", url, deviceId);

  HTTPClient http;
  beginHttp(http, url);
  http.addHeader("Content-Type", "application/json");

  JsonDocument reqDoc;
  reqDoc["device_id"]     = deviceId;
  reqDoc["device_secret"] = BOOT_DEVICE_SECRET;
  String body;
  serializeJson(reqDoc, body);

  int code = http.POST(body);
  Serial.printf("[AUTH] Response code: %d\n", code);

  if (code == 200) {
    String response = http.getString();
    JsonDocument doc;
    DeserializationError err = deserializeJson(doc, response);
    if (err) {
      Serial.printf("[AUTH] JSON parse error: %s\n", err.c_str());
      http.end();
      return false;
    }
    const char* token = doc["access_token"];
    if (token) {
      strncpy(jwtToken, token, sizeof(jwtToken) - 1);
      jwtToken[sizeof(jwtToken) - 1] = '\0';
      Serial.printf("[AUTH] Token acquired (%d chars)\n", (int)strlen(jwtToken));
      http.end();
      return true;
    }
    Serial.println("[AUTH] No access_token in response");
  } else {
    String errBody = http.getString();
    Serial.printf("[AUTH] Error: %s\n", errBody.c_str());
  }

  http.end();
  return false;
}

/* ======================= CONFIG FETCH (no boot) ======================= */

/**
 * Aplica um objeto JSON de config no cfg (vindo do fetch REST OU do push WS).
 * Campos ausentes são mantidos. Retorna true se algo mudou.
 */
static bool applyConfigJson(JsonObjectConst obj) {
  bool changed = false;

  if (!obj["volume"].isNull()) {
    uint8_t v = obj["volume"].as<uint8_t>();
    if (v > VOLUME_MAX) v = VOLUME_MAX;
    if (v != cfg.volume) {
      cfg.volume = v;
      currentVolume = v;
      es8311_voice_volume_set(es8311Handle, currentVolume, NULL);
      changed = true;
    }
  }
  if (!obj["voice"].isNull())            { cfg.voice = obj["voice"].as<const char*>(); changed = true; }
  if (!obj["persona"].isNull())          { cfg.persona = obj["persona"].as<const char*>(); changed = true; }
  if (!obj["moderation_level"].isNull()) { cfg.moderationLevel = obj["moderation_level"].as<const char*>(); changed = true; }

  JsonObjectConst vad = obj["vad"];
  if (!vad.isNull()) {
    if (!vad["silence_ms"].isNull()) { cfg.vadSilenceMs = vad["silence_ms"].as<uint32_t>(); changed = true; }
    if (!vad["threshold"].isNull())  { cfg.vadThreshold = vad["threshold"].as<uint32_t>();  changed = true; }
  }

  // Reprovisionamento remoto de rede/servidor (opcional; efetivo no próximo boot)
  if (!obj["server_url"].isNull()) { cfg.serverUrl = obj["server_url"].as<const char*>(); changed = true; }
  if (!obj["wifi_ssid"].isNull())  { cfg.wifiSsid  = obj["wifi_ssid"].as<const char*>();  changed = true; }
  if (!obj["wifi_pass"].isNull())  { cfg.wifiPass  = obj["wifi_pass"].as<const char*>();  changed = true; }

  return changed;
}

/**
 * GET /devices/{device_id}/config  (Bearer JWT)
 *   -> 200 { volume, voice, persona, moderation_level, vad:{silence_ms,threshold}, ... }
 * Aplica e persiste. Não-fatal: se falhar, segue com a config em cache.
 */
static bool fetchDeviceConfig() {
  char path[96];
  snprintf(path, sizeof(path), "/devices/%s/config", deviceId);
  char url[256];
  buildServerUrl(url, sizeof(url), path);
  Serial.printf("[CFG] GET %s\n", url);

  HTTPClient http;
  beginHttp(http, url);
  http.addHeader("Authorization", String("Bearer ") + jwtToken);

  int code = http.GET();
  Serial.printf("[CFG] Response code: %d\n", code);

  if (code == 200) {
    String response = http.getString();
    JsonDocument doc;
    if (deserializeJson(doc, response) == DeserializationError::Ok) {
      if (applyConfigJson(doc.as<JsonObjectConst>())) {
        saveConfig();
      }
      Serial.println("[CFG] Remote config applied");
      http.end();
      return true;
    }
    Serial.println("[CFG] JSON parse error");
  } else {
    Serial.println("[CFG] Fetch failed, keeping cached config");
  }
  http.end();
  return false;
}

/* ======================= WEBSOCKET ======================= */

static void handleTextMessage(uint8_t* payload, size_t length) {
  if (length > 4096) {
    Serial.printf("[WS] Text message too large (%d bytes), ignoring\n", (int)length);
    return;
  }

  JsonDocument doc;
  DeserializationError err = deserializeJson(doc, payload, length);
  if (err) {
    Serial.printf("[WS] JSON parse error: %s\n", err.c_str());
    return;
  }

  const char* type = doc["type"];
  if (!type) {
    Serial.println("[WS] JSON missing 'type' field");
    return;
  }

  if (strcmp(type, "status") == 0) {
    const char* text = doc["text"] | "";
    Serial.printf("[WS] Status: %s\n", text);
  }
  else if (strcmp(type, "transcription") == 0) {
    const char* text = doc["text"] | "";
    Serial.printf("[WS] Transcription: %s\n", text);
  }
  else if (strcmp(type, "token") == 0) {
    const char* tok = doc["token"] | "";
    Serial.print(tok);
  }
  else if (strcmp(type, "response") == 0) {
    const char* text = doc["text"] | "";
    Serial.printf("\n[WS] Response: %s\n", text);
  }

  // --- v4: push de configuração ao vivo (para o app) ---
  else if (strcmp(type, "config") == 0) {
    Serial.println("[WS] Config push received");
    JsonObjectConst obj = doc.as<JsonObjectConst>();
    if (applyConfigJson(obj)) {
      saveConfig();
      Serial.println("[WS] Config push applied & saved");
    }
  }

  // --- Audio lifecycle ---
  else if (strcmp(type, "tts_start") == 0) {
    const char* text = doc["text"] | "";
    Serial.printf("\n[TTS] Speaking: %s\n", text);
    if (currentState != STATE_RESPONDING) {
      firstBinaryChunk = false;
      setState(STATE_RESPONDING);
    }
  }
  else if (strcmp(type, "tts_done") == 0) {
    Serial.println("[TTS] Sentence done");
  }

  // --- Cycle control ---
  else if (strcmp(type, "done") == 0) {
    Serial.println("[WS] Done — cycle complete");
    if (currentState == STATE_PROCESSING || currentState == STATE_RESPONDING) {
      wsDoneReceived = true;
    }
  }
  else if (strcmp(type, "error") == 0) {
    const char* text = doc["text"] | "unknown";
    Serial.printf("[WS] ERROR: %s\n", text);
    if (currentState == STATE_PROCESSING || currentState == STATE_RESPONDING) {
      wsDoneReceived = true;
    } else {
      Serial.println("[WS] (ignored — not in active session)");
    }
  }
  else if (strcmp(type, "page_image") == 0) {
    int vol = doc["volume"] | 0;
    int page = doc["page"] | 0;
    Serial.printf("[WS] Page image: Vol %d, Page %d\n", vol, page);
  }
  else {
    Serial.printf("[WS] Unknown type: %s\n", type);
  }
}

static void handleBinaryMessage(uint8_t* payload, size_t length) {
  if (length == 0) return;

  if (firstBinaryChunk) {
    firstBinaryChunk = false;
    if (currentState != STATE_RESPONDING) {
      setState(STATE_RESPONDING);
    }
  }

  size_t offset = 0;
  while (offset < length) {
    AudioBlock_t block;
    size_t toWrite = length - offset;
    if (toWrite > AUDIO_BLOCK_SIZE) toWrite = AUDIO_BLOCK_SIZE;

    memcpy(block.data, payload + offset, toWrite);
    block.len = (uint16_t)toWrite;

    if (xQueueSend(wsToSpkQueue, &block, pdMS_TO_TICKS(500)) != pdTRUE) {
      Serial.println("[WS] Speaker queue full after 500ms, dropping chunk");
    }

    offset += toWrite;
  }
}

static void webSocketEvent(WStype_t type, uint8_t* payload, size_t length) {
  switch (type) {
    case WStype_CONNECTED:
      Serial.printf("[WS] Connected to %s://%s:%d\n",
                    serverSSL ? "wss" : "ws", serverHost, serverPort);
      wsConnected = true;
      setState(STATE_IDLE);
      break;

    case WStype_DISCONNECTED:
      Serial.println("[WS] Disconnected");
      wsConnected = false;
      if (currentState != STATE_SETUP) {
        setState(STATE_SETUP);
      }
      break;

    case WStype_TEXT:
      handleTextMessage(payload, length);
      break;

    case WStype_BIN:
      handleBinaryMessage(payload, length);
      break;

    case WStype_ERROR:
      Serial.printf("[WS] Error: %.*s\n", (int)length, payload);
      break;

    case WStype_PING:
      Serial.println("[WS] Ping");
      break;

    case WStype_PONG:
      break;

    default:
      break;
  }
}

static void connectWebSocket() {
  // v4: envia device_id junto do token para o servidor rotear/config por device.
  char path[640];
  snprintf(path, sizeof(path), "/esp32/voice?token=%s&device_id=%s", jwtToken, deviceId);
  Serial.printf("[WS] Connecting to %s://%s:%d/esp32/voice?token=***&device_id=%s\n",
                serverSSL ? "wss" : "ws", serverHost, serverPort, deviceId);

  if (serverSSL) {
    webSocket.beginSSL(serverHost, serverPort, path);
  } else {
    webSocket.begin(serverHost, serverPort, path);
  }
  webSocket.onEvent(webSocketEvent);
  webSocket.setReconnectInterval(3000);
  webSocket.enableHeartbeat(60000, 30000, 3);
}

/* ======================= AUDIO INIT ======================= */

static bool initAudio() {
  Serial.println("[AUDIO] Initializing I2C bus...");
  Wire.begin(I2C_SDA_PIN, I2C_SCL_PIN);

  Serial.println("[AUDIO] Initializing TCA9555...");
  TCA9555PWR_Init(0xFE00);
  Set_EXIO(TCA9555_EXIO7, 1);
  Set_EXIO(EXIO_PA_EN, 1);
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

static void taskNetwork(void* param) {
  Serial.println("[TASK] Network started on core 0");

  for (;;) {
    webSocket.loop();

    if (recordingReady && wsConnected) {
      recordingReady = false;

      if (currentState != STATE_LISTENING) {
        Serial.println("[NET] Stale recordingReady, skipping");
        vTaskDelay(pdMS_TO_TICKS(5));
        continue;
      }

      size_t numSamples = recordSampleCount;
      if (numSamples == 0) {
        Serial.println("[NET] No samples recorded, skipping send");
        setState(STATE_IDLE);
        vTaskDelay(pdMS_TO_TICKS(5));
        continue;
      }

      size_t dataBytes = numSamples * sizeof(int16_t);
      size_t wavSize   = WAV_HEADER_SIZE + dataBytes;
      uint8_t* wavBuf  = (uint8_t*)heap_caps_malloc(wavSize, MALLOC_CAP_SPIRAM);

      if (!wavBuf) {
        Serial.printf("[NET] Failed to allocate WAV buffer (%d bytes)!\n", (int)wavSize);
        setState(STATE_IDLE);
        vTaskDelay(pdMS_TO_TICKS(5));
        continue;
      }

      writeWavHeader(wavBuf, I2S_SAMPLE_RATE, 16, 1, numSamples);
      memcpy(wavBuf + WAV_HEADER_SIZE, recordBuffer, dataBytes);

      Serial.printf("[NET] Sending WAV: %d samples, %d bytes total\n",
                    (int)numSamples, (int)wavSize);

      bool sent = webSocket.sendBIN(wavBuf, wavSize);
      heap_caps_free(wavBuf);

      if (sent) {
        Serial.println("[NET] WAV sent successfully");
        setState(STATE_PROCESSING);
      } else {
        Serial.println("[NET] WAV send FAILED");
        setState(STATE_IDLE);
      }
    }

    if (currentState == STATE_LISTENING) {
      if (millis() - listenStartMs > LISTEN_TIMEOUT_MS) {
        Serial.println("[TIMEOUT] Listening timed out");
        setState(STATE_IDLE);
      }
    }

    vTaskDelay(pdMS_TO_TICKS(5));
  }
}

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

      // VAD com limiares vindos da config remota (cfg.vad*)
      uint32_t rms = computeRMS(micChunk, monoSamples);
      unsigned long now = millis();
      unsigned long elapsed = now - listenStartMs;

      if (rms >= cfg.vadThreshold) {
        if (!voiceDetected) {
          voiceDetected = true;
          Serial.printf("[VAD] Voice detected (RMS=%lu)\n", (unsigned long)rms);
        }
        lastVoiceMs = now;
      } else {
        if (elapsed > VAD_GRACE_PERIOD_MS && voiceDetected) {
          unsigned long silenceMs = now - lastVoiceMs;
          if (silenceMs >= cfg.vadSilenceMs) {
            Serial.printf("[VAD] Silence for %lu ms -> stop (RMS=%lu, samples=%d)\n",
                          silenceMs, (unsigned long)rms, (int)recordSampleCount);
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

static void taskSpeaker(void* param) {
  Serial.println("[TASK] Speaker started on core 1");

  static int16_t stereoOut[AUDIO_BLOCK_SIZE];

  for (;;) {
    AudioBlock_t block;

    if (xQueueReceive(wsToSpkQueue, &block, pdMS_TO_TICKS(100)) == pdTRUE) {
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
      if (wsDoneReceived && uxQueueMessagesWaiting(wsToSpkQueue) == 0) {
        if (currentState == STATE_RESPONDING || currentState == STATE_PROCESSING) {
          Serial.println("[SPK] All audio played, done");
          wsDoneReceived = false;
          firstBinaryChunk = true;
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
  setAllLEDs(CRGB(255, 100, 0));  // laranja = "vivo, bootando!"

  Serial.begin(115200);
  delay(500);
  Serial.println("\n\n========================================");
  Serial.println("  Robot Voice Assistant v4 — Waveshare");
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

  // ====== STAGE 1: Config + memória (1 LED laranja) ======
  showBootStage(CRGB(255, 100, 0), 1);
  Serial.println("[BOOT] Stage 1/6: Loading config & allocating memory...");

  computeDeviceId();
  Serial.printf("[ID] Device ID: %s\n", deviceId);
  loadConfig();
  currentVolume = cfg.volume;

  recordBuffer = (int16_t*)heap_caps_malloc(MAX_RECORD_BYTES, MALLOC_CAP_SPIRAM);
  if (!recordBuffer) {
    Serial.println("[FATAL] Failed to allocate record buffer in PSRAM!");
    setAllLEDs(CRGB::Red);
    while (1) delay(1000);
  }
  Serial.printf("[MEM] Record buffer: %d bytes in PSRAM (max %d sec)\n",
                (int)MAX_RECORD_BYTES, MAX_RECORD_SECS);

  wsToSpkQueue = xQueueCreate(SPK_QUEUE_LEN, sizeof(AudioBlock_t));
  if (!wsToSpkQueue) {
    Serial.println("[FATAL] Failed to create speaker queue!");
    setAllLEDs(CRGB::Red);
    while (1) delay(1000);
  }

  // ====== STAGE 2: Audio hardware (2 LEDs azul) ======
  showBootStage(CRGB::Blue, 2);
  Serial.println("[BOOT] Stage 2/6: Initializing audio hardware...");

  if (!initAudio()) {
    Serial.println("[FATAL] Audio init failed!");
    setAllLEDs(CRGB::Red);
    while (1) { showErrorLEDs(3); delay(2000); }
  }

  // ====== STAGE 3: WiFi (3 LEDs ciano) ======
  showBootStage(CRGB::Cyan, 3);
  Serial.println("[BOOT] Stage 3/6: Connecting to WiFi...");

  parseServerUrl(cfg.serverUrl.c_str());
  Serial.printf("[CFG] Server: %s://%s:%d\n",
                serverSSL ? "https" : "http", serverHost, serverPort);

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

  // ====== STAGE 4: Auth por pareamento (4 LEDs amarelo) ======
  showBootStage(CRGB(255, 200, 0), 4);
  Serial.println("[BOOT] Stage 4/6: Authenticating (device pairing)...");

  {
    int authRetries = 0;
    while (!authenticate()) {
      authRetries++;
      Serial.printf("[AUTH] Retry %d/3...\n", authRetries);
      showErrorLEDs(2);
      if (authRetries >= 3) {
        Serial.println("[FATAL] Auth failed after 3 retries. Restarting...");
        for (int i = 0; i < 10; i++) {
          setAllLEDs(CRGB::Red); delay(100);
          setAllLEDs(CRGB::Black); delay(100);
        }
        ESP.restart();
      }
      showBootStage(CRGB(255, 200, 0), 4);
      delay(2000);
    }
  }

  // ====== STAGE 5: Config fetch (5 LEDs branco) ======
  showBootStage(CRGB::White, 5);
  Serial.println("[BOOT] Stage 5/6: Fetching device config...");
  fetchDeviceConfig();  // não-fatal: segue com cache se falhar
  es8311_voice_volume_set(es8311Handle, currentVolume, NULL);

  // ====== STAGE 6: WebSocket + Tasks (roxo → verde) ======
  showBootStage(CRGB::Purple, 5);
  Serial.println("[BOOT] Stage 6/6: Starting WebSocket & tasks...");

  connectWebSocket();

  attachInterrupt(digitalPinToInterrupt(BUTTON_PIN), buttonISR, CHANGE);

  xTaskCreatePinnedToCore(taskNetwork,    "net",  TASK_NET_STACK, NULL, TASK_NET_PRIO, &taskNetHandle, 0);
  xTaskCreatePinnedToCore(taskMicrophone, "mic",  TASK_MIC_STACK, NULL, TASK_MIC_PRIO, &taskMicHandle, 1);
  xTaskCreatePinnedToCore(taskSpeaker,    "spk",  TASK_SPK_STACK, NULL, TASK_SPK_PRIO, &taskSpkHandle, 1);
  xTaskCreatePinnedToCore(taskButtons,    "btn",  TASK_BTN_STACK, NULL, TASK_BTN_PRIO, NULL, 0);

  for (int i = 0; i < 3; i++) {
    setAllLEDs(CRGB::Green); delay(200);
    setAllLEDs(CRGB::Black); delay(150);
  }
  setAllLEDs(CRGB::Green);

  Serial.println("\n[SETUP] All systems initialized.");
  Serial.printf("[SETUP] Device %s waiting for WebSocket connection...\n\n", deviceId);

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
    Serial.printf("[MEM] Heap: %d | PSRAM: %d | SpkQ: %d/%d | State: %s | Vol: %d%%\n",
                  ESP.getFreeHeap(), ESP.getFreePsram(),
                  (int)uxQueueMessagesWaiting(wsToSpkQueue), SPK_QUEUE_LEN,
                  stateNames[currentState], currentVolume);
  }

  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("[WIFI] Connection lost, reconnecting...");
    connectWiFi();
    if (WiFi.status() == WL_CONNECTED) {
      authenticate();
      connectWebSocket();
    }
  }

  vTaskDelay(pdMS_TO_TICKS(10));
}
