#pragma once
/**
 * config.h — identidade do device + configuração persistida em NVS.
 *
 * Toda config mutável vive em NVS (namespace "robot"), carregada no boot. Os
 * #define BOOT_* de secrets.h são apenas o fallback de primeira inicialização.
 *
 * Duas origens de config, mesma função de aplicação (`applyConfigJson`):
 *   (a) config-fetch no boot  — GET /devices/{id}/config
 *   (b) push ao vivo pela WS  — evento TEXT {"type":"config", ...}
 * Ambos carregam o mesmo shape (DeviceConfig de server/app/models.py).
 */

#include <Arduino.h>
#include <ArduinoJson.h>

#define NVS_NAMESPACE "robot"

struct RobotConfig {
  // --- Rede / servidor ---
  // Não vêm do servidor: o DeviceConfig não tem esses campos (ver applyConfigJson).
  // Hoje só saem do bootstrap de secrets.h; a partir de 1.1 quem escreve é o
  // captive portal do PROVISIONING.
  String   serverUrl;      // ex.: "http://192.168.0.6:8000"
  String   wifiSsid;
  String   wifiPass;

  // --- Aplicado localmente no device ---
  uint8_t  volume;         // 0..100
  uint32_t vadSilenceMs;   // auto-stop após este tanto de silêncio
  uint32_t vadThreshold;   // limiar RMS de voz

  // --- Cache do lado servidor ---
  // O servidor é a fonte da verdade (ele resolve voz/persona/moderação no
  // pipeline). O device guarda só para log/telemetria e para não perder o valor
  // entre boots — não muda o comportamento local.
  String   voice;
  String   persona;
  String   moderationLevel;
};

extern RobotConfig cfg;

// Identidade estável derivada do eFuse MAC: "robot-XXXXXX".
extern char deviceId[24];

void computeDeviceId();
void loadConfig();
void saveConfig();
void saveVolume();

/**
 * Aplica um objeto JSON de config no `cfg` (do fetch REST OU do push WS).
 * Campos ausentes são mantidos. Retorna true se algo mudou.
 *
 * Aplica exatamente o que DeviceConfig (server/app/models.py) expõe:
 *   volume, voice, persona, moderation_level, vad{silence_ms, threshold}
 *
 * O v4 também lia server_url/wifi_ssid/wifi_pass daqui, mas o servidor nunca
 * enviou esses campos — era código morto, e era o caminho pelo qual um push
 * inválido podia derrubar a rede do device (dívida registrada no item 1.2 do
 * checklist). Removido de propósito: reprovisionar rede é trabalho do
 * PROVISIONING (1.1), não de um push de config.
 */
bool applyConfigJson(JsonObjectConst obj);
