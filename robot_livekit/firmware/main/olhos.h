#pragma once

#include "logica.h"

/// Liga os olhos e a leitura dos botões. `ao_apertar` roda em outra tarefa.
void olhos_iniciar(void (*ao_apertar)(void));

void olhos_padrao(olhos_t padrao);

/// Três piscadas curtas, e volta ao padrão.
void olhos_erro(void);
