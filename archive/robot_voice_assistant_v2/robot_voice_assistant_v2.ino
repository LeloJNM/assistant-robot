        /**
        * ============================================================================
        *  Robot Voice Assistant v2 — Waveshare ESP32-S3-AUDIO-Board v1.1
        * ============================================================================
        *
        *  Thin-client de áudio em tempo real. Captura microfone via ES7210 ADC,
        *  acumula em buffer PSRAM, envia como WAV completo via WebSocket, e
        *  reproduz a resposta no alto-falante via ES8311 codec.
        *
        *  Board : Waveshare ESP32-S3-AUDIO-Board v1.1 (N16R8, Arduino Core 3.x)
        *  Audio : ES8311 (DAC/speaker) + ES7210 (ADC/mic) on shared I2S bus
        *  I/O   : TCA9555 GPIO expander (buttons + PA enable)
        *  LEDs  : 5x WS2812B RGB chain on GPIO38 (FastLED)
        *  Libs  : arduinoWebSockets, ArduinoJson v7, ESP_I2S, FastLED
        *
        *  Migrated from robot_voice_assistant.ino (INMP441 + MAX98357A version)
        * ============================================================================
        */

        #include <WiFi.h>
        #include <WiFiClientSecure.h>
        #include <HTTPClient.h>
        #include <ArduinoJson.h>
        #include <WebSocketsClient.h>
        #include "ESP_I2S.h"
        #include <math.h>
        #include <Wire.h>
        #include <FastLED.h>
        #include "esp_sleep.h"
        #include "driver/rtc_io.h"
        #include "es8311.h"
        #include "es7210.h"
        #include "TCA9555PWR.h"

        /* ======================= CONFIGURATION ======================= */

        // --- WiFi ---
        #define WIFI_SSID          "brisa-3729860"
        #define WIFI_PASSWORD      "qtexnykr"

        // --- Server (change this to your ngrok URL or local IP) ---
        // Examples:
        //   "http://192.168.0.3:8000"          -> local, no SSL
        //   "https://abc123.ngrok-free.app"     -> ngrok, SSL
        #define SERVER_URL         "http://192.168.0.6:8000"

        // --- Auth (fixed per device) ---
        #define AUTH_USERNAME      "aureliojr2002@gmail.com"
        #define AUTH_PASSWORD      "chuchu22"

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
        // Wake sources: GPIO0 (BOOT) or GPIO4 (external sleep button)
        #define WAKEUP_MASK  ((1ULL << GPIO_NUM_0) | (1ULL << GPIO_NUM_4))

        // --- Volume ---
        #define VOLUME_DEFAULT     70
        #define VOLUME_STEP        10
        #define VOLUME_MIN         0
        #define VOLUME_MAX         100

        // --- Audio buffer (PSRAM) ---
        #define MIC_CHUNK_SAMPLES  512                                      // samples per I2S read
        #define MIC_CHUNK_BYTES    (MIC_CHUNK_SAMPLES * sizeof(int16_t))    // 1024 bytes
        #define MIC_STEREO_BYTES   (MIC_CHUNK_BYTES * 2)                     // stereo read = 2x mono
        #define MAX_RECORD_SECS    15                                       // max recording seconds
        #define MAX_RECORD_SAMPLES (I2S_SAMPLE_RATE * MAX_RECORD_SECS)      // 240000 samples
        #define MAX_RECORD_BYTES   (MAX_RECORD_SAMPLES * sizeof(int16_t))   // 480000 bytes
        #define WAV_HEADER_SIZE    44

        // --- Speaker buffer ---
        #define AUDIO_BLOCK_SIZE   2048
        #define SPK_QUEUE_LEN      48    // ~96KB buffer — enough for a full sentence

        // --- Task config ---
        #define TASK_NET_STACK     8192
        #define TASK_MIC_STACK     8192
        #define TASK_SPK_STACK     8192   // doubled for mono→stereo conversion buffer
        #define TASK_BTN_STACK     4096   // button polling task
        #define TASK_NET_PRIO      4
        #define TASK_MIC_PRIO      3
        #define TASK_SPK_PRIO      5
        #define TASK_BTN_PRIO      3

        // --- Safety ---
        #define LISTEN_TIMEOUT_MS  30000

        // --- VAD (Voice Activity Detection) ---
        #define VAD_SILENCE_MS       1500   // ms of silence before auto-stop
        #define VAD_ENERGY_THRESHOLD 500    // RMS energy below this = silence
        #define VAD_GRACE_PERIOD_MS  800    // ignore silence for first N ms (beep echo)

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

        // WebSocket
        static WebSocketsClient webSocket;

        // FreeRTOS
        static QueueHandle_t wsToSpkQueue = NULL;   // network -> speaker task

        // Task handles
        static TaskHandle_t taskNetHandle = NULL;
        static TaskHandle_t taskMicHandle = NULL;
        static TaskHandle_t taskSpkHandle = NULL;

        // Auth token
        static char jwtToken[512] = {0};

        // Recording buffer in PSRAM
        static int16_t* recordBuffer = NULL;           // allocated in PSRAM at setup
        static volatile size_t recordSampleCount = 0;  // current sample count
        static volatile bool recordingReady = false;   // mic task signals: WAV ready to send
        static volatile bool micDone = false;          // mic task is done recording (only reset by button)

        // Flags
        static volatile bool wsDoneReceived   = false;
        static volatile bool wsConnected      = false;
        static volatile bool firstBinaryChunk = true;
        static volatile unsigned long listenStartMs = 0;

        // Button — PTT trigger flag (set by GPIO0 short-press, KEY2, EXIO12)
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

        // Parsed from SERVER_URL at startup
        static char    serverHost[128] = {0};
        static uint16_t serverPort     = 80;
        static bool    serverSSL       = false;

        /* ===================== AUDIO BLOCK STRUCT ===================== */

        typedef struct {
          uint8_t  data[AUDIO_BLOCK_SIZE];
          uint16_t len;
        } AudioBlock_t;

        /* ===================== WAV HEADER ===================== */

        /**
        * Escreve um header WAV padrão no início do buffer.
        * O buffer deve ter pelo menos WAV_HEADER_SIZE (44) bytes antes dos dados de áudio.
        */
        static void writeWavHeader(uint8_t* buf, uint32_t sampleRate, uint16_t bitsPerSample,
                                  uint16_t numChannels, uint32_t numSamples) {
          uint32_t dataSize  = numSamples * numChannels * (bitsPerSample / 8);
          uint32_t chunkSize = 36 + dataSize;
          uint32_t byteRate  = sampleRate * numChannels * (bitsPerSample / 8);
          uint16_t blockAlign = numChannels * (bitsPerSample / 8);

          // RIFF header
          memcpy(buf +  0, "RIFF", 4);
          memcpy(buf +  4, &chunkSize, 4);
          memcpy(buf +  8, "WAVE", 4);
          // fmt subchunk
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
          // data subchunk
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

        /**
         * Boot-stage LED indicator — call during setup() to show progress.
         * Each stage lights up LEDs in a distinct color so you know where
         * the boot process is even without a serial monitor.
         */
        static void showBootStage(CRGB color, int litCount = WS2812_COUNT) {
          for (int i = 0; i < WS2812_COUNT; i++) {
            leds[i] = (i < litCount) ? color : CRGB::Black;
          }
          FastLED.show();
        }

        /**
         * Error LED indicator — solid red blink pattern.
         * Blocks for the given duration so the user can see it.
         */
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

/**
 * Gracefully shut down peripherals and enter ESP32-S3 deep sleep.
 * Wake-up sources: GPIO0 (BOOT) or GPIO4 (external sleep btn) via ext1.
 * On wake, the chip resets and setup() runs again.
 */
static void enterDeepSleep() {
  Serial.println("[SLEEP] Entering deep sleep...");

  // Visual feedback: purple fade-out
  for (int b = 80; b >= 0; b -= 4) {
    FastLED.setBrightness(b);
    setAllLEDs(CRGB::Purple);
    delay(30);
  }
  setAllLEDs(CRGB::Black);

  // Disable speaker PA to save power
  Set_EXIO(EXIO_PA_EN, 0);

  // Disconnect network
  webSocket.disconnect();
  WiFi.disconnect(true);
  WiFi.mode(WIFI_OFF);

  // ESP32-S3 uses ext1 (ext0 not available on S3)
  // Wake when GPIO0 OR GPIO4 is pulled LOW (either button press).
  //
  // CRITICAL: the pinMode() INPUT_PULLUP is dropped once deep sleep starts.
  // The wake pins must be held HIGH by the RTC pull-ups, otherwise a pin with
  // no external pull-up (GPIO4 = bare button to GND) floats LOW and wakes the
  // chip the instant it sleeps. Enable RTC pull-up / disable pull-down on each.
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

/**
 * GPIO0 ISR — tracks press (FALLING) and release (RISING) for
 * long-press detection. Attached with CHANGE mode.
 */
static void IRAM_ATTR buttonISR() {
  unsigned long now = millis();
  if (now - lastButtonMs < DEBOUNCE_MS) return;
  lastButtonMs = now;

  if (digitalRead(BUTTON_PIN) == LOW) {
    // Button pressed down
    btnPressStartMs = now;
    btnIsHeld = true;
    btnWasReleased = false;
    btnLongPressHandled = false;
  } else {
    // Button released
    if (btnIsHeld) {
      btnIsHeld = false;
      btnWasReleased = true;
    }
  }
}

/**
 * Poll GPIO0 state each loop() tick:
 *  - Held >= 3s → enter deep sleep
 *  - Released before 3s → set buttonFlag (PTT)
 */
static void handleGPIO0Button() {
  // Long-press detection while button is physically held
  if (btnIsHeld && !btnLongPressHandled) {
    if (millis() - btnPressStartMs >= DEEP_SLEEP_LONG_PRESS_MS) {
      btnLongPressHandled = true;
      btnIsHeld = false;
      enterDeepSleep();  // never returns
    }
  }

  // Short-press: released before threshold
  if (btnWasReleased && !btnLongPressHandled) {
    btnWasReleased = false;
    buttonFlag = true;  // trigger PTT via handleButton()
  }
}

/**
 * Consume PTT trigger (set by GPIO0 short-press, KEY2, EXIO12)
 * and start the listening cycle.
 */
static void handleButton() {
  if (!buttonFlag) return;
  buttonFlag = false;

  if (currentState == STATE_IDLE && wsConnected) {
    Serial.println("[BTN] Click -> start listening");
    enqueueBeep();

    // Reset recording buffer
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
        * Parses SERVER_URL into serverHost, serverPort, serverSSL.
        * Accepted formats:
        *   https://example.com          -> host=example.com, port=443, ssl=true
        *   https://example.com:8443     -> host=example.com, port=8443, ssl=true
        *   http://192.168.0.3:8000      -> host=192.168.0.3, port=8000, ssl=false
        *   example.com:3000             -> host=example.com, port=3000, ssl=false
        *   example.com                  -> host=example.com, port=443, ssl=true (default)
        */
        static void parseServerUrl(const char* input) {
          char tmp[256];
          strlcpy(tmp, input, sizeof(tmp));

          // Trim trailing whitespace and slashes
          size_t len = strlen(tmp);
          while (len > 0 && (tmp[len - 1] == ' ' || tmp[len - 1] == '/')) {
            tmp[--len] = '\0';
          }

          const char* hostStart = tmp;

          // Detect and strip scheme
          if (strncmp(tmp, "https://", 8) == 0) {
            serverSSL  = true;
            serverPort = 443;
            hostStart  = tmp + 8;
          } else if (strncmp(tmp, "http://", 7) == 0) {
            serverSSL  = false;
            serverPort = 80;
            hostStart  = tmp + 7;
          } else {
            // No scheme — default to HTTPS
            serverSSL  = true;
            serverPort = 443;
          }

          // Copy host part
          strlcpy(serverHost, hostStart, sizeof(serverHost));

          // Extract port if present (last colon)
          char* colon = strrchr(serverHost, ':');
          if (colon) {
            *colon = '\0';
            uint16_t p = (uint16_t)atoi(colon + 1);
            if (p > 0) serverPort = p;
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

        /* ======================= AUTH ======================= */

        static bool authenticate() {
          char url[256];
          uint16_t defaultPort = serverSSL ? 443 : 80;
          if (serverPort == defaultPort) {
            snprintf(url, sizeof(url), "%s://%s/auth/login",
                     serverSSL ? "https" : "http", serverHost);
          } else {
            snprintf(url, sizeof(url), "%s://%s:%d/auth/login",
                     serverSSL ? "https" : "http", serverHost, serverPort);
          }
          Serial.printf("[AUTH] POST %s\n", url);

          HTTPClient http;

          if (serverSSL) {
            static WiFiClientSecure secureClient;
            secureClient.setInsecure();  // accept any certificate (fine for dev/ngrok)
            http.begin(secureClient, url);
          } else {
            http.begin(url);
          }

          http.addHeader("Content-Type", "application/x-www-form-urlencoded");
          http.setTimeout(15000);  // 15s timeout (TLS handshake can be slow)

          char body[256];
          snprintf(body, sizeof(body), "username=%s&password=%s", AUTH_USERNAME, AUTH_PASSWORD);

          int code = http.POST(body);
          Serial.printf("[AUTH] Response code: %d\n", code);

          if (code == 200) {
            String response = http.getString();
            Serial.printf("[AUTH] Body: %s\n", response.c_str());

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

          // --- Informational messages ---
          if (strcmp(type, "status") == 0) {
            const char* text = doc["text"] | "";
            Serial.printf("[WS] Status: %s\n", text);
          }
          else if (strcmp(type, "transcription") == 0) {
            const char* text = doc["text"] | "";
            Serial.printf("[WS] Transcription: %s\n", text);
          }
          else if (strcmp(type, "token") == 0) {
            // LLM token streaming — could display on LCD/TFT
            const char* tok = doc["token"] | "";
            Serial.print(tok);  // print tokens inline (no newline)
          }
          else if (strcmp(type, "response") == 0) {
            // Legacy: full response text (backward compat)
            const char* text = doc["text"] | "";
            Serial.printf("\n[WS] Response: %s\n", text);
          }

          // --- Audio lifecycle ---
          else if (strcmp(type, "tts_start") == 0) {
            // New sentence about to be spoken — transition to responding
            const char* text = doc["text"] | "";
            Serial.printf("\n[TTS] Speaking: %s\n", text);
            if (currentState != STATE_RESPONDING) {
              firstBinaryChunk = false;
              setState(STATE_RESPONDING);
            }
          }
          else if (strcmp(type, "tts_done") == 0) {
            // Current sentence audio finished — more may follow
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
              // 500ms backpressure: blocks until speaker drains a slot
              // Only drops if speaker is truly stuck (unlikely)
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
          char path[600];
          snprintf(path, sizeof(path), "/esp32/voice?token=%s", jwtToken);
          Serial.printf("[WS] Connecting to %s://%s:%d%s\n",
                        serverSSL ? "wss" : "ws", serverHost, serverPort, "/esp32/voice?token=***");

          if (serverSSL) {
            webSocket.beginSSL(serverHost, serverPort, path);
          } else {
            webSocket.begin(serverHost, serverPort, path);
          }
          webSocket.onEvent(webSocketEvent);
          webSocket.setReconnectInterval(3000);
          // TTS on CPU can take 30+ seconds for long responses — use very generous timeouts
          webSocket.enableHeartbeat(60000, 30000, 3);  // ping every 60s, timeout 30s, 3 retries
        }

        /* ======================= AUDIO INIT ======================= */

        static bool initAudio() {
          Serial.println("[AUDIO] Initializing I2C bus...");
          Wire.begin(I2C_SDA_PIN, I2C_SCL_PIN);

          // --- TCA9555 GPIO Expander ---
          Serial.println("[AUDIO] Initializing TCA9555...");
          TCA9555PWR_Init(0xFE00);  // EXIO15-9=INPUT, EXIO8-0=OUTPUT
          Set_EXIO(TCA9555_EXIO7, 1);  // Keep USB enabled (CRITICAL)
          Set_EXIO(EXIO_PA_EN, 1);     // Enable speaker PA
          delay(50);

          // --- ES8311 Codec (Speaker DAC) ---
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

          // --- ES7210 Mic ADC ---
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

          // --- Shared I2S Bus ---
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
        * Task de Rede / WebSocket — Core 0
        *
        * - Chama webSocket.loop()
        * - Quando recordingReady, constrói WAV e envia pelo WS
        */
        static void taskNetwork(void* param) {
          Serial.println("[TASK] Network started on core 0");

          for (;;) {
            webSocket.loop();

            // When mic task signals recording is ready, build WAV and send
            if (recordingReady && wsConnected) {
              recordingReady = false;

              // Only send if we're still in LISTENING (first send) — skip stale signals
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

              // Build WAV in-place: we reserved WAV_HEADER_SIZE bytes before the audio data
              // The recordBuffer starts at index 0 with audio data. We need a separate
              // WAV buffer: header + data. Allocate from PSRAM.
              size_t dataBytes = numSamples * sizeof(int16_t);
              size_t wavSize   = WAV_HEADER_SIZE + dataBytes;
              uint8_t* wavBuf  = (uint8_t*)heap_caps_malloc(wavSize, MALLOC_CAP_SPIRAM);

              if (!wavBuf) {
                Serial.printf("[NET] Failed to allocate WAV buffer (%d bytes)!\n", (int)wavSize);
                setState(STATE_IDLE);
                vTaskDelay(pdMS_TO_TICKS(5));
                continue;
              }

              // Write WAV header
              writeWavHeader(wavBuf, I2S_SAMPLE_RATE, 16, 1, numSamples);

              // Copy audio data after header
              memcpy(wavBuf + WAV_HEADER_SIZE, recordBuffer, dataBytes);

              Serial.printf("[NET] Sending WAV: %d samples, %d bytes total\n",
                            (int)numSamples, (int)wavSize);

              // Send as single binary WebSocket message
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

            // Check listen timeout (safety)
            if (currentState == STATE_LISTENING) {
              if (millis() - listenStartMs > LISTEN_TIMEOUT_MS) {
                Serial.println("[TIMEOUT] Listening timed out");
                setState(STATE_IDLE);
              }
            }

            vTaskDelay(pdMS_TO_TICKS(5));
          }
        }

        /**
        * Task I2S RX (Microfone) — Core 1
        *
        * Acumula samples no recordBuffer (PSRAM). Quando VAD detecta silêncio
        * de VAD_SILENCE_MS, sinaliza recordingReady para a task de rede.
        */
        static void taskMicrophone(void* param) {
          Serial.println("[TASK] Microphone started on core 1");

          int16_t stereoChunk[MIC_CHUNK_SAMPLES * 2]; // stereo buffer (2x)
          int16_t micChunk[MIC_CHUNK_SAMPLES];         // mono output after downmix

          for (;;) {
            if (currentState != STATE_LISTENING || micDone) {
              vTaskDelay(pdMS_TO_TICKS(50));
              continue;
            }

            // Read stereo from shared I2S bus (ES7210 TDM)
            size_t bytesRead = i2s.readBytes((char*)stereoChunk, MIC_STEREO_BYTES);

            if (bytesRead > 0) {
              size_t stereoSamples = bytesRead / sizeof(int16_t);
              size_t monoSamples = stereoSamples / 2;

              // Average L+R for better SNR (no extra power cost)
              for (size_t i = 0; i < monoSamples; i++) {
                int32_t avg = ((int32_t)stereoChunk[i * 2] + (int32_t)stereoChunk[i * 2 + 1]) / 2;
                micChunk[i] = (int16_t)avg;
              }

              // --- Accumulate into PSRAM buffer ---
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

              // --- VAD: detect silence ---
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
                // Only check silence after grace period and if voice was detected
                if (elapsed > VAD_GRACE_PERIOD_MS && voiceDetected) {
                  unsigned long silenceMs = now - lastVoiceMs;
                  if (silenceMs >= VAD_SILENCE_MS) {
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

        /**
        * Task I2S TX (Speaker) — Core 1
        */
        static void taskSpeaker(void* param) {
          Serial.println("[TASK] Speaker started on core 1");

          // Persistent stereo output buffer (mono→stereo expansion)
          static int16_t stereoOut[AUDIO_BLOCK_SIZE]; // enough for double the mono data

          for (;;) {
            AudioBlock_t block;

            if (xQueueReceive(wsToSpkQueue, &block, pdMS_TO_TICKS(100)) == pdTRUE) {
              int16_t* mono = (int16_t*)block.data;
              size_t monoSamples = block.len / sizeof(int16_t);

              // Expand mono to stereo (ES8311 expects stereo on shared bus)
              for (size_t i = 0; i < monoSamples; i++) {
                stereoOut[i * 2]     = mono[i]; // L
                stereoOut[i * 2 + 1] = mono[i]; // R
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
              // Queue empty — check if done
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
            // KEY1 → Volume UP
            if (Read_EXIO(EXIO_KEY1) == 0) {
              vTaskDelay(pdMS_TO_TICKS(10));  // debounce
              if (Read_EXIO(EXIO_KEY1) == 0) {
                adjustVolume(+VOLUME_STEP);
                while (Read_EXIO(EXIO_KEY1) == 0) vTaskDelay(pdMS_TO_TICKS(50));
              }
            }

            // KEY2 → Start listening (same as BOOT button)
            if (Read_EXIO(EXIO_KEY2) == 0) {
              vTaskDelay(pdMS_TO_TICKS(10));
              if (Read_EXIO(EXIO_KEY2) == 0) {
                buttonFlag = true;
                while (Read_EXIO(EXIO_KEY2) == 0) vTaskDelay(pdMS_TO_TICKS(50));
              }
            }

            // KEY3 → Volume DOWN
            if (Read_EXIO(EXIO_KEY3) == 0) {
              vTaskDelay(pdMS_TO_TICKS(10));
              if (Read_EXIO(EXIO_KEY3) == 0) {
                adjustVolume(-VOLUME_STEP);
                while (Read_EXIO(EXIO_KEY3) == 0) vTaskDelay(pdMS_TO_TICKS(50));
              }
            }

            // IO3 → External Push-to-Talk button (direct GPIO)
            if (digitalRead(EXT_PTT_PIN) == LOW) {
              vTaskDelay(pdMS_TO_TICKS(10));  // debounce
              if (digitalRead(EXT_PTT_PIN) == LOW) {
                buttonFlag = true;
                while (digitalRead(EXT_PTT_PIN) == LOW) vTaskDelay(pdMS_TO_TICKS(50));
              }
            }

            // IO4 → External Deep Sleep button (direct GPIO)
            if (digitalRead(EXT_SLEEP_PIN) == LOW) {
              vTaskDelay(pdMS_TO_TICKS(10));  // debounce
              if (digitalRead(EXT_SLEEP_PIN) == LOW) {
                Serial.println("[BTN] IO4 sleep button -> DEEP SLEEP");
                // Wait for button release before sleeping
                while (digitalRead(EXT_SLEEP_PIN) == LOW) vTaskDelay(pdMS_TO_TICKS(50));
                enterDeepSleep();  // never returns
              }
            }

            vTaskDelay(pdMS_TO_TICKS(50));
          }
        }

        /* ======================= SETUP ======================= */

        void setup() {
          // ====== IMMEDIATE LED INIT — first thing, before anything else ======
          // This ensures the user sees light the moment the board powers on,
          // whether running on battery or USB. No serial dependency.
          FastLED.addLeds<WS2812B, WS2812_PIN, RGB>(leds, WS2812_COUNT)
                 .setCorrection(TypicalLEDStrip);
          FastLED.setBrightness(80);
          setAllLEDs(CRGB(255, 100, 0));  // BRIGHT ORANGE = "I'm alive, booting!"

          // Serial is optional — works with or without USB connected
          Serial.begin(115200);
          delay(500);  // reduced from 1000ms — just enough for serial to stabilize
          Serial.println("\n\n========================================");
          Serial.println("  Robot Voice Assistant v2 — Waveshare");
          Serial.println("========================================\n");

          // Detect wake-up reason (informational)
          esp_sleep_wakeup_cause_t wakeReason = esp_sleep_get_wakeup_cause();
          if (wakeReason == ESP_SLEEP_WAKEUP_EXT1) {
            Serial.println("[BOOT] Woke from deep sleep via button!");
          } else {
            Serial.println("[BOOT] Normal power-on boot");
          }

          // --- Buttons (direct GPIO, active LOW) ---
          pinMode(BUTTON_PIN, INPUT_PULLUP);   // GPIO0 — BOOT (PTT + long-press sleep)
          pinMode(EXT_PTT_PIN, INPUT_PULLUP);   // IO3  — External PTT
          pinMode(EXT_SLEEP_PIN, INPUT_PULLUP); // IO4  — External sleep + wake

          setState(STATE_SETUP);

          // ====== STAGE 1: Memory allocation (1 LED orange) ======
          showBootStage(CRGB(255, 100, 0), 1);
          Serial.println("[BOOT] Stage 1/5: Allocating memory...");

          recordBuffer = (int16_t*)heap_caps_malloc(MAX_RECORD_BYTES, MALLOC_CAP_SPIRAM);
          if (!recordBuffer) {
            Serial.println("[FATAL] Failed to allocate record buffer in PSRAM!");
            setAllLEDs(CRGB::Red);  // SOLID RED = fatal error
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
          Serial.printf("[QUEUE] wsToSpk: %d slots, AudioBlock: %d bytes\n",
                        SPK_QUEUE_LEN, (int)sizeof(AudioBlock_t));

          // ====== STAGE 2: Audio hardware init (2 LEDs blue) ======
          showBootStage(CRGB::Blue, 2);
          Serial.println("[BOOT] Stage 2/5: Initializing audio hardware...");

          if (!initAudio()) {
            Serial.println("[FATAL] Audio init failed!");
            setAllLEDs(CRGB::Red);
            while (1) { showErrorLEDs(3); delay(2000); }  // blink red forever
          }

          // ====== STAGE 3: WiFi connection (3 LEDs cyan) ======
          showBootStage(CRGB::Cyan, 3);
          Serial.println("[BOOT] Stage 3/5: Connecting to WiFi...");

          parseServerUrl(SERVER_URL);
          Serial.printf("[CFG] Server: %s://%s:%d\n",
                        serverSSL ? "https" : "http", serverHost, serverPort);

          // Retry WiFi with visible LED feedback (no silent reboot!)
          {
            int wifiRetries = 0;
            while (!connectWiFi()) {
              wifiRetries++;
              Serial.printf("[WIFI] Retry %d/5...\n", wifiRetries);
              showErrorLEDs(3);  // blink red 3x to show failure
              if (wifiRetries >= 5) {
                Serial.println("[FATAL] WiFi failed after 5 retries. Restarting...");
                // Fast red pulse before restart so user sees something
                for (int i = 0; i < 10; i++) {
                  setAllLEDs(CRGB::Red); delay(100);
                  setAllLEDs(CRGB::Black); delay(100);
                }
                ESP.restart();
              }
              showBootStage(CRGB::Cyan, 3);  // back to cyan for retry
              delay(2000);
            }
          }

          // ====== STAGE 4: Authentication (4 LEDs yellow) ======
          showBootStage(CRGB(255, 200, 0), 4);
          Serial.println("[BOOT] Stage 4/5: Authenticating...");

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

          // ====== STAGE 5: WebSocket + Tasks (5 LEDs purple → green) ======
          showBootStage(CRGB::Purple, 5);
          Serial.println("[BOOT] Stage 5/5: Starting WebSocket & tasks...");

          connectWebSocket();

          // --- BOOT button interrupt ---
          attachInterrupt(digitalPinToInterrupt(BUTTON_PIN), buttonISR, CHANGE);

          // --- FreeRTOS Tasks ---
          xTaskCreatePinnedToCore(taskNetwork,    "net",  TASK_NET_STACK, NULL, TASK_NET_PRIO, &taskNetHandle, 0);
          xTaskCreatePinnedToCore(taskMicrophone, "mic",  TASK_MIC_STACK, NULL, TASK_MIC_PRIO, &taskMicHandle, 1);
          xTaskCreatePinnedToCore(taskSpeaker,    "spk",  TASK_SPK_STACK, NULL, TASK_SPK_PRIO, &taskSpkHandle, 1);
          xTaskCreatePinnedToCore(taskButtons,    "btn",  TASK_BTN_STACK, NULL, TASK_BTN_PRIO, NULL, 0);

          // ====== BOOT COMPLETE — flash green to celebrate ======
          for (int i = 0; i < 3; i++) {
            setAllLEDs(CRGB::Green); delay(200);
            setAllLEDs(CRGB::Black); delay(150);
          }
          setAllLEDs(CRGB::Green);  // solid green while waiting for WS

          Serial.println("\n[SETUP] All systems initialized.");
          Serial.println("[SETUP] Waiting for WebSocket connection...\n");

          Serial.printf("[MEM] Free heap: %d bytes | PSRAM: %d bytes\n",
                        ESP.getFreeHeap(), ESP.getFreePsram());
        }

        /* ======================= LOOP ======================= */

        void loop() {
          updateLEDs();
          handleGPIO0Button();  // long-press detection + short-press → PTT flag
          handleButton();       // consume PTT flag from any source

          // Periodic heap monitoring
          static unsigned long lastHeapLog = 0;
          if (millis() - lastHeapLog > 10000) {
            lastHeapLog = millis();
            Serial.printf("[MEM] Heap: %d | PSRAM: %d | SpkQ: %d/%d | State: %s | Vol: %d%%\n",
                          ESP.getFreeHeap(), ESP.getFreePsram(),
                          (int)uxQueueMessagesWaiting(wsToSpkQueue), SPK_QUEUE_LEN,
                          stateNames[currentState], currentVolume);
          }

          // WiFi reconnection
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
