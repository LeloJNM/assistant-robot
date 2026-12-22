![Robô tutor branco com olhos de LED azul, a placa ESP32-S3 com o anel de luz verde e o robô ao lado de uma mão](docs/images/robo.png)

# Robô tutor de voz

Um robô que conversa com estudantes. O aluno fala, a IA entende e o robô responde em voz alta. Desenvolvi o sistema inteiro no laboratório TRIL (UFPB), em parceria com uma empresa: o pipeline de voz com IA, o backend, o app de administração e o firmware.

**[Ver vídeos do robô](https://lelojnm.github.io/projetos/voice-tutor/)** · **[Project page in English](https://lelojnm.github.io/en/projects/voice-tutor/)**

## Destaques

- **Três motores de voz, escolhidos por robô:** OpenAI em três etapas (STT → LLM → TTS), OpenAI Realtime e um modo 100% local, sem nenhuma API na nuvem.
- **Resposta em streaming:** o robô começa a falar antes de a resposta completa ficar pronta.
- **Modo local em uma GPU de 8 GB:** Cohere Transcribe, Qwen 3.5 4B, Kokoro e Llama Guard 3 em uma RTX 2070. O [benchmark](resultados/2026-12-11-benchmark-2.7/README.md) compara modelos, tempos e uso de memória.
- **Configuração sem regravar a placa:** Wi-Fi pelo celular (captive portal) e voz, persona e volume pelo app.
- **Testes automatizados** no servidor (pytest) e testes com o hardware real. Feito com Claude Code.

| Parte | Tecnologias |
|---|---|
| IA | OpenAI API, Ollama, Qwen 3.5, Cohere Transcribe, Kokoro, Llama Guard 3 |
| Backend | Python, FastAPI, WebSocket, SQLite, JWT |
| App de administração | PWA |
| Firmware | C++, ESP32-S3, áudio I2S |

```
┌─────────────┐   áudio (WebSocket)   ┌──────────────┐        ┌─────────────────┐
│  ESP32-S3   │ ────────────────────→ │   FastAPI    │ ─────→ │ STT → LLM → TTS │
│ (firmware)  │ ←──────────────────── │  (servidor)  │ ←───── │ nuvem ou local  │
└─────────────┘   resposta em voz     └──────┬───────┘        └─────────────────┘
                                             │ configuração
                                      ┌──────┴───────┐
                                      │ PWA de admin │
                                      └──────────────┘
```

---

# Documentação técnica

Arquitetura e decisões em [`prd.md`](prd.md). Histórico de implementação, com bugs encontrados e comandos de verificação, em [`IMPLEMENTATION_CHECKLIST.md`](IMPLEMENTATION_CHECKLIST.md).

## Visão geral da arquitetura

- **`server/`** (FastAPI + Python 3.14) — autentica devices e admin, roda o turno de voz por
  trás do seam `VoiceEngine` (três motores: **discreto** STT→LLM→TTS, **realtime** áudio↔áudio
  e **local** com modelos self-hosted, escolhidos por device), guarda a config de cada device (`DeviceStore` em SQLite,
  `server/data/devices.db`), serve a PWA de administração em `/app` e fala com o firmware por
  WebSocket (`/esp32/voice`).
- **`robot_voice_assistant_v5/`** (firmware Arduino/ESP32-S3) — grava áudio do mic, manda pro
  servidor, toca a resposta no alto-falante, mostra estado nos WS2812 (dentro) e nos
  2 LEDs "olhos" (fora da carcaça), e tem um modo `PROVISIONING` (SoftAP + captive portal)
  para configurar Wi-Fi sem reflash.
- **`archive/`** — versões anteriores (v2/v4), usadas só como referência de leitura (pinagem,
  drivers de hardware). Não editar.

## 1. Rodando o servidor localmente

```powershell
cd server
.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000
# ou, a partir da raiz do repo:
server\.venv\Scripts\python.exe -m uvicorn server.app.main:app --host 0.0.0.0 --port 8000
```

Se o venv ainda não existir:

```powershell
python -m venv server\.venv
server\.venv\Scripts\pip.exe install -r server\requirements.txt
```

`--host 0.0.0.0` é obrigatório para o ESP32 (ou qualquer dispositivo na LAN) alcançar o
servidor — com `localhost` ninguém fora da própria máquina consegue chegar até ele.

### Configuração (`.env`)

Copie `server/.env.example` para `server/.env` e preencha pelo menos:

| Variável | Para quê |
|---|---|
| `OPENAI_API_KEY` | pipeline de voz (STT/LLM/TTS/moderação **e** modo realtime) |
| `JWT_SECRET` | assina os tokens de device e admin — troque o default em produção |
| `DEVICE_SHARED_SECRET` | segredo do auto-pareamento de devices novos |
| `ADMIN_PASSWORD` | login do painel PWA (`POST /admin/login`); **vazio = login desabilitado (fail-closed)** |

Sem essas variáveis o servidor sobe normalmente, mas auth de device, pipeline de voz e login
de admin falham na hora de usar.

Opcionais úteis (defaults de fábrica; o app sobrescreve por device):

| Variável | Default | Para quê |
|---|---|---|
| `VOICE_ENGINE` | `discrete` | motor de voz de fábrica para device novo: `discrete`, `realtime` ou `local` |
| `REALTIME_MODEL` | `gpt-realtime-2.1-mini` | modelo do modo realtime (`gpt-realtime-2.1-mini` ou `gpt-realtime-2.1`) |

Todas as variáveis espelham `server/app/config.py:Settings` — ver `server/.env.example` para a
lista completa (modelos STT/LLM/TTS, taxas de áudio, câmbio do resumo de custo, etc.).

### Verificação rápida

```powershell
curl http://localhost:8000/health
# -> {"status":"ok"}
```

### Acesso remoto fora de casa (ngrok)

Para alcançar o servidor de qualquer lugar (fora da LAN), sem IP fixo nem
port-forward, um túnel ngrok expõe a porta `8000` local sob um domínio HTTPS
público. **O PC precisa ficar ligado** com o servidor e o túnel rodando — é a opção
de MVP. Para não depender do PC, faça deploy em nuvem (ver `server/Dockerfile` +
`server/fly.toml`).

Reserve um **domínio estático grátis** (1 por conta) no painel do ngrok. Ele é
permanente ("yours forever"), então você configura o firmware uma vez só e nunca
mais reflasha por causa da URL.

1. Suba o servidor local (seção 1) e, noutro terminal, o túnel amarrado ao seu
   domínio fixo:

   ```powershell
   ngrok http --url=https://<seu-dominio>.ngrok-free.dev 8000
   ```

2. No firmware, aponte `BOOT_SERVER_URL` para esse domínio (uma vez; reflashe com
   `--clean`, ver seção 4):

   ```c
   #define BOOT_SERVER_URL "https://<seu-dominio>.ngrok-free.dev"
   ```

Para não digitar a flag toda vez, fixe o túnel no `ngrok.yml`
(`%LOCALAPPDATA%\ngrok\ngrok.yml`) e rode só `ngrok start robot`:

```yaml
version: "2"
authtoken: SEU_AUTHTOKEN
tunnels:
  robot:
    proto: http
    addr: 8000
    domain: <seu-dominio>.ngrok-free.dev
```

**Subir servidor + túnel junto com o PC:** salve um `.bat` na pasta de
inicialização (Win+R → `shell:startup`):

```bat
@echo off
cd /d C:\Users\lelo\assistant-robot\server
start "servidor" .venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000
start "ngrok" ngrok start robot
```

**Antes de deixar aberto na internet**, endureça o essencial no `server/.env`:
`JWT_SECRET` e `ADMIN_PASSWORD` fortes, e desligue o auto-pareamento
(`AUTH_ALLOW_AUTO_PAIR=false`) depois do robô parear uma vez — ver dívidas técnicas
ao final deste README. No plano gratuito, abrir a PWA `/app` no **navegador** mostra
uma página de aviso do ngrok na primeira visita (só clicar para prosseguir); o
ESP32 não é afetado.

### Rodando os testes

```powershell
cd server
.venv\Scripts\pytest.exe
# ou, a partir da raiz:
server\.venv\Scripts\pytest.exe server
```

`pytest` sem argumento a partir da raiz do repo **falha** (`ModuleNotFoundError: No module
named 'app'`) — sempre aponte para `server` explicitamente quando rodar da raiz.

## 2. Painel de administração (PWA)

Com o servidor de pé e `ADMIN_PASSWORD` configurado, acesse:

```
http://<host>:8000/app/
```

Login com a senha de admin → lista os devices cadastrados → editar voz, **modo de voz**,
persona, nível de moderação e volume de cada um → `Salvar` empurra a config via `PUT
/devices/{id}/config` (aplicada ao vivo no device conectado via WebSocket, sem precisar de
reboot). É instalável como PWA (manifest + service worker com precache do shell; as chamadas
de API nunca são cacheadas).

O seletor **Modo de voz** escolhe entre `Discreto` e `Realtime`; ao escolher `Realtime`,
aparece um segundo seletor **Modelo realtime** (`Mini` ou `Completo`). O `Salvar` envia só o
campo que mudou (diff), e valores fora da allowlist são rejeitados pelo servidor com `422`.

### Modos de voz (discreto, realtime e local)

O turno de voz roda por trás do seam `VoiceEngine`, com três motores intercambiáveis
**por device** (o firmware é oblívio a qual rodou — continua mandando 1 WAV por turno e
recebendo PCM+eventos de volta):

- **`discrete`** — pipeline em três etapas STT → LLM → TTS (o de sempre).
- **`realtime`** — um único modelo áudio↔áudio da OpenAI (menor latência, fala mais natural),
  half-duplex (escuta → depois fala; sem barge-in). Lê `realtime_model` da config do device
  (`gpt-realtime-2.1-mini` ou `gpt-realtime-2.1`). Requer `OPENAI_API_KEY` válida.
- **`local`** — o mesmo pipeline do `discrete`, com todos os modelos rodando no PC. Preparação
  em [`docs/local-models-setup.md`](docs/local-models-setup.md).

Escolha o motor pelo app (seção 2) ou defina o default de fábrica via `VOICE_ENGINE`/
`REALTIME_MODEL` no `.env`.

## 3. Testando o pipeline de voz sem hardware

Com o servidor de pé, `server/scripts/ws_voice_test_client.py` simula um device: pareia
sozinho, sintetiza um áudio de entrada em PT-BR via TTS da OpenAI, envia pelo WebSocket de voz
e salva a resposta em `.wav`. Rode **como módulo, a partir da raiz do repo**:

```powershell
server\.venv\Scripts\python.exe -m server.scripts.ws_voice_test_client
# frase customizada:
server\.venv\Scripts\python.exe -m server.scripts.ws_voice_test_client --text "Quanto é 7 vezes 8?"
```

Saída em `server/scripts/output/` (gitignored). Útil para validar transcrição → resposta →
TTS sem precisar da placa física. Ele exercita o motor configurado para aquele device: para ver
um turno **realtime**, configure o device em `voice_engine=realtime` pelo app antes de rodar.

## 4. Rodando com o ESP32 (firmware `robot_voice_assistant_v5/`)

1. Descubra o IP da máquina na LAN (`ipconfig`, adaptador na mesma rede Wi-Fi do robô) — não
   use `localhost`.
2. Em `robot_voice_assistant_v5/`, copie `secrets.h.example` → `secrets.h` (gitignored) e
   preencha:
   - `BOOT_WIFI_SSID` / `BOOT_WIFI_PASSWORD` — Wi-Fi de bootstrap. **Deixe vazio** para forçar
     o device a entrar direto no modo `PROVISIONING` (SoftAP) no primeiro boot, em vez de usar
     credenciais fixas no binário.
   - `BOOT_SERVER_URL` — `http://<IP-DA-MAQUINA>:8000`.
   - `BOOT_DEVICE_SECRET` — precisa ser **idêntico** ao `DEVICE_SHARED_SECRET` do
     `server/.env` (com `AUTH_ALLOW_AUTO_PAIR=true`) para o auto-pareamento funcionar no
     primeiro boot; se divergirem, `POST /auth/device` retorna 401.
3. Compile e grave com `arduino-cli` (ESP32 core 3.x, `PSRAM=opi`, `PartitionScheme=huge_app`,
   `CDCOnBoot=cdc` para ver o monitor serial pelo USB):

   ```powershell
   arduino-cli compile --clean --fqbn esp32:esp32:esp32s3:PSRAM=opi,PartitionScheme=huge_app,CDCOnBoot=cdc robot_voice_assistant_v5
   arduino-cli upload -p <PORTA_COM> --fqbn esp32:esp32:esp32s3:PSRAM=opi,PartitionScheme=huge_app,CDCOnBoot=cdc robot_voice_assistant_v5
   ```

   **`--clean` é obrigatório** ao trocar `secrets.h` — sem ele o binário pode manter o
   `secrets.h` antigo compilado (confirmado por bug real durante o desenvolvimento).

4. **Se `wifiSsid` não estiver salvo no NVS** (device novo ou depois de um long-press de
   ≥10s no botão BOOT), o device sobe um SoftAP **`Robot-XXXXXX`** (aberto, sem senha) em
   `192.168.4.1`. Conecte um celular/laptop nessa rede — o captive portal abre sozinho e
   permite escolher a rede Wi-Fi, senha e URL do servidor (pré-preenchida). Ao salvar, o
   device reinicia e conecta.
5. Uma vez conectado: monitor serial mostra `POST /auth/device` (200), fetch de config (200) e
   abertura do WebSocket (`/esp32/voice`). Falar perto do mic dispara
   transcrição → resposta do LLM → áudio de volta, tocado no alto-falante.

### Botão BOOT (GPIO0) — comportamento por tempo de segurar

| Segurar e soltar | Ação |
|---|---|
| < 3 s | click normal |
| 3 – 10 s | deep sleep |
| ≥ 10 s | entra em `PROVISIONING` no próximo boot |

O LED muda de cor ao cruzar cada limiar (roxo = vai dormir, magenta = vai provisionar) para
não exigir contar mentalmente.

### Fiação externa (barra de pinos da Waveshare)

| Sinal | Pino | Ligação |
|---|---|---|
| Olho esquerdo | GPIO5 | GPIO → resistor ~100 Ω → ânodo do LED azul |
| Olho direito | GPIO6 | idem |
| Botão PTT | IO3 | fecha para GND (pull-up interno) |
| Botão sleep/wake | IO4 | fecha para GND (pull-up interno; acorda do deep sleep) |
| GND | pino 16 | cátodos dos 2 olhos + botão PTT, num cabo só |
| GND | pino 15 | botão sleep, sozinho |

GND é um nó só: os 4 retornos poderiam ir num único pino. A separação acima é só mecânica
(o botão que acorda a placa fica num fio independente). Não use GPIO em LOW como "GND
simulado" para o botão de sleep: as GPIOs desligam no deep sleep e o wake para de funcionar.
Se os olhos saírem trocados na carcaça, inverta `EYE_LEFT_PIN`/`EYE_RIGHT_PIN` em `pins.h`.

### Olhos — tradução de estado (`eyes.*`, escolhido em `updateLEDs()` de `ui.cpp`)

Os WS2812 sinalizam por cor; os olhos são monocromáticos (PWM via LEDC), então cada estado
vira um ritmo ou uma intensidade:

| Estado | WS2812 (dentro) | Olhos (fora) |
|---|---|---|
| Boot (`setup()`) | laranja → stages | fade-in, depois acesos fracos |
| Erro no boot / fatal | vermelho N piscos | N piscos iguais |
| Esperando WebSocket | verde escuro piscando | pisca lento (500 ms) |
| Idle | verde fixo | respiração lenta (~3 s) |
| Ouvindo | azul fixo | acesos cheio, fixos |
| Processando | laranja piscando | pisca rápido (250 ms) |
| Respondendo | verde-claro fixo | acesos, piscada dupla sincronizada a cada ~2,2 s |
| Provisioning | magenta pulsando | alternância esq/dir lenta (800 ms) |
| Preview long-press sleep | roxo | apagam |
| Preview long-press provisioning | magenta | alternância lenta |
| Deep sleep | fade roxo | fade-out |

Sem equivalente nos olhos (de propósito): overlay de bateria baixa e barra de volume.

### Rollback de config

Config inválida ou fora de faixa (`vad`, `volume`, tamanhos de `voice`/`persona`/
`moderation_level`) é clampada ou ignorada campo a campo **antes** de ser persistida no NVS —
o NVS nunca guarda um valor ruim, então nunca é preciso reverter. Push malformado não trava o
device.

## Dívidas técnicas conhecidas (MVP, não bloqueiam uso local/LAN)

Documentadas com detalhe em `prd.md` §14 — resumo do que existe hoje:

- Moderação em fail-open (se a chamada de moderação falhar, o turno segue sem bloquear).
- `DEVICE_SHARED_SECRET` compartilhado entre todos os devices (impersonação é possível se o
  segredo vazar).
- `JWT_SECRET` sem enforcement de tamanho mínimo em produção.
- Senha de admin em texto puro comparada com `hmac.compare_digest` (sem hash) — aceitável para
  admin único; vira dívida real só com múltiplos usuários (Fase 2.5).
- Servidor não valida faixa/tamanho de `vad`/`persona`/`voice`/`moderation_level` no `PUT`
  (o firmware valida na ponta, mas o servidor persiste o valor bruto).
- Token de admin em `localStorage` na PWA (XSS trade-off aceito para UX de admin único).
- Reconexão de WebSocket não reusa JWT — um token expirado no meio de uma sessão pode exigir
  reset do device até a próxima Fase de hardening.

Nenhuma delas bloqueia o uso em rede local; todas estão marcadas para revisão antes de expor o
servidor fora da LAN.

## Mais detalhes

- `IMPLEMENTATION_CHECKLIST.md` — progresso item a item, com o que foi feito, decisões
  tomadas com o usuário, bugs reais encontrados e comandos de verificação rodados.
- `prd.md` — especificação completa do produto e lista de dívidas técnicas (§14).
