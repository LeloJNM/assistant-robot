# Áudio PCM 24 kHz na Realtime API — o que foi preciso mudar

Resumo curto das mudanças que fizeram a transmissão de áudio **PCM16 24 kHz**
(qualidade cheia, sem som "de telefone") funcionar de ponta a ponta.

## O problema

Antes, o firmware usava **G.711 μ-law 8 kHz** no fio porque, ao tentar PCM 24 kHz,
a conexão WebSocket **caía no primeiro delta de áudio**. Os deltas de texto
(transcrição) chegavam normalmente; a resposta em áudio nunca.

## A causa raiz (a parte não-óbvia)

A biblioteca `arduinoWebSockets` (Links2004) limita o tamanho de um frame de RX a
**15 KB** e derruba a conexão (`clientDisconnect(1009)`, "message too big") acima
disso. Os deltas de áudio PCM 24 kHz (base64) passam de 15 KB → desconexão.

O truque: o sketch tentava subir esse teto com um `#define WEBSOCKETS_MAX_DATA_SIZE`
antes do `#include`, mas **isso não funciona**. A checagem
`if (payloadLen > WEBSOCKETS_MAX_DATA_SIZE)` fica em **`WebSockets.cpp`**, uma
*translation unit separada* que é compilada por conta própria e **não enxerga o
`#define` do `.ino`**. Só o valor compilado dentro da própria lib vale para essa
checagem. E o Arduino IDE não tem `build_flags` (`-D`) para injetar o valor em
todas as translation units.

## A correção (3 mudanças)

### 1. Teto do frame RX — patch na própria lib (essencial)

`libraries/WebSockets/src/WebSockets.h`, bloco `#if defined(ESP8266) || defined(ESP32)`:

```c
#ifndef WEBSOCKETS_MAX_DATA_SIZE
#define WEBSOCKETS_MAX_DATA_SIZE (256 * 1024)   // era (15 * 1024)
#endif
```

Assim `WebSockets.cpp` compila com 256 KB e aceita os deltas grandes. O `malloc`
do frame já era roteado para PSRAM (`heap_caps_malloc_extmem_enable(16*1024)` no
`setup()`), então cabe.

> ⚠️ Este arquivo é da lib do Arduino — **não está no git** e **não sobrevive a
> reinstalar a lib**. Precisa ser reaplicado em outra máquina.

### 2. Formato do áudio na sessão — `sendSessionUpdate()`

Trocado `audio/pcmu` (μ-law) por PCM 24 kHz nos dois sentidos:

```c
inFmt["type"]  = "audio/pcm";  inFmt["rate"]  = 24000;
outFmt["type"] = "audio/pcm";  outFmt["rate"] = 24000;
```

### 3. Pipeline sem resample — mic e playback

Como o barramento I2S e os codecs já rodam a 24 kHz, o áudio agora vai/vem **cru**,
sem o resample 3:1 nem o companding μ-law:

- **Mic** (`sendMicAppend`): base64 dos bytes PCM16 crus (2400 amostras/100ms ×
  2 = 4800 B → ~6,4 KB base64), sem downsample nem `pcm_to_ulaw`.
- **Playback** (`handleAudioDelta`): base64-decode → cast direto para `int16` →
  `enqueueSamples`, sem `ulaw_to_pcm` nem upsample x3.

Tudo isso fica atrás do toggle `#define AUDIO_FORMAT_PCM24` (ligado por padrão).
Comentar essa linha volta ao modo μ-law 8 kHz conhecido-bom, sem precisar do
patch da lib — útil como fallback se a vazão de 24 kHz causar cortes.

## Por que só o item 2/3 não bastava

Sem o item 1 (patch na lib), mudar o formato para PCM 24 kHz apenas fazia os
frames ficarem grandes de novo e a conexão caía no primeiro delta. O item 1 é o
que realmente destrava; os itens 2 e 3 usam a banda liberada.
