#include "servidor.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cJSON.h"
#include "esp_crt_bundle.h"
#include "esp_http_client.h"
#include "esp_log.h"
#include "esp_mac.h"
#include "sdkconfig.h"

static const char *TAG = "servidor";

#define RESPOSTA_MAX (16 * 1024)  // a configuração traz a personalidade inteira

// Devolve o JSON da resposta, ou NULL. Quem chama libera com cJSON_Delete.
static cJSON *pedir(esp_http_client_method_t metodo, const char *caminho, const char *jwt, const char *corpo)
{
    char url[256];
    snprintf(url, sizeof url, "%s%s", CONFIG_ROBO_SERVIDOR, caminho);
    esp_http_client_config_t cfg = {
        .url = url, .method = metodo, .timeout_ms = 10000, .crt_bundle_attach = esp_crt_bundle_attach,
        .buffer_size_tx = 2048,
    };
    esp_http_client_handle_t http = esp_http_client_init(&cfg);
    char *resposta = malloc(RESPOSTA_MAX);
    cJSON *json = NULL;
    if (!http || !resposta) goto fim;

    if (jwt) {
        char cabecalho[1024];
        snprintf(cabecalho, sizeof cabecalho, "Bearer %s", jwt);
        esp_http_client_set_header(http, "Authorization", cabecalho);
    }
    int tamanho = corpo ? strlen(corpo) : 0;
    if (corpo) esp_http_client_set_header(http, "Content-Type", "application/json");
    if (esp_http_client_open(http, tamanho) != ESP_OK) goto fim;
    if (tamanho && esp_http_client_write(http, corpo, tamanho) != tamanho) goto fim;
    esp_http_client_fetch_headers(http);
    int lidos = esp_http_client_read_response(http, resposta, RESPOSTA_MAX - 1);
    int status = esp_http_client_get_status_code(http);
    if (lidos >= 0 && status == 200) json = cJSON_ParseWithLength(resposta, lidos);
    if (!json) ESP_LOGE(TAG, "%s respondeu %d", caminho, status);  // sem o corpo: pode ter token
fim:
    if (http) esp_http_client_cleanup(http);
    free(resposta);
    return json;
}

static char *copiar(const cJSON *json, const char *campo)
{
    const char *texto = cJSON_GetStringValue(cJSON_GetObjectItem(json, campo));
    return texto ? strdup(texto) : NULL;
}

bool servidor_pedir_sala(sala_t *sala)
{
    *sala = (sala_t){.volume = -1};
    uint8_t mac[6];
    esp_read_mac(mac, ESP_MAC_WIFI_STA);
    char id[24], caminho[64];
    // A mesma identidade do v5 (computeDeviceId): a placa continua sendo o mesmo robô.
    snprintf(id, sizeof id, "robot-%02x%02x%02x", mac[5], mac[4], mac[3]);

    cJSON *pedido = cJSON_CreateObject();
    cJSON_AddStringToObject(pedido, "device_id", id);
    cJSON_AddStringToObject(pedido, "device_secret", CONFIG_ROBO_SEGREDO);
    char *corpo = cJSON_PrintUnformatted(pedido);
    cJSON *resposta = pedir(HTTP_METHOD_POST, "/auth/device", NULL, corpo);
    cJSON_free(corpo);
    cJSON_Delete(pedido);
    char *jwt = copiar(resposta, "access_token");
    cJSON_Delete(resposta);
    if (!jwt) return false;

    snprintf(caminho, sizeof caminho, "/devices/%s/config", id);
    resposta = pedir(HTTP_METHOD_GET, caminho, jwt, NULL);
    cJSON *volume = cJSON_GetObjectItem(resposta, "volume");
    if (cJSON_IsNumber(volume)) sala->volume = volume->valueint;
    cJSON_Delete(resposta);

    snprintf(caminho, sizeof caminho, "/devices/%s/livekit-token", id);
    resposta = pedir(HTTP_METHOD_POST, caminho, jwt, NULL);
    sala->url = copiar(resposta, "server_url");
    sala->token = copiar(resposta, "participant_token");
    cJSON_Delete(resposta);
    free(jwt);
    return sala->url && sala->token;
}

void servidor_liberar(sala_t *sala)
{
    free(sala->url);
    free(sala->token);
    *sala = (sala_t){0};
}
