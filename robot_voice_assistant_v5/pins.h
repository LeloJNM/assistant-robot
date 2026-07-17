#pragma once
/**
 * pins.h — pinagem e constantes de hardware da Waveshare ESP32-S3-AUDIO-Board v1.1.
 *
 * Valores confirmados contra `archive/robot_voice_assistant_v2/robot_voice_assistant_v2.ino`
 * (idênticos no v4). Não reabrir sem placa na mão.
 */

/* --- I2C (ES8311, ES7210, TCA9555, RTC) --- */
#define I2C_SCL_PIN        10
#define I2C_SDA_PIN        11

/* --- I2S (barramento compartilhado ADC+DAC) --- */
#define I2S_MCLK_PIN       12
#define I2S_SCLK_PIN       13
#define I2S_LCLK_PIN       14
#define I2S_DOUT_PIN       16   // DAC → speaker (ES8311)
#define I2S_DIN_PIN        15   // ADC ← mic (ES7210)
#define I2S_SAMPLE_RATE    16000
#define I2S_BIT_WIDTH      I2S_DATA_BIT_WIDTH_16BIT

/* --- Codecs (I2C) --- */
#define ES8311_I2C_ADDR     0x18
#define ES8311_MCLK_HZ      (I2S_SAMPLE_RATE * 256)  // 4.096 MHz
#define ES7210_I2C_ADDR_VAL 0x40

/* --- Expansor TCA9555 --- */
#define EXIO_PA_EN         8    // habilita o amplificador do alto-falante
#define EXIO_KEY1          9    // KEY1 — volume UP
#define EXIO_KEY2          10   // KEY2 — listen
#define EXIO_KEY3          11   // KEY3 — volume DOWN

/* --- Botões externos (GPIO direto, ativo em LOW com pull-up) --- */
#define EXT_PTT_PIN        3    // IO3 — push-to-talk
#define EXT_SLEEP_PIN      4    // IO4 — deep sleep

/* --- LEDs WS2812B --- */
#define WS2812_PIN         38
#define WS2812_COUNT       5

/* --- Botão BOOT --- */
#define BUTTON_PIN         0
#define DEBOUNCE_MS        80

/* --- Botão BOOT: limiares de long-press ---
 * A ação acontece AO SOLTAR (ver handleGPIO0Button em ui.cpp), não ao cruzar o
 * limiar: com o deep sleep disparando sozinho aos 3 s enquanto o botão estava
 * segurado, os 10 s do PROVISIONING seriam inalcançáveis. Enquanto segura, o LED
 * mostra em que faixa está (roxo = dorme, magenta = provisiona).
 *
 *   solta < 3 s   -> click (começa a ouvir)
 *   3 s .. 10 s   -> deep sleep
 *   >= 10 s       -> PROVISIONING (SoftAP + captive portal)
 */
#define DEEP_SLEEP_LONG_PRESS_MS    3000
#define PROVISIONING_LONG_PRESS_MS  10000
#define WAKEUP_MASK  ((1ULL << GPIO_NUM_0) | (1ULL << GPIO_NUM_4))

/* --- Volume --- */
#define VOLUME_DEFAULT     70   // bate com `default_volume` de server/app/config.py
#define VOLUME_STEP        10
#define VOLUME_MIN         0
#define VOLUME_MAX         100

/* --- Buffer de gravação (PSRAM) --- */
#define MIC_CHUNK_SAMPLES  512
#define MIC_CHUNK_BYTES    (MIC_CHUNK_SAMPLES * sizeof(int16_t))
#define MIC_STEREO_BYTES   (MIC_CHUNK_BYTES * 2)
#define MAX_RECORD_SECS    15
#define MAX_RECORD_SAMPLES (I2S_SAMPLE_RATE * MAX_RECORD_SECS)
#define MAX_RECORD_BYTES   (MAX_RECORD_SAMPLES * sizeof(int16_t))
#define WAV_HEADER_SIZE    44

/* --- Buffer do alto-falante --- */
#define AUDIO_BLOCK_SIZE   2048
#define SPK_QUEUE_LEN      48

/* --- Tasks --- */
#define TASK_NET_STACK     8192
#define TASK_MIC_STACK     8192
#define TASK_SPK_STACK     8192
#define TASK_BTN_STACK     4096
#define TASK_NET_PRIO      4
#define TASK_MIC_PRIO      3
#define TASK_SPK_PRIO      5
#define TASK_BTN_PRIO      3

/* --- Segurança --- */
#define LISTEN_TIMEOUT_MS  30000

/* --- VAD ---
 * silence_ms/threshold são só defaults: a fonte da verdade é o DeviceConfig do
 * servidor (VadConfig em server/app/models.py usa exatamente 1500/500), aplicado
 * no boot pelo config-fetch e ao vivo pelo push WS. Grace period é local — o
 * servidor não expõe knob para ele.
 */
#define VAD_SILENCE_MS_DEFAULT       1500   // ms de silêncio contínuo antes do auto-stop
#define VAD_ENERGY_THRESHOLD_DEFAULT 500    // RMS abaixo disto = silêncio
#define VAD_GRACE_PERIOD_MS          800    // ignora silêncio nos primeiros N ms (eco do beep)

/* --- VAD: faixas aceitas de config remota (validadas em applyConfigJson) ---
 * VadConfig (server/app/models.py) declara silence_ms/threshold como `int` puro,
 * sem ge/le — o servidor aceita e propaga 0 ou 10^9. Para estes dois campos o
 * device não é defesa em profundidade, é a única defesa.
 *
 * silence_ms: abaixo de 200 corta no meio da fala (pausa natural entre palavras
 *   é 200-500 ms); acima de 10 s o buffer de MAX_RECORD_SECS enche antes de o VAD
 *   disparar, e o knob vira mentira.
 * threshold: RMS de int16 satura em ~32767. 0 torna todo chunk "voz", o que trava
 *   o auto-stop tanto quanto um valor alto demais torna tudo "silêncio" — as duas
 *   pontas caem no mesmo lugar (grava até encher). 50 fica sob o ruído de fundo.
 */
#define VAD_SILENCE_MS_MIN           200
#define VAD_SILENCE_MS_MAX           10000
#define VAD_THRESHOLD_MIN            50
#define VAD_THRESHOLD_MAX            10000
