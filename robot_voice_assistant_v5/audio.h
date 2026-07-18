#pragma once
/**
 * audio.h — codecs (ES8311 DAC / ES7210 ADC), barramento I2S compartilhado,
 * gravação com VAD e reprodução.
 *
 * Fluxo de captura: taskMicrophone lê o I2S em TDM estéreo, faz downmix p/ mono,
 * acumula em `recordBuffer` (PSRAM) e aplica o VAD (RMS por chunk). Quando o VAD
 * corta (ou o buffer enche), marca `recordingReady` — quem envia é a taskNetwork.
 *
 * Fluxo de reprodução: net.cpp empurra os frames PCM16 16 kHz que descem da WS
 * via `audioEnqueuePcm`; taskSpeaker consome a fila, duplica mono→estéreo e
 * escreve no I2S.
 */

#include <Arduino.h>

/* --- Estado da gravação (compartilhado com net.cpp) --- */
extern int16_t* recordBuffer;
extern volatile size_t recordSampleCount;
extern volatile bool  recordingReady;   // buffer pronto p/ enviar
extern volatile bool  micDone;          // VAD cortou / buffer cheio
extern volatile unsigned long listenStartMs;

/* --- Instrumentação do orçamento de latência (checklist 2.2) ---
 * `vadCutMs` é o marco zero do turno: o millis() em que o VAD cortou a fala.
 * Todos os logs [LAT] do device são deltas contra ele, para o serial sozinho já
 * dar o time-to-first-audio decomposto (VAD -> WAV -> upload -> ... -> alto-
 * falante) sem precisar cruzar relógios com o servidor. Só observação: nenhum
 * consumidor decide nada com base nesses valores. */
extern volatile unsigned long vadCutMs;

/** Aloca recordBuffer (PSRAM) e a fila do alto-falante. false = fatal. */
bool audioAllocBuffers();

/** Inicializa I2C, TCA9555, ES8311, ES7210 e o barramento I2S. false = fatal. */
bool audioInit();

/** Sobe as tasks de microfone e alto-falante. */
void audioStartTasks();

/** Aplica volume 0..100 no ES8311. */
void audioSetVolume(uint8_t volume);

/** Liga/desliga o amplificador do alto-falante (EXIO_PA_EN). */
void audioPaEnable(bool on);

/** Zera o estado de gravação e arma o VAD — chamado ao entrar em LISTENING. */
void audioStartListening();

/**
 * Empacota o que foi gravado num WAV (16 kHz mono 16-bit) alocado em PSRAM.
 * Devolve nullptr se não houver amostras ou faltar memória.
 * O chamador é dono do ponteiro e deve liberar com `heap_caps_free`.
 */
uint8_t* audioBuildWav(size_t* outSize);

/** Enfileira PCM16 16 kHz mono vindo da WS para tocar. */
void audioEnqueuePcm(const uint8_t* payload, size_t length);

/** Beep de 1 kHz / 500 ms sinalizando "pode falar". */
void enqueueBeep();

/** true se não há mais áudio pendente na fila do alto-falante. */
bool audioSpeakerQueueEmpty();

/** Profundidade atual da fila (só para o log de saúde do loop). */
size_t audioSpeakerQueueDepth();
