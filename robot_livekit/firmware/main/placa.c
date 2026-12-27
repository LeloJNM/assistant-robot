// Parte do exemplo custom_hardware do livekit/client-sdk-esp32 0.3.13 (Apache-2.0), sem PMU.
#include "placa.h"

#include "driver/i2c_master.h"
#include "driver/i2s_std.h"
#include "driver/i2s_tdm.h"
#include "esp_check.h"
#include "esp_codec_dev_defaults.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "pins.h"
#include "sdkconfig.h"

static const char *TAG = "placa";

#define TCA9555 0x20
#define TCA_ENTRADA_1 0x01  // registradores da porta 1: EXIO8 a EXIO15
#define TCA_SAIDA_0 0x02
#define TCA_SAIDA_1 0x03
#define TCA_DIRECAO_0 0x06
#define TCA_DIRECAO_1 0x07

static i2c_master_bus_handle_t i2c;
static i2c_master_dev_handle_t expansor;
static i2s_chan_handle_t i2s_tx, i2s_rx;
static esp_codec_dev_handle_t alto_falante, microfone;

// ---- Expansor: o amplificador fica nele, não em um GPIO ----

static esp_err_t tca_escrever(uint8_t registrador, uint8_t valor)
{
    return i2c_master_transmit(expansor, (uint8_t[]){registrador, valor}, 2, 100);
}

static esp_err_t iniciar_expansor(void)
{
    i2c_device_config_t cfg = {
        .dev_addr_length = I2C_ADDR_BIT_LEN_7, .device_address = TCA9555, .scl_speed_hz = 400000,
    };
    ESP_RETURN_ON_ERROR(i2c_master_bus_add_device(i2c, &cfg, &expansor), TAG, "TCA9555");
    // Como no v5: EXIO0 a 8 são saídas em nível alto e o resto é entrada. O amplificador
    // começa desligado para não estalar.
    ESP_RETURN_ON_ERROR(tca_escrever(TCA_SAIDA_0, 0xFF), TAG, "TCA9555");
    ESP_RETURN_ON_ERROR(tca_escrever(TCA_SAIDA_1, 0xFE), TAG, "TCA9555");
    ESP_RETURN_ON_ERROR(tca_escrever(TCA_DIRECAO_0, 0x00), TAG, "TCA9555");
    return tca_escrever(TCA_DIRECAO_1, 0xFE);
}

// O driver do ES8311 liga e desliga o amplificador por esta interface de "GPIO".
static int amplificador_preparar(int16_t pino, audio_gpio_dir_t direcao, audio_gpio_mode_t modo)
{
    return 0;
}

static int amplificador_ligar(int16_t pino, bool ligado)
{
    _Static_assert(EXIO_PA_EN == 8, "o amplificador mudou de pino");
    esp_err_t erro = tca_escrever(TCA_SAIDA_1, ligado ? 0xFF : 0xFE);
    ESP_LOGI(TAG, "Amplificador %s%s", ligado ? "ligado" : "desligado", erro ? " (falhou)" : "");
    return erro == ESP_OK ? 0 : -1;
}

bool placa_key2_apertada(void)
{
    uint8_t porta = 0xFF;
    i2c_master_transmit_receive(expansor, (uint8_t[]){TCA_ENTRADA_1}, 1, &porta, 1, 100);
    return !(porta & (1 << (EXIO_KEY2 - 8)));
}

// ---- Microfone: toda leitura passa por aqui ----

typedef struct {
    audio_codec_data_if_t base;
    const audio_codec_data_if_t *i2s;
    int canais;
    bool ganho_pendente;
} entrada_t;

static entrada_t entrada;
static volatile fala_t fala_atual = OUVINDO;
static volatile int64_t mudou_em = -10000000;

void placa_fala(fala_t fala)
{
    if ((fala == FALANDO) != (fala_atual == FALANDO)) mudou_em = esp_timer_get_time();
    fala_atual = fala;
}

static bool entrada_aberta(const audio_codec_data_if_t *h) { return entrada.i2s->is_open(entrada.i2s); }

static int entrada_ligar(const audio_codec_data_if_t *h, esp_codec_dev_type_t tipo, bool ligar)
{
    entrada.ganho_pendente = ligar;
    return entrada.i2s->enable(entrada.i2s, tipo, ligar);
}

static int entrada_formato(const audio_codec_data_if_t *h, esp_codec_dev_type_t tipo, esp_codec_dev_sample_info_t *fs)
{
    entrada.canais = fs->channel_mask ? __builtin_popcount(fs->channel_mask) : fs->channel;
    return entrada.i2s->set_fmt(entrada.i2s, tipo, fs);
}

static int entrada_ler(const audio_codec_data_if_t *h, uint8_t *dados, int tamanho)
{
    if (entrada.ganho_pendente) {  // abrir o codec volta todos os canais para o mesmo ganho
        entrada.ganho_pendente = false;
        esp_codec_dev_set_in_channel_gain(
            microfone, BIT(entrada_do_slot(CONFIG_ROBO_SLOT_REFERENCIA)), CONFIG_ROBO_GANHO_REFERENCIA);
    }
    int erro = entrada.i2s->read(entrada.i2s, dados, tamanho);
#if CONFIG_ROBO_FECHAR_MICROFONE
    // Na conversa chegam só os dois canais usados, na ordem das posições.
    uint32_t ms = (uint32_t)((esp_timer_get_time() - mudou_em) / 1000);
    if (!erro && entrada.canais == 2 && mic_fechado(fala_atual, ms, CONFIG_ROBO_SOBRA_MS)) {
        calar_canal((int16_t *)dados, tamanho / 4, 2, CONFIG_ROBO_SLOT_MIC < CONFIG_ROBO_SLOT_REFERENCIA ? 0 : 1);
    }
#endif
    return erro;
}

// ---- I2S e codecs ----

static esp_err_t iniciar_i2c(void)
{
    i2c_master_bus_config_t cfg = {
        .clk_source = I2C_CLK_SRC_DEFAULT,
        .i2c_port = I2C_NUM_0,
        .scl_io_num = I2C_SCL_PIN,
        .sda_io_num = I2C_SDA_PIN,
        .glitch_ignore_cnt = 7,
        .flags.enable_internal_pullup = true,
    };
    return i2c_new_master_bus(&cfg, &i2c);
}

static esp_err_t iniciar_i2s(void)
{
    i2s_chan_config_t canal = I2S_CHANNEL_DEFAULT_CONFIG(I2S_NUM_0, I2S_ROLE_MASTER);
    canal.auto_clear = true;
    ESP_RETURN_ON_ERROR(i2s_new_channel(&canal, &i2s_tx, &i2s_rx), TAG, "I2S");

#define PINOS_I2S {.mclk = I2S_MCLK_PIN, .bclk = I2S_SCLK_PIN, .ws = I2S_LCLK_PIN, \
                   .dout = I2S_DOUT_PIN, .din = I2S_DIN_PIN}
    i2s_std_config_t saida = {
        .clk_cfg = I2S_STD_CLK_DEFAULT_CONFIG(TAXA),
        .slot_cfg = I2S_STD_MSB_SLOT_DEFAULT_CONFIG(32, I2S_SLOT_MODE_STEREO),
        .gpio_cfg = PINOS_I2S,
    };
    ESP_RETURN_ON_ERROR(i2s_channel_init_std_mode(i2s_tx, &saida), TAG, "I2S de saída");

    i2s_tdm_config_t captura = {
        .clk_cfg = I2S_TDM_CLK_DEFAULT_CONFIG(TAXA),
        .slot_cfg = I2S_TDM_PHILIPS_SLOT_DEFAULT_CONFIG(
            32, I2S_SLOT_MODE_STEREO, I2S_TDM_SLOT0 | I2S_TDM_SLOT1 | I2S_TDM_SLOT2 | I2S_TDM_SLOT3),
        .gpio_cfg = PINOS_I2S,
    };
    captura.slot_cfg.total_slot = 4;
    ESP_RETURN_ON_ERROR(i2s_channel_init_tdm_mode(i2s_rx, &captura), TAG, "I2S de entrada");

    // Os codecs precisam do clock ligado enquanto são configurados.
    ESP_RETURN_ON_ERROR(i2s_channel_enable(i2s_tx), TAG, "I2S de saída");
    return i2s_channel_enable(i2s_rx);
}

static const audio_codec_ctrl_if_t *controle(uint8_t endereco)
{
    audio_codec_i2c_cfg_t cfg = {.port = I2C_NUM_0, .bus_handle = i2c, .addr = endereco};
    return audio_codec_new_i2c_ctrl(&cfg);
}

static esp_err_t iniciar_alto_falante(void)
{
    static const audio_codec_gpio_if_t AMPLIFICADOR = {.setup = amplificador_preparar, .set = amplificador_ligar};
    es8311_codec_cfg_t cfg = {
        .codec_mode = ESP_CODEC_DEV_WORK_MODE_DAC,
        .ctrl_if = controle(ES8311_CODEC_DEFAULT_ADDR),
        .gpio_if = &AMPLIFICADOR,
        .pa_pin = EXIO_PA_EN,
        .use_mclk = true,
        .hw_gain = {.pa_gain = 6.0},
    };
    audio_codec_i2s_cfg_t i2s = {.port = I2S_NUM_0, .tx_handle = i2s_tx, .rx_handle = i2s_rx};
    esp_codec_dev_cfg_t dispositivo = {
        .codec_if = es8311_codec_new(&cfg),
        .data_if = audio_codec_new_i2s_data(&i2s),
        .dev_type = ESP_CODEC_DEV_TYPE_OUT,
    };
    ESP_RETURN_ON_FALSE(dispositivo.codec_if && dispositivo.data_if, ESP_FAIL, TAG, "ES8311");
    alto_falante = esp_codec_dev_new(&dispositivo);
    ESP_RETURN_ON_FALSE(alto_falante, ESP_FAIL, TAG, "ES8311");
    esp_codec_dev_set_out_vol(alto_falante, CONFIG_ROBO_VOLUME);
    return ESP_OK;
}

static esp_err_t iniciar_microfone(void)
{
    es7210_codec_cfg_t cfg = {
        .ctrl_if = controle(ES7210_CODEC_DEFAULT_ADDR),
        .mic_selected = ES7210_SEL_MIC1 | ES7210_SEL_MIC2 | ES7210_SEL_MIC3 | ES7210_SEL_MIC4,
    };
    audio_codec_i2s_cfg_t i2s = {.port = I2S_NUM_0, .rx_handle = i2s_rx};
    entrada.i2s = audio_codec_new_i2s_data(&i2s);
    entrada.base = (audio_codec_data_if_t){
        .is_open = entrada_aberta, .enable = entrada_ligar, .set_fmt = entrada_formato, .read = entrada_ler,
    };
    esp_codec_dev_cfg_t dispositivo = {
        .codec_if = es7210_codec_new(&cfg), .data_if = &entrada.base, .dev_type = ESP_CODEC_DEV_TYPE_IN,
    };
    ESP_RETURN_ON_FALSE(dispositivo.codec_if && entrada.i2s, ESP_FAIL, TAG, "ES7210");
    microfone = esp_codec_dev_new(&dispositivo);
    ESP_RETURN_ON_FALSE(microfone, ESP_FAIL, TAG, "ES7210");
    esp_codec_dev_set_in_gain(microfone, CONFIG_ROBO_GANHO_MIC);
    return ESP_OK;
}

void placa_iniciar(void)
{
    ESP_ERROR_CHECK(iniciar_i2c());
    ESP_ERROR_CHECK(iniciar_expansor());
    ESP_ERROR_CHECK(iniciar_i2s());
    ESP_ERROR_CHECK(iniciar_alto_falante());
    ESP_ERROR_CHECK(iniciar_microfone());
}

esp_codec_dev_handle_t placa_alto_falante(void) { return alto_falante; }
esp_codec_dev_handle_t placa_microfone(void) { return microfone; }
