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

/* --- Tetos de tamanho dos campos que o device só cacheia ---
 * voice/persona/moderation_level não mudam o comportamento local (o servidor os
 * resolve no pipeline), então o risco deles não é semântico, é de memória: NVS
 * limita strings a ~4000 bytes e o buffer do push WS a 4096. Um teto explícito
 * evita depender do putString falhar em silêncio.
 *
 * Sem validação de enum de propósito: fixar a lista de vozes da OpenAI (ou
 * kids/teen/off) aqui acoplaria o firmware ao catálogo do servidor — voz nova
 * exigiria reflash de um valor que o device sequer lê.
 */
#define CFG_VOICE_MAX_CHARS      32
#define CFG_MOD_LEVEL_MAX_CHARS  16
#define CFG_PERSONA_MAX_CHARS    2000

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
 * Marca no NVS "no próximo boot, entre em PROVISIONING" e reinicia — **não retorna**.
 * É o gatilho 3 do 1.1 (long-press de 10 s no BOOT, ver ui.cpp).
 *
 * Divergência consciente do prd.md §6.1(c), que descreve o long-press como um
 * "reset-to-provisioning que limpa wifiSsid/wifiPass": aqui a rede salva NÃO é
 * apagada. Motivo: como o AP não tem timeout (decisão desta rodada), apagar a config
 * antes de entrar no portal tornaria um long-press acidental irreversível sem um
 * celular por perto — o device ficaria preso no AP para sempre. Com a flag, o
 * power-cycle é a saída: sem submit, o boot seguinte volta a usar a rede boa. O
 * apagamento também não compra nada funcionalmente, já que o submit sobrescreve
 * wifiSsid/wifiPass de qualquer jeito.
 */
void requestProvisioning();

/** Lê e limpa a flag acima. Consumir cedo garante que o portal não vira loop. */
bool consumeProvisioningRequest();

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
 *
 * Validação (item 1.2), por campo — um push parcial ruim não descarta o que veio
 * bom junto, espelhando o PUT parcial do DeviceConfigUpdate:
 *   - tipo errado  -> campo ignorado, valor atual mantido (não há intenção a
 *                     inferir de "abc", e inferir era o bug: as<uint8_t>("abc")
 *                     devolve 0 e mutava o device);
 *   - fora da faixa -> clampado para o limite mais próximo (a intenção é clara).
 *
 * É isto que faz o rollback: valor inválido nunca chega ao `cfg`, então nunca
 * chega ao NVS — o NVS *é* a última config boa, por construção. Divergência
 * consciente do prd.md §6.1, que descreve "manter última config boa" como uma
 * segunda cópia: uma cópia só poderia restaurar de um estado que a validação
 * torna inalcançável, e custaria a reescrita de NVS que o 0.5 removeu.
 */
bool applyConfigJson(JsonObjectConst obj);
