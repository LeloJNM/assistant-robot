#pragma once
/**
 * provisioning.h — estado PROVISIONING: SoftAP + captive portal (checklist 1.1).
 *
 * Sobe um AP aberto "Robot-XXXXXX" (sufixo do deviceId), um DNSServer que resolve
 * qualquer nome para o IP do AP (é isso que faz o celular abrir a página sozinho) e
 * um WebServer com a página de setup: lista de redes escaneadas, senha e URL do
 * servidor. Ao salvar, persiste em NVS e reinicia.
 *
 * Só libs nativas do core ESP32 (WiFi/WebServer/DNSServer) — sem BLE, sem lib nova
 * (prd.md §6.1).
 *
 * Chamado do setup() (.ino, Stage 3) por três gatilhos:
 *   1. flag de provisioning pedida por long-press (ver consumeProvisioningRequest)
 *   2. NVS sem wifiSsid (device novo)
 *   3. 5 falhas consecutivas de connectWiFi no boot
 *
 * Roda no contexto do setup(), antes de as tasks de rede/botões subirem: por isso o
 * loop interno pisca os LEDs por conta própria (updateLEDs) — o loop() do .ino nunca
 * chega a rodar.
 */

/**
 * Entra em PROVISIONING e **não retorna**: ou o usuário salva a config (e o device
 * reinicia), ou o AP fica no ar indefinidamente.
 *
 * Sem timeout por decisão (2026-07-16): sem Wi-Fi o device não tem nada a fazer, e um
 * timeout que derrubasse o AP no meio da digitação seria pior que esperar. A saída sem
 * configurar é o power-cycle.
 *
 * `reason` é só para o log — identifica qual dos três gatilhos disparou.
 */
void runProvisioningPortal(const char* reason);
