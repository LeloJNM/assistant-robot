#pragma once
/**
 * eyes.h — os "olhos" do robô: 2 LEDs azuis comuns (EYE_LEFT_PIN / EYE_RIGHT_PIN)
 * com PWM via LEDC.
 *
 * Os WS2812 ficam dentro da carcaça e sinalizam por COR. Os olhos são a versão
 * visível de fora, monocromática, então cada estado vira um RITMO (piscada,
 * alternância esquerda/direita) ou uma INTENSIDADE (respiração, fade). A tabela
 * cor → padrão está em updateLEDs() (ui.cpp), que é quem escolhe o padrão; aqui
 * só se anima.
 */

#include <Arduino.h>

enum EyePattern : uint8_t {
  EYES_OFF,          // apagados (preview de "vai dormir")
  EYES_ON,           // os dois acesos cheio, fixos — "atento" (LISTENING)
  EYES_BLINK_SLOW,   // os dois piscando a 500 ms — esperando WS (STATE_SETUP)
  EYES_BLINK_FAST,   // os dois piscando a 250 ms — pensando (PROCESSING)
  EYES_BREATHE,      // respiração lenta, os dois juntos — vivo (IDLE)
  EYES_ALT_SLOW,     // alterna esq/dir a 800 ms — "me configure" (PROVISIONING)
  EYES_TALK,         // acesos, piscada dupla sincronizada + pausa — falando (RESPONDING)
};

/** Configura os dois canais LEDC. Chamar logo depois de uiInitLeds(). */
void eyesInit();

/** Escreve os dois olhos direto (0..EYE_DUTY_MAX). Para sequências bloqueantes
 *  (erro, fade) e previews de long-press; o próximo eyesTick() com padrão ativo
 *  retoma a animação por cima. */
void eyesSet(uint8_t left, uint8_t right);

/** Troca o padrão. Idempotente: repetir o mesmo padrão não reinicia a fase, para
 *  que updateLEDs() possa chamar isto a cada volta do loop() sem engasgar a animação. */
void eyesSetPattern(EyePattern pattern);

/** Uma volta da animação do padrão atual. Não bloqueia. Chamada por updateLEDs(). */
void eyesTick();

/** N piscos bloqueantes (onMs aceso / offMs apagado). Espelha showErrorLEDs(). */
void eyesBlinkBlocking(int count, uint16_t onMs, uint16_t offMs);

/** Fade bloqueante de 0 → cheio (boot) e de cheio → 0 (deep sleep). */
void eyesFadeIn(uint16_t durationMs);
void eyesFadeOut(uint16_t durationMs);
