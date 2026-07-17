# Checklist de implementação — Robô Tutor de Estudos (PRD v2)

> Acompanha a implementação de `prd.md` (raiz). Ver também o plano desta rodada em
> `C:\Users\lelo\.claude\plans\claude-preciso-que-voce-temporal-turing.md` para o contexto
> completo da decisão de reescrita.

## Decisões desta rodada

- **Reescrita do zero**, não restauração do `archive/`. `archive/server/` e
  `archive/robot_voice_assistant_v4/` (+ `archive/robot_voice_assistant_v2/` para os drivers de
  hardware) são usados **só como referência de leitura** — protocolo WS já validado, pinagem,
  modelo de JWT, abstração `DeviceStore`, fatiamento por frase etc. Nada de lá é movido/editado
  in-place.
- **Servidor novo:** `server/` na raiz, seguindo a mesma separação de módulos do arquivado
  (`config.py`, `auth.py`, `models.py`, `router.py`, `devices/store.py`, `pipeline/*`,
  `ws/voice.py`, `moderation/policy.py`, `context/provider.py`), mas já **desenhado com o plano
  de controle embutido desde o início** (claim de admin real no JWT, rotas `/admin/*`,
  `StaticFiles`) em vez de remendado depois.
- **Firmware novo:** `robot_voice_assistant_v5/` na raiz — reaproveita os **drivers de hardware**
  do v4 arquivado (`I2C_Driver.*`, `TCA9555*.cpp/h`, `es7210.*`, `es8311.*`) e reimplementa a
  camada de aplicação já **incluindo o estado `PROVISIONING`** desde o design inicial.
- `archive/` fica intocado.
- Datasheet da placa (PDF) continua ausente do repo — itens de hardware marcados 🔁 dependem
  dele e ficam em best-effort até ele voltar.

## Como usamos este checklist

1. Cada sessão futura pega **uma parte** (ex.: "0.1"), implementa, verifica, marca o checkbox e
   para. Não avançamos partes em sequência automática sem check-in com o usuário.
2. Cada item já traz o comando/critério de verificação ao lado, para que qualquer sessão saiba
   validar sem precisar reperguntar.
3. Ordem sugerida: Fase 0 antes da Fase 1 (não dá pra testar o plano de controle sem o servidor e
   o firmware básicos rodando). Fase 2 fica em backlog, sem detalhamento até chegar a vez.

---

## Fase 0 — Fundação (scaffolding + bring-up local)

- [x] **0.1 Esqueleto do `server/` novo** — módulos seguindo o padrão de `archive/server/app/*`
      (referência, não cópia): `config.py`, `auth.py` (JWT já com `scope: "device" | "admin"`
      real, não hardcoded), `models.py`, `router.py`, `devices/store.py`, `pipeline/*`,
      `ws/voice.py`, `moderation/policy.py`, `context/provider.py`.
      Verificação: `python -m py_compile` em todos os módulos sem erro.
      Feito em 2026-07-15: `server/app/` (layout `server/`=projeto, `app/`=pacote, espelhando
      o arquivado) + `server/app/main.py` mínimo (FastAPI + lifespan + `/health`, necessário
      para 0.2 ter algo pra subir). `auth.py` usa `create_token(subject, scope)` /
      `verify_token(token) -> TokenPayload(subject, scope)` genéricos — nenhum scope fixo no
      código, pronto para 1.3 emitir tokens `scope="admin"` sem mexer em `auth.py`.
      `python -m py_compile` rodou verde em todos os módulos.

- [x] **0.2 Ambiente rodando** — `requirements.txt`, `.env.example`, venv, `uvicorn` de pé.
      Verificação: `curl http://localhost:8000/health` → `{"status":"ok"}`.
      Feito em 2026-07-15: `server/requirements.txt` (fastapi 0.139.0, uvicorn[standard] 0.51.0,
      pydantic 2.13.4, pydantic-settings 2.14.2, PyJWT 2.13.0, openai 2.45.0, numpy 2.5.1,
      scipy 1.18.0 — versões resolvidas por `pip install` num venv limpo, não chutadas) +
      `server/.env.example` documentando todas as `Settings` de `config.py`. `server/.venv`
      criado com `python -m venv` (Python 3.14.0) e dependências instaladas.
      O import real (`from server.app.main import app`, diferente do `py_compile` do 0.1)
      revelou um erro que só aparece em runtime: `AsyncOpenAI(api_key=None)` levanta
      `OpenAIError` na `lifespan` quando `OPENAI_API_KEY` está vazio — bloqueava o boot antes
      mesmo de chegar a 0.3. Fix mínimo em `server/app/main.py`: placeholder
      (`"sk-not-set-see-env-example"`) no lugar de `None` quando a settings vier vazia; o
      client OpenAI só falha de verdade quando uma chamada é feita (0.3). `uvicorn
      server.app.main:app` rodou a partir do venv e `curl http://localhost:8000/health` →
      `{"status":"ok"}` (HTTP 200), confirmado manualmente.
      Revisão de segurança automática do push achou 3 pontos válidos (decisões conscientes de
      MVP, não corrigidos nesta sessão): fail-open na moderação, impersonation de device via
      `DEVICE_SHARED_SECRET` compartilhado, e default fraco de `JWT_SECRET` sem enforcement.
      Registrados como dívida em `prd.md` §14, item 8 — resolver antes de expor o servidor fora
      da rede local.

- [x] **0.3 Pipeline de voz mínimo com OpenAI real** — WAV de teste → WS →
      transcrição/resposta/áudio, com `OPENAI_API_KEY` real. Confirma nomes/preços vigentes dos
      modelos (`gpt-4o-transcribe`, `gpt-4o-mini`, `gpt-4o-mini-tts`, `omni-moderation-latest`)
      em developers.openai.com/api/docs/pricing.
      Verificação: rodar o cliente de teste WS manualmente e ouvir o áudio de resposta.
      Feito em 2026-07-15: confirmado em developers.openai.com/api/docs/pricing +
      /api/docs/deprecations + páginas de cada modelo — os 4 defaults do `config.py` seguem
      corretos e não-deprecated: `gpt-4o-transcribe` ($2.50/$10 por 1M tokens, ~$0.006/min),
      `gpt-4o-mini` ($0.15/$0.60 por 1M tokens, ainda marcado "Default"), `gpt-4o-mini-tts`
      (alias aponta pro snapshot `2025-12-15`; só o snapshot antigo `2025-03-20` é que sai de
      linha em 2026-07-23), `omni-moderation-latest` (alias de `omni-moderation-2024-09-26`,
      grátis). `server/.env` já sobrescrevia `LLM_MODEL=gpt-5-mini` (de uma sessão anterior) —
      confirmado current e sem deprecação também. Nenhum default mudou de nome.
      Cliente de teste: `server/scripts/ws_voice_test_client.py` (fora de `server/app/` de
      propósito) — `POST /auth/device` (auto-pareamento), abre `/esp32/voice`, sintetiza o
      próprio WAV de entrada em PT-BR via TTS real da OpenAI (decisão tomada com o usuário —
      sem WAV de teste no repo, sem gravação manual), manda como BINARY, loga os eventos TEXT e
      salva os frames PCM16 entre `tts_start`/`tts_done` em `.wav` por frase + um combinado
      (`server/scripts/output/`, gitignored).
      O teste contra a API real revelou 2 bugs de runtime corrigidos nesta sessão (mesma regra
      do 0.2 — mínimo necessário): (1) `DEVICE_SHARED_SECRET` vazio em `server/.env` — auto-pair
      nunca funcionaria; gerado um segredo de dev aleatório. (2) `config.py` usava
      `env_file=".env"` relativo ao cwd do processo; como `uvicorn server.app.main:app` (comando
      documentado) roda com cwd=raiz do repo, o `.env` nunca era carregado de verdade e todos os
      `Settings` caíam nos defaults em silêncio (chave OpenAI placeholder, segredo vazio) — fix:
      caminho absoluto baseado em `Path(__file__)`.
      Rodado manualmente contra o servidor local com a chave real: transcrição, resposta em
      streaming e TTS por frase funcionaram ponta-a-ponta (verificado ao vivo, não só "sem
      erro"). O usuário ouviu o áudio gerado e pediu para trocar a voz padrão — trocado
      `DEFAULT_VOICE` de `alloy` para `marin` (recomendada pela OpenAI como voz de melhor
      qualidade) em `config.py`/`.env`/`.env.example`; reconfirmado rodando o cliente de novo.

- [x] **0.4 Testes automatizados mínimos** — pytest para `pipeline/sentences.py` (fatiador de
      frase). O repo arquivado alegava ter isso e não tinha nenhum arquivo de teste real — não
      repetir a lacuna.
      Verificação: `pytest` verde.
      Feito em 2026-07-15: `pytest==9.1.1` (versão resolvida por `pip install` no
      `server/.venv` já existente, mesmo padrão do 0.2) adicionado a `server/requirements.txt`.
      12 testes reais em `server/tests/pipeline/test_sentences.py` para
      `SentenceAccumulator`: fechamento em cada caractere de `_SENTENCE_ENDINGS`
      (parametrizado, incluindo o `.strip()` que consome o `\n` mas preserva pontuação
      visível), guarda de `_MIN_SENTENCE_CHARS` (abreviação curta tipo "Dr." não fatia — nem
      com `min_chars` default nem custom), múltiplas frases completas num único `push()`,
      acúmulo por `push()`s parciais antes de fechar, e `flush()` do resto sem pontuação
      (incluindo buffer vazio e buffer só com espaço, ambos retornando `None`). Nenhum bug
      real encontrado em `sentences.py` — só um teste inicial com expectativa errada
      (esperava `"A\n"` de volta, mas o código dá `.strip()` na frase fechada), corrigido no
      teste, não no código.
      Config: `server/pyproject.toml` (`[tool.pytest.ini_options]`, `testpaths=["tests"]`,
      `pythonpath=["."]`) — `server/`=rootdir do pytest, `app/` importável como pacote de
      topo (`from app.pipeline.sentences import ...`, mesmo estilo dos imports relativos
      internos de `app/*`). Validado rodando dos dois lugares: `cd server && pytest` (12
      passed) e, da raiz, `pytest server` (12 passed, mesmo rootdir resolvido via
      `server/pyproject.toml`). Achado (não é bug, é comportamento normal de resolução de
      rootdir do pytest — mesma classe de sensibilidade a cwd do device 0.2/0.3, mas aqui só
      afeta como invocar o comando, não o app): `pytest` **sem argumento** a partir da raiz do
      repo falha com `ModuleNotFoundError: No module named 'app'`, porque o pytest só procura
      `pyproject.toml`/`pytest.ini` subindo a partir do cwd, não descendo em subpastas — por
      isso a partir da raiz é preciso apontar para `server` explicitamente (`pytest server`).

- [x] **0.5 Firmware `robot_voice_assistant_v5/`** — portar drivers de HW
      (`I2C_Driver`, `TCA9555*`, `es7210`, `es8311`) e pinagem confirmada de
      `archive/robot_voice_assistant_v2/robot_voice_assistant_v2.ino` (I2C 10/11, I2S
      12/13/14/16/15, PA EXIO8, LEDs GPIO38×5); reimplementar setup/loop, config NVS,
      `robot-XXXXXX`, `POST /auth/device`, fetch/push de config.
      Verificação: leitura de código / revisão manual (sem toolchain ainda nesta etapa).
      Feito em 2026-07-15: 12 drivers copiados do v4 e conferidos byte-a-byte com `cmp`
      (todos idênticos). Pinagem reconferida contra o v2 — igual ao v4, nada reaberto.
      Camada de aplicação reescrita do zero contra o contrato atual de `server/`, **em
      módulos** em vez de um `.ino` único (decisão tomada com o usuário): `pins.h`,
      `state.h/.cpp`, `config.h/.cpp` (NVS + `applyConfigJson`), `net.h/.cpp` (Wi-Fi,
      auth, fetch, WS), `audio.h/.cpp` (codecs/I2S/VAD/tasks), `ui.h/.cpp` (LEDs,
      botões, volume, deep sleep), `.ino` fino com setup/loop, + `secrets.h.example`.
      Motivo: o `.ino` do v4 já tem 1366 linhas e a 1.1 (SoftAP + DNSServer + WebServer
      + página) entraria em cima; assim ela vira `provisioning.h/.cpp`. O Arduino compila
      todo `.cpp` da pasta do sketch, então o 0.6 não muda por causa do split.
      `PROVISIONING` reservado como pedido: está no enum de `state.h`, tem LED próprio
      (magenta pulsando, `ui.cpp`) e os **três gatilhos do 1.1 já têm o lugar marcado**
      com `TODO(1.1)` — NVS sem `wifiSsid` e 5 falhas de Wi-Fi no boot (`.ino`), e
      long-press dedicado (`ui.cpp`, `handleGPIO0Button`, reusando o `btnPressStartMs`
      do ISR que já existe). `enterProvisioning()` é um no-op deliberado que só loga e
      devolve o controle: entrar no estado sem corpo deixaria o device parado num estado
      sem saída, então até a 1.1 o boot segue com o bootstrap de `secrets.h`.
      Outras decisões tomadas com o usuário: **não** persistir o JWT no NVS (re-auth a
      cada boot, como o v4 — um token de 7 dias vencido no NVS só renderia loop de
      reconexão contra o 1008, que é a dívida "reconexão sem reuso de JWT" ainda aberta
      para a reconexão em runtime); VAD idêntico ao do v4 (`silence_ms`/`threshold` vêm
      do `DeviceConfig`, cujos defaults 1500/500 batem com `VadConfig` de `models.py`;
      grace period de 800 ms, teto de 15 s e timeout de 30 s ficam locais).
      A revisão por leitura (que é a verificação deste item) achou **3 divergências reais
      entre o `.ino` do v4 e o `server/` de hoje** — o contrato mudou desde o arquivado:
      (1) o `applyConfigJson` do v4 aplicava `server_url`/`wifi_ssid`/`wifi_pass`, mas o
      `DeviceConfig` de `models.py` não tem esses campos e o servidor nunca os envia (nem
      no GET nem no `hub.push_config`) — era código morto **e** era exatamente o caminho
      pelo qual "um push de URL/Wi-Fi inválido pode travar o device" (risco do item 1.2);
      não portado, então o 1.2 nasce menor: reprovisionar rede passa a ser só do
      PROVISIONING. (2) o v4 tratava os eventos `response` e `page_image`; o
      `orchestrator.py` não emite nenhum dos dois — não portados. (3) o v4 marcava
      `changed=true` em toda string recebida, mesmo igual à atual, então todo
      config-fetch de boot reescrevia o NVS à toa — o v5 compara antes de marcar.
      Também unificado o `currentVolume` global do v4 com `cfg.volume` (eram dois espelhos
      do mesmo número, sincronizados na mão).
      Contrato conferido campo a campo contra `auth.py`/`router.py`/`models.py`/
      `ws/voice.py`, incluindo o `device_id` do query param ter que bater com o `sub` do
      token (senão 1008) e o WAV subir como **uma** mensagem BINARY 16 kHz mono 16-bit.
      Verificações mecânicas rodadas: `cmp` nos 12 drivers; todo símbolo cross-module tem
      declaração em `.h`; cada `extern` tem exatamente 1 definição; balanço de chaves e
      parênteses; `git check-ignore` confirmando que `secrets.h` é ignorado e que
      `secrets.h.example` é rastreável.
      NÃO compilado (0.6) nem testado em placa (0.7) — sem toolchain nesta etapa. O 0.6
      vai precisar copiar `secrets.h.example` → `secrets.h` antes de compilar: o
      `secrets.h` real é gitignored e não existe no repo, então hoje o build falha no
      `#include "secrets.h"` de `config.cpp`/`net.cpp`.

- [x] **0.6 Compilar firmware** — `arduino-cli` com ESP32 core 3.x, PSRAM OPI, partição Huge APP.
      Verificação: `arduino-cli compile` sem erros.

- [x] **0.7 Flash + ciclo de voz ponta-a-ponta na placa real** — mic → servidor → alto-falante.
      Verificação: teste manual com a placa física, monitor serial sem erros fatais.

## Fase 1 — Plano de controle (coração do PRD)

- [x] **1.1 Firmware: estado `PROVISIONING`** — SoftAP `Robot-XXXXXX` + `DNSServer` (captive
      portal) + `WebServer` mínimo servindo página de setup (scan de redes, senha, URL do
      servidor). Gatilhos: NVS sem `wifiSsid`; N falhas de boot; long-press dedicado (estende o
      padrão de ISR do botão BOOT já existente no v4 arquivado, hoje só usado para deep sleep).
      Verificação: device novo sem NVS sobe AP visível; celular conecta e vê a página.
      Feito em 2026-07-16: `provisioning.h/.cpp` novo (o split em módulos do 0.5 pagou o que
      prometia — o `.ino` só ganhou as 3 chamadas de gatilho). SoftAP **aberto**
      `Robot-XXXXXX` em 192.168.4.1, `DNSServer` com `"*"` → IP do AP, `WebServer` na 80 com
      `/` (página), `/rescan` e `POST /save`; `onNotFound` devolve 302 para o AP, que é o que
      dispara o "entrar na rede" do Android/iOS. Modo `WIFI_AP_STA` (não AP puro):
      `WiFi.scanNetworks()` precisa da interface STA. SSID do vizinho passa por `htmlEscape`
      (entrada não-confiável indo pra dentro do HTML); SSIDs vazios/duplicados (mesh) são
      filtrados. Só libs nativas do core, como manda o prd.md §6.1.
      Decisões tomadas com o usuário (todas registradas no prd.md): **AP sem timeout** — sem
      Wi-Fi o device não tem o que fazer, e derrubar o AP no meio da digitação é pior que
      esperar; saída sem configurar = power-cycle. **AP aberto** — captive portal com senha
      exigiria o usuário descobrir a senha em algum lugar, e o robô não tem tela (§8.1).
      **URL do servidor exposta** no portal, pré-preenchida (resolve prd.md §14 item 7 como o
      PRD recomendava; campo apagado no submit mantém o valor atual em vez de virar string
      vazia). **Fallback de `secrets.h` ganha do gatilho 1** — NVS limpo + `BOOT_WIFI_SSID`
      preenchido entra direto na rede; o portal exige `BOOT_WIFI_SSID` vazio, que passa a ser
      a config de "unidade de produção" (documentado no `secrets.h.example`).
      Divergência consciente do prd.md §6.1(c): o long-press **não** limpa `wifiSsid`/`wifiPass`.
      Grava a flag `provReq` no NVS e reinicia; o boot consome a flag e sobe o portal. Motivo:
      com o AP sem timeout, apagar a rede antes de entrar no portal tornaria um long-press
      acidental irreversível sem um celular por perto — com a flag, o power-cycle é a saída. O
      apagamento também não compra nada, já que o submit sobrescreve as credenciais. Efeito
      colateral bom: o portal roda no `setup()`, antes das tasks de rede/áudio/botões subirem,
      então não precisa coordenar shutdown de task nenhuma.
      **Conflito real de design encontrado no botão** (não estava no PRD): o `handleGPIO0Button`
      chamava `enterDeepSleep()` assim que cruzava os 3 s **enquanto o botão estava segurado**,
      então o limiar de 10 s do provisioning seria inalcançável — a placa apagava na mão do
      usuário aos 3 s. Resolvido movendo a decisão para o **soltar** (escolha do usuário):
      solta <3 s = click, 3–10 s = deep sleep, ≥10 s = provisioning, com o LED mudando de cor ao
      cruzar cada faixa (roxo = vai dormir, magenta = vai provisionar) para não exigir contar
      mentalmente. `updateLEDs()` sai cedo enquanto o hint está ativo, para não brigar pelos LEDs.
      **Bugs reais encontrados durante o teste na placa (3):**
      (1) **`deviceId` usava o OUI do fabricante, não a placa.** `computeDeviceId()` fazia
      `mac & 0xFFFFFF`, mas `ESP.getEfuseMac()` devolve os bytes invertidos — os 24 bits baixos
      são `MAC[0..2]`, o prefixo da Espressif. O MAC real da placa é `44:1b:f6:85:26:38` e o AP
      subiu como `Robot-f61b44` (= `44:1b:f6` invertido). **Todo robô desta linha teria o mesmo
      `deviceId` e o mesmo SSID**, colidindo no `DeviceStore` do servidor e no ar. Achado
      exatamente por conferir o SSID do AP contra o MAC impresso pelo esptool. Corrigido para
      `(mac >> 24) & 0xFFFFFF` → `robot-382685`, confirmado na placa. Bug do 0.5, invisível até
      existir algo que expusesse o `deviceId` fora do próprio device.
      (2) **A ISR do botão come a borda de release em taps curtos.** `DEBOUNCE_MS` é 80 ms e
      descarta qualquer borda dentro da janela, incluindo o *release* — `btnIsHeld` ficava `true`
      para sempre. Com a lógica nova isso travaria o botão; com a **antiga era pior**: o press
      eterno cruzava os 3 s sozinho e a placa **entrava em deep sleep sem ninguém pedir**.
      Corrigido com um `digitalRead` de conferência no `handleGPIO0Button`, guardado por uma
      janela de `DEBOUNCE_MS` para não ler repique mecânico como release.
      (3) **`arduino-cli compile` sem `--clean` gravou um binário com o `secrets.h` velho.**
      Depois de esvaziar `BOOT_WIFI_SSID` para testar o gatilho 1, o device continuou entrando na
      rede antiga; quase virou um diagnóstico errado de "o NVS sobreviveu ao erase-flash".
      Confirmado comparando os binários: com `--clean` a string do SSID some do `.bin`, sem
      `--clean` ela fica. Aviso adicionado ao `secrets.h.example`.
      Comandos de verificação rodados e resultado observado:
      `arduino-cli compile --clean --fqbn esp32:esp32:esp32s3:PSRAM=opi,PartitionScheme=huge_app`
      → 0 erros, **0 warnings**, 49% da flash (1.566.171 B) e 17% da RAM. Achado de toolchain
      que o 0.6/0.7 não registrou: o default é **`CDCOnBoot=default` (Disabled)**, e com ele o
      `Serial` sai pela UART0 física — pelo USB só aparecem as mensagens do ROM e do
      `ESP_LOG`, e o boot parece mudo. Monitorar exige `CDCOnBoot=cdc` no FQBN.
      Teste na placa real (COM3, ESP32-S3 rev v0.2, MAC `44:1b:f6:85:26:38`):
      `esptool erase-flash` (simula device novo, sem NVS) + upload → serial mostrou
      `[PROV] Entering PROVISIONING (NVS sem wifiSsid)`, `[STATE] SETUP -> PROVISIONING`,
      `[PROV] Found 15 networks`, `[PROV] AP "Robot-382685" (aberto) no ar — http://192.168.4.1/`.
      O usuário conectou o celular: **a página abriu sozinha** (cabeçalho "Fazer login em
      Robot-382685" = UI de captive portal do Android, provando DNSServer + 302), com o scan
      preenchido, o `deviceId` no topo e a URL pré-preenchida. Salvou a rede → reboot →
      `[CFG] Loaded: server=http://192.168.0.7:8000 wifi=brisa-3729860` →
      `[WIFI] Connected! IP: 192.168.0.9` → `[AUTH] POST .../auth/device (device=robot-382685)`.
      Ciclo do PRD §15 fechado: device novo → SoftAP → configura pelo celular → conecta, **sem
      reflashar e sem app nativo**. O `[AUTH] Response code: -1` seguinte é só o servidor não
      estar de pé nessa hora — fora do escopo do item.
      Fora de escopo, registrado e não feito: o contador de 5 falhas de Wi-Fi cai no portal, mas
      "config nova (voz/persona/volume) derrubou o device por N boots" continua sendo do 1.2 —
      este contador é só de Wi-Fi e zera a cada boot. Também não testado: os gatilhos 2 (5 falhas)
      e 3 (long-press de 10 s) foram exercitados só por leitura de código; a verificação oficial
      do item é o gatilho 1, que é o que foi validado na placa.

- [ ] **1.2 Firmware: rollback de config** — validar antes de persistir; manter última config
      boa; cair em `PROVISIONING` após N boots falhos com config nova (dívida já registrada no
      `ESTADO_E_ROADMAP.md` arquivado: hoje um push de URL/Wi-Fi inválido pode travar o device).
      Verificação: push de config propositalmente inválida não trava o device (cai em
      provisioning ou reverte sozinho).

- [ ] **1.3 Servidor: auth de admin** — `ADMIN_PASSWORD` em `config.py`/`.env`,
      `POST /admin/login` → JWT com claim de admin real, `GET /devices` (lista via
      `DeviceStore`).
      Verificação: `curl -X POST /admin/login` com a senha certa retorna token; senha errada →
      401.

- [ ] **1.4 Servidor: autorização mista** — trocar guarda `auth_id == device_id` por
      `require_admin_or_device` em `GET/PUT /devices/{id}/config`.
      Verificação: token de admin consegue `GET/PUT` em qualquer device; token de outro device
      continua bloqueado (403).

- [ ] **1.5 Servidor: servir estáticos** — montar `StaticFiles` em `/app`.
      Verificação: `curl /app/` retorna HTML.

- [ ] **1.6 PWA de configuração** — login (senha → token no navegador), lista de devices
      (`GET /devices`), editor de config (voz/persona/volume/moderação via `GET/PUT
      /devices/{id}/config`), manifest + service worker, tema claro/escuro.
      Verificação: fluxo completo no navegador — login, listar, editar, salvar.

- [ ] **1.7 Teste ponta-a-ponta do plano de controle** — device novo sobe SoftAP → provisiona
      Wi-Fi pelo celular → conecta → admin loga na PWA → muda config → chega ao vivo no device
      (push WS) → persiste após reboot (config-fetch no boot).
      Verificação: roteiro manual completo com hardware real.

## Fase 2 — Backlog (detalhar quando chegar a vez)

- [ ] 2.1 RAG real (`ContextProvider` concreto + storage de arquivos + vector store).
- [x] 2.2 ~~Upload streamado (chunks) +~~ TTS streamado — redução de latência.
      Upload streamado ainda pendente; TTS streamado implementado em 2026-07-15.
      **Problema:** `synthesize_pcm16k` acumulava TODOS os chunks da OpenAI TTS
      antes de reamostrar e enviar — tempo morto de ~1.6 s antes do 1º byte de
      áudio sair pro WS.
      **Solução:** `stream_pcm16k` (gerador assíncrono) + `StreamingResampler`
      (lfilter com estado zi/zf) — envia ~300 ms de áudio 16 kHz assim que a
      OpenAI entrega os primeiros bytes, sem esperar a frase inteira.
      **Decisão de resampling:** upsample→lfilter(zi/zf)→decimate, porque:
      (1) continuidade perfeita entre chunks via estado do filtro — zero estalos;
      (2) mesmo filtro Kaiser (β=5.0) do resample_poly — mesma qualidade;
      (3) sem dependência externa (soxr/samplerate não necessários).
      Alternativa descartada: `upfirdn` com overlap manual — gerenciamento de
      estado difícil com ratios racionais (up=2/down=3).
      Alternativa descartada: `resample_poly` por chunk sem estado — estalos
      audíveis confirmados em teste.
      **Acumulação:** ~300 ms (14.400 bytes @ 24 kHz) por window antes de cada
      push ao resampler — tradeoff entre latência mínima e overhead do filtro.
      **Testes:** 10 testes em `server/tests/pipeline/test_transcode.py` —
      self-consistency (chunk vs single-push), sem cliques (análise de derivada),
      correlação com batch >0.99, razão de samples correta.
      **Arquivos alterados:** `server/app/pipeline/transcode.py` (StreamingResampler),
      `server/app/pipeline/tts.py` (stream_pcm16k), `server/app/pipeline/orchestrator.py`
      (_speak streaming).
- [ ] 2.3 `DeviceStore` de produção (SQLite/Postgres) substituindo `JSONDeviceStore`.
- [ ] 2.4 App nativo + BLE provisioning; barge-in; monitor de bateria (🔁 resolver GPIO do
      BAT_ADC quando o datasheet voltar).
- [ ] 2.5 Contas de usuário (multi-tenant) substituindo senha admin única.
- [ ] 2.6 Abstração `VoiceEngine` — seam para trocar o pipeline discreto pelo modo realtime da
      OpenAI sem reescrever o servidor.
      Decisão (2026-07-16, brainstorming com o usuário): abstrair o **turno inteiro**
      (STT+LLM+TTS) atrás de um `Protocol` `VoiceEngine.run_turn(client, device_id, wav_bytes,
      config, context_provider, moderation, history) -> AsyncIterator[dict]` em novo
      `pipeline/engine.py` — não só a etapa de LLM, porque a Realtime API da OpenAI substitui os
      três estágios por um único modelo áudio↔áudio; isolar só `stream_reply()` não teria valor
      real. `DiscretePipelineEngine` envolve o `run_pipeline` atual sem mudar comportamento;
      `get_engine(settings.voice_engine)` (novo campo em `Settings`, default `"discrete"`)
      resolve a implementação em `app.state.engine`; `ws/voice.py` passa a chamar
      `app.state.engine.run_turn(...)` em vez de importar `run_pipeline` direto.
      `context_provider`/`moderation` continuam na assinatura mas documentados como opcionais —
      um `RealtimeEngine` pode não usá-los da mesma forma.
      Fora de escopo aqui: implementar o `RealtimeEngine` de fato — isso também exige mudar o
      protocolo WS (hoje é 1 WAV completo por turno; realtime é streaming full-duplex com VAD do
      servidor) e o firmware. Fica para quando o modo realtime for priorizado.
      Verificação (quando implementado): `DiscretePipelineEngine` produz os mesmos eventos que
      `run_pipeline` produzia antes (regressão comportamental zero); testes migram para
      exercitar via `run_turn`.

---

## Referências (arquivos de leitura, não editar diretamente)

- `archive/server/app/*.py` — padrão de módulos, contrato REST/WS, `DeviceStore`.
- `archive/robot_voice_assistant_v4/robot_voice_assistant_v4.ino` — máquina de estados, NVS,
  auth, config fetch/push, boot stages, ISR do botão BOOT.
- `archive/robot_voice_assistant_v4/{I2C_Driver,TCA9555*,es7210,es8311}.*` — drivers de HW a
  portar quase sem alteração.
- `archive/robot_voice_assistant_v2/robot_voice_assistant_v2.ino` — pinagem original validada.
- `archive/robot_voice_assistant_v4/ESTADO_E_ROADMAP.md` — dívidas já conhecidas (rollback, TLS
  `setInsecure()`, `BOOT_DEVICE_SECRET` no binário, reconexão sem reuso de JWT).
- `prd.md` (raiz) — especificação completa; caminhos citados lá (`server/`,
  `robot_voice_assistant_v4/`) devem ser lidos como `robot_voice_assistant_v5/` a partir desta
  rodada.
