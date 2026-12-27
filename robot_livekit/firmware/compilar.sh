#!/usr/bin/env bash
# Compila na imagem oficial do ESP-IDF, sem instalar nada no PC.
#
#   ./compilar.sh          firmware, em saida/
#   ./compilar.sh testes   testes da lógica, no PC
set -euo pipefail
cd "$(dirname "$0")"
imagem=espressif/idf:v5.5.7
raiz=$(cd ../.. && (pwd -W 2>/dev/null || pwd))  # -W: caminho do Windows no Git Bash
export MSYS_NO_PATHCONV=1
rodar() {
    docker run --rm -v "$raiz:/repo" -v robo-livekit-build:/build -w /repo/robot_livekit/firmware "$imagem" bash -c "$1"
}

if [ "${1:-}" = testes ]; then
    rodar 'gcc -Wall -Wextra -Werror -Imain testes/test_logica.c main/logica.c -lm -o /tmp/t && /tmp/t'
    exit
fi
# O sdkconfig é refeito sempre, para o sdkconfig.local valer.
rodar 'set -e
    rm -f /build/sdkconfig
    idf.py -B /build/fw -D SDKCONFIG=/build/sdkconfig build
    mkdir -p saida
    cp /build/fw/bootloader/bootloader.bin /build/fw/partition_table/partition-table.bin /build/fw/robo_livekit.bin saida/'
