#pragma once

#include <stdbool.h>

typedef struct {
    char *url;
    char *token;
    int volume;  // -1 se o servidor não informou
} sala_t;

/// Autentica a placa em server/ e pega o acesso a uma sala nova. `false` se algo falhar.
bool servidor_pedir_sala(sala_t *sala);

void servidor_liberar(sala_t *sala);
