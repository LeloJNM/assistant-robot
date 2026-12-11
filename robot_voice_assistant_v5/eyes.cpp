#include <math.h>

#include "eyes.h"
#include "pins.h"

/* Períodos dos padrões (ms). Os de piscada espelham os dos WS2812 em
 * updateLEDs() — quem olha de fora e quem abre a carcaça veem o mesmo ritmo. */
#define EYES_BLINK_SLOW_MS   500
#define EYES_BLINK_FAST_MS   250
#define EYES_ALT_SLOW_MS     800
#define EYES_TALK_CLOSED_MS  110    // olho fechado em cada piscada da dupla
#define EYES_TALK_GAP_MS     140    // aberto entre as duas piscadas
#define EYES_TALK_PERIOD_MS  2200   // ciclo inteiro; o resto é a pausa de olhos abertos
#define EYES_BREATHE_MS      3000   // ciclo completo (inspira + expira)
#define EYES_FADE_STEP_MS    15

static EyePattern currentPattern = EYES_OFF;
static unsigned long patternStartMs = 0;
static uint8_t curLeft = 0, curRight = 0;   // último duty escrito (para fades)

/* Correção de gama: o olho percebe brilho de forma ~logarítmica, então uma rampa
 * linear de duty parece "acender rápido e ficar saturado". Elevar ao quadrado
 * aproxima o suficiente para 8 bits. */
static uint8_t gamma8(float x) {
  if (x <= 0.0f) return 0;
  if (x >= 1.0f) return EYE_DUTY_MAX;
  return (uint8_t)(x * x * EYE_DUTY_MAX + 0.5f);
}

void eyesInit() {
  ledcAttach(EYE_LEFT_PIN,  EYE_PWM_FREQ_HZ, EYE_PWM_BITS);
  ledcAttach(EYE_RIGHT_PIN, EYE_PWM_FREQ_HZ, EYE_PWM_BITS);
  eyesSet(0, 0);
}

void eyesSet(uint8_t left, uint8_t right) {
  curLeft = left;
  curRight = right;
  ledcWrite(EYE_LEFT_PIN,  left);
  ledcWrite(EYE_RIGHT_PIN, right);
}

void eyesSetPattern(EyePattern pattern) {
  if (pattern == currentPattern) return;
  currentPattern = pattern;
  patternStartMs = millis();
}

void eyesTick() {
  const unsigned long t = millis() - patternStartMs;

  switch (currentPattern) {
    case EYES_OFF: eyesSet(0, 0); break;
    case EYES_ON:  eyesSet(EYE_DUTY_MAX, EYE_DUTY_MAX); break;

    case EYES_BLINK_SLOW:
    case EYES_BLINK_FAST: {
      const unsigned long half = (currentPattern == EYES_BLINK_SLOW)
                                   ? EYES_BLINK_SLOW_MS : EYES_BLINK_FAST_MS;
      const bool on = ((t / half) % 2) == 0;
      const uint8_t d = on ? EYE_DUTY_MAX : 0;
      eyesSet(d, d);
      break;
    }

    case EYES_ALT_SLOW: {
      const bool leftOn = ((t / EYES_ALT_SLOW_MS) % 2) == 0;
      eyesSet(leftOn ? EYE_DUTY_MAX : 0, leftOn ? 0 : EYE_DUTY_MAX);
      break;
    }

    case EYES_TALK: {
      // Piscada dupla com os dois olhos juntos logo no início do ciclo, depois
      // pausa aberta. Fase 0 = entrada no estado, então a fala começa piscando.
      const unsigned long p = t % EYES_TALK_PERIOD_MS;
      const unsigned long secondStart = EYES_TALK_CLOSED_MS + EYES_TALK_GAP_MS;
      const bool closed = (p < EYES_TALK_CLOSED_MS) ||
                          (p >= secondStart && p < secondStart + EYES_TALK_CLOSED_MS);
      const uint8_t d = closed ? 0 : EYE_DUTY_MAX;
      eyesSet(d, d);
      break;
    }

    case EYES_BREATHE: {
      // Cosseno levantado: 0 → 1 → 0 ao longo de um ciclo, sem degrau nas pontas.
      const float phase = (float)(t % EYES_BREATHE_MS) / EYES_BREATHE_MS;
      const float x = 0.5f - 0.5f * cosf(2.0f * (float)M_PI * phase);
      const uint8_t d = gamma8(x);
      eyesSet(d, d);
      break;
    }
  }
}

void eyesBlinkBlocking(int count, uint16_t onMs, uint16_t offMs) {
  for (int i = 0; i < count; i++) {
    eyesSet(EYE_DUTY_MAX, EYE_DUTY_MAX);
    delay(onMs);
    eyesSet(0, 0);
    delay(offMs);
  }
}

/* Rampa em brilho percebido (gamma8 por cima), de `from` até `to` em [0,1]. */
static void fade(float from, float to, uint16_t durationMs) {
  const int steps = max(1, durationMs / EYES_FADE_STEP_MS);
  for (int i = 0; i <= steps; i++) {
    const float x = from + (to - from) * ((float)i / steps);
    const uint8_t d = gamma8(x);
    eyesSet(d, d);
    delay(EYES_FADE_STEP_MS);
  }
}

void eyesFadeIn(uint16_t durationMs) { fade(0.0f, 1.0f, durationMs); }

void eyesFadeOut(uint16_t durationMs) {
  // Parte de onde está: se o preview do long-press já apagou os olhos, não
  // pode dar um flash cheio antes de dormir. Inverte a gama para voltar ao
  // espaço perceptual em que fade() trabalha.
  const uint8_t cur = max(curLeft, curRight);
  const float from = sqrtf((float)cur / EYE_DUTY_MAX);
  fade(from, 0.0f, durationMs);
}
