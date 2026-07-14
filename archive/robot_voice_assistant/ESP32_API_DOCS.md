# Integração ESP32 com Chat IA — WebSocket

## Visão Geral do Fluxo

```
ESP32 ? conecta WebSocket ? envia WAV ? recebe tokens + PCM frase a frase ? reproduz via I2S
```

Toda a comunicação acontece por **uma única conexão WebSocket persistente**:
- STT, LLM e TTS são feitos pelo servidor
- O ESP32 só precisa gravar, enviar e reproduzir

---

## Endpoint

```
ws://<SEU_IP>:8000/esp32/voice?token=<JWT>
```

### Autenticação

Obtenha o JWT via `POST /auth/login` e passe como query param na URL do WebSocket.

```http
POST /auth/login
Content-Type: application/json

{
  "email": "usuario@email.com",
  "password": "senha"
}
```

**Resposta:**
```json
{
  "access_token": "eyJhbGciOi...",
  "token_type": "bearer"
}
```

---

## Protocolo de Mensagens

### ESP32 ? Servidor

| Tipo | Conteúdo |
|------|----------|
| **BINARY** | Áudio WAV (16 kHz, mono, 16-bit PCM) gravado pelo microfone |

---

### Servidor ? ESP32

| Tipo | JSON | Descrição |
|------|------|-----------|
| TEXT | `{"type":"status","text":"transcrevendo..."}` | Servidor iniciou o STT |
| TEXT | `{"type":"transcription","text":"<fala>"}` | Texto reconhecido pelo STT |
| TEXT | `{"type":"status","text":"processando..."}` | Iniciando resposta da LLM |
| TEXT | `{"type":"token","token":"<tok>"}` | Token da LLM em tempo real (para display) |
| TEXT | `{"type":"tts_start","text":"<frase>"}` | Início do áudio desta frase |
| **BINARY** | bytes PCM 16 kHz, int16, little-endian | Áudio da frase para reproduzir via I2S |
| TEXT | `{"type":"tts_done"}` | Fim do áudio desta frase |
| TEXT | `{"type":"page_image","volume":N,"page":N,"image_base64":"..."}` | Imagem de página (se pediu) |
| TEXT | `{"type":"done"}` | Ciclo completo — ESP32 pode gravar novamente |
| TEXT | `{"type":"error","text":"<mensagem>"}` | Erro em alguma etapa |

---

## Ciclo Completo por Mensagem

```
ESP32                                  Servidor
  |                                       |
  |==== BINARY (WAV) ===================>|
  |                                       |  STT
  |<--- {"type":"transcription"} ---------|
  |                                       |  LLM streaming
  |<--- {"type":"token","token":"Ol"} ----|
  |<--- {"type":"token","token":"a!"} ----|
  |                                       |  TTS frase 1
  |<--- {"type":"tts_start"} -------------|
  |<--- BINARY (PCM 16kHz) ---------------|  <- reproduzir via I2S
  |<--- BINARY (PCM 16kHz) ---------------|
  |<--- {"type":"tts_done"} --------------|
  |                                       |  TTS frase 2...
  |<--- {"type":"tts_start"} -------------|
  |<--- BINARY (PCM 16kHz) ---------------|
  |<--- {"type":"tts_done"} --------------|
  |                                       |
  |<--- {"type":"done"} ------------------|  <- gravar proxima fala
  |                                       |
```

---

## Código ESP32 (Arduino/C++)

```cpp
#include <WiFi.h>
#include <WebSocketsClient.h>  // https://github.com/Links2004/arduinoWebSockets
#include <ArduinoJson.h>
#include <driver/i2s.h>

// Configuracoes
const char* WIFI_SSID     = "SEU_WIFI";
const char* WIFI_PASSWORD = "SUA_SENHA";
const char* SERVER_HOST   = "192.168.1.100";
const int   SERVER_PORT   = 8000;
const char* JWT_TOKEN     = "eyJhbGciOi..."; // obtido via POST /auth/login

// I2S Saida (DAC / amplificador)
#define I2S_BCK_PIN   26
#define I2S_WS_PIN    25
#define I2S_DATA_PIN  22

// I2S Entrada (Microfone INMP441 ou similar)
#define I2S_MIC_BCK   14
#define I2S_MIC_WS    15
#define I2S_MIC_DATA  32

WebSocketsClient ws;
bool canRecord = true;

void setupI2SOutput() {
    i2s_config_t cfg = {
        .mode                 = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_TX),
        .sample_rate          = 16000,
        .bits_per_sample      = I2S_BITS_PER_SAMPLE_16BIT,
        .channel_format       = I2S_CHANNEL_FMT_ONLY_LEFT,
        .communication_format = I2S_COMM_FORMAT_STAND_I2S,
        .intr_alloc_flags     = 0,
        .dma_buf_count        = 8,
        .dma_buf_len          = 512,
        .use_apll             = false,
    };
    i2s_pin_config_t pins = {
        .bck_io_num   = I2S_BCK_PIN,
        .ws_io_num    = I2S_WS_PIN,
        .data_out_num = I2S_DATA_PIN,
        .data_in_num  = I2S_PIN_NO_CHANGE,
    };
    i2s_driver_install(I2S_NUM_0, &cfg, 0, NULL);
    i2s_set_pin(I2S_NUM_0, &pins);
}

void setupI2SMic() {
    i2s_config_t cfg = {
        .mode                 = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_RX),
        .sample_rate          = 16000,
        .bits_per_sample      = I2S_BITS_PER_SAMPLE_16BIT,
        .channel_format       = I2S_CHANNEL_FMT_ONLY_LEFT,
        .communication_format = I2S_COMM_FORMAT_STAND_I2S,
        .intr_alloc_flags     = 0,
        .dma_buf_count        = 8,
        .dma_buf_len          = 512,
        .use_apll             = false,
    };
    i2s_pin_config_t pins = {
        .bck_io_num   = I2S_MIC_BCK,
        .ws_io_num    = I2S_MIC_WS,
        .data_out_num = I2S_PIN_NO_CHANGE,
        .data_in_num  = I2S_MIC_DATA,
    };
    i2s_driver_install(I2S_NUM_1, &cfg, 0, NULL);
    i2s_set_pin(I2S_NUM_1, &pins);
}

void onWebSocketEvent(WStype_t type, uint8_t* payload, size_t length) {
    switch (type) {

        case WStype_CONNECTED:
            Serial.println("WebSocket conectado!");
            canRecord = true;
            break;

        case WStype_DISCONNECTED:
            Serial.println("WebSocket desconectado. Reconectando...");
            canRecord = false;
            break;

        case WStype_TEXT: {
            StaticJsonDocument<1024> doc;
            deserializeJson(doc, payload, length);
            String msgType = doc["type"].as<String>();

            if (msgType == "transcription") {
                Serial.printf("Voce disse: %s\n", doc["text"].as<const char*>());

            } else if (msgType == "token") {
                // Token da LLM — exibir em display se disponivel
                Serial.print(doc["token"].as<const char*>());

            } else if (msgType == "tts_start") {
                Serial.printf("\n[Falando]: %s\n", doc["text"].as<const char*>());

            } else if (msgType == "tts_done") {
                // Fim de uma frase — proxima vem logo em seguida

            } else if (msgType == "page_image") {
                Serial.printf("Imagem: Vol %d, Pag %d\n",
                    doc["volume"].as<int>(), doc["page"].as<int>());
                // doc["image_base64"] = PNG base64 para exibir em TFT

            } else if (msgType == "done") {
                Serial.println("\n--- Ciclo completo. Pode falar. ---");
                canRecord = true;

            } else if (msgType == "error") {
                Serial.printf("Erro: %s\n", doc["text"].as<const char*>());
                canRecord = true;

            } else if (msgType == "status") {
                Serial.printf("[%s]\n", doc["text"].as<const char*>());
            }
            break;
        }

        case WStype_BIN: {
            // Audio PCM 16kHz int16 little-endian — reproduzir via I2S
            size_t bytesWritten = 0;
            i2s_write(I2S_NUM_0, payload, length, &bytesWritten, portMAX_DELAY);
            break;
        }

        default:
            break;
    }
}

// Grava audio do microfone e retorna os bytes PCM brutos
// Para producao, use PSRAM para buffers maiores
std::vector<uint8_t> recordAudio(int durationMs = 3000) {
    const int totalSamples = 16000 * durationMs / 1000;
    std::vector<int16_t> samples(totalSamples);
    size_t bytesRead = 0;
    int offset = 0;
    while (offset < totalSamples) {
        i2s_read(I2S_NUM_1,
                 samples.data() + offset,
                 (totalSamples - offset) * sizeof(int16_t),
                 &bytesRead, portMAX_DELAY);
        offset += bytesRead / sizeof(int16_t);
    }
    // Converte para bytes e adiciona header WAV (44 bytes) antes de enviar
    uint8_t* ptr = (uint8_t*)samples.data();
    return std::vector<uint8_t>(ptr, ptr + totalSamples * sizeof(int16_t));
}

void setup() {
    Serial.begin(115200);

    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
    while (WiFi.status() != WL_CONNECTED) delay(500);
    Serial.println("Wi-Fi: " + WiFi.localIP().toString());

    setupI2SOutput();
    setupI2SMic();

    String path = String("/esp32/voice?token=") + JWT_TOKEN;
    ws.begin(SERVER_HOST, SERVER_PORT, path);
    ws.onEvent(onWebSocketEvent);
    ws.setReconnectInterval(3000);
}

void loop() {
    ws.loop(); // mantem a conexao e processa eventos

    if (canRecord && ws.isConnected()) {
        Serial.println("Gravando 3s...");
        canRecord = false;

        std::vector<uint8_t> audio = recordAudio(3000);
        ws.sendBIN(audio.data(), audio.size());
    }
}
```

---

## Fluxo de Estados no ESP32

```
    [canRecord = true]
           |
           | Grava WAV e envia via ws.sendBIN()
           v
    [aguardando resposta]
           |
           |-- TEXT "transcription"  -> exibe no Serial/LCD
           |-- TEXT "token"          -> exibe no display
           |-- TEXT "tts_start"      -> prepara reproducao
           |-- BINARY PCM chunks     -> i2s_write() em loop
           |-- TEXT "tts_done"       -> frase concluida
           |   (repete tts_start ... tts_done por frase)
           |-- TEXT "page_image"     -> exibe imagem no TFT
           |-- TEXT "done"           -> canRecord = true
           |
           v
    [canRecord = true]  <- ciclo reinicia
```

---

## Dicas Importantes

| Situação | Recomendação |
|----------|--------------|
| Reconexão automática | `ws.setReconnectInterval(3000)` já trata isso |
| JWT expirado | Renove via `POST /auth/login` e redefina o path do WebSocket |
| Buffer de áudio grande | Use `ps_malloc` (PSRAM) para gravações acima de 3s |
| Detecção de silêncio | Implemente VAD no ESP32 para não enviar silêncio ao servidor |
| Display LCD/TFT | Acumule os `token` recebidos para mostrar a resposta em tempo real |
| Imagem de página | `page_image` é base64 PNG — decodifique com `base64_decode` e exiba no TFT |
| Sample rate do I2S | Servidor envia PCM **16kHz, int16, little-endian** — configure I2S exatamente assim |
| Latência | A primeira frase chega antes da LLM terminar — reprodução começa imediatamente |
