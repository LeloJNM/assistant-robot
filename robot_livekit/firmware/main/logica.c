#include "logica.h"

#include <math.h>
#include <string.h>

acao_t conversa_passo(estado_t *estado, evento_t evento)
{
    if (*estado == PARADO) {
        if (evento != EV_BOTAO) return NADA;
        *estado = ENTRANDO;
        return ENTRAR;
    }
    switch (evento) {
        case EV_BOTAO:
        case EV_SALA_FECHADA:
            *estado = PARADO;
            return SAIR;
        case EV_FALHOU:
            *estado = PARADO;
            return SAIR_COM_ERRO;
        case EV_AGENTE_DEMOROU:
            if (*estado != ENTRANDO) return NADA;
            *estado = PARADO;
            return SAIR_COM_ERRO;
        case EV_AGENTE_CHEGOU:
            if (*estado == ENTRANDO) *estado = CONVERSANDO;
            return NADA;
        case EV_RECONECTANDO:
            if (*estado == CONVERSANDO) *estado = RECONECTANDO;
            return NADA;
        case EV_CONECTADO:
            if (*estado == RECONECTANDO) *estado = CONVERSANDO;
            return NADA;
    }
    return NADA;
}

bool ler_fala(const char *texto, size_t tamanho, fala_t *fala)
{
    static const char *const NOMES[] = {[OUVINDO] = "ouvindo", [PENSANDO] = "pensando", [FALANDO] = "falando"};
    for (int i = 0; texto && i < 3; i++) {
        if (strlen(NOMES[i]) == tamanho && !memcmp(NOMES[i], texto, tamanho)) {
            *fala = (fala_t)i;
            return true;
        }
    }
    return false;
}

olhos_t olhar(estado_t estado, fala_t fala)
{
    if (estado == PARADO) return OLHOS_RESPIRA;
    if (estado != CONVERSANDO) return OLHOS_PISCA_LENTO;
    return fala == FALANDO ? OLHOS_FALA : fala == PENSANDO ? OLHOS_PISCA_RAPIDO : OLHOS_ACESOS;
}

uint8_t brilho(olhos_t padrao, uint32_t ms)
{
    switch (padrao) {
        case OLHOS_ACESOS:
            return 255;
        case OLHOS_PISCA_RAPIDO:
            return ms / 250 % 2 ? 0 : 255;
        case OLHOS_PISCA_LENTO:
            return ms / 500 % 2 ? 0 : 255;
        case OLHOS_FALA: {  // piscada dupla de 110 ms, com 140 ms no meio, a cada 2,2 s
            uint32_t p = ms % 2200;
            return p < 110 || (p >= 250 && p < 360) ? 0 : 255;
        }
        case OLHOS_RESPIRA: {
            float x = 0.5f - 0.5f * cosf(2 * 3.14159265f * (ms % 3000) / 3000);
            return (uint8_t)(x * x * 255 + 0.5f);  // o quadrado corrige a percepção do olho
        }
    }
    return 0;
}

float nivel_db(const int16_t *pcm, size_t quadros, int canais, int canal)
{
    double soma = 0;
    for (size_t i = 0; i < quadros; i++) {
        double x = pcm[i * canais + canal] / 32768.0;
        soma += x * x;
    }
    float db = quadros && soma > 0 ? (float)(10 * log10(soma / quadros)) : -96.0f;
    return db < -96.0f ? -96.0f : db;
}

void calar_canal(int16_t *pcm, size_t quadros, int canais, int canal)
{
    for (size_t i = 0; i < quadros; i++) pcm[i * canais + canal] = 0;
}

bool mic_fechado(fala_t fala, uint32_t ms_desde_a_mudanca, uint32_t sobra_ms)
{
    return fala == FALANDO || ms_desde_a_mudanca < sobra_ms;
}

int entrada_do_slot(int slot)
{
    static const int ENTRADA[] = {0, 2, 1, 3};
    return ENTRADA[slot & 3];
}
