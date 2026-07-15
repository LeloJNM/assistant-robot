#pragma once
/**
 * net.h — Wi-Fi, pareamento, config-fetch e o WebSocket de voz.
 *
 * Contrato com o servidor (fonte da verdade: server/app/{auth,router,models}.py
 * e server/app/ws/voice.py):
 *
 *   POST /auth/device  {device_id, device_secret} -> {access_token, token_type}
 *     Auto-pareamento: se o device_id é novo e o segredo bate com o
 *     DEVICE_SHARED_SECRET do servidor (AUTH_ALLOW_AUTO_PAIR), ele cadastra o par
 *     na hora — é o bootstrap com BOOT_DEVICE_SECRET. Nos boots seguintes o
 *     device já está registrado e o segredo é conferido contra o cadastrado.
 *
 *   GET /devices/{id}/config  (Bearer JWT) -> DeviceConfig
 *
 *   WS /esp32/voice?token=...&device_id=...
 *     Só token com scope="device". O device_id do query param TEM que bater com
 *     o subject do token, senão o servidor fecha com 1008.
 *     Sobe : uma mensagem BINARY = um WAV completo (16 kHz mono 16-bit) por
 *            interação. Não é streaming contínuo — o VAD de fim-de-fala é
 *            responsabilidade do device (ver audio.cpp).
 *     Desce: eventos TEXT JSON intercalados com BINARY PCM16 16 kHz por frase.
 *
 * O JWT não é persistido: reautenticamos a cada boot. O token tem TTL de 7 dias
 * (jwt_ttl_seconds) e o arduinoWebSockets reconecta sozinho a cada 3 s sem
 * reautenticar — guardar um token vencido no NVS só renderia um loop de
 * reconexão contra o 1008 do servidor (dívida "reconexão sem reuso de JWT" do
 * ESTADO_E_ROADMAP arquivado, que continua em aberto para a reconexão em runtime).
 */

#include <Arduino.h>

extern volatile bool wsConnected;
extern volatile bool wsDoneReceived;   // servidor sinalizou fim do ciclo

/** Parseia cfg.serverUrl em host/porta/SSL. Chamar antes de qualquer request. */
void parseServerUrl(const char* input);

/** Monta "scheme://host[:port]path" a partir da URL já parseada. */
void buildServerUrl(char* out, size_t outSize, const char* path);

bool connectWiFi();

/** POST /auth/device com BOOT_DEVICE_SECRET; guarda o JWT em memória. */
bool authenticate();

/** GET /devices/{id}/config; aplica e persiste. Não-fatal: cai no cache do NVS. */
bool fetchDeviceConfig();

void connectWebSocket();

/** Sobe a task de rede (webSocket.loop + envio do WAV + timeout de LISTENING). */
void netStartTask();

/** Rearma o rastreio do primeiro frame binário entre um ciclo e o próximo. */
void netResetResponseState();

/** Fecha WS e Wi-Fi — usado antes do deep sleep. */
void netShutdown();
