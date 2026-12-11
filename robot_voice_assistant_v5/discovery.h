#pragma once
/**
 * discovery.h — acha o servidor na LAN por mDNS (item 2.7, T16).
 *
 * O servidor se anuncia como `_robotvoice._tcp` (server/app/mdns.py, com
 * MDNS_ENABLED=true). Chamar DEPOIS de o Wi-Fi conectar e ANTES de parseServerUrl.
 *
 *   "auto"                    -> queryService("robotvoice","tcp") -> http://<ip>:<porta>
 *   "http://meu-pc.local:8000" -> queryHost("meu-pc") troca só o host pelo IP
 *   qualquer outra URL         -> devolvida sem mudança (sem mDNS)
 *
 * Resolveu: o resultado é salvo no NVS ("lastSrv"). Não resolveu: usa o último
 * salvo; sem ele, devolve a URL original, a auth falha e o device cai no portal.
 * Só roda no boot: se o IP do PC mudar com o robô ligado, o próximo boot acha de novo.
 */

#include <Arduino.h>

String resolveServerUrl(const String& url);
