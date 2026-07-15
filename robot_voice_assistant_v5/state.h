#pragma once
/**
 * state.h — máquina de estados do firmware.
 *
 * STATE_PROVISIONING está reservado desde o design inicial (decisão da rodada,
 * ver "Decisões desta rodada" no IMPLEMENTATION_CHECKLIST.md). O corpo dele —
 * SoftAP `Robot-XXXXXX` + DNSServer (captive portal) + WebServer com a página de
 * setup — é o item 1.1 do checklist e ainda NÃO está implementado. O que já
 * existe aqui é o lugar dele: o estado no enum, o nome, o LED próprio (ui.cpp) e
 * os pontos de entrada marcados com TODO(1.1) no .ino. Assim a Fase 1 acrescenta
 * provisioning.h/.cpp e liga os gatilhos, sem redesenhar a máquina de estados.
 *
 * Transições implementadas hoje:
 *
 *   SETUP ──(WS conectada)──> IDLE
 *   IDLE ──(botão/PTT)──> LISTENING ──(VAD corta / buffer cheio)──> PROCESSING
 *   PROCESSING ──(tts_start | 1º BINARY)──> RESPONDING ──(done + fila vazia)──> IDLE
 *   qualquer ──(WS caiu)──> SETUP
 *   LISTENING ──(LISTEN_TIMEOUT_MS)──> IDLE
 *   PROCESSING ──(evento error)──> IDLE
 *
 * Transições previstas para 1.1 (ainda não ligadas):
 *
 *   SETUP ──(NVS sem wifiSsid | N falhas de boot | long-press dedicado)──> PROVISIONING
 *   PROVISIONING ──(credenciais salvas)──> reboot ──> SETUP
 */

enum SystemState {
  STATE_SETUP,
  STATE_PROVISIONING,   // reservado para 1.1 (SoftAP + captive portal) — sem corpo ainda
  STATE_IDLE,
  STATE_LISTENING,
  STATE_PROCESSING,
  STATE_RESPONDING
};

extern volatile SystemState currentState;

const char* stateName(SystemState s);
void setState(SystemState newState);
