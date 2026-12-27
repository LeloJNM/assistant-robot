// Roda no PC, sem placa: ./compilar.sh testes
#undef NDEBUG
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

#include "logica.h"

static void conversa_do_botao_ao_fim(void)
{
    estado_t e = PARADO;
    assert(conversa_passo(&e, EV_BOTAO) == ENTRAR && e == ENTRANDO);
    assert(conversa_passo(&e, EV_CONECTADO) == NADA && e == ENTRANDO);  // falta o agente
    assert(conversa_passo(&e, EV_AGENTE_CHEGOU) == NADA && e == CONVERSANDO);
    assert(conversa_passo(&e, EV_SALA_FECHADA) == SAIR && e == PARADO);  // 60 s de silêncio
}

static void o_botao_tambem_encerra(void)
{
    for (estado_t inicio = ENTRANDO; inicio <= RECONECTANDO; inicio++) {
        estado_t e = inicio;
        assert(conversa_passo(&e, EV_BOTAO) == SAIR && e == PARADO);
    }
}

static void queda_da_rede_volta_para_a_conversa(void)
{
    estado_t e = CONVERSANDO;
    assert(conversa_passo(&e, EV_RECONECTANDO) == NADA && e == RECONECTANDO);
    assert(conversa_passo(&e, EV_CONECTADO) == NADA && e == CONVERSANDO);
    conversa_passo(&e, EV_RECONECTANDO);
    assert(conversa_passo(&e, EV_FALHOU) == SAIR_COM_ERRO && e == PARADO);
}

static void agente_que_nao_chega_e_erro(void)
{
    estado_t e = ENTRANDO;
    assert(conversa_passo(&e, EV_AGENTE_DEMOROU) == SAIR_COM_ERRO && e == PARADO);
    e = CONVERSANDO;  // o aviso atrasado não derruba uma conversa que começou
    assert(conversa_passo(&e, EV_AGENTE_DEMOROU) == NADA && e == CONVERSANDO);
}

static void evento_atrasado_nao_mexe_no_robo_parado(void)
{
    estado_t e = PARADO;
    for (evento_t ev = EV_CONECTADO; ev <= EV_FALHOU; ev++) {
        assert(conversa_passo(&e, ev) == NADA && e == PARADO);
    }
}

static void le_os_tres_estados_do_agente(void)
{
    fala_t f = OUVINDO;
    assert(ler_fala("falando", 7, &f) && f == FALANDO);
    assert(ler_fala("pensando", 8, &f) && f == PENSANDO);
    assert(ler_fala("ouvindo", 7, &f) && f == OUVINDO);
    f = FALANDO;
    assert(!ler_fala("falandoo", 8, &f) && !ler_fala("fala", 4, &f) && !ler_fala(NULL, 0, &f));
    assert(f == FALANDO);  // mensagem estranha não muda nada
}

static void cada_estado_tem_um_olhar(void)
{
    assert(olhar(CONVERSANDO, OUVINDO) == OLHOS_ACESOS);
    assert(olhar(CONVERSANDO, PENSANDO) == OLHOS_PISCA_RAPIDO);
    assert(olhar(CONVERSANDO, FALANDO) == OLHOS_FALA);
    assert(olhar(PARADO, FALANDO) == OLHOS_RESPIRA);
    assert(olhar(ENTRANDO, OUVINDO) == OLHOS_PISCA_LENTO);
    assert(olhar(RECONECTANDO, FALANDO) == OLHOS_PISCA_LENTO);
}

static void ritmo_dos_olhos_igual_ao_v5(void)
{
    assert(brilho(OLHOS_ACESOS, 12345) == 255);
    assert(brilho(OLHOS_PISCA_RAPIDO, 0) == 255 && brilho(OLHOS_PISCA_RAPIDO, 250) == 0);
    assert(brilho(OLHOS_PISCA_LENTO, 499) == 255 && brilho(OLHOS_PISCA_LENTO, 500) == 0);
    assert(brilho(OLHOS_FALA, 50) == 0 && brilho(OLHOS_FALA, 200) == 255);
    assert(brilho(OLHOS_FALA, 300) == 0 && brilho(OLHOS_FALA, 1000) == 255);
    assert(brilho(OLHOS_RESPIRA, 0) == 0 && brilho(OLHOS_RESPIRA, 1500) == 255);
}

static void nivel_separa_os_canais(void)
{
    int16_t q[400];
    for (int i = 0; i < 100; i++) {
        q[4 * i] = 0;
        q[4 * i + 1] = i % 2 ? 32767 : -32768;
        q[4 * i + 2] = i % 2 ? 3277 : -3277;
        q[4 * i + 3] = 0;
    }
    assert(nivel_db(q, 100, 4, 0) == -96.0f);  // mudo: o piso de 16 bits
    assert(fabsf(nivel_db(q, 100, 4, 1)) < 0.1f);
    assert(fabsf(nivel_db(q, 100, 4, 2) + 20.0f) < 0.1f);
}

static void fecha_so_o_microfone_e_nao_a_referencia(void)
{
    int16_t q[6] = {1, 2, 3, 4, 5, 6};
    calar_canal(q, 3, 2, 0);
    assert(!memcmp(q, (int16_t[]){0, 2, 0, 4, 0, 6}, sizeof q));
}

static void microfone_reabre_depois_da_sobra_de_som(void)
{
    assert(mic_fechado(FALANDO, 0, 500) && mic_fechado(FALANDO, 99999, 500));
    assert(mic_fechado(OUVINDO, 499, 500) && !mic_fechado(OUVINDO, 500, 500));
}

static void posicao_no_quadro_e_entrada_do_es7210(void)
{
    // Em TDM o ES7210 manda MIC1, MIC3, MIC2, MIC4.
    assert(entrada_do_slot(0) == 0 && entrada_do_slot(1) == 2);
    assert(entrada_do_slot(2) == 1 && entrada_do_slot(3) == 3);
}

int main(void)
{
    conversa_do_botao_ao_fim();
    o_botao_tambem_encerra();
    queda_da_rede_volta_para_a_conversa();
    agente_que_nao_chega_e_erro();
    evento_atrasado_nao_mexe_no_robo_parado();
    le_os_tres_estados_do_agente();
    cada_estado_tem_um_olhar();
    ritmo_dos_olhos_igual_ao_v5();
    nivel_separa_os_canais();
    fecha_so_o_microfone_e_nao_a_referencia();
    microfone_reabre_depois_da_sobra_de_som();
    posicao_no_quadro_e_entrada_do_es7210();
    puts("12 testes passaram");
    return 0;
}
