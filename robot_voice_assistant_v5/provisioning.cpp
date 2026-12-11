#include <WiFi.h>
#include <WebServer.h>
#include <DNSServer.h>

#include "provisioning.h"
#include "pins.h"
#include "state.h"
#include "config.h"
#include "ui.h"

/* ======================= GLOBAIS ======================= */

static const byte DNS_PORT = 53;

static const IPAddress AP_IP(192, 168, 4, 1);
static const IPAddress AP_NETMASK(255, 255, 255, 0);

static DNSServer dnsServer;
static WebServer webServer(80);

static char apSsid[32] = {0};
static int  scanCount  = 0;

/* ======================= HELPERS ======================= */

/** Escapa texto que vai para dentro do HTML (SSID de vizinho é entrada não-confiável). */
static String htmlEscape(const String& in) {
  String out;
  out.reserve(in.length() + 16);
  for (size_t i = 0; i < in.length(); i++) {
    char c = in[i];
    switch (c) {
      case '&':  out += F("&amp;");  break;
      case '<':  out += F("&lt;");   break;
      case '>':  out += F("&gt;");   break;
      case '"':  out += F("&quot;"); break;
      case '\'': out += F("&#39;");  break;
      default:   out += c;
    }
  }
  return out;
}

static void scanNetworks() {
  Serial.println("[PROV] Scanning networks...");
  WiFi.scanDelete();                 // descarta o resultado anterior (rescan)
  scanCount = WiFi.scanNetworks();
  Serial.printf("[PROV] Found %d networks\n", scanCount);
}

/** True se o SSID do índice i já apareceu antes — mesh/repetidor repete o nome. */
static bool isDuplicateSsid(int i) {
  for (int j = 0; j < i; j++) {
    if (WiFi.SSID(j) == WiFi.SSID(i)) return true;
  }
  return false;
}

/* ======================= PÁGINA ======================= */

static const char PAGE_CSS[] PROGMEM =
  "*{box-sizing:border-box}"
  "body{margin:0;padding:24px 16px;font-family:system-ui,-apple-system,sans-serif;"
  "background:#14121a;color:#eee;line-height:1.5}"
  ".card{max-width:420px;margin:0 auto}"
  "h1{font-size:1.4rem;margin:0 0 4px}"
  ".sub{color:#9a94a8;font-size:.9rem;margin:0 0 24px}"
  "label{display:block;margin:16px 0 6px;font-size:.85rem;color:#c8c2d4}"
  "select,input{width:100%;padding:12px;border-radius:8px;border:1px solid #3a3448;"
  "background:#1e1b26;color:#eee;font-size:1rem}"
  ".hint{font-size:.75rem;color:#7d7689;margin-top:6px}"
  "button{width:100%;margin-top:24px;padding:14px;border:0;border-radius:8px;"
  "background:#a855f7;color:#fff;font-size:1rem;font-weight:600}"
  "a{color:#a855f7;font-size:.85rem}";

static void handleRoot() {
  String html;
  html.reserve(4096);

  html += F("<!DOCTYPE html><html lang=\"pt-BR\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            "<title>Configurar robo</title><style>");
  html += FPSTR(PAGE_CSS);
  html += F("</style></head><body><div class=\"card\"><h1>Configurar o robo</h1>"
            "<p class=\"sub\">");
  html += htmlEscape(String(deviceId));
  html += F("</p><form method=\"POST\" action=\"/save\">"
            "<label for=\"ssid\">Rede Wi-Fi</label>"
            "<select id=\"ssid\" name=\"ssid\">");

  if (scanCount <= 0) {
    html += F("<option value=\"\">-- nenhuma rede encontrada --</option>");
  }
  for (int i = 0; i < scanCount; i++) {
    String ssid = WiFi.SSID(i);
    if (ssid.isEmpty() || isDuplicateSsid(i)) continue;  // oculta / repetida
    String esc = htmlEscape(ssid);
    html += F("<option value=\"");
    html += esc;
    html += F("\">");
    html += esc;
    html += F(" (");
    html += String(WiFi.RSSI(i));
    html += F(" dBm)");
    html += (WiFi.encryptionType(i) == WIFI_AUTH_OPEN) ? F(" - aberta") : F("");
    html += F("</option>");
  }

  html += F("</select><p class=\"hint\"><a href=\"/rescan\">Procurar redes de novo</a></p>"
            "<label for=\"ssidManual\">Ou digite o nome da rede</label>"
            "<input id=\"ssidManual\" name=\"ssidManual\" autocapitalize=\"none\" autocorrect=\"off\">"
            "<p class=\"hint\">Use se a rede for oculta ou nao aparecer na lista. "
            "Se preenchido, tem prioridade sobre a lista.</p>"
            "<label for=\"pass\">Senha do Wi-Fi</label>"
            "<input id=\"pass\" name=\"pass\" type=\"password\">"
            "<p class=\"hint\">Deixe vazio se a rede for aberta.</p>"
            "<label for=\"url\">URL do servidor</label>"
            "<input id=\"url\" name=\"url\" autocapitalize=\"none\" autocorrect=\"off\" value=\"");
  html += htmlEscape(cfg.serverUrl);
  html += F("\"><p class=\"hint\">Ja preenchido com o valor atual. Mude so se o servidor "
            "estiver em outro endereco. Digite <b>auto</b> para o robo achar o servidor "
            "na rede sozinho (mDNS), ou use http://&lt;ip&gt;:8000.</p>"
            "<button type=\"submit\">Salvar e reiniciar</button></form></div></body></html>");

  webServer.send(200, "text/html; charset=utf-8", html);
}

static void handleRescan() {
  scanNetworks();
  webServer.sendHeader("Location", "/", true);
  webServer.send(302, "text/plain", "");
}

/** Página de resultado (sucesso ou erro), sem depender do form. */
static void sendResultPage(int code, const String& title, const String& body) {
  String html;
  html.reserve(1024);
  html += F("<!DOCTYPE html><html lang=\"pt-BR\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            "<title>Configurar robo</title><style>");
  html += FPSTR(PAGE_CSS);
  html += F("</style></head><body><div class=\"card\"><h1>");
  html += title;
  html += F("</h1><p class=\"sub\">");
  html += body;
  html += F("</p></div></body></html>");
  webServer.send(code, "text/html; charset=utf-8", html);
}

static void handleSave() {
  // O campo manual ganha da lista: quem digitou tinha um motivo (rede oculta).
  String ssid = webServer.arg("ssidManual");
  ssid.trim();
  if (ssid.isEmpty()) ssid = webServer.arg("ssid");
  ssid.trim();

  if (ssid.isEmpty()) {
    sendResultPage(400, F("Faltou a rede"),
                   F("Escolha uma rede na lista ou digite o nome. "
                     "<a href=\"/\">Voltar</a>"));
    return;
  }

  String url = webServer.arg("url");
  url.trim();
  if (url.isEmpty()) url = cfg.serverUrl;   // campo apagado = mantém o que já havia

  cfg.wifiSsid  = ssid;
  cfg.wifiPass  = webServer.arg("pass");
  cfg.serverUrl = url;
  saveConfig();

  Serial.printf("[PROV] Saved: ssid=\"%s\" server=%s -> restarting\n",
                cfg.wifiSsid.c_str(), cfg.serverUrl.c_str());

  sendResultPage(200, F("Salvo!"),
                 F("O robo esta reiniciando e vai tentar entrar na rede escolhida. "
                   "Pode fechar esta pagina e voltar o celular para o Wi-Fi normal."));

  // Dá tempo de a resposta sair pelo socket antes do reset.
  delay(1500);
  ESP.restart();
}

/**
 * Qualquer outra URL vira redirect para a página. É isso que dispara o "entrar na
 * rede" do Android/iOS: eles pedem uma URL conhecida e esperam 204/200 — um 302
 * sinaliza portal cativo e o sistema abre o navegador sozinho.
 */
static void handleNotFound() {
  webServer.sendHeader("Location", String("http://") + AP_IP.toString() + "/", true);
  webServer.send(302, "text/plain", "");
}

/* ======================= PORTAL ======================= */

void runProvisioningPortal(const char* reason) {
  Serial.printf("\n[PROV] Entering PROVISIONING (%s)\n", reason);
  setState(STATE_PROVISIONING);

  // deviceId é "robot-xxxxxx"; +6 pula o prefixo e reaproveita o mesmo sufixo hex,
  // então o SSID no celular bate visivelmente com o ID que aparece no serial.
  snprintf(apSsid, sizeof(apSsid), "Robot-%s", deviceId + 6);

  WiFi.disconnect(true);
  // AP_STA e não AP puro: WiFi.scanNetworks() precisa da interface STA para varrer.
  WiFi.mode(WIFI_AP_STA);
  WiFi.softAPConfig(AP_IP, AP_IP, AP_NETMASK);
  WiFi.softAP(apSsid);   // aberto, sem senha (decisão de 2026-07-16, ver provisioning.h)

  scanNetworks();

  dnsServer.setErrorReplyCode(DNSReplyCode::NoError);
  dnsServer.start(DNS_PORT, "*", AP_IP);   // "*" = resolve tudo para o AP

  webServer.on("/", HTTP_GET, handleRoot);
  webServer.on("/rescan", HTTP_GET, handleRescan);
  webServer.on("/save", HTTP_POST, handleSave);
  webServer.onNotFound(handleNotFound);
  webServer.begin();

  Serial.printf("[PROV] AP \"%s\" (aberto) no ar — http://%s/\n",
                apSsid, AP_IP.toString().c_str());
  Serial.println("[PROV] Aguardando configuracao pelo celular (sem timeout)...");

  for (;;) {
    dnsServer.processNextRequest();
    webServer.handleClient();
    updateLEDs();          // magenta pulsando: o loop() do .ino nunca roda daqui
    delay(2);
  }
}
