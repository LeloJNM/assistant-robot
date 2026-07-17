#pragma once
/**
 * state.h — máquina de estados do firmware.
 *
 * STATE_PROVISIONING foi reservado desde o design inicial (decisão da rodada, ver
 * "Decisões desta rodada" no IMPLEMENTATION_CHECKLIST.md) e implementado no item
 * 1.1: SoftAP `Robot-XXXXXX` + DNSServer (captive portal) + WebServer com a página
 * de setup vivem em provisioning.h/.cpp.
 *
 * É um estado terminal do ponto de vista da máquina: `runProvisioningPortal()` não
 * retorna. A saída é sempre por reboot — automático ao salvar a config, ou manual
 * (power-cycle) se o usuário desistir.
 *
 * Transições implementadas hoje:
 *
 *   SETUP ──(WS conectada)──> IDLE
 *   IDLE ──(botão/PTT)──> LISTENING ──(VAD corta / buffer cheio)──> PROCESSING
 *   PROCESSING ──(tts_start | 1º BINARY)──> RESPONDING ──(done + fila vazia)──> IDLE
 *   qualquer ──(WS caiu)──> SETUP
 *   LISTENING ──(LISTEN_TIMEOUT_MS)──> IDLE
 *   PROCESSING ──(evento error)──> IDLE
 *   SETUP ──(NVS sem wifiSsid | 5 falhas de Wi-Fi | flag de long-press)──> PROVISIONING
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
