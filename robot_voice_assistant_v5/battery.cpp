#include "battery.h"
#include "pins.h"
#include "state.h"

static float   emaVolts      = 0.0f;
static bool    hasReading    = false;
static float   lastLoggedV   = 0.0f;
static uint32_t lastSampleMs = 0;
static uint32_t lastReportMs = 0;

void batteryInit() {
  analogReadResolution(12);
  Serial.printf("[BAT] Monitor ativo no GPIO%d (divisor %.1f, offset %.6f)\n",
                BAT_ADC_PIN, BAT_DIVIDER_RATIO, BAT_CAL_OFFSET);
}

/** Mediana de N leituras. Mediana e não média: spike de ADC é outlier, não
 *  ruído gaussiano — a média deixa o spike vazar para o resultado. */
static uint32_t medianMillivolts() {
  uint32_t s[BAT_MEDIAN_SAMPLES];
  for (int i = 0; i < BAT_MEDIAN_SAMPLES; i++) {
    s[i] = analogReadMilliVolts(BAT_ADC_PIN);
  }
  // Insertion sort: N=5, não vale nada mais elaborado.
  for (int i = 1; i < BAT_MEDIAN_SAMPLES; i++) {
    uint32_t key = s[i];
    int j = i - 1;
    while (j >= 0 && s[j] > key) { s[j + 1] = s[j]; j--; }
    s[j + 1] = key;
  }
  return s[BAT_MEDIAN_SAMPLES / 2];
}

void batteryTick() {
  uint32_t now = millis();
  if (now - lastSampleMs < BAT_SAMPLE_MS) return;
  lastSampleMs = now;

  // Durante o TTS o PA puxa corrente e afunda a tensão transitoriamente: medir
  // aqui daria uma leitura pessimista que não reflete o estado da célula.
  if (currentState == STATE_RESPONDING) return;

  uint32_t mv = medianMillivolts();
  float volts = ((float)mv * BAT_DIVIDER_RATIO / 1000.0f) / BAT_CAL_OFFSET;

  if (!hasReading) {
    // Semear o EMA com a PRIMEIRA mediana, não com zero. Semeado em zero ele
    // sobe a partir de 0 V e passa vários ciclos abaixo de BAT_LOW_VOLTS,
    // acendendo "bateria baixa" com a célula cheia.
    emaVolts   = volts;
    hasReading = true;
    lastLoggedV = volts;
    Serial.printf("[BAT] Primeira leitura: %.2f V (%lu mV no pino)\n",
                  emaVolts, (unsigned long)mv);
    return;
  }

  emaVolts = BAT_EMA_ALPHA * volts + (1.0f - BAT_EMA_ALPHA) * emaVolts;

  if (fabsf(emaVolts - lastLoggedV) >= BAT_LOG_DELTA) {
    lastLoggedV = emaVolts;
    Serial.printf("[BAT] %.2f V%s\n", emaVolts, batteryIsLow() ? "  [BAIXA]" : "");
  }
}

float batteryVolts() { return emaVolts; }

bool batteryHasReading() { return hasReading; }

bool batteryIsLow() { return hasReading && emaVolts < BAT_LOW_VOLTS; }

bool batteryShouldReport() {
  if (!hasReading) return false;
  uint32_t now = millis();
  if (now - lastReportMs < BAT_REPORT_MS) return false;
  lastReportMs = now;
  return true;
}
