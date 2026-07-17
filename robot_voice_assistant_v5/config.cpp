#include <Preferences.h>

#include "config.h"
#include "pins.h"
#include "audio.h"
#include "secrets.h"   // BOOT_WIFI_SSID/PASSWORD, BOOT_SERVER_URL, BOOT_DEVICE_SECRET

RobotConfig cfg;
char deviceId[24] = {0};

static Preferences prefs;

void computeDeviceId() {
  uint64_t mac = ESP.getEfuseMac();

  // ESP.getEfuseMac() devolve os 6 bytes do MAC em ordem INVERTIDA: os 24 bits
  // baixos são MAC[0..2], que é o OUI do fabricante (44:1b:f6 = Espressif) — igual
  // em toda placa da mesma linha. O que identifica a unidade é MAC[3..5], que fica
  // nos 24 bits altos.
  //
  // Até a 1.1 isto era `mac & 0xFFFFFF`, ou seja, o OUI: todo robô recebia o mesmo
  // "robot-f61b44", colidindo no DeviceStore do servidor e no SSID do SoftAP.
  // Descoberto ao conferir o SSID do AP contra o MAC real da placa no teste da 1.1.
  uint32_t suffix = (uint32_t)((mac >> 24) & 0xFFFFFF);
  snprintf(deviceId, sizeof(deviceId), "robot-%06x", suffix);
}

void loadConfig() {
  prefs.begin(NVS_NAMESPACE, /*readOnly=*/true);
  cfg.serverUrl       = prefs.getString("serverUrl", BOOT_SERVER_URL);
  cfg.wifiSsid        = prefs.getString("wifiSsid",  BOOT_WIFI_SSID);
  cfg.wifiPass        = prefs.getString("wifiPass",  BOOT_WIFI_PASSWORD);
  cfg.volume          = prefs.getUChar ("volume",    VOLUME_DEFAULT);
  cfg.vadSilenceMs    = prefs.getULong ("vadSil",    VAD_SILENCE_MS_DEFAULT);
  cfg.vadThreshold    = prefs.getULong ("vadThr",    VAD_ENERGY_THRESHOLD_DEFAULT);
  cfg.voice           = prefs.getString("voice",     "");
  cfg.persona         = prefs.getString("persona",   "");
  cfg.moderationLevel = prefs.getString("modLevel",  "");
  prefs.end();

  Serial.printf("[CFG] Loaded: server=%s wifi=%s vol=%d vad(sil=%lu,thr=%lu) voice=%s mod=%s\n",
                cfg.serverUrl.c_str(), cfg.wifiSsid.c_str(), cfg.volume,
                (unsigned long)cfg.vadSilenceMs, (unsigned long)cfg.vadThreshold,
                cfg.voice.c_str(), cfg.moderationLevel.c_str());
}

void saveConfig() {
  prefs.begin(NVS_NAMESPACE, /*readOnly=*/false);
  prefs.putString("serverUrl", cfg.serverUrl);
  prefs.putString("wifiSsid",  cfg.wifiSsid);
  prefs.putString("wifiPass",  cfg.wifiPass);
  prefs.putUChar ("volume",    cfg.volume);
  prefs.putULong ("vadSil",    cfg.vadSilenceMs);
  prefs.putULong ("vadThr",    cfg.vadThreshold);
  prefs.putString("voice",     cfg.voice);
  prefs.putString("persona",   cfg.persona);
  prefs.putString("modLevel",  cfg.moderationLevel);
  prefs.end();
  Serial.println("[CFG] Saved to NVS");
}

void saveVolume() {
  prefs.begin(NVS_NAMESPACE, /*readOnly=*/false);
  prefs.putUChar("volume", cfg.volume);
  prefs.end();
}

void requestProvisioning() {
  prefs.begin(NVS_NAMESPACE, /*readOnly=*/false);
  prefs.putBool("provReq", true);
  prefs.end();

  Serial.println("[CFG] Provisioning pedido -> reiniciando para subir o portal");
  Serial.flush();
  delay(100);
  ESP.restart();
}

bool consumeProvisioningRequest() {
  prefs.begin(NVS_NAMESPACE, /*readOnly=*/false);
  bool requested = prefs.getBool("provReq", false);
  if (requested) prefs.remove("provReq");
  prefs.end();
  return requested;
}

/**
 * Lê um inteiro de `v`, validado contra [lo..hi]. False = campo deve ser ignorado.
 *
 * A leitura é em int64_t com sinal ANTES do range-check e do estreitamento, e a
 * ordem é o ponto: ler direto no tipo de destino converte -5 em 251 (uint8_t), e
 * o clamp então "corrige" 251 para VOLUME_MAX — um volume negativo virava volume
 * máximo. int64_t também deixa um silence_ms de 10^10 ser clampado como o número
 * que é, em vez de recusado como "não é inteiro" por não caber em int32_t.
 */
static bool readClampedInt(JsonVariantConst v, const char* name,
                           int64_t lo, int64_t hi, int64_t* out) {
  if (!v.is<int64_t>()) {
    Serial.printf("[CFG] Campo \"%s\" ignorado: nao e um inteiro\n", name);
    return false;
  }

  int64_t raw = v.as<int64_t>();
  int64_t val = raw < lo ? lo : (raw > hi ? hi : raw);

  if (val != raw) {
    Serial.printf("[CFG] Campo \"%s\"=%lld fora da faixa [%lld..%lld] -> clampado para %lld\n",
                  name, (long long)raw, (long long)lo, (long long)hi, (long long)val);
  }
  *out = val;
  return true;
}

/** Lê uma string de `v` com teto de tamanho. False = campo deve ser ignorado. */
static bool readCappedString(JsonVariantConst v, const char* name,
                             size_t maxChars, String* out) {
  if (!v.is<const char*>()) {
    Serial.printf("[CFG] Campo \"%s\" ignorado: nao e uma string\n", name);
    return false;
  }

  const char* s = v.as<const char*>();
  if (!s) return false;

  size_t len = strlen(s);
  if (len > maxChars) {
    // Truncar seria pior que ignorar: nada no device lê estes campos, então uma
    // persona cortada pela metade só viraria um cache que mente sobre o servidor.
    Serial.printf("[CFG] Campo \"%s\" ignorado: %u chars excede o teto de %u\n",
                  name, (unsigned)len, (unsigned)maxChars);
    return false;
  }

  *out = s;
  return true;
}

bool applyConfigJson(JsonObjectConst obj) {
  bool changed = false;
  int64_t n;
  String  s;

  if (!obj["volume"].isNull() &&
      readClampedInt(obj["volume"], "volume", VOLUME_MIN, VOLUME_MAX, &n) &&
      (uint8_t)n != cfg.volume) {
    cfg.volume = (uint8_t)n;
    audioSetVolume(cfg.volume);
    changed = true;
  }

  if (!obj["voice"].isNull() &&
      readCappedString(obj["voice"], "voice", CFG_VOICE_MAX_CHARS, &s) &&
      s != cfg.voice) {
    cfg.voice = s;
    changed = true;
  }

  if (!obj["persona"].isNull() &&
      readCappedString(obj["persona"], "persona", CFG_PERSONA_MAX_CHARS, &s) &&
      s != cfg.persona) {
    cfg.persona = s;
    changed = true;
  }

  if (!obj["moderation_level"].isNull() &&
      readCappedString(obj["moderation_level"], "moderation_level",
                       CFG_MOD_LEVEL_MAX_CHARS, &s) &&
      s != cfg.moderationLevel) {
    cfg.moderationLevel = s;
    changed = true;
  }

  JsonObjectConst vad = obj["vad"];
  if (!vad.isNull()) {
    if (!vad["silence_ms"].isNull() &&
        readClampedInt(vad["silence_ms"], "vad.silence_ms",
                       VAD_SILENCE_MS_MIN, VAD_SILENCE_MS_MAX, &n) &&
        (uint32_t)n != cfg.vadSilenceMs) {
      cfg.vadSilenceMs = (uint32_t)n;
      changed = true;
    }

    if (!vad["threshold"].isNull() &&
        readClampedInt(vad["threshold"], "vad.threshold",
                       VAD_THRESHOLD_MIN, VAD_THRESHOLD_MAX, &n) &&
        (uint32_t)n != cfg.vadThreshold) {
      cfg.vadThreshold = (uint32_t)n;
      changed = true;
    }
  }

  return changed;
}
