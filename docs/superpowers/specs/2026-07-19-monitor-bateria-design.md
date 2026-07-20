# Monitor de bateria — design (checklist 2.4)

Data: 2026-07-19. Decisões fechadas com o usuário via `superpowers:brainstorming`.

## Problema

O item 2.4 do checklist está escrito como três sub-itens ("App nativo + BLE
provisioning; barge-in; monitor de bateria"), redigidos na Fase 0 e nunca
revisados depois que 1.1/1.6/2.2/2.3 foram entregues. Dois dos três foram
superados ou mal-alocados. Este design **renegocia o escopo do item** e depois
projeta o único sub-item que sobrevive.

## Renegociação de escopo

### App nativo + BLE — riscado

`prd.md:219` diz "**nativas do core**, sem BLE, sem libs novas" e `prd.md:292-293`
diz "**Sem app nativo, sem BLE**". O sub-item contradiz o próprio PRD. A origem é
`prd.md:383`, a lista de backlog da Fase 2 escrita antes de o provisioning por
SoftAP + captive portal (1.1) e a PWA (1.6) existirem.

O ciclo já está fechado ponta-a-ponta na placa real (1.7): provisioning inicial
sem rede, reconfiguração posterior sem reflash (`prd.md:544`) e controle pela
PWA. Nenhuma capacidade foi identificada que um app nativo/BLE adicionasse — o
único caso teórico (provisionar sem o celular largar a rede móvel) é conforto,
e custaria uma stack de rádio mais um app em duas lojas contra o padrão de zero
dependência nova vigente desde o 0.2.

**Ação:** riscar do 2.4 com justificativa e corrigir `prd.md:383`, que é a
origem do zumbi.

### Barge-in — movido para o 2.6

`prd.md:170` atribui a limitação ao "I2S half-duplex desta placa". A leitura do
código mostra que essa não é a causa **atual**: existe um único `I2SClass`
(`audio.cpp:16`) inicializado com DOUT e DIN (`audio.cpp:217`), e mic e speaker
são tasks no mesmo core (`audio.cpp:398-399`). O bloqueio efetivo hoje é de
**estado**: `taskMicrophone` descarta o chunk quando
`currentState != STATE_LISTENING` (`audio.cpp:275`) — durante `STATE_RESPONDING`
o mic simplesmente não é lido.

Se o barramento aceita leitura e escrita simultâneas **não foi testado** e não é
afirmado aqui. Mas o barge-in acústico esbarra num obstáculo independente disso:
não há **AEC**, e o ES7210 roda com `mic_gain = 30DB` (`audio.cpp:207`) no mesmo
gabinete do alto-falante. Ler o mic durante o TTS devolve o próprio TTS, e o VAD
por RMS (`audio.cpp:314-318`) auto-dispararia no primeiro chunk.

Barge-in de verdade depende de AEC ou de streaming full-duplex — ou seja, do
**2.6 (VoiceEngine + Realtime)**, que é onde `prd.md:172-174` já tinha chegado
por outro caminho.

Existe uma versão degradada viável (clique em `STATE_RESPONDING` esvazia a fila
do speaker e volta a IDLE; hoje `handleButton` só age em `STATE_IDLE`,
`ui.cpp:233`), mas ela exige decidir o comportamento do servidor para o turno
abortado — cancel novo no protocolo WS vs. descartar até o `done` — e essa é
exatamente a superfície que o 2.6 reabre. **Decisão do usuário: não fazer agora.**

**Ação:** mover para o 2.6 com esta evidência registrada.

### Monitor de bateria — o escopo real do 2.4

Único sub-item entregável agora, e o bloqueio declarado ("esperar o datasheet")
é falso.

## Resolução da divergência 🔁 #1 (BAT_ADC)

`prd.md:83-84` registra GPIO1 (datasheet) vs GPIO8
(`robot_voice_assistant/MIGRATION_PLAN.md:667`).

Investigação: `MIGRATION_PLAN.md:667` diz "**Hardware confirmed**" mas cita
`BAT_Driver.h`, arquivo que **não existe no repo** — a confirmação não era
verificável. O lado GPIO1 depende do PDF ausente. Ou seja, a divergência não era
entre duas fontes confiáveis; era entre duas fontes igualmente não-auditáveis.

O usuário localizou o demo do fabricante em
`C:\Users\lelo\Downloads\ESP32-S3-AUDIO-Board-Demo\Arduino\examples\LVGL_Arduino`:

```c
// BAT_Driver.h:4-5
#define BAT_ADC_PIN   8
#define Measurement_offset 0.990476

// BAT_Driver.cpp:12-13
int Volts = analogReadMilliVolts(BAT_ADC_PIN);
BAT_analogVolts = (float)(Volts * 3.0 / 1000.0) / Measurement_offset;
```

Antes de aceitar, foi verificado que o demo é da **mesma placa**: `I2S_Driver.h:11-14`
dá SCLK 13 / MCLK 12 / LCLK 14 / DOUT 16 e `I2C_Driver.h:6-7` dá SCL 10 / SDA 11 —
idêntico ao nosso `pins.h`. `GPIO1` não aparece em nenhum arquivo do demo.

Três consequências:

1. **É GPIO8.** `MIGRATION_PLAN.md` estava certo; a afirmação suspeita passa a ser
   `prd.md:83` ("datasheet indica GPIO1").
2. **O divisor é 1/3, não 1/2.** Suposição inicial de 2:1 estava errada; implementar
   por ela produziria leitura ~33% baixa — célula cheia parecendo quase morta.
3. **Não precisa de hardware novo.** Divisor na placa, célula de 600 mAh já ligada.

Checagens de colisão (feitas antes de fechar): `pins.h` ocupa 0, 3, 4, 10, 11, 12,
13, 14, 15, 16, 38 — GPIO1 e GPIO8 livres (o `8` em `pins.h:29` é `EXIO_PA_EN`, pino
do expansor TCA9555, não GPIO). No ESP32-S3, ADC1 = GPIO1–10 e ADC2 = GPIO11–20:
**ambos os candidatos são ADC1**, nenhum cai em ADC2, então o risco de
inutilização com Wi-Fi ligado não se aplica. Nenhum é strapping pin (S3: 0, 3, 45, 46).
Não existe `analogRead` em nenhum ponto do firmware atual.

**A medição na placa continua obrigatória**, mas muda de natureza: deixa de ser
desempate cego e vira confirmação com valor previsto (GPIO8 na faixa 3,0–4,2 V,
GPIO1 lixo). Se GPIO8 sair da faixa, o demo não vale para nossa revisão de placa
e o item volta para discussão.

### RESOLUÇÃO EMPÍRICA (2026-07-19, placa no COM3) — o demo NÃO vale para esta placa

Exatamente o cenário previsto acima. GPIO8 **saiu da faixa**: leu ~3126 mV → 9,4 V
(rejeitado pelo servidor). GPIO1 leu ~3154 mV constante → mesma coisa. Como o serial
USB-CDC nativo estava mudo (o cabo entrega USB-Serial/JTAG, mas `CDCOnBoot=cdc` joga o
`Serial` no USB-OTG/HWCDC), a medição foi feita **pelo canal WS**: uma build de
diagnóstico enviou os brutos de todo o ADC1 livre na telemetria.

- Célula medida no multímetro: **4,11 V**. Divisor 1/3 daria **~1370 mV** no ADC.
- Varredura GPIO 1,2,5,6,7,8,9, **com e sem USB** (idêntico nos dois): GPIO 1/2/5/6/8
  saturam em ~3154 mV (rail); GPIO7 e GPIO9 **flutuam derivando** (7: 2976→2408→2645;
  9: 2354→2102→2218). **Nenhum** lê ~1370 mV.
- O usuário forneceu o esquemático (`REFBAT1/2.png`, `Captura*.png` na raiz): o caminho
  de sense tem **três jumpers 0R marcados NC** — `R1` (alimentação do divisor), `R53`
  (GPIO1↔CAM_HREF) e `R78` (BAT_ADC↔GPIO6). O divisor **não chega a nenhum GPIO**.
- A própria doc do fabricante se contradiz sobre o pino: `refbat2` rotula "GPIO1
  (BAT_ADC)"; o bloco de config roteia BAT_ADC→**GPIO6** (via R78); o demo usa **GPIO8**.

**Conclusão:** o circuito de sense da bateria está **DNP (não populado)** nesta revisão
de placa. A divergência 🔁 #1 não é GPIO1 vs GPIO8 — é "nenhum, porque não há sinal". O
software do monitor está correto e provado ponta-a-ponta; a leitura lixo (~9,5 V, alta) é
rejeitada pelo guard `ge/le` do servidor (app mostra "—") e não aciona `batteryIsLow()`.
`BAT_ADC_PIN` fica em GPIO1 (rótulo BAT_ADC do esquemático); se alguém popular o sense,
**re-verificar por medição** — a doc erra aqui.

## Design

### 1. Sonda de medição (descartável)

Sketch temporário em scratchpad (`bat_probe/`), **não** no `v5` — código de
investigação não polui o firmware.

Problema de observabilidade: sem USB não há serial, então "ler com e sem USB" não
é diretamente observável. Desconectar o USB não reseta o ESP32 (segue na bateria),
mas o replug pode resetar conforme a enumeração CDC.

Solução: o sketch acumula leituras timestampadas de **ambos** os pinos num buffer
`RTC_DATA_ATTR`, que sobrevive a reset e a deep sleep. Sequência: liga com USB →
~30 s → desconecta USB → ~60 s na bateria → reconecta → despeja o buffer.

Registrar no checklist o **valor numérico** de cada pino nas duas condições.

### 2. Firmware — leitura e filtragem

Módulo novo isolado: `battery.h` / `battery.cpp`.

Constantes em `pins.h`, com procedência no comentário:

```c
#define BAT_ADC_PIN         8       // ADC1_CH7
#define BAT_DIVIDER_RATIO   3.0f
#define BAT_CAL_OFFSET      0.990476f
#define BAT_SAMPLE_MS       10000   // intervalo de amostragem local
#define BAT_REPORT_MS       60000   // intervalo de telemetria para o servidor
#define BAT_MEDIAN_SAMPLES  5
#define BAT_EMA_ALPHA       0.2f
#define BAT_LOW_VOLTS       3.5f
#define BAT_LOG_DELTA       0.05f
#define BAT_LOW_LED_INDEX   4       // qual dos 5 LEDs sinaliza bateria baixa
```

Amostragem (10 s) e report (60 s) são intervalos distintos de propósito: o filtro
precisa de amostras frequentes para convergir, mas o servidor não precisa de seis
mensagens por minuto para um dado que muda em escala de hora.

`batteryTick()` é chamada do `taskButtons` existente (`ui.cpp:243`) — laço lento
no core 0, encaixe natural, evita gastar mais 4 KB de stack numa task nova.

A cada 10 s: 5 leituras consecutivas → **mediana** → EMA (α=0,2). Mediana em vez
de média porque spike de ADC é outlier, não ruído gaussiano.

Não amostra em `STATE_RESPONDING`: o PA puxa corrente no TTS e afunda a tensão
transitoriamente, produzindo leitura pessimista.

**Armadilha a evitar:** o EMA precisa ser semeado com a primeira mediana, não com
zero — senão sobe a partir de 0 e dispara "bateria baixa" falso nos primeiros ciclos.

Log serial só quando o valor filtrado muda mais que `BAT_LOG_DELTA`.

### 3. Firmware — LED

Sem corte por bateria baixa (decisão do usuário), "bateria baixa" é um estado que
dura horas, não um evento. Isso torna a colisão de paleta concreta: vermelho
piscando já é `showErrorLEDs` (`ui.cpp:40-47`); verde/azul/magenta/roxo/laranja
já estão tomados por estado.

Solução espacial em vez de cromática, usando o primitivo que já existe
(`showBootStage(color, litCount)`, `ui.cpp:33`): abaixo de 3,5 V, **o último dos 5
LEDs (`BAT_LOW_LED_INDEX = 4`) fica vermelho fixo** e os outros 4 seguem na cor de
estado. Índice fixo e não "algum" — senão a implementação escolhe sozinha e o
comportamento vira surpresa. Distinto de erro (5 piscando), não gasta cor nova, e o
robô continua comunicando estado.

**Sem corte automático.** O pack Li-ion tem PCM próprio (~2,5 V) para proteger a
célula; o corte em software só evitaria brownout do codec (`MIGRATION_PLAN.md:670`),
e o usuário preferiu não arriscar desligar o robô sozinho por leitura ruim.

### 4. Protocolo — primeira mensagem device→servidor

Hoje o device é **mudo**: `net.cpp:419` só faz `sendBIN` do WAV; o `doc["type"]`
de `net.cpp:231` é exclusivamente descida. Do lado do servidor, `ws/voice.py:87`
descarta todo frame de texto ("Frames de texto do device não são esperados no
protocolo atual").

Envelope **genérico**, não específico de bateria, para o 2.6 acrescentar campo em
vez de inventar mensagem:

```json
{"type": "telemetry", "battery_volts": 3.92}
```

Enviado: no connect, a cada 60 s em `STATE_IDLE`, e imediatamente ao cruzar o
limiar. Nunca durante um turno em voo.

No servidor, `ws/voice.py:87` passa a fazer parse em vez de `continue`.

### 5. Servidor — telemetria em memória

`TelemetryStore` novo, **em memória** (`app.state`), não no SQLite.

Razão de mérito antes de custo: tensão de bateria é **efêmera** — o valor anterior
a um restart não vale nada. A tabela `devices` guarda config, que é durável.
Misturar as duas categorias na mesma linha envelhece mal, e a telemetria ganha
casa própria para quando o 2.6 reabrir o protocolo.

Razão de custo, secundária mas real: `_SCHEMA` (`store.py:48-54`) é
`CREATE TABLE IF NOT EXISTS` puro e `_SCHEMA_VERSION` (linha 56) é **escrito e
nunca lido** (`PRAGMA user_version` em `store.py:85`, sem leitor). Não há
maquinário de migração. Como `server/data/devices.db` já existe desde o 2.3,
adicionar coluna exigiria escrever a primeira migração do projeto.

`BatteryTelemetry` em `models.py` **com `ge`/`le` reais** — lição do `VadConfig`,
que declarou `int` puro sem limites e obrigou o device a ser a única defesa
(documentado no comentário do VAD em `pins.h`). Aqui o servidor valida.

Campo `battery: BatteryTelemetry | None` em `DeviceSummary` (`models.py:46-49`),
então `GET /devices` entrega para a PWA sem rota nova.

**Obsolescência:** valor com mais de 180 s (`TELEMETRY_STALE_SECONDS`, 3× o
`BAT_REPORT_MS` do device) é marcado como obsoleto **pelo servidor**, não pelo JS — a regra vive num lugar só e é
testável em Python. Robô desligado há 40 min não pode exibir bateria saudável.

### 6. PWA — indicador

Na linha `card-meta` (`app.js:213-217`), ao lado de "Voz:":

```
Voz: alloy   ·   Bateria: 3,92 V
```

**Não reusa `renderMeter`** (`app.js:107`), apesar da consistência visual tentadora.
No card, o medidor de 5 segmentos representa **volume** (`app.js:221-227`), que é
configuração editável — o card inteiro é um `<button>` que abre o editor. Um
segundo medidor idêntico sugeriria que bateria também se ajusta. Bateria é
medição, não ajuste.

Classe `bat`, modificador `bat-low` abaixo de 3,5 V com **cor mais símbolo** — não
só cor, senão quem não distingue vermelho não recebe a informação. O `aria-label`
do card (`app.js:200`), hoje só "Configurar X", passa a incluir a tensão.

Obsoleto ou `null` (device que nunca reportou) caem ambos em `Bateria: —`.

**Não aparece no editor**: o editor é a superfície de configuração, e um dado
read-only ali reforçaria a confusão que o design evita.

## Testes

Lógica Python testável, TDD com RED observado **por teste** (`ImportError` na
coleção não é RED legítimo — lição do 2.3):

- `TelemetryStore`: device desconhecido devolve `None`; escrita/leitura; sobrescrita.
- Obsolescência: valor dentro de 180 s é válido; acima é marcado obsoleto; limiar exato.
- Parse da mensagem: JSON malformado não derruba a WS; `type` desconhecido é ignorado;
  campo ausente; tensão fora de faixa rejeitada.
- `is_low` no limiar.

Se algum teste passar de primeira, provar por sabotagem que ele morde.

Firmware verifica-se **na placa, ao vivo no serial** — não por leitura de código.

## Verificação

- Compilar com `--clean` se `secrets.h` for tocado, e `CDCOnBoot=cdc` no FQBN.
- Servidor de teste com `--host 0.0.0.0` e `DEVICE_STORE_PATH` isolado no scratchpad —
  `server/data/devices.db` real não recebe linha de teste.
- `superpowers:verification-before-completion` antes de qualquer alegação de conclusão.
- `archive/` intocado; confirmar com `git status` no fim.

## Fora de escopo

- Barge-in em qualquer forma (movido para 2.6).
- App nativo / BLE (riscado).
- Corte automático por bateria baixa (decidido contra).
- Persistência de telemetria (em memória por design).
- Percentual de bateria: a curva Li-ion é não-linear e um mapa linear 3,3–4,2
  mente no meio da faixa. Exibimos tensão, não um "72%" inventado.
- Qualquer item de 2.5/2.6.
- Dependência nova, no servidor ou no firmware.
