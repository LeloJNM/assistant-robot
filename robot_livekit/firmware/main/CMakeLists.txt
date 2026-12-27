idf_component_register(
    SRCS "main.c" "logica.c" "placa.c" "midia.c" "olhos.c" "servidor.c" "diagnostico.c"
    INCLUDE_DIRS "." "../../../robot_voice_assistant_v5"  # só pins.h
    PRIV_REQUIRES esp_driver_gpio esp_driver_i2c esp_driver_i2s esp_driver_ledc esp_hw_support
                  esp_http_client esp_lcd esp_netif esp_timer esp_wifi json mbedtls
)
