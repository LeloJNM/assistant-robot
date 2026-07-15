/**
 * ============================================================================
 *  Robot Voice Assistant v5 — Waveshare ESP32-S3-AUDIO-Board v1.1
 * ============================================================================
 *
 *  Thin-client de áudio do robô tutor. Captura o microfone via ES7210, acumula
 *  em PSRAM, corta a fala com VAD local, envia o WAV completo por WebSocket e
 *  toca a resposta (PCM16 16 kHz, frase a frase) no ES8311. Todo o pipeline
 *  (STT → moderação → contexto → LLM → TTS) roda no servidor.
 *
 *  Camada de aplicação reescrita do zero contra o contrato atual de `server/`
 *  (não é uma cópia do v4). Drivers de hardware portados verbatim do v4.
 *
 *  Organização (o Arduino compila todo .cpp desta pasta):
 *    pins.h     — pinagem e constantes de hardware
 *    state.*    — máquina de estados (inclui PROVISIONING, reservado p/ 1.1)
 *    config.*   — identidade robot-XXXXXX + config NVS + applyConfigJson
 *    net.*      — Wi-Fi, /auth/device, config-fetch, WebSocket de voz
 *    audio.*    — ES8311/ES7210/I2S, VAD, tasks de mic e alto-falante
 *    ui.*       — LEDs, botões, volume, deep sleep
 *    secrets.h  — bootstrap (copiar de secrets.h.example; gitignored)
 *
 *  Board : Waveshare ESP32-S3-AUDIO-Board v1.1 (N16R8, Arduino Core 3.x)
 *  Libs  : arduinoWebSockets, ArduinoJson v7, ESP_I2S, FastLED, Preferences
 * ============================================================================
 */

#include <Arduino.h>
#include <WiFi.h>
#include "esp_sleep.h"

#include "pins.h"
#include "state.h"
#include "config.h"
#include "net.h"
#include "audio.h"
#include "ui.h"

/* ======================= FALHA FATAL ======================= */

/** Trava piscando vermelho. Usado só para falhas irrecuperáveis de hardware. */
static void fatal(const char* msg) {
  Serial.printf("[FATAL] %s\n", msg);
  for (;;) {
    showErrorLEDs(3);
    delay(2000);
  }
}

/* ======================= PROVISIONING (reservado — checklist 1.1) ======================= */

/**
 * Ponto de entrada do estado PROVISIONING.
 *
 * TODO(1.1): implementar o corpo — SoftAP "Robot-XXXXXX" + DNSServer (captive
 * portal) + WebServer servindo a página de setup (scan de redes, senha, URL do
 * servidor); ao salvar, persistir em NVS (cfg.wifiSsid/wifiPass/serverUrl +
 * saveConfig()) e reiniciar. Provavelmente em provisioning.h/.cpp, chamado daqui.
 *
 * Os três gatilhos previstos no checklist já têm seus lugares marcados:
 *   1. NVS sem wifiSsid        — abaixo, no Stage 3 do setup()
 *   2. N falhas de boot        — abaixo, no retry de Wi-Fi do Stage 3
 *   3. long-press dedicado     — em ui.cpp, handleGPIO0Button()
 *
 * Hoje é deliberadamente um no-op que só loga e devolve o controle: entrar em
 * STATE_PROVISIONING sem corpo deixaria o device parado num estado sem saída.
 * Enquanto 1.1 não existe, o boot segue com as credenciais de secrets.h.
 */
static void enterProvisioning(const char* reason) {
  Serial.printf("[PROV] Provisioning requested (%s)\n", reason);
  Serial.println("[PROV] NOT IMPLEMENTED YET (checklist 1.1) — seguindo com o bootstrap de secrets.h");
  // setState(STATE_PROVISIONING);
  // runProvisioningPortal();   // não retorna: salva e reinicia
}

/* ======================= SETUP ======================= */

void setup() {
  uiInitLeds();
  setAllLEDs(CRGB(255, 100, 0));  // laranja = "vivo, bootando!"

  Serial.begin(115200);
  delay(500);
  Serial.println("\n\n========================================");
  Serial.println("  Robot Voice Assistant v5 — Waveshare");
  Serial.println("========================================\n");

  if (esp_sleep_get_wakeup_cause() == ESP_SLEEP_WAKEUP_EXT1) {
    Serial.println("[BOOT] Woke from deep sleep via button!");
  } else {
    Serial.println("[BOOT] Normal power-on boot");
  }

  uiInitButtons();
  setState(STATE_SETUP);

  /* ====== STAGE 1: Config + memória (1 LED laranja) ====== */
  showBootStage(CRGB(255, 100, 0), 1);
  Serial.println("[BOOT] Stage 1/6: Loading config & allocating memory...");

  computeDeviceId();
  Serial.printf("[ID] Device ID: %s\n", deviceId);
  loadConfig();

  if (!audioAllocBuffers()) fatal("Memory allocation failed");

  /* ====== STAGE 2: Hardware de áudio (2 LEDs azul) ====== */
  showBootStage(CRGB::Blue, 2);
  Serial.println("[BOOT] Stage 2/6: Initializing audio hardware...");

  if (!audioInit()) fatal("Audio init failed");

  /* ====== STAGE 3: Wi-Fi (3 LEDs ciano) ====== */
  showBootStage(CRGB::Cyan, 3);
  Serial.println("[BOOT] Stage 3/6: Connecting to WiFi...");

  parseServerUrl(cfg.serverUrl.c_str());

  // Gatilho 1 do PROVISIONING: device novo, NVS ainda sem rede configurada.
  if (cfg.wifiSsid.isEmpty()) {
    enterProvisioning("NVS sem wifiSsid");
  }

  {
    int wifiRetries = 0;
    while (!connectWiFi()) {
      wifiRetries++;
      Serial.printf("[WIFI] Retry %d/5...\n", wifiRetries);
      showErrorLEDs(3);
      if (wifiRetries >= 5) {
        // Gatilho 2 do PROVISIONING: N falhas seguidas. Enquanto 1.1 não existe,
        // reiniciamos — o que com credenciais erradas vira um loop de reboot
        // (exatamente o que 1.1/1.2 vêm resolver).
        enterProvisioning("5 falhas de Wi-Fi no boot");
        Serial.println("[FATAL] WiFi failed after 5 retries. Restarting...");
        ESP.restart();
      }
      showBootStage(CRGB::Cyan, 3);
      delay(2000);
    }
  }

  /* ====== STAGE 4: Pareamento (4 LEDs amarelo) ====== */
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
        ESP.restart();
      }
      showBootStage(CRGB(255, 200, 0), 4);
      delay(2000);
    }
  }

  /* ====== STAGE 5: Config fetch (5 LEDs branco) ====== */
  showBootStage(CRGB::White, 5);
  Serial.println("[BOOT] Stage 5/6: Fetching device config...");
  fetchDeviceConfig();  // não-fatal: segue com o cache do NVS se falhar

  /* ====== STAGE 6: WebSocket + tasks (roxo → verde) ====== */
  showBootStage(CRGB::Purple, 5);
  Serial.println("[BOOT] Stage 6/6: Starting WebSocket & tasks...");

  connectWebSocket();
  netStartTask();
  audioStartTasks();
  uiStartButtonTask();

  for (int i = 0; i < 3; i++) {
    setAllLEDs(CRGB::Green); delay(200);
    setAllLEDs(CRGB::Black); delay(150);
  }
  setAllLEDs(CRGB::Green);

  Serial.println("\n[SETUP] All systems initialized.");
  Serial.printf("[SETUP] Device %s waiting for WebSocket connection...\n", deviceId);
  Serial.printf("[MEM] Free heap: %d bytes | PSRAM: %d bytes\n\n",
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
                  (int)audioSpeakerQueueDepth(), SPK_QUEUE_LEN,
                  stateName(currentState), cfg.volume);
  }

  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("[WIFI] Connection lost, reconnecting...");
    if (connectWiFi()) {
      // Reautentica: o WS reconecta sozinho a cada 3 s, mas com o token antigo
      // na URL — se ele tiver vencido o servidor fecha com 1008 num loop. Um
      // token novo + reconnect explícito quebra esse ciclo.
      if (authenticate()) {
        connectWebSocket();
      }
    }
  }

  vTaskDelay(pdMS_TO_TICKS(10));
}
