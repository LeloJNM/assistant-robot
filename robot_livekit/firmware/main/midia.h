#pragma once

#include "av_render.h"
#include "esp_capture.h"

/// Captura com cancelamento de eco e reprodução, como o SDK do LiveKit espera.
void midia_iniciar(void);

esp_capture_handle_t midia_captura(void);
av_render_handle_t midia_reproducao(void);
