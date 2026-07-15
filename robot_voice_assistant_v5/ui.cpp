#include "esp_sleep.h"
#include "driver/rtc_io.h"

#include "ui.h"
#include "state.h"
#include "config.h"
#include "audio.h"
#include "net.h"
#include "TCA9555PWR.h"

/* ======================= LEDS ======================= */

static CRGB leds[WS2812_COUNT];
static unsigned long lastBlinkMs = 0;
static bool blinkState = false;

void uiInitLeds() {
  FastLED.addLeds<WS2812B, WS2812_PIN, RGB>(leds, WS2812_COUNT)
         .setCorrection(TypicalLEDStrip);
  FastLED.setBrightness(80);
}

void setAllLEDs(CRGB color) {
  fill_solid(leds, WS2812_COUNT, color);
  FastLED.show();
}

void showBootStage(CRGB color, int litCount) {
  for (int i = 0; i < WS2812_COUNT; i++) {
    leds[i] = (i < litCount) ? color : CRGB::Black;
  }
  FastLED.show();
}

void showErrorLEDs(int blinkCount) {
  for (int i = 0; i < blinkCount; i++) {
    setAllLEDs(CRGB::Red);
    delay(300);
    setAllLEDs(CRGB::Black);
    delay(200);
  }
}

void updateLEDs() {
  unsigned long now = millis();
  switch (currentState) {
    case STATE_SETUP:
      if (now - lastBlinkMs >= 500) {
        lastBlinkMs = now; blinkState = !blinkState;
        setAllLEDs(blinkState ? CRGB(0, 68, 0) : CRGB::Black);
      }
      break;

    case STATE_PROVISIONING:
      // Magenta pulsando devagar = "me configure pelo celular". Cor exclusiva
      // deste estado de propósito: é o sinal de que o SoftAP está no ar.
      // O estado ainda não é alcançável (ver 1.1 no checklist), mas o LED já
      // existe para não virar detalhe esquecido depois.
      if (now - lastBlinkMs >= 800) {
        lastBlinkMs = now; blinkState = !blinkState;
        setAllLEDs(blinkState ? CRGB::Magenta : CRGB::Black);
      }
      break;

    case STATE_IDLE:      setAllLEDs(CRGB::Green);        break;
    case STATE_LISTENING: setAllLEDs(CRGB::Blue);         break;

    case STATE_PROCESSING:
      if (now - lastBlinkMs >= 250) {
        lastBlinkMs = now; blinkState = !blinkState;
        setAllLEDs(blinkState ? CRGB(255, 136, 0) : CRGB::Black);
      }
      break;

    case STATE_RESPONDING: setAllLEDs(CRGB(0, 255, 68));  break;
  }
}

/* ======================= VOLUME ======================= */

static void showVolumeFeedback() {
  uint8_t litCount = (cfg.volume * WS2812_COUNT + 50) / 100;
  for (int i = 0; i < WS2812_COUNT; i++) {
    leds[i] = (i < litCount) ? CRGB::White : CRGB::Black;
  }
  FastLED.show();
  vTaskDelay(pdMS_TO_TICKS(400));
}

void adjustVolume(int8_t delta) {
  int16_t newVol = (int16_t)cfg.volume + delta;
  if (newVol < VOLUME_MIN) newVol = VOLUME_MIN;
  if (newVol > VOLUME_MAX) newVol = VOLUME_MAX;

  // No mínimo/máximo o valor não muda: não reescreve o NVS (desgaste de flash à
  // toa), mas ainda pisca o feedback — o usuário apertou o botão e merece ver
  // onde o volume está.
  if ((uint8_t)newVol != cfg.volume) {
    cfg.volume = (uint8_t)newVol;
    audioSetVolume(cfg.volume);
    saveVolume();
  }
  showVolumeFeedback();
}

/* ======================= DEEP SLEEP ======================= */

void enterDeepSleep() {
  Serial.println("[SLEEP] Entering deep sleep...");

  for (int b = 80; b >= 0; b -= 4) {
    FastLED.setBrightness(b);
    setAllLEDs(CRGB::Purple);
    delay(30);
  }
  setAllLEDs(CRGB::Black);

  audioPaEnable(false);
  netShutdown();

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

/* ======================= BOTÕES ======================= */

static volatile bool buttonFlag = false;
static volatile unsigned long lastButtonMs = 0;
static volatile unsigned long btnPressStartMs = 0;
static volatile bool btnIsHeld = false;
static volatile bool btnWasReleased = false;
static bool btnLongPressHandled = false;

static void IRAM_ATTR buttonISR() {
  unsigned long now = millis();
  if (now - lastButtonMs < DEBOUNCE_MS) return;
  lastButtonMs = now;

  if (digitalRead(BUTTON_PIN) == LOW) {
    btnPressStartMs = now;
    btnIsHeld = true;
    btnWasReleased = false;
    btnLongPressHandled = false;
  } else if (btnIsHeld) {
    btnIsHeld = false;
    btnWasReleased = true;
  }
}

void uiInitButtons() {
  pinMode(BUTTON_PIN, INPUT_PULLUP);
  pinMode(EXT_PTT_PIN, INPUT_PULLUP);
  pinMode(EXT_SLEEP_PIN, INPUT_PULLUP);
  attachInterrupt(digitalPinToInterrupt(BUTTON_PIN), buttonISR, CHANGE);
}

void handleGPIO0Button() {
  // TODO(1.1): este é o ponto de entrada do PROVISIONING por long-press. Hoje o
  // BOOT só distingue click (falar) de long-press de 3 s (deep sleep). A 1.1
  // acrescenta um terceiro limiar — segurar ~10 s entra em PROVISIONING em vez
  // de dormir — reusando btnPressStartMs, sem ISR nova.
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

void handleButton() {
  if (!buttonFlag) return;
  buttonFlag = false;

  // Só faz sentido gravar se a WS está de pé — o WAV não teria pra onde ir.
  if (currentState == STATE_IDLE && wsConnected) {
    Serial.println("[BTN] Click -> start listening");
    enqueueBeep();

    audioStartListening();
    netResetResponseState();
    wsDoneReceived = false;
    setState(STATE_LISTENING);
  }
}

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

void uiStartButtonTask() {
  xTaskCreatePinnedToCore(taskButtons, "btn", TASK_BTN_STACK, NULL, TASK_BTN_PRIO, NULL, 0);
}
