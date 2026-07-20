#pragma once
/**
 * battery.h — monitor de bateria (checklist 2.4).
 *
 * Só medição e sinalização: NÃO há corte automático por bateria baixa. O pack
 * Li-ion tem PCM próprio (~2,5 V) para proteger a célula; um corte em software
 * só evitaria brownout do codec, e foi decidido contra por não valer o risco de
 * desligar o robô sozinho por causa de uma leitura ruim.
 */

#include <Arduino.h>

/** analogReadResolution(12). Chamar uma vez no setup. */
void batteryInit();

/** Uma volta do amostrador. Chamada do taskButtons (ui.cpp), que já é um laço
 *  lento no core 0 — evita gastar stack numa task só para isto. */
void batteryTick();

/** Última tensão filtrada da célula, em volts. 0.0 antes da primeira amostra. */
float batteryVolts();

/** true depois da primeira amostra válida. Antes disso batteryVolts() não
 *  significa nada e ninguém deve decidir com base nele. */
bool batteryHasReading();

/** Abaixo de BAT_LOW_VOLTS. Sempre false enquanto !batteryHasReading(). */
bool batteryIsLow();

/** true quando já passou BAT_REPORT_MS desde o último report — consome o flag. */
bool batteryShouldReport();
