#include <ESPmDNS.h>
#include <Preferences.h>

#include "discovery.h"
#include "config.h"   // deviceId, NVS_NAMESPACE

// O último servidor achado fica atrelado à URL configurada que o achou
// ("lastSrcU"): trocar de "auto" para outro host .local (ou vice-versa) não
// reaproveita um IP de outra origem.
static const char* NVS_LAST_SERVER = "lastSrv";
static const char* NVS_LAST_SOURCE = "lastSrcU";

/** Último servidor salvo para esta URL configurada; "" se não há ou é de outra. */
static String loadLastServer(const String& source) {
  Preferences p;
  p.begin(NVS_NAMESPACE, /*readOnly=*/true);
  String src = p.getString(NVS_LAST_SOURCE, "");
  String s   = p.getString(NVS_LAST_SERVER, "");
  p.end();
  return src == source ? s : String("");
}

static void saveLastServer(const String& source, const String& url) {
  if (url == loadLastServer(source)) return;   // poupa escrita no flash
  Preferences p;
  p.begin(NVS_NAMESPACE, /*readOnly=*/false);
  p.putString(NVS_LAST_SOURCE, source);
  p.putString(NVS_LAST_SERVER, url);
  p.end();
}

/** IPv4 utilizável como servidor: nem 0.0.0.0 (resposta sem registro A) nem loopback. */
static bool usableIp(const IPAddress& ip) {
  return ip != IPAddress(0, 0, 0, 0) && ip[0] != 127;
}

static bool mdnsStarted = false;

static bool ensureMdns() {
  if (!mdnsStarted) mdnsStarted = MDNS.begin(deviceId);
  if (!mdnsStarted) Serial.println("[MDNS] MDNS.begin falhou");
  return mdnsStarted;
}

/**
 * "auto": procura o serviço do servidor. "" se nenhuma resposta for utilizável.
 * Respostas sem IPv4 (0.0.0.0), loopback ou porta 0 são ignoradas, para nunca
 * sobrescrever um lastSrv bom com lixo. Com mais de uma resposta, prefere o
 * servidor já salvo (o robô não troca de PC só porque outro apareceu na rede).
 */
static String discoverService(const String& saved) {
  if (!ensureMdns()) return "";
  int n = MDNS.queryService("robotvoice", "tcp");
  String first;
  int usable = 0;
  for (int i = 0; i < n; i++) {
    IPAddress ip = MDNS.address(i);
    uint16_t port = MDNS.port(i);
    if (!usableIp(ip) || port == 0) continue;
    String url = String("http://") + ip.toString() + ":" + String(port);
    if (saved.length() > 0 && url == saved) return url;
    if (first.isEmpty()) first = url;
    usable++;
  }
  if (usable > 1) Serial.printf("[MDNS] %d servidores na rede; usando o primeiro\n", usable);
  return first;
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
  if (!usableIp(ip)) return "";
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

  String last = loadLastServer(u);
  String found = isAuto ? discoverService(last) : resolveLocalHost(u);
  if (found.length() > 0) {
    Serial.printf("[MDNS] %s -> %s\n", u.c_str(), found.c_str());
    saveLastServer(u, found);
    return found;
  }

  if (last.length() > 0) {
    Serial.printf("[MDNS] %s nao respondeu; usando o ultimo servidor salvo: %s\n",
                  u.c_str(), last.c_str());
    return last;
  }
  Serial.printf("[MDNS] %s nao respondeu e nao ha servidor salvo\n", u.c_str());
  return u;
}
