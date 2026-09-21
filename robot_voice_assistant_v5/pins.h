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

/* --- Olhos: 2 LEDs azuis comuns na barra de pinos (eyes.h) ---
 * Ânodo ← resistor (~100 Ω) ← GPIO; cátodos dos dois juntos no GND da barra.
 * Ficam do lado de fora da carcaça, onde os WS2812 não aparecem — são a
 * sinalização visual de estado, traduzida de cor para ritmo/intensidade.
 * PWM via LEDC; 5 kHz fica acima do flicker visível e do alcance de áudio
 * do codec (que compartilha o mesmo 3V3). */
#define EYE_LEFT_PIN       5
#define EYE_RIGHT_PIN      6
#define EYE_PWM_FREQ_HZ    5000
#define EYE_PWM_BITS       8
#define EYE_DUTY_MAX       255
#define EYE_DUTY_BOOT      40     // "acordando": aceso fraco durante os stages do setup()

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
#define EXT_PROVISIONING_LONG_PRESS_MS 5000
#define WAKEUP_MASK  ((1ULL << GPIO_NUM_0) | (1ULL << GPIO_NUM_4))

/* --- Monitor de bateria (checklist 2.4) — SENSE NÃO POPULADO NESTA PLACA ---
 * MEDIDO na placa real (2026-07-19, COM3): o circuito de sense da bateria está
 * DNP (não montado). Célula a 4,11 V (multímetro); um divisor 1/3 daria ~1370 mV
 * no ADC. Varredura de todo o ADC1 livre (GPIO 1,2,5,6,7,8,9), com e sem USB:
 * todos saturam em ~3154 mV (rail) ou flutuam derivando (GPIO7 ~2,5V, GPIO9 ~2,1V).
 * Nenhum lê o divisor. Esquemático confirma: R1, R53 e R78 = NC (os três jumpers
 * do caminho de sense). Ver docs/superpowers/specs/2026-07-19-monitor-bateria-design.md.
 *
 * Sobre o pino "certo" (irrelevante enquanto DNP, mas para um mod futuro): a doc do
 * fabricante se contradiz — refbat2 rotula "GPIO1 (BAT_ADC)"; o bloco de config
 * (Captura 220055) roteia BAT_ADC→GPIO6 via R78; o demo (BAT_Driver.h) usa GPIO8.
 * Fica GPIO1 (= ADC1_CH0, rótulo BAT_ADC do esquemático). Se popularem o sense,
 * RE-VERIFICAR por medição — não confiar na doc, que erra aqui.
 *
 * Degradação com o sense DNP: batteryVolts() lê ~9,5 V (lixo alto); o servidor
 * rejeita pelo guard ge/le (BatteryTelemetry) → app mostra "—"; e como o lixo é
 * ALTO (>3,5 V), batteryIsLow() é sempre false → LED de baixa nunca acende sozinho.
 * O divisor 1/3 e o offset abaixo valem para quando/se o sense for populado.
 */
#define BAT_ADC_PIN         1    // ADC1_CH0 — rótulo BAT_ADC do esquemático (sense DNP nesta placa)
#define BAT_DIVIDER_RATIO   3.0f
#define BAT_CAL_OFFSET      0.990476f   // calibração do fabricante
#define BAT_SAMPLE_MS       10000       // amostragem local
#define BAT_REPORT_MS       60000       // telemetria para o servidor
#define BAT_MEDIAN_SAMPLES  5
#define BAT_EMA_ALPHA       0.2f
#define BAT_LOW_VOLTS       3.5f        // espelha BATTERY_LOW_VOLTS do servidor
#define BAT_LOG_DELTA       0.05f       // só loga se mudou mais que isto
#define BAT_LOW_LED_INDEX   4           // qual dos 5 LEDs sinaliza bateria baixa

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
