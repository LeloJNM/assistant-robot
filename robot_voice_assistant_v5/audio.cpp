#include <Wire.h>
#include <math.h>
#include "ESP_I2S.h"

#include "audio.h"
#include "pins.h"
#include "state.h"
#include "config.h"
#include "net.h"
#include "es8311.h"
#include "es7210.h"
#include "TCA9555PWR.h"

/* ======================= GLOBAIS ======================= */

static I2SClass i2s;
static es8311_handle_t     es8311Handle = NULL;
static es7210_dev_handle_t es7210Handle = NULL;

static QueueHandle_t wsToSpkQueue = NULL;

int16_t* recordBuffer = NULL;
volatile size_t recordSampleCount = 0;
volatile bool  recordingReady = false;
volatile bool  micDone = false;
volatile unsigned long listenStartMs = 0;
volatile unsigned long vadCutMs = 0;
// Arma o log [LAT] do primeiro i2s.write de cada turno (ver taskSpeaker).
static volatile bool spkFirstWriteLogged = true;

// Estado interno do VAD.
static volatile unsigned long lastVoiceMs = 0;
static volatile bool voiceDetected = false;

typedef struct {
  uint8_t  data[AUDIO_BLOCK_SIZE];
  uint16_t len;
} AudioBlock_t;

/* ======================= WAV ======================= */

static void writeWavHeader(uint8_t* buf, uint32_t sampleRate, uint16_t bitsPerSample,
                           uint16_t numChannels, uint32_t numSamples) {
  uint32_t dataSize   = numSamples * numChannels * (bitsPerSample / 8);
  uint32_t chunkSize  = 36 + dataSize;
  uint32_t byteRate   = sampleRate * numChannels * (bitsPerSample / 8);
  uint16_t blockAlign = numChannels * (bitsPerSample / 8);

  memcpy(buf +  0, "RIFF", 4);
  memcpy(buf +  4, &chunkSize, 4);
  memcpy(buf +  8, "WAVE", 4);
  memcpy(buf + 12, "fmt ", 4);
  uint32_t fmtSize = 16;
  memcpy(buf + 16, &fmtSize, 4);
  uint16_t audioFormat = 1;  // PCM
  memcpy(buf + 20, &audioFormat, 2);
  memcpy(buf + 22, &numChannels, 2);
  memcpy(buf + 24, &sampleRate, 4);
  memcpy(buf + 28, &byteRate, 4);
  memcpy(buf + 32, &blockAlign, 2);
  memcpy(buf + 34, &bitsPerSample, 2);
  memcpy(buf + 36, "data", 4);
  memcpy(buf + 40, &dataSize, 4);
}

uint8_t* audioBuildWav(size_t* outSize) {
  size_t numSamples = recordSampleCount;
  if (numSamples == 0) return nullptr;

  size_t dataBytes = numSamples * sizeof(int16_t);
  size_t wavSize   = WAV_HEADER_SIZE + dataBytes;

  uint8_t* wavBuf = (uint8_t*)heap_caps_malloc(wavSize, MALLOC_CAP_SPIRAM);
  if (!wavBuf) {
    Serial.printf("[AUDIO] Failed to allocate WAV buffer (%d bytes)!\n", (int)wavSize);
    return nullptr;
  }

  writeWavHeader(wavBuf, I2S_SAMPLE_RATE, 16, 1, numSamples);
  memcpy(wavBuf + WAV_HEADER_SIZE, recordBuffer, dataBytes);

  *outSize = wavSize;
  return wavBuf;
}

/* ======================= BEEP ======================= */

void enqueueBeep() {
  const int durationMs   = 500;
  const int freq         = 1000;
  const int totalSamples = (I2S_SAMPLE_RATE * durationMs) / 1000;
  const float amplitude  = 8000.0f;

  int samplesLeft = totalSamples;

  while (samplesLeft > 0) {
    AudioBlock_t block;
    int maxSamples   = AUDIO_BLOCK_SIZE / sizeof(int16_t);
    int samplesToGen = (samplesLeft > maxSamples) ? maxSamples : samplesLeft;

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
}

/* ======================= VAD ======================= */

static uint32_t computeRMS(const int16_t* samples, size_t count) {
  if (count == 0) return 0;
  uint64_t sumSq = 0;
  for (size_t i = 0; i < count; i++) {
    int32_t s = (int32_t)samples[i];
    sumSq += (uint64_t)(s * s);
  }
  return (uint32_t)sqrtf((float)sumSq / (float)count);
}

/* ======================= INIT ======================= */

bool audioAllocBuffers() {
  recordBuffer = (int16_t*)heap_caps_malloc(MAX_RECORD_BYTES, MALLOC_CAP_SPIRAM);
  if (!recordBuffer) {
    Serial.println("[FATAL] Failed to allocate record buffer in PSRAM!");
    return false;
  }
  Serial.printf("[MEM] Record buffer: %d bytes in PSRAM (max %d sec)\n",
                (int)MAX_RECORD_BYTES, MAX_RECORD_SECS);

  wsToSpkQueue = xQueueCreate(SPK_QUEUE_LEN, sizeof(AudioBlock_t));
  if (!wsToSpkQueue) {
    Serial.println("[FATAL] Failed to create speaker queue!");
    return false;
  }
  return true;
}

void audioPaEnable(bool on) {
  Set_EXIO(EXIO_PA_EN, on ? 1 : 0);
}

void audioSetVolume(uint8_t volume) {
  if (!es8311Handle) return;
  esp_err_t err = es8311_voice_volume_set(es8311Handle, volume, NULL);
  if (err != ESP_OK) {
    Serial.printf("[VOL] Failed to set volume: %d\n", err);
    return;
  }
  Serial.printf("[VOL] Volume: %d%%\n", volume);
}

bool audioInit() {
  Serial.println("[AUDIO] Initializing I2C bus...");
  Wire.begin(I2C_SDA_PIN, I2C_SCL_PIN);

  Serial.println("[AUDIO] Initializing TCA9555...");
  TCA9555PWR_Init(0xFE00);
  Set_EXIO(TCA9555_EXIO7, 1);
  audioPaEnable(true);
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
  audioSetVolume(cfg.volume);
  es8311_microphone_config(es8311Handle, false);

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

/* ======================= FILA DO ALTO-FALANTE ======================= */

void audioEnqueuePcm(const uint8_t* payload, size_t length) {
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

bool audioSpeakerQueueEmpty() {
  return uxQueueMessagesWaiting(wsToSpkQueue) == 0;
}

size_t audioSpeakerQueueDepth() {
  return (size_t)uxQueueMessagesWaiting(wsToSpkQueue);
}

/* ======================= LISTENING ======================= */

void audioStartListening() {
  recordSampleCount = 0;
  recordingReady = false;
  micDone = false;
  listenStartMs = millis();
  lastVoiceMs   = millis();
  voiceDetected = false;
}

/* ======================= TASKS ======================= */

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
      size_t monoSamples   = stereoSamples / 2;

      // Downmix: os dois mics do ES7210 chegam intercalados em TDM.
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
        // Mesmo marco zero do corte por VAD: aqui o turno acabou por buffer
        // cheio, sem espera de silêncio (é o piso do orçamento).
        vadCutMs = millis();
        spkFirstWriteLogged = false;
        Serial.println("[LAT] t=0 buffer cheio (sem espera de silêncio)");
        micDone = true;
        recordingReady = true;
        continue;
      }

      // VAD: corta após cfg.vadSilenceMs de silêncio contínuo, mas só depois de
      // ter ouvido voz ao menos uma vez (senão um IDLE silencioso cortaria na
      // hora) e só passado o grace period (o beep ecoa no próprio mic).
      uint32_t rms = computeRMS(micChunk, monoSamples);
      unsigned long now = millis();
      unsigned long elapsed = now - listenStartMs;

      if (rms >= cfg.vadThreshold) {
        if (!voiceDetected) {
          voiceDetected = true;
          Serial.printf("[VAD] Voice detected (RMS=%lu)\n", (unsigned long)rms);
        }
        lastVoiceMs = now;
      } else if (elapsed > VAD_GRACE_PERIOD_MS && voiceDetected) {
        unsigned long silenceMs = now - lastVoiceMs;
        if (silenceMs >= cfg.vadSilenceMs) {
          Serial.printf("[VAD] Silence for %lu ms -> stop (RMS=%lu, samples=%d)\n",
                        silenceMs, (unsigned long)rms, (int)recordSampleCount);
          // Marco zero do turno. `silenceMs` é o tempo morto que o VAD impõe
          // depois do fim real da fala — o primeiro termo do orçamento.
          vadCutMs = now;
          spkFirstWriteLogged = false;
          Serial.printf("[LAT] t=0 corte do VAD (espera de silêncio: %lu ms)\n",
                        silenceMs);
          micDone = true;
          recordingReady = true;
          continue;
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

      // Fim da métrica governante: primeiro áudio do turno realmente saindo no
      // alto-falante. Tudo entre este log e o "[LAT] t=0" é o time-to-first-audio.
      if (!spkFirstWriteLogged) {
        spkFirstWriteLogged = true;
        Serial.printf("[LAT] primeiro i2s.write (ALTO-FALANTE): +%lu ms\n",
                      millis() - vadCutMs);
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
      // Fila vazia + servidor já mandou "done" = ciclo acabou de verdade.
      // Só aqui voltamos p/ IDLE, senão cortaríamos a última frase no meio.
      if (wsDoneReceived && audioSpeakerQueueEmpty()) {
        if (currentState == STATE_RESPONDING || currentState == STATE_PROCESSING) {
          Serial.println("[SPK] All audio played, done");
          wsDoneReceived = false;
          netResetResponseState();
          setState(STATE_IDLE);
        }
      }
    }
  }
}

void audioStartTasks() {
  xTaskCreatePinnedToCore(taskMicrophone, "mic", TASK_MIC_STACK, NULL, TASK_MIC_PRIO, NULL, 1);
  xTaskCreatePinnedToCore(taskSpeaker,    "spk", TASK_SPK_STACK, NULL, TASK_SPK_PRIO, NULL, 1);
}
