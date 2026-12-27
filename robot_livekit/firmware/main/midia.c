// Parte do exemplo custom_hardware do livekit/client-sdk-esp32 0.3.13 (Apache-2.0).
#include "midia.h"

#include <assert.h>

#include "av_render_default.h"
#include "esp_audio_dec_default.h"
#include "esp_audio_enc_default.h"
#include "esp_capture_defaults.h"
#include "placa.h"
#include "sdkconfig.h"

_Static_assert(CONFIG_ROBO_SLOT_MIC != CONFIG_ROBO_SLOT_REFERENCIA, "microfone e referência no mesmo canal");

static esp_capture_handle_t captura;
static av_render_handle_t reproducao;

void midia_iniciar(void)
{
    esp_audio_enc_register_default();
    esp_audio_dec_register_default();

    // Dos quatro canais do ES7210, só passam o microfone (M) e o retorno do som (R).
    esp_capture_audio_aec_src_cfg_t eco = {
        .mic_layout = CONFIG_ROBO_SLOT_MIC < CONFIG_ROBO_SLOT_REFERENCIA ? "MR" : "RM",
        .record_handle = placa_microfone(),
        .channel = 4,
        .channel_mask = (1 << CONFIG_ROBO_SLOT_MIC) | (1 << CONFIG_ROBO_SLOT_REFERENCIA),
    };
    esp_capture_cfg_t cfg = {
        .sync_mode = ESP_CAPTURE_SYNC_MODE_AUDIO,
        .audio_src = esp_capture_new_audio_aec_src(&eco),
    };
    assert(cfg.audio_src);
    esp_capture_open(&cfg, &captura);
    assert(captura);

    i2s_render_cfg_t saida = {.play_handle = placa_alto_falante()};
    av_render_cfg_t render = {
        .audio_render = av_render_alloc_i2s_render(&saida),
        .audio_raw_fifo_size = 8 * 4096,
        .audio_render_fifo_size = 100 * 1024,
        .allow_drop_data = false,
    };
    assert(render.audio_render);
    reproducao = av_render_open(&render);
    assert(reproducao);
    av_render_audio_frame_info_t formato = {.sample_rate = TAXA, .channel = 2, .bits_per_sample = 16};
    av_render_set_fixed_frame_info(reproducao, &formato);
}

esp_capture_handle_t midia_captura(void) { return captura; }
av_render_handle_t midia_reproducao(void) { return reproducao; }
