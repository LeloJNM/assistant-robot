#pragma once
// Waveshare ESP32-S3-AUDIO-Board: I2C, expansor TCA9555, I2S e os dois codecs.

#include <stdbool.h>

#include "esp_codec_dev.h"
#include "logica.h"

#define TAXA 16000

void placa_iniciar(void);

esp_codec_dev_handle_t placa_alto_falante(void);
esp_codec_dev_handle_t placa_microfone(void);

/// KEY2, no expansor.
bool placa_key2_apertada(void);

/// Estado da fala, para a opção que fecha o microfone.
void placa_fala(fala_t fala);
