# Migration Plan: Robot Voice Assistant → Waveshare ESP32-S3-AUDIO-Board

## Overview

This plan migrates the existing robot voice assistant firmware from a custom ESP32-S3 DevKit wired with discrete components (INMP441 microphone + MAX98357A amplifier + GPIO-controlled LEDs + single push-button) to the **Waveshare ESP32-S3-AUDIO-Board v1.1**, which integrates:

- **ES8311** codec (I²C-controlled, I2S DAC + ADC) for speaker output  
- **ES7210** 4-channel microphone ADC (I²C-controlled, I2S input, TDM stereo)  
- **WS2812B** RGB LEDs in a daisy-chain (5 onboard) — data on **GPIO38**  
- **TCA9555** I²C GPIO expander at address `0x20` — 16 expansion GPIOs routed to keys/LEDs/PA-enable  
- **I2C bus** on **GPIO10 (SCL) / GPIO11 (SDA)** — dedicated, cannot be used for anything else  
- **I2S shared bus** on **GPIO12 (MCLK) / GPIO13 (SCLK) / GPIO14 (LCLK) / GPIO16 (DOUT DAC) / GPIO15 (DIN ADC)**  
- **BOOT button** on GPIO0 (direct ESP32 pin)  
- **KEY1/KEY2/KEY3** on TCA9555 EXIO9/EXIO10/EXIO11  
- **PA Power Amplifier enable** via TCA9555 **EXIO8** (HIGH = speaker enabled)

---

## Key Hardware Differences

| Feature | Old (DevKit) | New (Waveshare Board) |
|---|---|---|
| **Microphone** | INMP441 (direct I2S RX) | ES7210 ADC (I²C config + shared I2S TDM) |
| **Speaker** | MAX98357A (direct I2S TX, no control) | ES8311 codec (I²C config + shared I2S + PA enable via TCA9555 EXIO8) |
| **I2S pins** | MIC: SCK=4, WS=5, SD=6 / SPK: BCLK=15, LRC=14, DIN=16 | Single shared bus: MCLK=12, SCLK=13, LCLK=14, DOUT=16, DIN=15 |
| **I2C bus** | Not used | GPIO10 (SCL) / GPIO11 (SDA) — required for ES8311, ES7210, TCA9555 |
| **LEDs** | 4x discrete GPIO LEDs (pins 39, 40, 41, 42) | 5x WS2812B RGB chain on GPIO38 |
| **Button** | Single button (GPIO38, ISR) | BOOT on GPIO0 + KEY1/2/3 via TCA9555 expander (polled task) |
| **Slot mode** | Mic: mono-left / Speaker: mono | Mic: stereo TDM (16-bit) / Speaker: stereo (16-bit) |
| **PA Enable** | N/A (always on) | TCA9555 EXIO8 must be HIGH to enable speaker amp |
| **PSRAM** | 16 MB external | Available (ESP32-S3-N16R8) |

---

## Open Questions

> [!NOTE]
> **✅ DECIDED — Microphone channel**: Average L+R from the ES7210 stereo TDM stream before running VAD and accumulating the record buffer. This gives slightly better SNR for transcription vs. a single channel, with zero extra power draw (it's purely a software average of two already-read samples).

> [!NOTE]
> **✅ DECIDED — WS2812 library**: Use **FastLED**. It provides a cleaner abstraction layer (supports NeoPixel, APA102, SK6812, etc.) making future LED type changes a one-line swap, vs. Adafruit_NeoPixel which is tighter to WS2812 only.

> [!NOTE]
> **✅ DECIDED — Expansion GPIO**: Document all available expansion pins clearly in the plan as a reference table so future additions are straightforward. No additional code beyond the TCA9555 init and mode setting is needed — future devs just call `Mode_EXIO()` + `Set_EXIO()` / `Read_EXIO()`.

> [!WARNING]  
> **Shared I2S bus**: The ES8311 (DAC/speaker) and ES7210 (ADC/microphone) share the same I2S bus in the Waveshare design. The demo handles this using a **single `I2SClass i2s` instance** configured as stereo with MCLK. Your current firmware uses **two separate `I2SClass` instances** (`i2sRx` + `i2sTx`). The migration requires using a single I2S instance for both directions OR using two separate I2S peripherals if the hardware routes allow it. The demo uses `I2S_NUM_0` for audio output (`Audio audio(false, 3, I2S_NUM_0)`) and the same I2S pins for mic input — this needs careful handling.

---

## Proposed Changes

### 1. New Dependency: WS2812 LED Library

Add **Adafruit_NeoPixel** (or FastLED) to the project. Install via Arduino Library Manager.

---

### 2. Pin Configuration Block — Full Replacement

#### [MODIFY] [robot_voice_assistant.ino](file:///home/lelo/Documentos/Projetos/robot_WS/robot_voice_assistant/robot_voice_assistant.ino)

Replace the entire `#define` pin/configuration section:

**Remove:**
```cpp
// I2S RX (INMP441)
#define MIC_SCK_PIN        4
#define MIC_WS_PIN         5
#define MIC_SD_PIN         6
// ...
// I2S TX (MAX98357A)
#define SPK_BCLK_PIN       15
#define SPK_LRC_PIN        14
#define SPK_DIN_PIN        16
// ...
// LEDs
#define LED_BLUE1_PIN      39
#define LED_BLUE2_PIN      40
#define LED_GREEN1_PIN     41
#define LED_GREEN2_PIN     42
// Button
#define BUTTON_PIN         38
```

**Add:**
```cpp
// --- I2C (ES8311, ES7210, TCA9555) ---
#define I2C_SCL_PIN        10
#define I2C_SDA_PIN        11

// --- I2S Shared Bus ---
#define I2S_MCLK_PIN       12
#define I2S_SCLK_PIN       13
#define I2S_LCLK_PIN       14
#define I2S_DOUT_PIN       16   // DAC → speaker (ES8311 ASDOUT)
#define I2S_DIN_PIN        15   // ADC ← mic (ES7210 DSDIN)
#define I2S_SAMPLE_RATE    16000
#define I2S_BIT_WIDTH      I2S_DATA_BIT_WIDTH_16BIT

// --- ES8311 Codec (Speaker DAC via I2C) ---
#define ES8311_I2C_ADDR    ES8311_ADDRRES_0  // 0x18
#define ES8311_MCLK_HZ     (I2S_SAMPLE_RATE * 256)  // 4.096 MHz
#define ES8311_VOLUME      80   // 0–100

// --- ES7210 Mic ADC (via I2C) ---
#define ES7210_I2C_ADDR    0x40

// --- TCA9555 GPIO Expander ---
#define TCA9555_I2C_ADDR   0x20
#define EXIO_PA_EN         8    // Speaker power amplifier enable
#define EXIO_KEY1          9    // KEY1 (volume up in demo)
#define EXIO_KEY2          10   // KEY2 (play/pause in demo) — use as LISTEN button
#define EXIO_KEY3          11   // KEY3 (volume down in demo)

// --- WS2812B Onboard RGB LEDs ---
#define WS2812_PIN         38
#define WS2812_COUNT       5

// --- BOOT button (direct GPIO, active LOW) ---
#define BUTTON_PIN         0
#define DEBOUNCE_MS        80

// --- LED color presets (RGB) ---
// State colors mapped to RGB (for NeoPixel)
#define LED_COLOR_OFF      0x000000
#define LED_COLOR_SETUP    0x004400   // dim green
#define LED_COLOR_IDLE     0x00FF00   // solid green
#define LED_COLOR_LISTEN   0x0000FF   // blue
#define LED_COLOR_PROCESS  0xFF8800   // orange
#define LED_COLOR_RESPOND  0x00FF44   // cyan-green
```

---

### 3. New Include Block

**Add:**
```cpp
#include <Wire.h>
#include <Adafruit_NeoPixel.h>
#include "es8311.h"         // from demo libraries
#include "es7210.h"         // from demo libraries
#include "TCA9555PWR.h"     // from demo libraries (wraps TCA9555.h)
```

**Remove:**
```cpp
// No more direct i2sRx / i2sTx separate instances
```

---

### 4. I2S Architecture Change

**Old approach**: Two separate `I2SClass` instances — `i2sRx` (RX-only, INMP441) and `i2sTx` (TX-only, MAX98357A).

**New approach**: Single shared I2S port. The ES8311 + ES7210 share the same clock signals. Use **two separate ESP-IDF I2S channels** (duplex mode) or a **single I2SClass configured in full-duplex stereo mode**. 

The simplest approach matching the demo pattern:
- Use `I2SClass i2s` in stereo mode for mic read (`i2s.readBytes()`)
- Use `Audio audio(false, 3, I2S_NUM_0)` for speaker playback (from `ESP32-audioI2S-master` lib)

However, since our firmware drives raw PCM via WebSocket (not file-based Audio), we should NOT use the high-level `Audio` object. Instead:
- Use a **single `I2SClass i2s`** initialized in full-duplex mode (stereo, 16-bit, 16kHz)
- For TX: `i2s.write()` as before
- For RX: `i2s.readBytes()` and extract the left channel (every other `int16_t`)

**Init code:**
```cpp
static bool initI2S() {
  Wire.begin(I2C_SDA_PIN, I2C_SCL_PIN);
  TCA9555PWR_Init(0x0E00); // EXIO9/10/11 as inputs (buttons), rest as output

  // ES8311 Codec init (speaker DAC)
  es8311_handle_t es_handle = es8311_create(I2C_NUM_0, ES8311_I2C_ADDR);
  const es8311_clock_config_t es_clk = {
    .mclk_inverted = false, .sclk_inverted = false,
    .mclk_from_mclk_pin = true,
    .mclk_frequency = ES8311_MCLK_HZ,
    .sample_frequency = I2S_SAMPLE_RATE
  };
  es8311_init(es_handle, &es_clk, ES8311_RESOLUTION_16, ES8311_RESOLUTION_16);
  es8311_voice_volume_set(es_handle, ES8311_VOLUME, NULL);
  es8311_microphone_config(es_handle, false);

  // ES7210 Mic ADC init
  es7210_i2c_config_t es7210_i2c_conf = { .i2c_port = I2C_NUM_0, .i2c_addr = ES7210_I2C_ADDR };
  es7210_dev_handle_t es7210_handle = NULL;
  es7210_new_codec(&es7210_i2c_conf, &es7210_handle);
  es7210_codec_config_t mic_conf = {
    .sample_rate_hz = I2S_SAMPLE_RATE, .mclk_ratio = 256,
    .i2s_format = ES7210_I2S_FMT_I2S, .bit_width = ES7210_I2S_BITS_16B,
    .mic_bias = ES7210_MIC_BIAS_2V87, .mic_gain = ES7210_MIC_GAIN_30DB,
  };
  mic_conf.flags.tdm_enable = true;
  es7210_config_codec(es7210_handle, &mic_conf);

  // Single shared I2S bus
  i2s.setPins(I2S_SCLK_PIN, I2S_LCLK_PIN, I2S_DOUT_PIN, I2S_DIN_PIN, I2S_MCLK_PIN);
  i2s.setTimeout(1000);
  if (!i2s.begin(I2S_MODE_STD, I2S_SAMPLE_RATE, I2S_BIT_WIDTH, I2S_SLOT_MODE_STEREO)) {
    Serial.println("[I2S] Init FAILED!");
    return false;
  }

  // Enable PA (speaker amp)
  Set_EXIO(EXIO_PA_EN, true);
  delay(50);

  Serial.println("[I2S] Shared bus + codecs ready");
  return true;
}
```

---

### 5. Microphone Task — Stereo→Mono Downmix

The ES7210 delivers **stereo TDM** data. Each I2S frame contains [LEFT, RIGHT] 16-bit samples. We only need mono for the WebSocket WAV. Modify `taskMicrophone`:

```cpp
// Read stereo pairs and average L+R for better SNR
size_t bytesRead = i2s.readBytes((char*)stereoChunk, MIC_CHUNK_BYTES * 2); // 2x for stereo
size_t stereoSamples = bytesRead / sizeof(int16_t);
size_t monoSamples = stereoSamples / 2;

for (size_t i = 0; i < monoSamples; i++) {
  int32_t avg = ((int32_t)stereoChunk[i * 2] + (int32_t)stereoChunk[i * 2 + 1]) / 2;
  micChunk[i] = (int16_t)avg; // L+R average — better SNR, no power cost
}
// Then continue with VAD and accumulation as before using micChunk[0..monoSamples-1]
```
> No extra power draw — the ES7210 already reads both channels regardless. This is a pure firmware average.

---

### 6. Speaker Task — Mono→Stereo Upscale

The ES8311 expects stereo data on the shared I2S bus. Modify `taskSpeaker` to duplicate each mono sample to both channels:

```cpp
// Convert mono AudioBlock to stereo before writing
int16_t* mono = (int16_t*)block.data;
size_t monoSamples = block.len / sizeof(int16_t);
// Expand in-place (or use a temp stereo buffer)
static int16_t stereoOut[AUDIO_BLOCK_SIZE]; // double size
for (size_t i = 0; i < monoSamples; i++) {
  stereoOut[i * 2]     = mono[i]; // L
  stereoOut[i * 2 + 1] = mono[i]; // R
}
i2s.write(stereoOut, monoSamples * 2 * sizeof(int16_t));
```

> [!WARNING]  
> This doubles the audio write rate. `AUDIO_BLOCK_SIZE` may need to increase (or the stereo buffer be heap-allocated) to avoid stack overflow in the speaker task. The plan includes bumping `TASK_SPK_STACK` from 4096 to 8192.

---

### 7. LED Management — WS2812B RGB

Replace the 4-pin `digitalWrite` LED system with **FastLED** — chosen for its abstraction layer (changing LED type later = one-line change):

```cpp
#include <FastLED.h>
#define LED_TYPE WS2812B
#define COLOR_ORDER GRB
static CRGB leds[WS2812_COUNT];

static void setAllLEDs(CRGB color) {
  fill_solid(leds, WS2812_COUNT, color);
  FastLED.show();
}

static void updateLEDs() {
  unsigned long now = millis();
  switch (currentState) {
    case STATE_SETUP:
      if (now - lastBlinkMs >= 500) {
        lastBlinkMs = now; blinkState = !blinkState;
        setAllLEDs(blinkState ? CRGB(0, 68, 0) : CRGB::Black); // dim green blink
      }
      break;
    case STATE_IDLE:      setAllLEDs(CRGB::Green);   break; // solid green
    case STATE_LISTENING: setAllLEDs(CRGB::Blue);    break; // solid blue
    case STATE_PROCESSING:
      if (now - lastBlinkMs >= 250) {
        lastBlinkMs = now; blinkState = !blinkState;
        setAllLEDs(blinkState ? CRGB(255, 136, 0) : CRGB::Black); // orange blink
      }
      break;
    case STATE_RESPONDING: setAllLEDs(CRGB(0, 255, 68)); break; // cyan-green
  }
}
```

> **Future LED type change**: swap `#define LED_TYPE WS2812B` for `APA102`, `SK6812`, `NEOPIXEL`, etc. — zero other code changes needed. This is the key advantage of FastLED over Adafruit_NeoPixel.

Setup: add `FastLED.addLeds<LED_TYPE, WS2812_PIN, COLOR_ORDER>(leds, WS2812_COUNT).setCorrection(TypicalLEDStrip); FastLED.setBrightness(80);`

---

### 8. Button Role Assignment — All 4 Buttons Mapped

The board has 4 physical buttons. Each gets a dedicated role in the firmware:

| Button | GPIO / EXIO | Detection | Role |
|---|---|---|---|
| **BOOT** | GPIO0 (direct) | Hardware ISR (falling edge) | 🎙️ Start listening (primary) |
| **KEY1** | TCA9555 EXIO9 | I²C polled task | 🔊 Volume UP (+10) |
| **KEY2** | TCA9555 EXIO10 | I²C polled task | 🎙️ Start listening (alternate) |
| **KEY3** | TCA9555 EXIO11 | I²C polled task | 🔉 Volume DOWN (−10) |

> [!NOTE]
> BOOT (GPIO0) keeps its ISR because it's a direct GPIO — fast and interrupt-capable. KEY1/2/3 are read via I²C through the TCA9555, so they **must be polled**, not interrupt-driven. A dedicated FreeRTOS task handles all three at 50 ms intervals (same pattern as the Waveshare demo's `Timer_Callback`).

The polled button task replaces the single `handleButton()` call in `loop()`. The ISR for BOOT remains in `setup()`:

```cpp
// --- Button polling task (Core 0, priority 3) ---
static void taskButtons(void* param) {
  for (;;) {
    unsigned long now = millis();

    // KEY1 → Volume UP
    if (Read_EXIO(EXIO_KEY1) == 0) {
      vTaskDelay(pdMS_TO_TICKS(10));  // debounce
      if (Read_EXIO(EXIO_KEY1) == 0) {
        adjustVolume(+10);
        while (Read_EXIO(EXIO_KEY1) == 0) vTaskDelay(pdMS_TO_TICKS(50)); // wait release
      }
    }

    // KEY2 → Start listening (same as BOOT)
    if (Read_EXIO(EXIO_KEY2) == 0) {
      vTaskDelay(pdMS_TO_TICKS(10));
      if (Read_EXIO(EXIO_KEY2) == 0) {
        buttonFlag = true;  // reuse existing flag
        while (Read_EXIO(EXIO_KEY2) == 0) vTaskDelay(pdMS_TO_TICKS(50));
      }
    }

    // KEY3 → Volume DOWN
    if (Read_EXIO(EXIO_KEY3) == 0) {
      vTaskDelay(pdMS_TO_TICKS(10));
      if (Read_EXIO(EXIO_KEY3) == 0) {
        adjustVolume(-10);
        while (Read_EXIO(EXIO_KEY3) == 0) vTaskDelay(pdMS_TO_TICKS(50));
      }
    }

    vTaskDelay(pdMS_TO_TICKS(50));
  }
}
```

Create task in `setup()` alongside the other FreeRTOS tasks:
```cpp
xTaskCreatePinnedToCore(taskButtons, "btn", 4096, NULL, 3, NULL, 0);
```

---

### 9. Software Volume Control — ES8311

Volume is **fully software-controlled** through the ES8311 codec via I²C. There is no hardware potentiometer involved. The ES8311 accepts a value from **0–100** (linear percentage mapped to its internal DAC attenuation register).

#### Global volume variable

```cpp
// --- Volume ---
#define VOLUME_DEFAULT   70    // startup volume (0–100)
#define VOLUME_STEP      10    // change per button press
#define VOLUME_MIN        0
#define VOLUME_MAX      100

static uint8_t currentVolume = VOLUME_DEFAULT;
static es8311_handle_t es_handle = NULL;  // kept globally so volume can be changed at runtime
```

The `es_handle` must be a **global or static** variable (not local to `initI2S()`) so `adjustVolume()` can call it at any time from any task.

#### Volume adjustment function

```cpp
static void adjustVolume(int8_t delta) {
  int16_t newVol = (int16_t)currentVolume + delta;
  if (newVol < VOLUME_MIN) newVol = VOLUME_MIN;
  if (newVol > VOLUME_MAX) newVol = VOLUME_MAX;
  currentVolume = (uint8_t)newVol;

  esp_err_t err = es8311_voice_volume_set(es_handle, currentVolume, NULL);
  if (err == ESP_OK) {
    Serial.printf("[VOL] Volume: %d%%\n", currentVolume);
    showVolumeFeedback();  // brief LED flash
  } else {
    Serial.printf("[VOL] Failed to set volume: %d\n", err);
  }
}
```

#### LED feedback during volume change

When volume is adjusted, flash all LEDs briefly white to give tactile-free feedback, then restore the current state color:

```cpp
static void showVolumeFeedback() {
  // Show volume level as a fill across the 5 LEDs
  // e.g. volume 0% = 0 lit, 50% = 2–3 lit, 100% = all 5 lit
  uint8_t litCount = (currentVolume * WS2812_COUNT + 50) / 100;  // round
  for (int i = 0; i < WS2812_COUNT; i++) {
    leds[i] = (i < litCount) ? CRGB::White : CRGB::Black;
  }
  FastLED.show();
  vTaskDelay(pdMS_TO_TICKS(400));  // hold 400ms
  // State color will be restored on next updateLEDs() call in loop()
}
```

> [!NOTE]
> This gives a **volume bar visualisation** using the 5 onboard LEDs:
> - 0 lit = muted / 0%
> - 1 lit ≈ 20%
> - 2 lit ≈ 40%
> - 3 lit ≈ 60%
> - 4 lit ≈ 80%
> - 5 lit = 100%
>
> It auto-resets back to the state color (green/blue/etc.) on the next `updateLEDs()` cycle.

> [!IMPORTANT]
> `showVolumeFeedback()` calls `vTaskDelay()` — it **must only be called from a FreeRTOS task context** (i.e. from `taskButtons`), never from an ISR or from `loop()` directly.

#### Volume persistence (optional future improvement)

To survive reboots, save `currentVolume` to NVS (ESP32 Non-Volatile Storage):
```cpp
#include <Preferences.h>
Preferences prefs;
// On startup: prefs.begin("vol", false); currentVolume = prefs.getUChar("v", VOLUME_DEFAULT);
// On change:  prefs.putUChar("v", currentVolume);
```
This is **not in scope** for the initial migration but takes ~5 lines to add later.

---

### 10. TCA9555 Expansion GPIO — External LEDs & Buttons

Based on the schematic, the available expansion pins are:

| EXIO Pin | Schematic Net | Safe to use? | Direction | Suggested Future Use |
|---|---|---|---|---|
| EXIO0 | `Extend_IO0` — expansion header | ✅ **Free** | OUTPUT | External LED, relay, indicator |
| EXIO1 | `Extend_IO1` — expansion header | ✅ **Free** | OUTPUT | External LED, relay, indicator |
| EXIO2 | `Extend_IO2` — expansion header | ✅ **Free** | OUTPUT | External LED, relay, indicator |
| EXIO3 | Not routed to expansion connector | ⚠️ Unconfirmed | — | Avoid until verified on hardware |
| EXIO4 | `Extend_IO4` — expansion header | ✅ **Free** | OUTPUT | External LED, relay, indicator |
| EXIO5 | Not routed to expansion connector | ⚠️ Unconfirmed | — | Avoid until verified on hardware |
| EXIO6 | `Camera_SEL` — camera mux | ❌ Board use | OUTPUT | Do not use |
| EXIO7 | USB D+/D- enable | ❌ **Critical** | OUTPUT HIGH | **Must remain HIGH** or USB/flashing breaks |
| EXIO8 | `PA_EN` — speaker amp power | ❌ Board use | OUTPUT | Already used by firmware |
| EXIO9 | `KEY1` — board button | ✅ Input | INPUT | Volume up (demo) / spare trigger |
| EXIO10 | `KEY2` — board button | ✅ Input | INPUT | **Listen trigger** (used by firmware) |
| EXIO11 | `KEY3` — board button | ✅ Input | INPUT | Volume down (demo) / spare trigger |
| EXIO12 | `Extend_IO12` — expansion header | ✅ **Free** | INPUT | External push button |
| EXIO13 | `Extend_IO13` — expansion header | ✅ **Free** | INPUT | External push button |
| EXIO14 | `Extend_IO14` — expansion header | ✅ **Free** | INPUT | External push button |
| EXIO15 | `Extend_IO15` — expansion header | ✅ **Free** | INPUT | External push button |

> [!IMPORTANT]
> **How to add an external LED in the future** (e.g., on EXIO0):
> ```cpp
> Mode_EXIO(TCA9555_EXIO0, 0); // Set as OUTPUT in TCA9555PWR_Init call
> Set_EXIO(TCA9555_EXIO0, true);  // Turn ON
> Set_EXIO(TCA9555_EXIO0, false); // Turn OFF
> ```
> Wire the LED anode to 3.3V (via 220Ω resistor) and cathode to the expansion header pin.

> [!IMPORTANT]
> **How to add an external button in the future** (e.g., on EXIO12):
> ```cpp
> Mode_EXIO(TCA9555_EXIO12, 1); // Set as INPUT in TCA9555PWR_Init call
> uint8_t state = Read_EXIO(TCA9555_EXIO12); // 0 = pressed (wire to GND)
> ```
> Wire button between the expansion header pin and GND. TCA9555 has internal pull-ups.

> [!NOTE]
> All TCA9555 I/O is **polled via I²C** — there are no hardware interrupts. Use a FreeRTOS task with `vTaskDelay(pdMS_TO_TICKS(50))` polling loop, exactly as the Waveshare `Timer_Callback` pattern.

> [!NOTE]
> **Initial `TCA9555PWR_Init()` bitmask** must be updated when adding new pins. The 16-bit value sets OUTPUT(0) or INPUT(1) for each pin. Current planned value:
> ```cpp
> // Bit positions:  15-14-13-12 | 11-10-9-8 | 7-6-5-4 | 3-2-1-0
> // Desired mode:   1  1  1  1  |  1  1  1  0 | 0  0  0  0 | 0  0  0  0
> //                (inputs)      (inputs+PA)   (outputs)    (outputs)
> TCA9555PWR_Init(0xFE00); // EXIO15-12 + EXIO11-9 as INPUT; EXIO8-0 as OUTPUT; EXIO7=OUTPUT forced HIGH after
> Set_EXIO(TCA9555_EXIO7, true); // Keep USB enabled
> Set_EXIO(TCA9555_EXIO8, true); // Enable speaker PA
> ```

---

### 10. Libraries to Install / Copy

| Library | Source | Action |
|---|---|---|
| `es8311` | `AudioDevBoardDatasheet/…/libraries/es8311/` | Copy to sketch folder or Arduino `libraries/` |
| `es7210` | `AudioDevBoardDatasheet/…/libraries/es7210/` | Copy to sketch folder or Arduino `libraries/` |
| `TCA9555` | `AudioDevBoardDatasheet/…/libraries/TCA9555/` | Copy to sketch folder or Arduino `libraries/` |
| **FastLED** | Arduino Library Manager | Install — replaces discrete LED pins |
| `ESP32-audioI2S` | Already in demo | Not needed (we use raw I2S, not file playback) |

The existing dependencies (`WebSocketsClient`, `ArduinoJson`, `ESP_I2S`, `WiFi`) remain unchanged.

---

### 11. Setup Sequence Change

**Old `setup()` order:**
1. GPIO init (LED pins + button)
2. PSRAM buffer alloc
3. Queue create
4. `initMicI2S()` + `initSpeakerI2S()`
5. WiFi + Auth + WS connect
6. FreeRTOS tasks

**New `setup()` order:**
1. GPIO init (WS2812 leds.begin + BOOT button)
2. PSRAM buffer alloc
3. Queue create
4. `Wire.begin(SDA, SCL)` — I2C bus first
5. `TCA9555PWR_Init(0x0E00)` — configure button/output pins
6. `initI2S()` — ES8311 + ES7210 + shared I2S + PA enable
7. WiFi + Auth + WS connect
8. FreeRTOS tasks

---

## Verification Plan

### Build Check
- Compile with `esp32s3` board target in Arduino IDE (or PlatformIO)
- Confirm no missing header or linker errors with new library paths

### Functional Tests (Hardware)
1. **LED test**: All 5 WS2812B LEDs cycle through state colors at boot
2. **Mic test**: Record 3 sec, check WAV is non-zero energy (VAD triggers)
3. **Speaker test**: Beep plays through ES8311 + PA amp at boot
4. **Button test**: BOOT button starts listening, KEY2 also starts listening
5. **Full cycle**: Press button → speak → receive TTS response → LEDs return to idle

### Regression Tests
- WebSocket reconnection after WiFi drop still works
- PSRAM allocation still succeeds (same sizes)
- VAD silence detection still triggers at correct threshold

---

## Risks & Notes

> [!WARNING]
> **Stereo I2S double-bandwidth**: Recording now reads 2x bytes (stereo), and playback now writes 2x bytes. Confirm PSRAM and queue sizes are still adequate. With 16 MB PSRAM this is fine, but the speaker task stack needs to be increased.

> [!NOTE]
> **EXIO7 USB warning from schematic**: The datasheet warns in Chinese: *"When EXIO7 is set LOW, GPIO19/GPIO20 USB function is not available and you must enter download mode before flashing."* — `TCA9555PWR_Init(0x0E00)` must keep EXIO7 HIGH (output, default).

> [!NOTE]
> **Single I2S in duplex**: ESP32-S3 I2S peripheral can operate in simplex TX or RX, but not true simultaneous full-duplex on `I2SClass`. The firmware's state machine already prevents simultaneous recording and playback — so the single `I2SClass` instance is safe. During `STATE_LISTENING`, only `readBytes()` is called; during `STATE_RESPONDING`, only `write()` is called.

---

## 💡 Future Feature Ideas

All features below are based on **confirmed onboard hardware** — no extra modules needed unless noted. Each is self-contained and can be added independently after the base migration is stable.

---

### 📷 Camera Connector — Visual Context for the AI

**Hardware confirmed**: DVP camera connector on the board, pins mapped in `Camera_Driver.h` (`esp_camera.h`, XCLK=GPIO43, PCLK=GPIO44, VSYNC=GPIO21, HREF=GPIO1, D0–D7 on GPIOs 2/17/18/39/45/46/47/48). Supports OV2640 and compatible modules.

#### Idea A — Multimodal "What do you see?" queries
Capture a JPEG when the user asks something visual (e.g. *"what's in front of me?"*), encode it as base64, and send it alongside the audio transcript to the server. The server passes both to a vision-capable LLM (GPT-4o, Claude 3, Gemini).

```
User presses button → audio captured → image captured → server receives {wav + jpeg}
                                                           ↓
                                            LLM sees both, replies with speech
```

> Effort: **Medium** — firmware side is ~50 lines. Server side needs a multimodal endpoint.

#### Idea B — Face-detection Wake Word
Use **ESP-WHO** (Espressif's on-device face detection library) to automatically activate the assistant when a face is detected in frame — no button press needed. LEDs could pulse slowly while watching, then turn blue when a face triggers listening.

> Effort: **High** — ESP-WHO requires ESP-IDF build system, not pure Arduino.

#### Idea C — QR Code Config Portal
Scan a QR code to update the server URL or WiFi credentials on the fly, without reflashing. Print a QR code pointing to `http://ip/configure` or encoding a config JSON.

> Effort: **Low-Medium** — `esp_qrcode` or `quirc` library handles decoding.

---

### 💾 SD Card — Logging, Caching & Config

**Hardware confirmed**: 1-bit SDIO on GPIO40 (CLK), GPIO42 (CMD), GPIO41 (D0) via `SD_MMC`. The `SD_Card.cpp` driver from the Waveshare demo is ready to use.

#### Idea A — Conversation Log
Save every exchange to a timestamped `.txt` file on the SD card:
```
[2026-06-01 17:43:12] USER: What's the weather like today?
[2026-06-01 17:43:15] BOT:  It's 24°C and sunny in your area.
```
Requires the RTC (already onboard) for accurate timestamps.

> Effort: **Very Low** — ~20 lines using `SD_MMC` + `PCF85063_Read_Time()`.

#### Idea B — TTS Audio Cache
Pre-generate and store common TTS phrases as `.wav` files on the SD card (e.g. *"I didn't catch that"*, *"Connecting…"*, *"Battery low"*). Play them instantly from the speaker without a network round-trip.

```cpp
// Instant local playback — no server needed
playFromSD("/sounds/connecting.wav");
```

> Effort: **Low** — files generated offline, playback via `SD_MMC` + `i2s.write()`.

#### Idea C — Config File (no reflashing)
Store `wifi_ssid`, `wifi_pass`, `server_url`, `volume` in a `/config.json` on the SD card. Read at boot with `ArduinoJson`. Change settings by editing the file from a PC — no USB cable or reflash needed.

> Effort: **Very Low** — ~30 lines, replaces the current hardcoded `#define` values.

#### Idea D — OTA via SD Card
Drop a new `firmware.bin` on the SD card. At boot, the firmware checks for it, flashes itself via `esp_ota_ops`, then deletes the file. Useful for field updates without WiFi.

> Effort: **Medium** — standard ESP32 OTA pattern applied to SD source.

---

### ⏰ RTC (PCF85063) — Time Awareness

**Hardware confirmed**: PCF85063 at I²C address `0x51`, already on the shared I²C bus. Has alarm and timer registers. Library in `RTC_PCF85063.h`.

#### Idea A — Time-aware Greetings
The assistant knows what time it is without asking the internet:
- *"Good morning!"* before 12:00
- *"Good evening!"* after 18:00
- *"It's 3 AM, are you sure you want to chat?"*

> Effort: **Very Low** — read `datetime.hour` from `PCF85063_Read_Time()`.

#### Idea B — Scheduled Alarms / Reminders
*"Remind me in 30 minutes"* → firmware sets a PCF85063 alarm → at trigger time, the assistant wakes up and speaks the reminder using cached TTS audio from SD.

> Effort: **Medium** — requires `PCF85063_Set_Alarm()` + interrupt pin wiring check.

#### Idea C — SD Log Timestamps
Pairs with Idea A of the SD section — every log line gets a real wall-clock timestamp instead of just `millis()`.

> Effort: **Trivial** — already solved by combining both features.

---

### 🔋 Battery Monitor (ADC GPIO8)

**Hardware confirmed**: Battery voltage divider on `BAT_ADC_PIN` (GPIO8), read via `BAT_Get_Volts()` in `BAT_Driver.h`. Returns voltage as a float.

#### Idea A — Low Battery Voice Alert
When battery drops below ~3.5V, the assistant speaks *"Battery is low"* (from SD cache) and the LEDs pulse red. Below 3.3V, mute the speaker and blink red to prevent codec brownout corruption.

```cpp
float volts = BAT_Get_Volts();
if (volts < 3.5f) warnLowBattery();
```

> Effort: **Very Low** — 15 lines + a cached audio file.

#### Idea B — Battery % via Voice Query
*"How's your battery?"* → assistant replies *"I'm at 72%"*. Map voltage range 3.3V–4.2V to 0–100%.

> Effort: **Very Low**.

---

### 🧠 Multimodal Super-feature: Camera + Audio + Vision LLM

Combines everything above into a single **"describe my environment"** mode:

1. User says *"look around"* → VAD triggers
2. Camera captures a JPEG → encoded to base64
3. Server receives: `{ audio: wav, image: jpeg_base64, timestamp: rtc_time }`
4. GPT-4o / Gemini 1.5 / Claude 3 Vision returns spoken description
5. Response is streamed back via WebSocket → speaker plays it
6. Log saved to SD card with timestamp

> Effort: **Medium-High** — most sub-components already exist individually. Main work is the server-side multimodal endpoint and the image+audio bundling in firmware.

---

### 🎤 Wake Word Detection — *"E aí, Teco!"*

**Infrastructure confirmed in demo**: The Waveshare LVGL demo already uses **Espressif ESP-SR** (`esp32-hal-sr.h`) running on the same ES7210 microphone + shared I2S bus. The engine supports two modes that switch automatically:
- `SR_MODE_WAKEWORD` — always listening for the trigger phrase, near-zero CPU in idle
- `SR_MODE_COMMAND` — after wake, listens for a spoken command

The demo even shows the two-stage flow: `SR_EVENT_WAKEWORD` → `SR_EVENT_WAKEWORD_CHANNEL` → `SR_EVENT_COMMAND` → `SR_EVENT_TIMEOUT`. **The firmware hook for "start listening" is literally a single callback event**.

---

#### ⚠️ The Portuguese Reality Check

The hard part is **not the firmware** — it's the wake word model. Espressif's WakeNet is a trained neural network, not a rule-based phoneme matcher. This means:

| Approach | Portuguese support | Effort | Cost |
|---|---|---|---|
| **Built-in WakeNet models** | ❌ English + Chinese only | — | Free |
| **Espressif Custom Service** | ✅ Any language | 2–3 weeks + fee | Commercial |
| **Edge Impulse (DIY)** | ✅ Any language | ~1 weekend | Free for personal use |
| **Picovoice Porcupine** | ✅ PT-BR supported | ~1 hour | Free tier available |

> [!NOTE]
> **"E aí, Teco"** is a great choice — 4 syllables with distinctive phonemes (the "aí" diphthong is very recognizable). Short enough for low latency, distinct enough to avoid false positives.

---

#### 🟢 Best Path: Edge Impulse (Recommended for this project)

[Edge Impulse](https://edgeimpulse.com) is a free platform that lets you train a custom TensorFlow Lite wake word model on your own audio samples and export it directly as Arduino-compatible code for the ESP32-S3.

**Steps:**
1. **Record ~150 samples** of *"E aí, Teco"* — different speakers, rooms, distances (~15 min total)
2. Record ~150 "noise" samples (background, other speech, silence)
3. Train a keyword classifier on Edge Impulse (automatic, ~5 min)
4. Export as **ESP32 Arduino library** → gets imported as a `.zip`
5. In firmware: replace `ESP_SR_My.begin_My(...)` with the Edge Impulse inference runner

The resulting model runs fully **on-device**, no internet needed, ~50–80KB flash, ~30KB RAM.

```
"E aí, Teco" detected on-device
        ↓
setState(STATE_LISTENING)   ← same as pressing the button
        ↓
Mic starts recording → VAD → send WAV via WebSocket
```

> Effort: **Medium** (~1 weekend for data collection + training + integration)  
> Cost: **Free** for personal/non-commercial use  
> Accuracy: **Good** (>95%) with 150+ diverse samples

---

#### 🟡 Alternative: Picovoice Porcupine

[Porcupine](https://picovoice.ai/platform/porcupine/) has a free tier with custom wake words and **explicitly supports PT-BR Portuguese**. You type the phrase, download the model `.ppn` file, and load it in firmware.

> Effort: **Low** (~a few hours)  
> Cost: Free tier (1 wake word, non-commercial)  
> Requires: Picovoice Arduino SDK, slightly different API than ESP-SR

---

#### Firmware Architecture Change Needed

> [!IMPORTANT]
> The current firmware only activates the mic in `STATE_LISTENING`. Wake word detection requires the mic to be **always on in the background** — even in `STATE_IDLE`.

The change is a new permanent `taskWakeWord` task (Core 0, low priority) that runs ESP-SR/Edge Impulse inference continuously, and fires `buttonFlag = true` when the wake phrase is confirmed:

```cpp
static void taskWakeWord(void* param) {
  // Initialize inference engine (Edge Impulse or Porcupine)
  wakeword_init();

  for (;;) {
    // Only run inference in IDLE state — mic free in other states
    if (currentState == STATE_IDLE) {
      if (wakeword_detect()) {          // blocking, ~100ms window
        Serial.println("[WAKE] 'E aí, Teco' detected!");
        buttonFlag = true;             // same path as physical button press
      }
    } else {
      vTaskDelay(pdMS_TO_TICKS(50));   // yield while busy
    }
  }
}
```

> [!NOTE]
> Because the state machine already prevents simultaneous recording + playback, and the wake word task only runs inference during `STATE_IDLE`, there's **no conflict** with the main mic/speaker architecture.

**LED integration**: While in `STATE_IDLE`, the LEDs could do a very slow dim pulse (breathing green) to signal "I'm listening for my name". When the wake word fires, they snap to solid blue instantly.

---

### 📊 Feature Priority Matrix

| Feature | Effort | Coolness | Dependencies |
|---|---|---|---|
| SD Config File | ⭐ Very Low | ⭐⭐⭐ | SD card |
| Conversation Log | ⭐ Very Low | ⭐⭐⭐ | SD + RTC |
| Battery Voice Alert | ⭐ Very Low | ⭐⭐ | BAT pin |
| Time-aware Greetings | ⭐ Very Low | ⭐⭐ | RTC |
| TTS Audio Cache (SD) | ⭐⭐ Low | ⭐⭐⭐⭐ | SD |
| **Wake Word PT (Porcupine)** | **⭐⭐ Low** | **⭐⭐⭐⭐⭐** | **Picovoice SDK** |
| QR Code Config | ⭐⭐ Low-Med | ⭐⭐⭐ | Camera |
| **Wake Word PT (Edge Impulse)** | **⭐⭐⭐ Medium** | **⭐⭐⭐⭐⭐** | **Edge Impulse + audio samples** |
| OTA via SD | ⭐⭐⭐ Medium | ⭐⭐⭐⭐ | SD |
| Scheduled Alarms | ⭐⭐⭐ Medium | ⭐⭐⭐⭐ | RTC |
| Multimodal (Camera+AI) | ⭐⭐⭐⭐ High | ⭐⭐⭐⭐⭐ | Camera + Server |
| Face-detection Wake | ⭐⭐⭐⭐⭐ Very High | ⭐⭐⭐⭐⭐ | Camera + ESP-IDF |

