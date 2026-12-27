#include "diagnostico.h"

#include <math.h>
#include <stdio.h>
#include <string.h>

#include "placa.h"
#include "sdkconfig.h"

#define QUADROS (TAXA / 50)  // 20 ms
#define CANAIS 4

// Toca `amplitude` por 3 s e devolve a média de cada canal, sem o primeiro meio segundo.
static void medir(float amplitude, float media[CANAIS])
{
    static int16_t som[QUADROS * 2], ouvido[QUADROS * CANAIS];
    memset(media, 0, CANAIS * sizeof(float));
    for (int i = 0; i < QUADROS; i++) {  // 1 kHz cabe inteiro em 20 ms, então não estala
        som[2 * i] = som[2 * i + 1] = (int16_t)(32767 * amplitude * sinf(2 * 3.14159265f * 1000 * i / TAXA));
    }
    for (int bloco = 0; bloco < 150; bloco++) {
        esp_codec_dev_write(placa_alto_falante(), som, sizeof som);
        esp_codec_dev_read(placa_microfone(), ouvido, sizeof ouvido);
        for (int c = 0; bloco >= 25 && c < CANAIS; c++) media[c] += nivel_db(ouvido, QUADROS, CANAIS, c) / 125;
    }
}

void diagnostico(void)
{
    esp_codec_dev_sample_info_t entrada = {
        .sample_rate = TAXA, .bits_per_sample = 16, .channel = CANAIS, .channel_mask = 0xF,
    };
    esp_codec_dev_sample_info_t saida = {.sample_rate = TAXA, .bits_per_sample = 16, .channel = 2};
    ESP_ERROR_CHECK(esp_codec_dev_open(placa_microfone(), &entrada));
    ESP_ERROR_CHECK(esp_codec_dev_open(placa_alto_falante(), &saida));

    printf("\nDIAGNÓSTICO: 3 s em silêncio, 3 s com um tom de 1 kHz. Reinicie para sair.\n");
    for (;;) {
        float quieto[CANAIS], com_tom[CANAIS];
        medir(0, quieto);
        medir(0.2f, com_tom);
        printf("\nposição  entrada  silêncio   com tom  diferença  uso configurado\n");
        for (int c = 0; c < CANAIS; c++) {
            printf("   %d      MIC%d   %6.1f dB %6.1f dB  %6.1f dB  %s\n", c, entrada_do_slot(c) + 1, quieto[c],
                   com_tom[c], com_tom[c] - quieto[c],
                   c == CONFIG_ROBO_SLOT_MIC          ? "microfone"
                   : c == CONFIG_ROBO_SLOT_REFERENCIA ? "retorno do alto-falante"
                                                      : "-");
        }
    }
}
