// Os dois LEDs dos olhos e os botões, em uma tarefa só.
#include "olhos.h"

#include "driver/gpio.h"
#include "driver/ledc.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "pins.h"
#include "placa.h"

#define PASSO_MS 20

static volatile olhos_t padrao = OLHOS_PISCA_LENTO;
static volatile bool erro;
static void (*avisar)(void);

static void acender(uint8_t nivel)
{
    for (int canal = 0; canal < 2; canal++) {
        ledc_set_duty(LEDC_LOW_SPEED_MODE, canal, nivel);
        ledc_update_duty(LEDC_LOW_SPEED_MODE, canal);
    }
}

// Os mesmos botões do v5 para conversar: BOOT, o externo do IO3 e a KEY2.
static bool apertado(void)
{
    return !gpio_get_level(BUTTON_PIN) || !gpio_get_level(EXT_PTT_PIN) || placa_key2_apertada();
}

static void tarefa(void *arg)
{
    olhos_t atual = padrao;
    int64_t inicio = esp_timer_get_time();
    int apertado_ms = 0;
    for (;;) {
        if (erro) {
            erro = false;
            for (int i = 0; i < 6; i++) {
                acender(i % 2 ? 0 : 255);
                vTaskDelay(pdMS_TO_TICKS(120));
            }
        }
        if (atual != padrao) {
            atual = padrao;
            inicio = esp_timer_get_time();
        }
        acender(brilho(atual, (uint32_t)((esp_timer_get_time() - inicio) / 1000)));

        apertado_ms = apertado() ? apertado_ms + PASSO_MS : 0;
        if (apertado_ms == DEBOUNCE_MS) avisar();  // uma vez por aperto
        vTaskDelay(pdMS_TO_TICKS(PASSO_MS));
    }
}

void olhos_iniciar(void (*ao_apertar)(void))
{
    _Static_assert(DEBOUNCE_MS % PASSO_MS == 0, "o aperto nunca seria avisado");
    avisar = ao_apertar;
    gpio_config_t botoes = {
        .pin_bit_mask = BIT64(BUTTON_PIN) | BIT64(EXT_PTT_PIN),
        .mode = GPIO_MODE_INPUT,
        .pull_up_en = GPIO_PULLUP_ENABLE,
    };
    ESP_ERROR_CHECK(gpio_config(&botoes));
    ledc_timer_config_t tempo = {
        .speed_mode = LEDC_LOW_SPEED_MODE, .duty_resolution = LEDC_TIMER_8_BIT,
        .freq_hz = EYE_PWM_FREQ_HZ, .clk_cfg = LEDC_AUTO_CLK,
    };
    ESP_ERROR_CHECK(ledc_timer_config(&tempo));
    const int pinos[] = {EYE_LEFT_PIN, EYE_RIGHT_PIN};
    for (int canal = 0; canal < 2; canal++) {
        ledc_channel_config_t cfg = {
            .gpio_num = pinos[canal], .speed_mode = LEDC_LOW_SPEED_MODE, .channel = canal,
        };
        ESP_ERROR_CHECK(ledc_channel_config(&cfg));
    }
    xTaskCreate(tarefa, "olhos", 4096, NULL, 3, NULL);
}

void olhos_padrao(olhos_t novo) { padrao = novo; }
void olhos_erro(void) { erro = true; }
