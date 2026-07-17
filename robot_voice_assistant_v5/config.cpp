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

bool applyConfigJson(JsonObjectConst obj) {
  bool changed = false;

  if (!obj["volume"].isNull()) {
    uint8_t v = obj["volume"].as<uint8_t>();
    if (v > VOLUME_MAX) v = VOLUME_MAX;  // o servidor já valida 0..100; defesa em profundidade
    if (v != cfg.volume) {
      cfg.volume = v;
      audioSetVolume(v);
      changed = true;
    }
  }

  if (!obj["voice"].isNull()) {
    String v = obj["voice"].as<const char*>();
    if (v != cfg.voice) { cfg.voice = v; changed = true; }
  }
  if (!obj["persona"].isNull()) {
    String v = obj["persona"].as<const char*>();
    if (v != cfg.persona) { cfg.persona = v; changed = true; }
  }
  if (!obj["moderation_level"].isNull()) {
    String v = obj["moderation_level"].as<const char*>();
    if (v != cfg.moderationLevel) { cfg.moderationLevel = v; changed = true; }
  }

  JsonObjectConst vad = obj["vad"];
  if (!vad.isNull()) {
    if (!vad["silence_ms"].isNull()) {
      uint32_t v = vad["silence_ms"].as<uint32_t>();
      if (v != cfg.vadSilenceMs) { cfg.vadSilenceMs = v; changed = true; }
    }
    if (!vad["threshold"].isNull()) {
      uint32_t v = vad["threshold"].as<uint32_t>();
      if (v != cfg.vadThreshold) { cfg.vadThreshold = v; changed = true; }
    }
  }

  return changed;
}
