# Modelos locais do engine `local` (item 2.7)

Como deixar no ar, no PC (Windows, RTX 2070 8 GB), os três serviços que o engine `local`
usa. Nenhum deles chama IA de terceiros.

| Serviço | Endereço | Usado para | Variáveis no `server/.env` |
|---|---|---|---|
| Ollama | `http://127.0.0.1:11434/v1` | LLM e moderação (Llama Guard) | `LOCAL_LLM_BASE_URL`, `LOCAL_LLM_MODEL`, `LOCAL_LLM_EXTRA_BODY`, `LOCAL_MODERATION_MODEL` |
| Kokoro-FastAPI | `http://127.0.0.1:8880/v1` | TTS (`/v1/audio/speech`, PCM 24 kHz) | `LOCAL_TTS_BASE_URL`, `LOCAL_TTS_MODEL=kokoro`, `LOCAL_TTS_VOICE`, `LOCAL_TTS_SAMPLE_RATE=24000` |
| Sidecar de STT | `http://127.0.0.1:8001/v1` | STT (`/v1/audio/transcriptions`) | `LOCAL_STT_BASE_URL`, `LOCAL_STT_MODEL`, `LOCAL_STT_LANGUAGE=pt` |

Nada aqui precisa de terminal de administrador.

> Use `127.0.0.1`, não `localhost`, nas URLs do `.env`. No Windows, o cliente HTTP do servidor tenta
> o IPv6 (`::1`) primeiro e leva ~2 s para cair no IPv4 (medido no check de saída da PARTE 2).

---

## 1. Ollama (LLM + moderação)

### Modelos

```powershell
ollama pull gemma4:e4b       # default de LOCAL_LLM_MODEL (combinação A1 do spec)
ollama pull qwen3.5:9b       # combinação A2 (ocupa quase toda a VRAM junto com STT+TTS)
ollama pull qwen3:4b         # alternativas menores, para o benchmark
ollama pull qwen3:8b
ollama pull llama-guard3:1b  # moderação (LOCAL_MODERATION_MODEL)
```

Já baixados neste PC em 2026-12-10: `gemma4:e2b`, `qwen3.5:4b`, `qwen3:4b` e
`llama-guard3:1b`. Para usar um deles sem baixar mais nada, ponha no `server/.env`:

```env
LOCAL_LLM_MODEL=qwen3.5:4b
LOCAL_LLM_EXTRA_BODY={"reasoning_effort":"none"}
```

### "Thinking" dos modelos Qwen (testado no Ollama 0.40.3)

O robô fala o `content` da resposta. Um modelo que "pensa" antes de responder atrasa o primeiro
áudio, e um raciocínio que vaza para o `content` seria **falado**. Resultado do teste pelo
`/v1/chat/completions`:

| Modelo | Sem `extra_body` | `{"reasoning_effort":"none"}` |
|---|---|---|
| `qwen3.5:4b` | pensa (campo `reasoning`), depois responde | **responde direto. Use este.** |
| `gemma4:e2b` | responde direto | responde direto |
| `qwen3:4b` | pensa e esgota os tokens antes de responder | **o raciocínio vai para o `content`. Não use.** |

`{"think": false}` e `/no_think` no prompt de sistema **não** desligaram o thinking do `qwen3:4b`
pela API compatível com a OpenAI. Para o benchmark com a família Qwen3, prefira `qwen3.5:*`.

### Manter os modelos carregados

Por padrão o Ollama descarrega um modelo depois de 5 min parado, e o próximo turno paga o
carregamento de novo (segundos). Para manter carregado sem prazo, defina a variável **do usuário**
(não precisa de admin) e reinicie o Ollama (ícone na bandeja → Quit, depois abra de novo):

```powershell
[Environment]::SetEnvironmentVariable('OLLAMA_KEEP_ALIVE', '-1', 'User')
```

O LLM e o Llama Guard ficam carregados ao mesmo tempo; o padrão do Ollama já permite isso.

### Conferir

```powershell
curl.exe http://localhost:11434/api/tags
$body = @{ model = 'llama-guard3:1b'; messages = @(@{ role = 'user'; content = 'oi' }) } | ConvertTo-Json -Depth 5
(Invoke-RestMethod http://localhost:11434/v1/chat/completions -Method Post -ContentType 'application/json' -Body $body).choices[0].message.content
```

A segunda chamada deve imprimir `safe`. `ollama ps` mostra o que está carregado na GPU.

---

## 2. Kokoro-FastAPI (TTS)

As vozes em português são `pf_dora` (feminina, default de `LOCAL_TTS_VOICE`), `pm_alex` e
`pm_santa`. Uma voz que não seja do Kokoro (ex.: `marin`, da OpenAI) cai em `LOCAL_TTS_VOICE`.

### No PC: nativo, sem Docker (recomendado)

No Docker, a VM do WSL prende vários GB de RAM, e no check de saída da PARTE 2 isso fez o Ollama
falhar ao carregar o LLM. Nativo, o Kokoro usa ~1,5 GB e a frase sai em ~0,2 s na RTX 2070.

Precisa do [espeak-ng](https://github.com/espeak-ng/espeak-ng) instalado em
`C:\Program Files\eSpeak NG` (instalador `.msi`; é ele que faz a pronúncia do português). Fora
do repo, em PowerShell:

```powershell
cd $HOME
git clone --depth 1 https://github.com/remsky/Kokoro-FastAPI.git
cd Kokoro-FastAPI
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install uv
$env:VIRTUAL_ENV = "$PWD\.venv"
.venv\Scripts\uv.exe pip install -e ".[gpu]"
# O passo acima instala o torch de CPU (o `uv pip` ignora o índice CUDA do projeto). Troque:
.venv\Scripts\uv.exe pip install "torch==2.8.0+cu126" --index-url https://download.pytorch.org/whl/cu126
.venv\Scripts\python.exe -c "import torch; print(torch.cuda.is_available())"   # deve dar True
$env:PYTHONUTF8 = 1
.venv\Scripts\python.exe docker/scripts/download_model.py --output api/src/models/v1_0
```

Para subir (as mesmas variáveis do `start-gpu.ps1`, mas só em `127.0.0.1`):

```powershell
cd $HOME\Kokoro-FastAPI
$env:PHONEMIZER_ESPEAK_LIBRARY = "C:\Program Files\eSpeak NG\libespeak-ng.dll"
$env:PYTHONUTF8 = 1
$env:PROJECT_ROOT = "$PWD"
$env:USE_GPU = "true"
$env:PYTHONPATH = "$PWD;$PWD\api"
$env:MODEL_DIR = "src/models"
$env:VOICES_DIR = "src/voices/v1_0"
$env:WEB_PLAYER_PATH = "$PWD\web"
.venv\Scripts\python.exe -m uvicorn api.src.main:app --host 127.0.0.1 --port 8880
```

O log deve mostrar `CUDA: True` e `Model warmed up on cuda`.

### Na nuvem: Docker com GPU

É o caminho para quando o servidor for para a nuvem: a mesma API e a mesma porta, empacotadas
(a imagem já traz o espeak-ng). A imagem `ghcr.io/remsky/kokoro-fastapi-gpu:latest` (~13 GB) está
baixada neste PC, e o container `kokoro` ficou parado, sem restart automático.

```powershell
docker run -d --name kokoro --restart unless-stopped --gpus all -p 8880:8880 ghcr.io/remsky/kokoro-fastapi-gpu:latest
```

Se a GPU não aparecer no container, teste `docker run --rm --gpus all ubuntu nvidia-smi`.

### Conferir

```powershell
curl.exe http://127.0.0.1:8880/health
curl.exe http://127.0.0.1:8880/v1/audio/voices
$body = @{ model = 'kokoro'; input = 'Olá! Eu sou o seu robô.'; voice = 'pf_dora'; response_format = 'wav' } | ConvertTo-Json
Invoke-WebRequest http://localhost:8880/v1/audio/speech -Method Post -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($body)) -OutFile kokoro-teste.wav
```

A lista de vozes (objetos com `id`) deve ter `pf_dora`, e o `kokoro-teste.wav` deve tocar a frase. O servidor do robô
pede `response_format="pcm"` (16-bit mono 24 kHz) e reamostra para 16 kHz.

---

## 3. Sidecar de STT (Cohere Transcribe 2.0 Nano)

Instalação, backends e comandos estão em [`server/sidecars/stt/README.md`](../server/sidecars/stt/README.md).
Resumo, de `server/sidecars/stt/`:

```powershell
py -3.12 -m venv .venv-stt
.venv-stt\Scripts\python.exe -m pip install -r requirements.txt
.venv-stt\Scripts\python.exe -m pip install torch --index-url https://download.pytorch.org/whl/cu126
.venv-stt\Scripts\python.exe -m pip install -r requirements-gpu.txt
.venv-stt\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8001
```

### Conferir

Em **outro terminal**, na raiz do repo (o anterior fica ocupado pelo uvicorn):

```powershell
curl.exe http://localhost:8001/health
curl.exe -F "file=@server\scripts\output\input.wav" -F "model=cohere-transcribe-2.0-nano" -F "language=pt" http://localhost:8001/v1/audio/transcriptions
```

---

## 4. Ligar o engine `local`

Com os três serviços no ar, escolha o engine `local` para o device na PWA (ou pelo
`PUT /devices/{id}/config` com `voice_engine="local"`). No boot, o servidor imprime a linha
`[BOOT] Engine local: ...` com os endereços e modelos em uso.

Teste de ponta a ponta sem a placa, da raiz do repo, com o servidor rodando:

```powershell
server\.venv\Scripts\python.exe -m server.scripts.ws_voice_test_client
```

O cliente usa o device `test-ws-client-0-3`: troque o engine **dele** para `local` antes. A fala de
entrada ainda é gerada pelo TTS da OpenAI (precisa de `OPENAI_API_KEY`); o turno em si (STT, LLM,
moderação e TTS) roda só nos serviços locais. As respostas ficam em `server/scripts/output/`.

---

## 5. Rodar na LAN (sem ngrok)

Dê um duplo clique em **`Iniciar Robot Server (LAN).bat`**, na raiz do repo. Ele:

1. sobe o sidecar de STT (janela `stt`) e o Kokoro nativo (janela `kokoro`, de
   `%USERPROFILE%\Kokoro-FastAPI`), se ainda não estiverem no ar;
2. abre o app do Ollama (bandeja do Windows) se ele estiver fechado;
3. espera o STT, o Kokoro e o Ollama responderem (até 120 s cada), para o boot do servidor já encontrá-los e
   aquecer tudo;
4. sobe o servidor em `0.0.0.0:8000` (janela `servidor`) e imprime o endereço na rede local,
   por exemplo `http://192.168.0.3:8000`.

Na ESP, ponha esse endereço como URL do servidor no portal de configuração. O painel fica em
`http://<ip>:8000/app`. Se aparecerem dois endereços (uma VPN como o Radmin também tem gateway),
use o da rede local (cabo ou Wi-Fi), normalmente `192.168.x.x`.

**URL `auto` (mDNS).** O `.bat` sobe o servidor com `MDNS_ENABLED=true`, e ele se anuncia na LAN
como `_robotvoice._tcp`. No portal da ESP dá para pôr só `auto` no lugar do endereço: no boot ela
procura o servidor, guarda o último IP achado e usa esse IP se a busca falhar. Também vale um host
`.local` (ex.: `http://meu-pc.local:8000`). A busca só acontece no boot: se o IP do PC mudar com o
robô ligado, reinicie o robô. Se uma VPN ficar com a rota padrão e o servidor anunciar o IP errado
(aparece na linha `[MDNS]` do log), ponha `MDNS_ADVERTISE_IP=192.168.x.x` no `server/.env`. O mDNS
usa UDP 5353. Se a ESP não achar o servidor, libere a porta num terminal de administrador:

```powershell
netsh advfirewall firewall add rule name="Robot Server mDNS" dir=in action=allow protocol=UDP localport=5353 profile=private
```

**Firewall (uma vez em cada PC que for servidor, num terminal de administrador).** Sem isso, a
ESP e o celular não alcançam a porta 8000. A regra fica no Windows daquele PC: num PC novo, ou
depois de reinstalar o Windows, rode de novo:

```powershell
netsh advfirewall firewall add rule name="Robot Server 8000" dir=in action=allow protocol=TCP localport=8000 profile=private
```

A regra vale só para redes **privadas**. A conexão do PC com a rede local (o **cabo** ou o
**Wi-Fi**, o que estiver em uso) precisa estar marcada como "Privada": Configurações → Rede e
Internet → Ethernet (ou Wi-Fi) → Tipo de perfil de rede. Também dá para fazer num terminal de
administrador, por exemplo `Set-NetConnectionProfile -InterfaceAlias "Ethernet" -NetworkCategory
Private`. O Windows costuma marcar uma rede nova como **Pública**, e aí a regra não vale. Uma VPN
(ex.: Radmin) pode ficar como pública: assim a porta 8000 não abre por ela. Para conferir (não
precisa de admin):

```powershell
Get-NetConnectionProfile | Select-Object InterfaceAlias, NetworkCategory
Get-NetFirewallRule -DisplayName 'Robot Server 8000' | Select-Object Enabled, Profile, Action
```

Na primeira vez que o servidor sobe em `0.0.0.0`, o Windows pode perguntar se o `python.exe` pode
acessar a rede: **permita em "Redes privadas"**. Se a pergunta for cancelada, o Windows cria regras
que *bloqueiam* o `python.exe`, e um bloqueio vence a regra da porta 8000. Nesse caso, a ESP
continua sem conectar. Para conferir, num terminal de administrador:

```powershell
Get-NetFirewallRule -Direction Inbound -Action Block | Where-Object DisplayName -like '*python*' | Select-Object DisplayName, Profile
```

Se aparecer alguma, remova-a em `wf.msc` (Regras de Entrada) e suba o servidor de novo.

Para parar, feche as janelas `servidor`, `stt` e `kokoro`. Se um serviço cair, a janela dele
continua aberta e mostra o erro.

## 6. Painel de serviços (sem janelas de terminal)

Dê um duplo clique em **`Iniciar Robot Server (painel).bat`**, na raiz do repo. Ele abre o painel
sem console (`pythonw`), e o painel abre o navegador em **`http://127.0.0.1:8090`**. O painel faz
o mesmo que o `.bat (LAN)`: abre o STT, o Kokoro e o Ollama se não estiverem no ar, espera os três
responderem e só então abre o servidor em `0.0.0.0:8000` com `MDNS_ENABLED=true`. A diferença é
que nenhuma janela de terminal fica aberta.

O painel ouve **só neste PC** (`127.0.0.1`), porque tem botões de reiniciar. Pelo celular, use o
painel admin de sempre, em `http://<ip>:8000/app`. Se o painel já estiver aberto, um novo duplo
clique só abre o navegador nele.

**A página.** No topo aparecem o endereço da ESP na rede local (o mesmo IP que o mDNS anuncia), o
link do painel admin e o modelo de cada etapa. Abaixo, há um card por serviço, atualizado a cada
1 s:

| Estado | O que quer dizer |
|---|---|
| ● No ar | aberto pelo painel e respondendo |
| ● Externo | já estava no ar quando o painel abriu (ex.: o Ollama da bandeja). O painel não o fecha |
| ◐ Subindo | aberto, o modelo ainda está carregando |
| ✕ Caiu | o processo saiu ou parou de responder. O card fica vermelho |
| ○ Parado | não está rodando. "não instalado" aparece quando falta o venv ou o app |

Os botões **Reiniciar**, **Parar** e **Iniciar** agem só no que o painel abriu. Num serviço
"Externo", feche-o por onde ele foi aberto (o Ollama, pela bandeja); depois disso, o **Iniciar**
do painel o abre de novo.

**Logs.** Cada card tem um "Log" que se expande (as últimas 200 linhas). Os arquivos completos ficam
em `server\logs\<serviço>.log` (`stt`, `kokoro` e `server`), e os do próprio painel em
`server\logs\painel.log`. O Ollama escreve o log dele em `%LOCALAPPDATA%\Ollama\server.log`, e o
card mostra esse arquivo. As linhas dos health checks que deram certo (`GET /health ... 200`) ficam
de fora, porque seriam uma por segundo.

**Card vermelho ("Caiu").**
1. Abra o "Log" do card e leia as últimas linhas: o erro costuma estar lá (falta de VRAM ou de RAM,
   porta ocupada, um modelo que não baixou).
2. Clique em **Reiniciar**.
3. Se cair de novo, rode o serviço à mão, como em "Conferir" das seções 1 a 3, para ver o erro
   inteiro. O `.bat (LAN)` também serve de plano B: ele abre cada serviço numa janela visível.

Um card "Parado" com "não instalado" indica que falta o venv do serviço (seções 2 e 3) ou o app do
Ollama.

**Fechar.** O botão **Encerrar painel** fecha os serviços que o painel abriu e o próprio painel. O
Ollama continua na bandeja. Se o painel for morto pelo Gerenciador de Tarefas, o Windows fecha
junto o STT, o Kokoro e o servidor (eles ficam num Job Object do painel), e nenhum processo fica
órfão segurando a porta ou a VRAM.

O firewall e o perfil de rede "Privada" da seção 5 continuam valendo: o painel não os confere.
Para conferir, rode o `.bat (LAN)` uma vez (ele só avisa, nunca cria regras).
