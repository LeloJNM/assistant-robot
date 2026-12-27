#pragma once
// Decisões do robô, sem nada da placa: por isso dá para testar no PC (testes/).

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef enum { PARADO, ENTRANDO, CONVERSANDO, RECONECTANDO } estado_t;

typedef enum {
    EV_BOTAO,
    EV_CONECTADO,
    EV_RECONECTANDO,
    EV_AGENTE_CHEGOU,
    EV_AGENTE_DEMOROU,
    EV_SALA_FECHADA,  // o agente encerrou a conversa
    EV_FALHOU,
} evento_t;

typedef enum { NADA, ENTRAR, SAIR, SAIR_COM_ERRO } acao_t;

/// Muda o estado e diz o que fazer.
acao_t conversa_passo(estado_t *estado, evento_t evento);

/// O que o agente publica no tópico "olhos" (robot_livekit/agent/atender.py).
typedef enum { OUVINDO, PENSANDO, FALANDO } fala_t;

/// Lê a mensagem do agente. `false`, sem mudar `fala`, se não for uma das três.
bool ler_fala(const char *texto, size_t tamanho, fala_t *fala);

/// Mesmos ritmos do v5 (eyes.cpp).
typedef enum {
    OLHOS_ACESOS,        // ouvindo
    OLHOS_PISCA_RAPIDO,  // pensando
    OLHOS_FALA,          // falando
    OLHOS_RESPIRA,       // parado, esperando o botão
    OLHOS_PISCA_LENTO,   // conectando
} olhos_t;

olhos_t olhar(estado_t estado, fala_t fala);

/// Brilho de 0 a 255, `ms` depois de o padrão começar.
uint8_t brilho(olhos_t padrao, uint32_t ms);

/// Nível de um canal em dB: 0 é o máximo, -96 é mudo.
float nivel_db(const int16_t *pcm, size_t quadros, int canais, int canal);

void calar_canal(int16_t *pcm, size_t quadros, int canais, int canal);

/// Com a opção ligada, o microfone fica fechado na fala do robô e em `sobra_ms` depois dela.
bool mic_fechado(fala_t fala, uint32_t ms_desde_a_mudanca, uint32_t sobra_ms);

/// Entrada do ES7210 (0 = MIC1) que chega em cada posição do quadro TDM.
int entrada_do_slot(int slot);
