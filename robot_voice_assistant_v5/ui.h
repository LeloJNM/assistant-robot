#pragma once
/**
 * ui.h — LEDs WS2812B (FastLED), botões (BOOT/PTT/sleep + KEY1..3 do TCA9555),
 * controle de volume e deep sleep.
 */

#include <Arduino.h>
#include <FastLED.h>
#include "pins.h"

/** Inicializa FastLED. Chamar cedo no setup(): é o primeiro sinal de vida. */
void uiInitLeds();

/** Configura os pinos dos botões diretos e arma a ISR do BOOT. */
void uiInitButtons();

/** Sobe a task de polling dos botões (KEY1..3 via I2C + PTT/sleep). */
void uiStartButtonTask();

void setAllLEDs(CRGB color);
void showBootStage(CRGB color, int litCount = WS2812_COUNT);
void showErrorLEDs(int blinkCount = 5);

/** Pinta os LEDs conforme currentState. Chamar do loop(). */
void updateLEDs();

/** Soma delta ao volume (clampado), aplica no codec e persiste no NVS. */
void adjustVolume(int8_t delta);

void enterDeepSleep();

/** Trata long-press (deep sleep) e click do BOOT. Chamar do loop(). */
void handleGPIO0Button();

/** Consome o pedido de "começar a ouvir" vindo dos botões. Chamar do loop(). */
void handleButton();
