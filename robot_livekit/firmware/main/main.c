// Robô tutor com LiveKit: o botão abre uma conversa, e o agente ou o botão a encerra.
#include <string.h>

#include "diagnostico.h"
#include "esp_log.h"
#include "esp_netif_sntp.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "livekit.h"
#include "livekit_example_utils.h"
#include "logica.h"
#include "midia.h"
#include "olhos.h"
#include "placa.h"
#include "servidor.h"

static const char *TAG = "robo";

#define ESPERA_DO_AGENTE_US (20 * 1000000LL)

static QueueHandle_t fila;
static livekit_room_handle_t sala;
static volatile fala_t fala = OUVINDO;

static void avisar(evento_t evento) { xQueueSend(fila, &evento, 0); }
static void ao_apertar(void) { avisar(EV_BOTAO); }

// ---- Avisos do LiveKit: chegam em outra tarefa ----

static bool fim_normal(livekit_failure_reason_t motivo)
{
    return motivo == LIVEKIT_FAILURE_REASON_NONE || motivo == LIVEKIT_FAILURE_REASON_ROOM_DELETED ||
           motivo == LIVEKIT_FAILURE_REASON_ROOM_CLOSED || motivo == LIVEKIT_FAILURE_REASON_PARTICIPANT_REMOVED;
}

static void ao_mudar_a_conexao(livekit_connection_state_t estado, void *ctx)
{
    livekit_failure_reason_t motivo = livekit_room_get_failure_reason(sala);
    ESP_LOGI(TAG, "Sala: %s (%s)", livekit_connection_state_str(estado), livekit_failure_reason_str(motivo));
    switch (estado) {
        case LIVEKIT_CONNECTION_STATE_CONNECTED: avisar(EV_CONECTADO); break;
        case LIVEKIT_CONNECTION_STATE_RECONNECTING: avisar(EV_RECONECTANDO); break;
        case LIVEKIT_CONNECTION_STATE_DISCONNECTED:
        case LIVEKIT_CONNECTION_STATE_FAILED: avisar(fim_normal(motivo) ? EV_SALA_FECHADA : EV_FALHOU); break;
        default: break;
    }
}

static void ao_receber(const livekit_data_received_t *dados, void *ctx)
{
    fala_t nova;
    if (!dados->topic || strcmp(dados->topic, "olhos")) return;
    if (!ler_fala((const char *)dados->payload.bytes, dados->payload.size, &nova)) return;
    fala = nova;
    placa_fala(nova);
    avisar(EV_AGENTE_CHEGOU);  // também acorda o laço para trocar o olhar
}

static void ao_ver_participante(const livekit_participant_info_t *quem, void *ctx)
{
    if (quem->kind != LIVEKIT_PARTICIPANT_KIND_AGENT) return;
    if (quem->state == LIVEKIT_PARTICIPANT_STATE_ACTIVE) avisar(EV_AGENTE_CHEGOU);
    if (quem->state == LIVEKIT_PARTICIPANT_STATE_DISCONNECTED) avisar(EV_SALA_FECHADA);
}

// ---- Entrar e sair ----

static bool sala_fechada(void)
{
    if (!sala) return true;
    livekit_connection_state_t estado = livekit_room_get_state(sala);
    return estado == LIVEKIT_CONNECTION_STATE_DISCONNECTED || estado == LIVEKIT_CONNECTION_STATE_FAILED;
}

static bool entrar(void)
{
    if (!sala_fechada()) return false;
    fala = OUVINDO;
    placa_fala(OUVINDO);
    if (!sala) {  // a mesma sala serve para todas as conversas: só o endereço e o token mudam
        livekit_room_options_t opcoes = {
            .publish = {
                .kind = LIVEKIT_MEDIA_TYPE_AUDIO,
                .audio_encode = {.codec = LIVEKIT_AUDIO_CODEC_OPUS, .sample_rate = TAXA, .channel_count = 1},
                .capturer = midia_captura(),
            },
            .subscribe = {.kind = LIVEKIT_MEDIA_TYPE_AUDIO, .renderer = midia_reproducao()},
            .on_state_changed = ao_mudar_a_conexao,
            .on_data_received = ao_receber,
            .on_participant_info = ao_ver_participante,
        };
        if (livekit_room_create(&sala, &opcoes) != LIVEKIT_ERR_NONE) return false;
    }
    sala_t acesso;
    bool ok = servidor_pedir_sala(&acesso);
    if (ok && acesso.volume >= 0) esp_codec_dev_set_out_vol(placa_alto_falante(), acesso.volume);
    ok = ok && livekit_room_connect(sala, acesso.url, acesso.token) == LIVEKIT_ERR_NONE;
    servidor_liberar(&acesso);
    return ok;
}

static void sair(void)
{
    for (int i = 0; i < 20 && !sala_fechada(); i++) {
        livekit_room_close(sala);
        vTaskDelay(pdMS_TO_TICKS(100));
    }
    if (sala) av_render_reset(midia_reproducao());
    xQueueReset(fila);  // avisos atrasados não podem derrubar a próxima conversa
}

void app_main(void)
{
    fila = xQueueCreate(16, sizeof(evento_t));
    placa_iniciar();
    if (placa_key2_apertada()) diagnostico();  // KEY2 segurada ao ligar

    olhos_iniciar(ao_apertar);
    livekit_system_init();
    midia_iniciar();
    lk_example_network_connect();  // só volta conectado: tenta para sempre
    esp_wifi_set_ps(WIFI_PS_NONE);  // economia de energia atrasa a voz
    esp_sntp_config_t hora = ESP_NETIF_SNTP_DEFAULT_CONFIG_MULTIPLE(
        2, ESP_SNTP_SERVER_LIST("time.google.com", "pool.ntp.org"));
    esp_netif_sntp_init(&hora);

    estado_t estado = PARADO;
    int64_t limite = 0;
    xQueueReset(fila);
    olhos_padrao(olhar(estado, fala));
    ESP_LOGI(TAG, "Pronto. Aperte o botão para conversar.");

    for (;;) {
        evento_t evento;
        if (!xQueueReceive(fila, &evento, pdMS_TO_TICKS(200))) {
            // O SDK 0.3.13 ignora o pedido de fechar enquanto espera para reconectar. Sem
            // insistir, o robô parado voltaria sozinho para a sala, com o microfone aberto.
            if (estado == PARADO && !sala_fechada()) livekit_room_close(sala);
            if (estado != ENTRANDO || esp_timer_get_time() < limite) continue;
            evento = EV_AGENTE_DEMOROU;
        }
        acao_t acao = conversa_passo(&estado, evento);
        olhos_padrao(olhar(estado, fala));
        if (acao == ENTRAR) {
            limite = esp_timer_get_time() + ESPERA_DO_AGENTE_US;
            if (!entrar()) avisar(EV_FALHOU);
        } else if (acao != NADA) {
            if (acao == SAIR_COM_ERRO) olhos_erro();
            sair();
            ESP_LOGI(TAG, "Conversa encerrada%s", acao == SAIR_COM_ERRO ? " por erro" : "");
        }
    }
}
