#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <ArduinoJson.h>
#include <WebSocketsClient.h>
#include <lwip/dns.h>   // dns_setserver: força resolver IPv4 (rede entrega DNS só-IPv6)

#include "net.h"
#include "pins.h"
#include "state.h"
#include "config.h"
#include "audio.h"
#include "battery.h"
#include "secrets.h"   // BOOT_DEVICE_SECRET

/* ======================= GLOBAIS ======================= */

static WebSocketsClient webSocket;

volatile bool wsConnected    = false;
volatile bool wsDoneReceived = false;

static volatile bool firstBinaryChunk = true;
// Instrumentação do orçamento de latência (checklist 2.2): arma o log [LAT] do
// primeiro BINARY de cada turno. Só observação — não muda comportamento.
static volatile bool latFirstBinLogged = true;
static char jwtToken[512] = {0};

// Parseados a partir de cfg.serverUrl no boot.
static char     serverHost[128] = {0};
static uint16_t serverPort      = 80;
static bool     serverSSL       = false;

/* ======================= URL ======================= */

void parseServerUrl(const char* input) {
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
    // Sem esquema explícito: assume TLS (mais seguro que assumir texto puro).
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

void buildServerUrl(char* out, size_t outSize, const char* path) {
  uint16_t defaultPort = serverSSL ? 443 : 80;
  if (serverPort == defaultPort) {
    snprintf(out, outSize, "%s://%s%s", serverSSL ? "https" : "http", serverHost, path);
  } else {
    snprintf(out, outSize, "%s://%s:%d%s", serverSSL ? "https" : "http", serverHost, serverPort, path);
  }
}

/** Aplica um cliente TLS inseguro quando serverSSL (dev/ngrok). */
static void beginHttp(HTTPClient& http, const char* url) {
  if (serverSSL) {
    static WiFiClientSecure secureClient;
    secureClient.setInsecure();  // aceita qualquer cert. TODO: pinar em prod (dívida do ESTADO_E_ROADMAP).
    http.begin(secureClient, url);
  } else {
    http.begin(url);
  }
  http.setTimeout(15000);
}

/* ======================= WIFI ======================= */

bool connectWiFi() {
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

    // Algumas redes entregam via DHCP apenas DNS IPv6 (WiFi.dnsIP() -> IPv6), que
    // o resolver do ESP32 não consegue consultar: hostByName dá timeout e retorna
    // 0.0.0.0. Enquanto o robô só falava com IP de LAN isso não aparecia; ao
    // resolver um nome (ngrok/nuvem) trava. Forçamos resolvedores IPv4, mantendo o
    // DHCP: o gateway (forwarder do roteador, adapta a qualquer rede) e 8.8.8.8.
    IPAddress gw = WiFi.gatewayIP();
    ip_addr_t d0, d1;
    IP_ADDR4(&d0, gw[0], gw[1], gw[2], gw[3]);
    IP_ADDR4(&d1, 8, 8, 8, 8);
    dns_setserver(0, &d0);
    dns_setserver(1, &d1);
    Serial.printf("[WIFI] DNS IPv4 forcado: %s / 8.8.8.8\n", gw.toString().c_str());

    return true;
  }

  Serial.println("[WIFI] Connection FAILED!");
  return false;
}

/* ======================= AUTH ======================= */

bool authenticate() {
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

  if (code != 200) {
    // 401 aqui = pareamento inválido: ou o BOOT_DEVICE_SECRET não bate com o
    // DEVICE_SHARED_SECRET do servidor, ou este device_id já está cadastrado
    // com outro segredo.
    Serial.printf("[AUTH] Error: %s\n", http.getString().c_str());
    http.end();
    return false;
  }

  String response = http.getString();
  http.end();

  JsonDocument doc;
  DeserializationError err = deserializeJson(doc, response);
  if (err) {
    Serial.printf("[AUTH] JSON parse error: %s\n", err.c_str());
    return false;
  }

  const char* token = doc["access_token"];
  if (!token) {
    Serial.println("[AUTH] No access_token in response");
    return false;
  }

  strlcpy(jwtToken, token, sizeof(jwtToken));
  Serial.printf("[AUTH] Token acquired (%d chars)\n", (int)strlen(jwtToken));
  return true;
}

/* ======================= CONFIG FETCH ======================= */

bool fetchDeviceConfig() {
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

  if (code != 200) {
    Serial.println("[CFG] Fetch failed, keeping cached config");
    http.end();
    return false;
  }

  String response = http.getString();
  http.end();

  JsonDocument doc;
  if (deserializeJson(doc, response) != DeserializationError::Ok) {
    Serial.println("[CFG] JSON parse error");
    return false;
  }

  if (applyConfigJson(doc.as<JsonObjectConst>())) {
    saveConfig();
  }
  Serial.println("[CFG] Remote config applied");
  return true;
}

/* ======================= WEBSOCKET ======================= */

void netResetResponseState() {
  firstBinaryChunk = true;
  latFirstBinLogged = true;  // rearmado no envio do WAV, não aqui
}

/**
 * Eventos TEXT que o servidor emite hoje (server/app/pipeline/orchestrator.py):
 *   status, transcription, token, tts_start, tts_done, done, error
 * mais `config`, emitido fora do pipeline pelo hub.push_config quando o PUT
 * /devices/{id}/config altera a config ao vivo (o app da Fase 1 — hoje nada
 * dispara isso, mas o caminho já funciona).
 *
 * O v4 também tratava `response` e `page_image`; nenhum dos dois existe no
 * servidor atual, então não foram portados.
 */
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

  // Os `const char*` intermediários são de propósito: passar o proxy do
  // ArduinoJson direto pro printf variádico não tem conversão garantida.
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

  // --- Push de config ao vivo (PUT /devices/{id}/config -> hub.push_config) ---
  else if (strcmp(type, "config") == 0) {
    Serial.println("[WS] Config push received");
    if (applyConfigJson(doc.as<JsonObjectConst>())) {
      saveConfig();
      Serial.println("[WS] Config push applied & saved");
    }
    // ACK de recepção/aplicação (design 2026-07-21). Enviado SEMPRE, mesmo quando
    // applyConfigJson devolve false (nada mudou): o admin quer confirmação de que
    // o push chegou e foi aplicado, não de "houve diferença". O `rev` é devolvido
    // ao servidor para casar com o PUT que originou o push. Ausente (servidor sem
    // rev) -> ACK sem rev, que o servidor trata como não-correlacionável.
    long rev = doc["rev"] | -1;
    char ack[48];
    if (rev >= 0) {
      snprintf(ack, sizeof(ack), "{\"type\":\"config_ack\",\"rev\":%ld}", rev);
    } else {
      snprintf(ack, sizeof(ack), "{\"type\":\"config_ack\"}");
    }
    webSocket.sendTXT(ack);
    Serial.printf("[WS] config_ack enviado: %s\n", ack);
  }

  // --- Ciclo de áudio ---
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

  // --- Controle de ciclo ---
  else if (strcmp(type, "done") == 0) {
    Serial.println("[WS] Done — cycle complete");
    if (currentState == STATE_PROCESSING || currentState == STATE_RESPONDING) {
      // Não voltamos p/ IDLE aqui: pode haver áudio ainda na fila. Quem fecha o
      // ciclo é a taskSpeaker, quando a fila esvazia.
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
  else {
    Serial.printf("[WS] Unknown type: %s\n", type);
  }
}

static void handleBinaryMessage(uint8_t* payload, size_t length) {
  if (length == 0) return;

  // Flag PRÓPRIO, não `firstBinaryChunk`: aquele já é zerado por `tts_start`
  // (que chega antes do primeiro BINARY) quando o estado ainda é PROCESSING,
  // então pendurar o log nele o deixaria mudo na maioria dos turnos.
  if (!latFirstBinLogged) {
    latFirstBinLogged = true;
    // Primeiro áudio chegando do servidor. A diferença entre este marco e o
    // "[LAT] primeiro i2s.write" é só a travessia da fila do alto-falante.
    Serial.printf("[LAT] primeiro BINARY recebido (%d bytes): +%lu ms\n",
                  (int)length, millis() - vadCutMs);
  }

  if (firstBinaryChunk) {
    firstBinaryChunk = false;
    if (currentState != STATE_RESPONDING) {
      setState(STATE_RESPONDING);
    }
  }
  audioEnqueuePcm(payload, length);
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

    default:
      break;
  }
}

void connectWebSocket() {
  // O servidor confere o device_id do query param contra o subject do token e
  // fecha com 1008 se divergirem (ws/voice.py).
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

void netShutdown() {
  webSocket.disconnect();
  WiFi.disconnect(true);
  WiFi.mode(WIFI_OFF);
}

/* ======================= TASK DE REDE ======================= */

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

      // audioBuildWav aloca um SEGUNDO buffer em PSRAM (até ~480 KB) e copia
      // tudo. É tempo morto puro entre o fim da fala e o início do upload.
      unsigned long buildT0 = millis();
      Serial.printf("[LAT] audioBuildWav inicio: +%lu ms\n", buildT0 - vadCutMs);
      size_t wavSize = 0;
      uint8_t* wavBuf = audioBuildWav(&wavSize);
      Serial.printf("[LAT] audioBuildWav fim: +%lu ms (durou %lu ms)\n",
                    millis() - vadCutMs, millis() - buildT0);
      if (!wavBuf) {
        Serial.println("[NET] Nothing to send (no samples or alloc failed)");
        setState(STATE_IDLE);
        vTaskDelay(pdMS_TO_TICKS(5));
        continue;
      }

      Serial.printf("[NET] Sending WAV: %d bytes\n", (int)wavSize);
      // sendBIN sobe o WAV inteiro numa única mensagem e BLOQUEIA: enquanto ele
      // corre, webSocket.loop() não roda e o device fica cego. Este é o termo
      // que ninguém tinha medido, e o único que escala com o tamanho do WAV —
      // é a inclinação dele que decide se o upload streamado se justifica.
      unsigned long sendT0 = millis();
      latFirstBinLogged = false;  // arma o log do primeiro BINARY da resposta
      Serial.printf("[LAT] sendBIN inicio (%d bytes): +%lu ms\n",
                    (int)wavSize, sendT0 - vadCutMs);
      bool sent = webSocket.sendBIN(wavBuf, wavSize);
      unsigned long sendMs = millis() - sendT0;
      Serial.printf("[LAT] sendBIN fim: +%lu ms (upload durou %lu ms, %.1f KB/s)\n",
                    millis() - vadCutMs, sendMs,
                    sendMs > 0 ? (wavSize / 1024.0f) / (sendMs / 1000.0f) : 0.0f);
      heap_caps_free(wavBuf);

      if (sent) {
        Serial.println("[NET] WAV sent successfully");
        setState(STATE_PROCESSING);
      } else {
        Serial.println("[NET] WAV send FAILED");
        setState(STATE_IDLE);
      }
    }

    if (currentState == STATE_LISTENING && millis() - listenStartMs > LISTEN_TIMEOUT_MS) {
      Serial.println("[TIMEOUT] Listening timed out");
      setState(STATE_IDLE);
    }

    // Telemetria de bateria (checklist 2.4) — primeira mensagem device→servidor
    // do protocolo. Só em IDLE: um frame de texto no meio de um turno disputaria
    // a WS com o upload do WAV, que já bloqueia o webSocket.loop().
    if (wsConnected && currentState == STATE_IDLE && batteryShouldReport()) {
      char msg[64];
      snprintf(msg, sizeof(msg),
               "{\"type\":\"telemetry\",\"battery_volts\":%.2f}", batteryVolts());
      webSocket.sendTXT(msg);
      Serial.printf("[BAT] Telemetria enviada: %s\n", msg);
    }

    vTaskDelay(pdMS_TO_TICKS(5));
  }
}

void netStartTask() {
  xTaskCreatePinnedToCore(taskNetwork, "net", TASK_NET_STACK, NULL, TASK_NET_PRIO, NULL, 0);
}
