#include "esp_sleep.h"
#include "driver/rtc_io.h"

#include "ui.h"
#include "eyes.h"
#include "state.h"
#include "config.h"
#include "audio.h"
#include "net.h"
#include "battery.h"
#include "TCA9555PWR.h"

/* ======================= LEDS ======================= */

static CRGB leds[WS2812_COUNT];
static unsigned long lastBlinkMs = 0;
static bool blinkState = false;

// Enquanto o BOOT está segurado além dos 3 s, o LED vira "preview" da ação que vai
// acontecer ao soltar. Nesse intervalo updateLEDs() sai de fininho para não brigar
// pelos mesmos LEDs a cada volta do loop().
static bool btnHintActive = false;

static void applyBatteryOverlay();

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
  // Os olhos não têm "stages": ficam acesos fracos ("acordando") durante todo o
  // setup(). Reescrito aqui porque cada retry do boot chama showErrorLEDs (que
  // apaga os olhos) e depois showBootStage de novo.
  eyesSet(EYE_DUTY_BOOT, EYE_DUTY_BOOT);
}

void showErrorLEDs(int blinkCount) {
  for (int i = 0; i < blinkCount; i++) {
    setAllLEDs(CRGB::Red);
    eyesSet(EYE_DUTY_MAX, EYE_DUTY_MAX);
    delay(300);
    setAllLEDs(CRGB::Black);
    eyesSet(0, 0);
    delay(200);
  }
}

/* Cada estado tem uma cor nos WS2812 (dentro da carcaça) e um ritmo nos olhos
 * (fora). Os dois são escolhidos aqui, lado a lado, para não divergirem. */
void updateLEDs() {
  if (btnHintActive) return;   // long-press em curso: o preview manda nos LEDs

  unsigned long now = millis();
  switch (currentState) {
    case STATE_SETUP:
      if (now - lastBlinkMs >= 500) {
        lastBlinkMs = now; blinkState = !blinkState;
        setAllLEDs(blinkState ? CRGB(0, 68, 0) : CRGB::Black);
      }
      eyesSetPattern(EYES_BLINK_SLOW);
      break;

    case STATE_PROVISIONING:
      // Magenta pulsando devagar = "me configure pelo celular". Cor exclusiva
      // deste estado de propósito: é o sinal de que o SoftAP está no ar. Quem
      // chama daqui é o loop do portal (provisioning.cpp), não o loop() do .ino.
      if (now - lastBlinkMs >= 800) {
        lastBlinkMs = now; blinkState = !blinkState;
        setAllLEDs(blinkState ? CRGB::Purple : CRGB::Black);
      }
      eyesSetPattern(EYES_ALT_SLOW);
      break;

    case STATE_IDLE:
      setAllLEDs(CRGB::Green);
      eyesSetPattern(EYES_BREATHE);
      break;

    case STATE_LISTENING:
      setAllLEDs(CRGB::Blue);
      eyesSetPattern(EYES_ON);
      break;

    case STATE_PROCESSING:
      if (now - lastBlinkMs >= 250) {
        lastBlinkMs = now; blinkState = !blinkState;
        setAllLEDs(blinkState ? CRGB(255, 136, 0) : CRGB::Black);
      }
      eyesSetPattern(EYES_BLINK_FAST);
      break;

    case STATE_RESPONDING:
      setAllLEDs(CRGB(0, 255, 68));
      eyesSetPattern(EYES_ALT_FAST);
      break;
  }
  eyesTick();

  applyBatteryOverlay();
}

/* Bateria baixa é um estado que dura HORAS (não há corte automático), então não
 * podia virar uma cor de tela cheia: vermelho piscando já é showErrorLEDs, e
 * verde/azul/magenta/roxo/laranja já são estados. A distinção aqui é ESPACIAL —
 * um único LED vermelho fixo, os outros 4 seguem comunicando o estado. */
static void applyBatteryOverlay() {
  if (!batteryIsLow()) return;
  leds[BAT_LOW_LED_INDEX] = CRGB::Red;
  FastLED.show();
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
  eyesFadeOut(600);   // os olhos "fecham" — sinal de fora da carcaça de que dormiu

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
static volatile unsigned long btnReleaseMs = 0;
static volatile bool btnIsHeld = false;
static volatile bool btnWasReleased = false;

static void IRAM_ATTR buttonISR() {
  unsigned long now = millis();
  if (now - lastButtonMs < DEBOUNCE_MS) return;
  lastButtonMs = now;

  if (digitalRead(BUTTON_PIN) == LOW) {
    btnPressStartMs = now;
    btnIsHeld = true;
    btnWasReleased = false;
  } else if (btnIsHeld) {
    btnIsHeld = false;
    btnReleaseMs = now;   // a duração do press é decidida no soltar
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
  // Rede de segurança para a borda de release comida pelo debounce da ISR: num tap
  // mais curto que DEBOUNCE_MS (80 ms — bem dentro do alcance humano) a ISR descarta
  // a borda de subida e btnIsHeld ficaria true para sempre. Como a decisão agora sai
  // no soltar, isso travaria o botão; antes da 1.1 era pior, porque o press eterno
  // cruzava os 3 s sozinho e a placa dormia sem ninguém pedir. O digitalRead resolve
  // pelo estado real do pino. A janela de DEBOUNCE_MS evita ler o repique mecânico
  // do início do press como se fosse um release.
  if (btnIsHeld && (millis() - btnPressStartMs) > DEBOUNCE_MS &&
      digitalRead(BUTTON_PIN) == HIGH) {
    btnIsHeld = false;
    btnReleaseMs = millis();
    btnWasReleased = true;
  }

  // Três ações no mesmo botão, decididas pela duração do press (limiares em pins.h).
  // Nada dispara enquanto o botão está segurado: o v5 até a 0.5 dormia assim que
  // cruzava os 3 s, o que tornava impossível chegar aos 10 s do PROVISIONING. Agora
  // o LED antecipa a ação e a decisão sai no soltar.
  if (btnIsHeld) {
    unsigned long heldMs = millis() - btnPressStartMs;

    // 0 = abaixo dos 3 s (não pinta nada: um click não deve apagar a cor do estado
    // atual), 1 = faixa do deep sleep, 2 = faixa do provisioning.
    static uint8_t lastBand = 0;
    uint8_t band = 0;
    if      (heldMs >= PROVISIONING_LONG_PRESS_MS) band = 2;
    else if (heldMs >= DEEP_SLEEP_LONG_PRESS_MS)   band = 1;

    if (band != 0 && band != lastBand) {
      lastBand = band;
      btnHintActive = true;
      setAllLEDs(band == 2 ? CRGB::Magenta   // = cor do PROVISIONING
                           : CRGB::Purple);  // = cor do deep sleep
      // Olhos: faixa do sleep = fecham (preview de dormir); faixa do
      // provisioning = alternância lenta, o mesmo ritmo do portal.
      if (band == 2) eyesSetPattern(EYES_ALT_SLOW);
      else           eyesSet(0, 0);
    }
    // updateLEDs() sai cedo enquanto btnHintActive; a alternância do preview
    // de provisioning precisa ser animada daqui.
    if (band == 2) eyesTick();
    if (band == 0) lastBand = 0;
  }

  if (!btnWasReleased) return;
  btnWasReleased = false;
  btnHintActive = false;

  unsigned long heldMs = btnReleaseMs - btnPressStartMs;

  if (heldMs >= PROVISIONING_LONG_PRESS_MS) {
    Serial.printf("[BTN] Long-press %lu ms -> PROVISIONING\n", heldMs);
    requestProvisioning();   // não retorna: marca a flag no NVS e reinicia
  } else if (heldMs >= DEEP_SLEEP_LONG_PRESS_MS) {
    Serial.printf("[BTN] Long-press %lu ms -> deep sleep\n", heldMs);
    enterDeepSleep();
  } else {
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
        const unsigned long pressStartMs = millis();
        bool provisioningPreview = false;

        while (digitalRead(EXT_SLEEP_PIN) == LOW) {
          if (!provisioningPreview &&
              millis() - pressStartMs >= EXT_PROVISIONING_LONG_PRESS_MS) {
            provisioningPreview = true;
            btnHintActive = true;
            setAllLEDs(CRGB::Purple);
            eyesSetPattern(EYES_ALT_SLOW);
          }
          // Com btnHintActive o loop() não anima os olhos; este laço já acorda
          // a cada 50 ms, então a alternância do preview é tocada daqui.
          if (provisioningPreview) eyesTick();
          vTaskDelay(pdMS_TO_TICKS(50));
        }

        btnHintActive = false;
        const unsigned long heldMs = millis() - pressStartMs;
        if (heldMs >= EXT_PROVISIONING_LONG_PRESS_MS) {
          Serial.printf("[BTN] IO4 long-press %lu ms -> PROVISIONING\n", heldMs);
          requestProvisioning();
        }

        Serial.printf("[BTN] IO4 sleep button %lu ms -> DEEP SLEEP\n", heldMs);
        enterDeepSleep();
      }
    }

    // Carona neste laço em vez de uma task própria: aqui já se acorda a cada
    // 50 ms no core 0, e batteryTick() sai na hora se não deu o intervalo.
    batteryTick();

    vTaskDelay(pdMS_TO_TICKS(50));
  }
}

void uiStartButtonTask() {
  xTaskCreatePinnedToCore(taskButtons, "btn", TASK_BTN_STACK, NULL, TASK_BTN_PRIO, NULL, 0);
}
