#include <ESPmDNS.h>
#include <Preferences.h>

#include "discovery.h"
#include "config.h"   // deviceId, NVS_NAMESPACE

static const char* NVS_LAST_SERVER = "lastSrv";

static String loadLastServer() {
  Preferences p;
  p.begin(NVS_NAMESPACE, /*readOnly=*/true);
  String s = p.getString(NVS_LAST_SERVER, "");
  p.end();
  return s;
}

static void saveLastServer(const String& url) {
  if (url == loadLastServer()) return;   // poupa escrita no flash
  Preferences p;
  p.begin(NVS_NAMESPACE, /*readOnly=*/false);
  p.putString(NVS_LAST_SERVER, url);
  p.end();
}

static bool mdnsStarted = false;

static bool ensureMdns() {
  if (!mdnsStarted) mdnsStarted = MDNS.begin(deviceId);
  if (!mdnsStarted) Serial.println("[MDNS] MDNS.begin falhou");
  return mdnsStarted;
}

/** "auto": procura o serviço do servidor. "" se ninguém respondeu. */
static String discoverService() {
  if (!ensureMdns()) return "";
  int n = MDNS.queryService("robotvoice", "tcp");
  if (n <= 0) return "";
  IPAddress ip = MDNS.address(0);
  uint16_t port = MDNS.port(0);
  if (n > 1) Serial.printf("[MDNS] %d servidores na rede; usando o primeiro\n", n);
  return String("http://") + ip.toString() + ":" + String(port);
}

/** "esquema://host.local[:porta][/...]": troca o host pelo IP. "" se não resolveu. */
static String resolveLocalHost(const String& url) {
  int schemeEnd = url.indexOf("://");
  int hostStart = schemeEnd >= 0 ? schemeEnd + 3 : 0;
  int hostEnd = hostStart;
  while (hostEnd < (int)url.length() && url[hostEnd] != ':' && url[hostEnd] != '/') hostEnd++;
  String host = url.substring(hostStart, hostEnd);
  if (!host.endsWith(".local")) return "";
  if (!ensureMdns()) return "";
  IPAddress ip = MDNS.queryHost(host.substring(0, host.length() - 6));
  if (ip == IPAddress(0, 0, 0, 0)) return "";
  return url.substring(0, hostStart) + ip.toString() + url.substring(hostEnd);
}

static bool hasLocalHost(const String& url) {
  int schemeEnd = url.indexOf("://");
  String rest = url.substring(schemeEnd >= 0 ? schemeEnd + 3 : 0);
  int end = 0;
  while (end < (int)rest.length() && rest[end] != ':' && rest[end] != '/') end++;
  return rest.substring(0, end).endsWith(".local");
}

String resolveServerUrl(const String& url) {
  String u = url;
  u.trim();
  bool isAuto = u.equalsIgnoreCase("auto");
  if (!isAuto && !hasLocalHost(u)) return u;

  String found = isAuto ? discoverService() : resolveLocalHost(u);
  if (found.length() > 0) {
    Serial.printf("[MDNS] %s -> %s\n", u.c_str(), found.c_str());
    saveLastServer(found);
    return found;
  }

  String last = loadLastServer();
  if (last.length() > 0) {
    Serial.printf("[MDNS] %s nao respondeu; usando o ultimo servidor salvo: %s\n",
                  u.c_str(), last.c_str());
    return last;
  }
  Serial.printf("[MDNS] %s nao respondeu e nao ha servidor salvo\n", u.c_str());
  return u;
}
