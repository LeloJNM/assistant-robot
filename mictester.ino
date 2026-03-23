#include <Arduino.h>
#include <driver/i2s.h>

// --- Microphone Pins (INMP441) ---
#define MIC_I2S_PORT   I2S_NUM_0
#define MIC_SCK_PIN    4
#define MIC_WS_PIN     5
#define MIC_SD_PIN     6

// --- Speaker Pins (MAX98357) ---
#define SPK_I2S_PORT   I2S_NUM_1
#define SPK_BCLK_PIN   15
#define SPK_LRC_PIN    14
#define SPK_DIN_PIN    16

// --- Debug Pins ---
#define LED_FAIL_A     39
#define LED_FAIL_B     40

// --- Audio Settings ---
#define SAMPLE_RATE    44100
#define BLOCK_SIZE     512

int zeroRmsCounter = 0; 
bool isMicDead = false;          // Tracks if we are currently in an error state
unsigned long lastBlinkTime = 0; // Timer for non-blocking LED flashes
bool ledToggle = false;          // Flips LEDs back and forth

void setup() {
  // 1. Setup Debug LEDs
  pinMode(LED_FAIL_A, OUTPUT);
  pinMode(LED_FAIL_B, OUTPUT);

  // 2. STABILIZATION DELAY: Give the Buck-Boost time to settle
  delay(2000);

  Serial.begin(115200);
  Serial.println("Starting Dual I2S Setup...");

  // 3. Configure Microphone (INMP441 - RX)
  i2s_config_t mic_config = {
    .mode = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_RX),
    .sample_rate = SAMPLE_RATE,
    .bits_per_sample = I2S_BITS_PER_SAMPLE_32BIT,
    .channel_format = I2S_CHANNEL_FMT_ONLY_LEFT,
    .communication_format = I2S_COMM_FORMAT_STAND_I2S,
    .intr_alloc_flags = ESP_INTR_FLAG_LEVEL1,
    .dma_buf_count = 8,
    .dma_buf_len = BLOCK_SIZE / 4,
    .use_apll = false
  };

  i2s_pin_config_t mic_pins = {
    .bck_io_num = MIC_SCK_PIN,
    .ws_io_num = MIC_WS_PIN,
    .data_out_num = I2S_PIN_NO_CHANGE,
    .data_in_num = MIC_SD_PIN
  };

  // If driver fails to install, hardware is broken. This must block.
  if (i2s_driver_install(MIC_I2S_PORT, &mic_config, 0, NULL) != ESP_OK || 
      i2s_set_pin(MIC_I2S_PORT, &mic_pins) != ESP_OK) {
    Serial.println("FATAL: FAILED to initialize Microphone I2S!");
    while(true); 
  }

  // 4. Configure Speaker (MAX98357 - TX)
  i2s_config_t spk_config = {
    .mode = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_TX),
    .sample_rate = SAMPLE_RATE,
    .bits_per_sample = I2S_BITS_PER_SAMPLE_32BIT, 
    .channel_format = I2S_CHANNEL_FMT_ONLY_LEFT,
    .communication_format = I2S_COMM_FORMAT_STAND_I2S,
    .intr_alloc_flags = ESP_INTR_FLAG_LEVEL1,
    .dma_buf_count = 8,
    .dma_buf_len = BLOCK_SIZE / 4,
    .use_apll = false
  };

  i2s_pin_config_t spk_pins = {
    .bck_io_num = SPK_BCLK_PIN,
    .ws_io_num = SPK_LRC_PIN,
    .data_out_num = SPK_DIN_PIN,
    .data_in_num = I2S_PIN_NO_CHANGE
  };

  if (i2s_driver_install(SPK_I2S_PORT, &spk_config, 0, NULL) != ESP_OK || 
      i2s_set_pin(SPK_I2S_PORT, &spk_pins) != ESP_OK) {
    Serial.println("FATAL: FAILED to initialize Speaker I2S!");
    while(true);
  }

  Serial.println("Both I2S devices initialized successfully.");
}

void loop() {
  int32_t samples[BLOCK_SIZE / 4]; 
  size_t bytesRead = 0;
  size_t bytesWritten = 0;
  static unsigned long lastPrintTime = 0; 
  
  // 1. Read a block of audio (Keeps running even if in error state!)
  esp_err_t result = i2s_read(MIC_I2S_PORT, &samples, sizeof(samples), &bytesRead, portMAX_DELAY);

  if (result == ESP_OK && bytesRead > 0) {
    int samplesRead = bytesRead / sizeof(int32_t);
    int64_t sumSquares = 0; 

    for (int i = 0; i < samplesRead; i++) {
       int32_t scaledSample = samples[i] >> 16; 
       sumSquares += (int64_t)scaledSample * scaledSample;
       samples[i] = samples[i] >> 2; // Volume reduction
    }

    float rms = sqrt((float)sumSquares / samplesRead);

    // --- NON-BLOCKING MIC HEALTH CHECK ---
    if (rms < 0.0001) {
      zeroRmsCounter++;
      if (zeroRmsCounter > 50) {
        isMicDead = true; // Enter error state
      }
    } else {
      // Mic is working! Reset everything.
      zeroRmsCounter = 0;
      isMicDead = false;
      digitalWrite(LED_FAIL_A, LOW);
      digitalWrite(LED_FAIL_B, LOW);
    }

    // --- HANDLE LED BLINKING IF DEAD ---
    if (isMicDead) {
      // Blink without using delay()
      if (millis() - lastBlinkTime > 150) {
        ledToggle = !ledToggle;
        digitalWrite(LED_FAIL_A, ledToggle ? HIGH : LOW);
        digitalWrite(LED_FAIL_B, ledToggle ? LOW : HIGH);
        lastBlinkTime = millis();
      }
    }

    // Print the volume every 100ms 
    if (millis() - lastPrintTime > 100) {
      if (isMicDead) {
         Serial.println("ERROR: Mic is 0 RMS! Attempting recovery...");
      } else {
         Serial.print("Mic Volume (RMS): ");
         Serial.println(rms);
      }
      lastPrintTime = millis();
    }

    // 2. Write the modified block of audio to the speaker
    // It will just output silence if the mic is dead, which is safe.
    i2s_write(SPK_I2S_PORT, &samples, bytesRead, &bytesWritten, portMAX_DELAY);
  }
}
