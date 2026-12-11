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
 *    state.*        — máquina de estados (inclui PROVISIONING)
 *    config.*       — identidade robot-XXXXXX + config NVS + applyConfigJson
 *    net.*          — Wi-Fi, /auth/device, config-fetch, WebSocket de voz
 *    audio.*        — ES8311/ES7210/I2S, VAD, tasks de mic e alto-falante
 *    ui.*           — LEDs, botões, volume, deep sleep
 *    eyes.*         — os 2 LEDs "olhos" (PWM), sinalização visível fora da carcaça
 *    provisioning.* — SoftAP + captive portal (estado PROVISIONING)
 *    secrets.h      — bootstrap (copiar de secrets.h.example; gitignored)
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
#include "eyes.h"
#include "battery.h"
#include "provisioning.h"
#include "discovery.h"

/* ======================= FALHA FATAL ======================= */

/** Trava piscando vermelho. Usado só para falhas irrecuperáveis de hardware. */
static void fatal(const char* msg) {
  Serial.printf("[FATAL] %s\n", msg);
  for (;;) {
    showErrorLEDs(3);
    delay(2000);
  }
}

/* ======================= SETUP ======================= */

void setup() {
  uiInitLeds();
  setAllLEDs(CRGB(255, 100, 0));  // laranja = "vivo, bootando!"
  eyesInit();
  eyesFadeIn(500);                // os olhos "abrem" — no lugar do delay() do Serial
  eyesSet(EYE_DUTY_BOOT, EYE_DUTY_BOOT);

  Serial.begin(115200);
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

  // Os três gatilhos do PROVISIONING. runProvisioningPortal() nunca retorna: ou o
  // usuário salva a config pelo celular (e o device reinicia), ou o AP fica no ar.

  // Gatilho 3: long-press de 10 s no BOOT pediu o portal e reiniciou (ver ui.cpp).
  // Testado antes do Wi-Fi de propósito — o pedido vale mesmo com uma rede que
  // funciona, que é justamente o caso de "quero trocar de rede".
  if (consumeProvisioningRequest()) {
    runProvisioningPortal("long-press do botao BOOT");
  }

  // Gatilho 1: device novo, NVS ainda sem rede configurada.
  if (cfg.wifiSsid.isEmpty()) {
    runProvisioningPortal("NVS sem wifiSsid");
  }

  {
    int wifiRetries = 0;
    while (!connectWiFi()) {
      wifiRetries++;
      Serial.printf("[WIFI] Retry %d/5...\n", wifiRetries);
      showErrorLEDs(3);
      if (wifiRetries >= 5) {
        // Gatilho 2: N falhas seguidas. Antes da 1.1 isso reiniciava, o que com
        // credenciais erradas virava loop de reboot; agora cai no portal para o
        // usuário corrigir a rede.
        //
        // Escopo: aqui a config *de rede* já é tratada. O caso de "config nova
        // (voz/persona/volume) derrubou o device por N boots" é do item 1.2 e não
        // está coberto — este contador é só de falha de Wi-Fi, e zera a cada boot.
        runProvisioningPortal("5 falhas de Wi-Fi no boot");
      }
      showBootStage(CRGB::Cyan, 3);
      delay(2000);
    }
  }

  // Depois do Wi-Fi (o mDNS precisa de rede): "auto" ou host ".local" viram
  // http://<ip>:<porta> (item 2.7, T16). Uma URL comum passa sem mudança.
  parseServerUrl(resolveServerUrl(cfg.serverUrl).c_str());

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
        // Servidor inalcançável (IP trocou, servidor fora do ar) ou pareamento
        // recusado. Antes isto reiniciava, o que com o servidor fora virava loop
        // de reboot eterno — e como handleGPIO0Button() só roda no loop(), que
        // nunca é alcançado nesse loop, o long-press de 10 s pro portal ficava
        // impossível de acionar. Cai no portal como o gatilho 2 do Wi-Fi faz
        // (linha ~125), pra o usuário corrigir a URL do servidor pelo celular.
        runProvisioningPortal("3 falhas de auth no boot (servidor inalcancavel?)");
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
  batteryInit();          // antes do taskButtons, que é quem chama batteryTick()
  netStartTask();
  audioStartTasks();
  uiStartButtonTask();

  for (int i = 0; i < 3; i++) {
    setAllLEDs(CRGB::Green); eyesSet(EYE_DUTY_MAX, EYE_DUTY_MAX); delay(200);
    setAllLEDs(CRGB::Black); eyesSet(0, 0);                       delay(150);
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
