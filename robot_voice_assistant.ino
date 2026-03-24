        /**
        * ============================================================================
        *  Robot Voice Assistant — ESP32-S3 Firmware
        * ============================================================================
        *
        *  Thin-client de áudio em tempo real. Captura microfone INMP441, acumula
        *  em buffer PSRAM, envia como WAV completo via WebSocket, e reproduz a
        *  resposta no alto-falante MAX98357A.
        *
        *  Board : ESP32-S3 DevKit N8R16 (Arduino Core 3.x)
        *  Libs  : arduinoWebSockets (Markus Sattler), ArduinoJson v7, ESP_I2S.h,
        *          WiFiManager (tzapu), LittleFS
        *
        *  Referência I2S: DAZI-AI (github.com/zenhall/DAZI-AI)
        * ============================================================================
        */

        #include <WiFi.h>
        #include <WiFiClientSecure.h>
        #include <WiFiManager.h>
        #include <LittleFS.h>
        #include <HTTPClient.h>
        #include <ArduinoJson.h>
        #include <WebSocketsClient.h>
        #include "ESP_I2S.h"
        #include <math.h>

        /* ======================= CONFIGURATION ======================= */

        // --- Auth (fixed per device) ---
        #define AUTH_USERNAME      "aureliojr2002@gmail.com"
        #define AUTH_PASSWORD      "chuchu22"

        // --- Config persistence ---
        #define CONFIG_FILE        "/config.json"
        #define CONFIG_LONG_PRESS_MS  15000   // 15 seconds to trigger config portal
        #define CONFIG_AP_NAME     "WiFiDoTeco"

        // --- I2S RX (Microphone INMP441) ---
        #define MIC_SCK_PIN        4
        #define MIC_WS_PIN         5
        #define MIC_SD_PIN         6
        #define MIC_SAMPLE_RATE    16000
        #define MIC_BIT_WIDTH      I2S_DATA_BIT_WIDTH_16BIT
        #define MIC_SLOT_MODE      I2S_SLOT_MODE_MONO
        #define MIC_SLOT_MASK      I2S_STD_SLOT_LEFT

        // --- I2S TX (Speaker MAX98357A) ---
        #define SPK_BCLK_PIN       15
        #define SPK_LRC_PIN        14
        #define SPK_DIN_PIN        16
        #define SPK_SAMPLE_RATE    16000
        #define SPK_BIT_WIDTH      I2S_DATA_BIT_WIDTH_16BIT
        #define SPK_SLOT_MODE      I2S_SLOT_MODE_MONO

        // --- LEDs (paired: two of each color) ---
        #define LED_BLUE1_PIN      39   // Listening / Processing
        #define LED_BLUE2_PIN      40
        #define LED_GREEN1_PIN     41   // Setup / Idle / Responding
        #define LED_GREEN2_PIN     42

        // --- Button ---
        #define BUTTON_PIN         38
        #define DEBOUNCE_MS        80

        // --- Audio buffer (PSRAM) ---
        #define MIC_CHUNK_SAMPLES  512                                      // samples per I2S read
        #define MIC_CHUNK_BYTES    (MIC_CHUNK_SAMPLES * sizeof(int16_t))    // 1024 bytes
        #define MAX_RECORD_SECS    15                                       // max recording seconds
        #define MAX_RECORD_SAMPLES (MIC_SAMPLE_RATE * MAX_RECORD_SECS)      // 240000 samples
        #define MAX_RECORD_BYTES   (MAX_RECORD_SAMPLES * sizeof(int16_t))   // 480000 bytes
        #define WAV_HEADER_SIZE    44

        // --- Speaker buffer ---
        #define AUDIO_BLOCK_SIZE   2048
        #define SPK_QUEUE_LEN      48    // ~96KB buffer — enough for a full sentence

        // --- Task config ---
        #define TASK_NET_STACK     8192
        #define TASK_MIC_STACK     8192   // increased from 4096 to avoid stack overflow
        #define TASK_SPK_STACK     4096
        #define TASK_NET_PRIO      4
        #define TASK_MIC_PRIO      3
        #define TASK_SPK_PRIO      5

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

        // I2S instances
        static I2SClass i2sRx;   // Microphone
        static I2SClass i2sTx;   // Speaker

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

        // Button
        static volatile bool buttonFlag = false;
        static volatile unsigned long lastButtonMs = 0;

        // LED blink tracking
        static unsigned long lastBlinkMs = 0;
        static bool blinkState = false;

        // VAD state
        static volatile unsigned long lastVoiceMs = 0;
        static volatile bool voiceDetected = false;

        // Dynamic config (loaded from LittleFS, set via WiFiManager)
        static char cfgApiHost[128] = {0};
        static uint16_t cfgApiPort   = 443;
        static bool cfgApiSSL        = true;    // true = https/wss, false = http/ws
        static bool shouldSaveConfig = false;

        // Long-press config trigger
        static unsigned long buttonPressStart = 0;
        static bool          buttonHeld       = false;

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
          const int totalSamples = (SPK_SAMPLE_RATE * durationMs) / 1000;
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
              float t = (float)(sampleIdx + i) / (float)SPK_SAMPLE_RATE;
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

        /* ======================= LED MANAGEMENT ======================= */

        static void setBlue(bool on) {
          digitalWrite(LED_BLUE1_PIN, on ? HIGH : LOW);
          digitalWrite(LED_BLUE2_PIN, on ? HIGH : LOW);
        }

        static void setGreen(bool on) {
          digitalWrite(LED_GREEN1_PIN, on ? HIGH : LOW);
          digitalWrite(LED_GREEN2_PIN, on ? HIGH : LOW);
        }

        static void ledsOff() {
          setBlue(false);
          setGreen(false);
        }

        static void updateLEDs() {
          unsigned long now = millis();

          switch (currentState) {
            case STATE_SETUP:
              setBlue(false);
              if (now - lastBlinkMs >= 500) {
                lastBlinkMs = now;
                blinkState = !blinkState;
                setGreen(blinkState);
              }
              break;

            case STATE_IDLE:
              setBlue(false);
              setGreen(true);  // solid green = ready
              break;

            case STATE_LISTENING:
              setBlue(true);
              setGreen(false);
              break;

            case STATE_PROCESSING:
              setGreen(false);
              if (now - lastBlinkMs >= 250) {
                lastBlinkMs = now;
                blinkState = !blinkState;
                setBlue(blinkState);
              }
              break;

            case STATE_RESPONDING:
              setBlue(false);
              setGreen(true);
              break;
          }
        }

        /* ======================= BUTTON HANDLING ======================= */

        static void IRAM_ATTR buttonISR() {
          unsigned long now = millis();
          if (now - lastButtonMs >= DEBOUNCE_MS) {
            lastButtonMs = now;
            buttonFlag = true;
          }
        }

        /**
        * Common helper: starts a new listening session.
        * Called by both button press and serial "ok" command.
        */
        static void startListening(const char* source) {
          if (currentState != STATE_IDLE || !wsConnected) return;

          Serial.printf("[%s] -> start listening\n", source);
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

        /**
        * Common helper: force-stops an active recording.
        * Called by serial "stop" command.
        */
        static void stopListening(const char* source) {
          if (currentState != STATE_LISTENING) return;

          Serial.printf("[%s] -> stop listening\n", source);
          micDone = true;
          recordingReady = true;  // signal network task to send whatever was recorded
        }

        static void handleButton() {
          if (!buttonFlag) return;
          buttonFlag = false;
          startListening("BTN");
        }

        /* ===================== SERIAL COMMAND HANDLING ===================== */

        static char serialCmdBuf[32];
        static uint8_t serialCmdLen = 0;

        /**
        * Reads serial input line-by-line.
        *   "ok"   -> start listening (same as button press)
        *   "stop" -> force-stop current recording
        */
        static void handleSerialCommand() {
          while (Serial.available()) {
            char c = (char)Serial.read();

            if (c == '\n' || c == '\r') {
              if (serialCmdLen == 0) continue;  // ignore empty lines

              serialCmdBuf[serialCmdLen] = '\0';

              // Trim and compare (case-insensitive)
              if (strcasecmp(serialCmdBuf, "ok") == 0) {
                startListening("SERIAL");
              } else if (strcasecmp(serialCmdBuf, "stop") == 0) {
                stopListening("SERIAL");
              } else {
                Serial.printf("[SERIAL] Unknown command: '%s'\n", serialCmdBuf);
                Serial.println("[SERIAL] Available commands: ok, stop");
              }

              serialCmdLen = 0;  // reset buffer
            } else {
              if (serialCmdLen < sizeof(serialCmdBuf) - 1) {
                serialCmdBuf[serialCmdLen++] = c;
              }
            }
          }
        }

        /* ======================= CONFIG (LittleFS) ======================= */

        static void loadConfig() {
          if (!LittleFS.begin(true)) {  // true = format on first use
            Serial.println("[FS] LittleFS mount failed");
            return;
          }
          if (!LittleFS.exists(CONFIG_FILE)) {
            Serial.println("[FS] No config file found");
            return;
          }
          File f = LittleFS.open(CONFIG_FILE, "r");
          if (!f) {
            Serial.println("[FS] Failed to open config file");
            return;
          }
          JsonDocument doc;
          if (deserializeJson(doc, f)) {
            Serial.println("[FS] Failed to parse config JSON");
            f.close();
            return;
          }
          f.close();
          strlcpy(cfgApiHost, doc["api_host"] | "", sizeof(cfgApiHost));
          cfgApiPort = doc["api_port"] | 443;
          cfgApiSSL  = doc["api_ssl"] | true;
          Serial.printf("[FS] Loaded config: host=%s port=%d ssl=%s\n",
                        cfgApiHost, cfgApiPort, cfgApiSSL ? "yes" : "no");
        }

        static void saveConfig() {
          JsonDocument doc;
          doc["api_host"] = cfgApiHost;
          doc["api_port"] = cfgApiPort;
          doc["api_ssl"]  = cfgApiSSL;
          File f = LittleFS.open(CONFIG_FILE, "w");
          if (!f) {
            Serial.println("[FS] Failed to open config for writing");
            return;
          }
          serializeJson(doc, f);
          f.close();
          Serial.println("[FS] Config saved");
        }

        /**
        * Parses a full URL or "host:port" into cfgApiHost + cfgApiPort + cfgApiSSL.
        * Accepted formats:
        *   https://example.com          -> host=example.com, port=443, ssl=true
        *   https://example.com:8443     -> host=example.com, port=8443, ssl=true
        *   http://example.com           -> host=example.com, port=80,  ssl=false
        *   http://example.com:3000      -> host=example.com, port=3000, ssl=false
        *   example.com:3000             -> host=example.com, port=3000, ssl=false
        *   example.com                  -> host=example.com, port=443,  ssl=true  (default)
        */
        static void parseApiUrl(const char* input) {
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
            cfgApiSSL  = true;
            cfgApiPort = 443;
            hostStart  = tmp + 8;
          } else if (strncmp(tmp, "http://", 7) == 0) {
            cfgApiSSL  = false;
            cfgApiPort = 80;
            hostStart  = tmp + 7;
          } else {
            // No scheme — default to HTTPS
            cfgApiSSL  = true;
            cfgApiPort = 443;
          }

          // Copy host part
          strlcpy(cfgApiHost, hostStart, sizeof(cfgApiHost));

          // Check for port after the host (last colon that's not inside brackets)
          char* colon = strrchr(cfgApiHost, ':');
          if (colon) {
            *colon = '\0';
            uint16_t p = (uint16_t)atoi(colon + 1);
            if (p > 0) cfgApiPort = p;
          }
        }

        /**
        * Opens the WiFiManager captive portal (blocking).
        * AP name: "RobotVoice-Setup". Timeout: 3 minutes.
        */
        static void startConfigPortal() {
          Serial.println("[CFG] Entering config portal...");

          // Build current value for the text field — show full URL
          char currentUrl[200] = {0};
          if (strlen(cfgApiHost) > 0) {
            uint16_t defaultPort = cfgApiSSL ? 443 : 80;
            if (cfgApiPort != defaultPort) {
              snprintf(currentUrl, sizeof(currentUrl), "%s://%s:%d",
                      cfgApiSSL ? "https" : "http", cfgApiHost, cfgApiPort);
            } else {
              snprintf(currentUrl, sizeof(currentUrl), "%s://%s",
                      cfgApiSSL ? "https" : "http", cfgApiHost);
            }
          }

          WiFiManager wm;
          WiFiManagerParameter apiParam("api_url", "API URL (e.g. https://example.ngrok-free.app)", currentUrl, 190);
          wm.addParameter(&apiParam);
          wm.setSaveParamsCallback([]() { shouldSaveConfig = true; });
          wm.setConfigPortalTimeout(180);  // 3 min timeout

          // Blocking — opens AP
          if (!wm.startConfigPortal(CONFIG_AP_NAME)) {
            Serial.println("[CFG] Portal timed out, restarting...");
            ESP.restart();
          }

          // Parse and save the new API URL
          parseApiUrl(apiParam.getValue());
          if (shouldSaveConfig) {
            saveConfig();
            shouldSaveConfig = false;
          }

          Serial.printf("[CFG] Config set: %s://%s:%d\n",
                      cfgApiSSL ? "https" : "http", cfgApiHost, cfgApiPort);
        }

        /* ============== LONG-PRESS CONFIG TRIGGER ============== */

        /**
        * Checks for a 15-second continuous button press.
        * While holding: blue LEDs blink rapidly.
        * After 15s: green LEDs confirm for 1s, then config portal opens.
        */
        static void handleLongPressConfig() {
          bool pressed = (digitalRead(BUTTON_PIN) == LOW);

          if (pressed && !buttonHeld) {
            // Button just pressed — start timer
            buttonHeld = true;
            buttonPressStart = millis();
          } else if (pressed && buttonHeld) {
            unsigned long held = millis() - buttonPressStart;

            // Visual feedback: blink blue rapidly while holding
            if ((millis() / 150) % 2) {
              setBlue(true);
            } else {
              setBlue(false);
            }

            if (held >= CONFIG_LONG_PRESS_MS) {
              // Confirmation: solid green for 1 second
              ledsOff();
              setGreen(true);
              delay(1000);
              ledsOff();

              // Enter config portal (blocking), then restart
              startConfigPortal();
              ESP.restart();
            }
          } else {
            // Button released before 15s
            if (buttonHeld) {
              buttonHeld = false;
              // Restore LED state based on current system state
              updateLEDs();
            }
          }
        }

        /* ======================= AUTH ======================= */

        static bool authenticate() {
          char url[256];
          uint16_t defaultPort = cfgApiSSL ? 443 : 80;
          if (cfgApiPort == defaultPort) {
            snprintf(url, sizeof(url), "%s://%s/auth/login",
                    cfgApiSSL ? "https" : "http", cfgApiHost);
          } else {
            snprintf(url, sizeof(url), "%s://%s:%d/auth/login",
                    cfgApiSSL ? "https" : "http", cfgApiHost, cfgApiPort);
          }
          Serial.printf("[AUTH] POST %s\n", url);

          HTTPClient http;

          if (cfgApiSSL) {
            // Use WiFiClientSecure for HTTPS — skip cert verification (fine for dev/ngrok)
            static WiFiClientSecure secureClient;
            secureClient.setInsecure();  // accept any certificate
            http.begin(secureClient, url);
          } else {
            http.begin(url);
          }

          http.addHeader("Content-Type", "application/x-www-form-urlencoded");
          http.setTimeout(15000);  // 15s timeout for HTTPS (TLS handshake takes longer)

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
                            cfgApiSSL ? "wss" : "ws", cfgApiHost, cfgApiPort);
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
                        cfgApiSSL ? "wss" : "ws", cfgApiHost, cfgApiPort, "/esp32/voice?token=***");

          if (cfgApiSSL) {
            webSocket.beginSSL(cfgApiHost, cfgApiPort, path);
          } else {
            webSocket.begin(cfgApiHost, cfgApiPort, path);
          }
          webSocket.onEvent(webSocketEvent);
          webSocket.setReconnectInterval(3000);
          // TTS on CPU can take 30+ seconds for long responses — use very generous timeouts
          webSocket.enableHeartbeat(60000, 30000, 3);  // ping every 60s, timeout 30s, 3 retries
        }

        /* ======================= I2S INIT ======================= */

        static bool initMicI2S() {
          Serial.println("[I2S] Initializing microphone (RX)...");
          i2sRx.setPins(MIC_SCK_PIN, MIC_WS_PIN, -1, MIC_SD_PIN);

          if (!i2sRx.begin(I2S_MODE_STD, MIC_SAMPLE_RATE, MIC_BIT_WIDTH, MIC_SLOT_MODE, MIC_SLOT_MASK)) {
            Serial.println("[I2S] Mic init FAILED!");
            return false;
          }
          Serial.println("[I2S] Mic ready (16kHz, 16-bit, mono-left)");
          return true;
        }

        static bool initSpeakerI2S() {
          Serial.println("[I2S] Initializing speaker (TX)...");
          i2sTx.setPins(SPK_BCLK_PIN, SPK_LRC_PIN, SPK_DIN_PIN, -1);

          if (!i2sTx.begin(I2S_MODE_STD, SPK_SAMPLE_RATE, SPK_BIT_WIDTH, SPK_SLOT_MODE)) {
            Serial.println("[I2S] Speaker init FAILED!");
            return false;
          }
          Serial.println("[I2S] Speaker ready (16kHz, 16-bit, mono)");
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
              writeWavHeader(wavBuf, MIC_SAMPLE_RATE, 16, 1, numSamples);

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

          int16_t micChunk[MIC_CHUNK_SAMPLES];  // 1 KB on stack — fine with 8 KB stack

          for (;;) {
            if (currentState != STATE_LISTENING || micDone) {
              vTaskDelay(pdMS_TO_TICKS(50));
              continue;
            }

            // Read from I2S mic
            size_t bytesRead = i2sRx.readBytes((char*)micChunk, MIC_CHUNK_BYTES);

            if (bytesRead > 0) {
              size_t samplesRead = bytesRead / sizeof(int16_t);

              // --- Accumulate into PSRAM buffer ---
              size_t spaceLeft = MAX_RECORD_SAMPLES - recordSampleCount;
              size_t toCopy = (samplesRead <= spaceLeft) ? samplesRead : spaceLeft;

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
              uint32_t rms = computeRMS(micChunk, samplesRead);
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
                    micDone = true;          // permanently stop reading
                    recordingReady = true;   // signal network task to send WAV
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

          for (;;) {
            AudioBlock_t block;

            if (xQueueReceive(wsToSpkQueue, &block, pdMS_TO_TICKS(100)) == pdTRUE) {
              size_t remaining = block.len;
              uint8_t* ptr = block.data;

              while (remaining > 0) {
                size_t w = i2sTx.write(ptr, remaining);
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

        /* ======================= SETUP ======================= */

        void setup() {
          Serial.begin(115200);
          delay(1000);
          Serial.println("\n\n========================================");
          Serial.println("  Robot Voice Assistant — ESP32-S3");
          Serial.println("========================================\n");

          // --- GPIOs ---
          pinMode(LED_BLUE1_PIN, OUTPUT);
          pinMode(LED_BLUE2_PIN, OUTPUT);
          pinMode(LED_GREEN1_PIN, OUTPUT);
          pinMode(LED_GREEN2_PIN, OUTPUT);
          pinMode(BUTTON_PIN, INPUT_PULLUP);
          ledsOff();

          setState(STATE_SETUP);

          // --- Allocate recording buffer in PSRAM ---
          recordBuffer = (int16_t*)heap_caps_malloc(MAX_RECORD_BYTES, MALLOC_CAP_SPIRAM);
          if (!recordBuffer) {
            Serial.println("[FATAL] Failed to allocate record buffer in PSRAM!");
            while (1) delay(1000);
          }
          Serial.printf("[MEM] Record buffer: %d bytes in PSRAM (max %d sec)\n",
                        (int)MAX_RECORD_BYTES, MAX_RECORD_SECS);

          // --- FreeRTOS Queue ---
          wsToSpkQueue = xQueueCreate(SPK_QUEUE_LEN, sizeof(AudioBlock_t));
          if (!wsToSpkQueue) {
            Serial.println("[FATAL] Failed to create speaker queue!");
            while (1) delay(1000);
          }
          Serial.printf("[QUEUE] wsToSpk: %d slots, AudioBlock: %d bytes\n",
                        SPK_QUEUE_LEN, (int)sizeof(AudioBlock_t));

          // --- I2S ---
          if (!initMicI2S()) {
            Serial.println("[FATAL] Mic I2S failed!");
            while (1) delay(1000);
          }
          if (!initSpeakerI2S()) {
            Serial.println("[FATAL] Speaker I2S failed!");
            while (1) delay(1000);
          }

          // --- Load saved config from LittleFS ---
          loadConfig();

          // --- WiFi via WiFiManager ---
          if (strlen(cfgApiHost) == 0) {
            // First boot or no config: force config portal
            Serial.println("[CFG] No API URL configured, opening portal...");
            startConfigPortal();
            ESP.restart();
          }

          {
            WiFiManager wm;
            wm.setConfigPortalTimeout(30);
            if (!wm.autoConnect(CONFIG_AP_NAME)) {
              Serial.println("[WIFI] Failed to connect. Restarting in 3s...");
              delay(3000);
              ESP.restart();
            }
          }
          Serial.printf("[WIFI] Connected! IP: %s\n", WiFi.localIP().toString().c_str());

          // --- Auth ---
          if (!authenticate()) {
            Serial.println("[FATAL] Auth failed! Restarting in 5s...");
            delay(5000);
            ESP.restart();
          }

          // --- WebSocket ---
          connectWebSocket();

          // --- Button interrupt ---
          attachInterrupt(digitalPinToInterrupt(BUTTON_PIN), buttonISR, FALLING);

          // --- FreeRTOS Tasks ---
          xTaskCreatePinnedToCore(taskNetwork,    "net",  TASK_NET_STACK, NULL, TASK_NET_PRIO, &taskNetHandle, 0);
          xTaskCreatePinnedToCore(taskMicrophone, "mic",  TASK_MIC_STACK, NULL, TASK_MIC_PRIO, &taskMicHandle, 1);
          xTaskCreatePinnedToCore(taskSpeaker,    "spk",  TASK_SPK_STACK, NULL, TASK_SPK_PRIO, &taskSpkHandle, 1);

          Serial.println("\n[SETUP] All systems initialized.");
          Serial.println("[SETUP] Waiting for WebSocket connection...\n");

          Serial.printf("[MEM] Free heap: %d bytes | PSRAM: %d bytes\n",
                        ESP.getFreeHeap(), ESP.getFreePsram());
        }

        /* ======================= LOOP ======================= */

        void loop() {
          handleLongPressConfig();  // check 15s long-press BEFORE normal button handling
          updateLEDs();
          handleButton();
          handleSerialCommand();    // serial commands: "ok" to start, "stop" to stop

          // Periodic heap monitoring
          static unsigned long lastHeapLog = 0;
          if (millis() - lastHeapLog > 10000) {
            lastHeapLog = millis();
            Serial.printf("[MEM] Heap: %d | PSRAM: %d | SpkQ: %d/%d | State: %s\n",
                          ESP.getFreeHeap(), ESP.getFreePsram(),
                          (int)uxQueueMessagesWaiting(wsToSpkQueue), SPK_QUEUE_LEN,
                          stateNames[currentState]);
          }

          // WiFi reconnection — restart cleanly so WiFiManager handles reconnect
          if (WiFi.status() != WL_CONNECTED) {
            Serial.println("[WIFI] Connection lost! Restarting in 3s...");
            setState(STATE_SETUP);
            delay(3000);
            ESP.restart();
          }

          vTaskDelay(pdMS_TO_TICKS(10));
        }
