# assistant-robot

Robô tutor de estudos: firmware ESP32-S3 (`robot_voice_assistant_v5/`) + servidor de voz e
plano de controle (`server/`, FastAPI). Detalhes de arquitetura e decisões em `prd.md`;
histórico completo de implementação (com bugs encontrados, decisões tomadas com o usuário e
comandos de verificação) em `IMPLEMENTATION_CHECKLIST.md`.

**Estado atual (2026-07-17): Fase 0 (fundação) e Fase 1 (plano de controle) completas.**
Servidor, firmware, provisionamento Wi-Fi via SoftAP, rollback de config, auth de admin, PWA
de configuração e o ciclo ponta-a-ponta com hardware real foram validados. Fase 2 (RAG real,
app nativo, multi-tenant, modo realtime da OpenAI) está em backlog — ver seção final do
checklist.

## Visão geral da arquitetura

- **`server/`** (FastAPI + Python 3.14) — autentica devices e admin, roda o pipeline de voz
  (STT → LLM → TTS via OpenAI), guarda a config de cada device (`DeviceStore`, hoje um
  `devices.json`), serve a PWA de administração em `/app` e fala com o firmware por
  WebSocket (`/esp32/voice`).
- **`robot_voice_assistant_v5/`** (firmware Arduino/ESP32-S3) — grava áudio do mic, manda pro
  servidor, toca a resposta no alto-falante, mostra estado em LEDs, e tem um modo
  `PROVISIONING` (SoftAP + captive portal) para configurar Wi-Fi sem reflash.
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
| `OPENAI_API_KEY` | pipeline de voz (STT/LLM/TTS/moderação) |
| `JWT_SECRET` | assina os tokens de device e admin — troque o default em produção |
| `DEVICE_SHARED_SECRET` | segredo do auto-pareamento de devices novos |
| `ADMIN_PASSWORD` | login do painel PWA (`POST /admin/login`); **vazio = login desabilitado (fail-closed)** |

Sem essas variáveis o servidor sobe normalmente, mas auth de device, pipeline de voz e login
de admin falham na hora de usar.

### Verificação rápida

```powershell
curl http://localhost:8000/health
# -> {"status":"ok"}
```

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

Login com a senha de admin → lista os devices cadastrados → editar voz, persona, nível de
moderação e volume de cada um → `Salvar` empurra a config via `PUT
/devices/{id}/config` (aplicada ao vivo no device conectado via WebSocket, sem precisar de
reboot). É instalável como PWA (manifest + service worker com precache do shell; as chamadas
de API nunca são cacheadas).

## 3. Testando o pipeline de voz sem hardware

Com o servidor de pé, `server/scripts/ws_voice_test_client.py` simula um device: pareia
sozinho, sintetiza um áudio de entrada em PT-BR via TTS da OpenAI, envia pelo WebSocket de voz
e salva a resposta em `.wav`:

```powershell
server\.venv\Scripts\python.exe server\scripts\ws_voice_test_client.py
```

Saída em `server/scripts/output/` (gitignored). Útil para validar transcrição → resposta →
TTS sem precisar da placa física.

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
