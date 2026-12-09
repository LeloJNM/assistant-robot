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
  
- [x] **1.2 Firmware: rollback de config** — validar antes de persistir; manter última config
      boa; cair em `PROVISIONING` após N boots falhos com config nova (dívida já registrada no
      `ESTADO_E_ROADMAP.md` arquivado: hoje um push de URL/Wi-Fi inválido pode travar o device).
      Verificação: push de config propositalmente inválida não trava o device (cai em
      provisioning ou reverte sozinho).
      Feito em 2026-07-17: validação campo a campo em `applyConfigJson` (`config.cpp`), dois
      helpers novos (`readClampedInt`, `readCappedString`) e as faixas em `pins.h`
      (`VAD_SILENCE_MS_MIN/MAX` 200..10000, `VAD_THRESHOLD_MIN/MAX` 50..10000) e `config.h`
      (`CFG_VOICE_MAX_CHARS` 32, `CFG_MOD_LEVEL_MAX_CHARS` 16, `CFG_PERSONA_MAX_CHARS` 2000).
      Nenhum arquivo novo, nenhuma lib nova, `server/` intocado.
      **Decisões tomadas com o usuário (todas registradas no prd.md §6.1/§14.3):**
      (1) **O contador de N boots falhos ficou fora de escopo, justificado** — não é preguiça, é
      que ele contaria uma falha que não tem como acontecer. Levantamento campo a campo: `voice`/
      `persona`/`moderation_level` são cache que o device nunca lê; `volume` só vai ao ES8311;
      `vad` só orienta a `taskMic`, e as duas pontas de falha (threshold 0 = tudo é voz; threshold
      alto = nada é voz) caem no **mesmo** teto local de `MAX_RECORD_SECS` (15 s) + 
      `LISTEN_TIMEOUT_MS` (30 s) — degrada, não trava. O caminho que brickava de verdade era
      `server_url`/`wifi_ssid`/`wifi_pass`, e o **0.5 já o removeu**. Volta ao escopo se um campo
      futuro do `DeviceConfig` passar a afetar o boot.
      (2) **Nenhuma "segunda cópia" de última config boa** (nem chaves espelhadas, nem blob, nem
      namespace `robot_bak`): como a validação roda antes de qualquer escrita, valor inválido nunca
      chega ao NVS, então **o NVS já é a última config boa, por construção**. Uma cópia só
      restauraria de um estado que a validação torna inalcançável, e custaria a reescrita de NVS
      que o 0.5 removeu de propósito. Divergência consciente do prd.md §6.1, que descrevia "manter
      última config boa" como um mecanismo separado.
      (3) **Política de coerção: tipo errado ignora o campo, fora da faixa clampa** — por campo, não
      o push inteiro, espelhando o PUT parcial do `DeviceConfigUpdate` (um `threshold` ruim não
      descarta um `volume` bom no mesmo payload).
      (4) **Sem validação de enum** para `voice`/`moderation_level`: fixar o catálogo da OpenAI no
      firmware exigiria reflash a cada voz nova, para campos que o device sequer lê. Só teto de
      tamanho, que é o risco real (memória/NVS).
      **Bugs reais encontrados (2, os dois em `applyConfigJson` do 0.5, ambos persistentes no NVS):**
      (1) **`{"volume":"abc"}` mutava o device.** Não havia checagem de tipo e
      `as<uint8_t>("abc")` devolve **0** — volume 0, salvo no NVS, sobrevivendo ao reboot.
      (2) **`{"volume":-5}` virava volume máximo.** `as<uint8_t>(-5)` estoura para **251**, e o
      clamp de `VOLUME_MAX` então "corrigia" 251 para **100**. A ordem era o bug: ler no tipo de
      destino antes do range-check. Corrigido lendo em `int64_t` com sinal → range-check → clamp →
      só então estreitar. `int64_t` (não `int32_t`) também deixa um `silence_ms` de 10^10 ser
      clampado como o número que é, em vez de recusado como "não é inteiro" por não caber.
      **Achado de ambiente (não é bug do 1.2, mas bloqueava o teste):** `BOOT_DEVICE_SECRET` do
      `secrets.h` (`2da859d6…`) **nunca bateu** com `DEVICE_SHARED_SECRET` do `server/.env`
      (`VFPrwTZK…`) → `POST /auth/device` → **401**. O 1.1 não pegou porque o servidor não estava
      de pé no teste dele (`[AUTH] Response code: -1`); esta foi a primeira vez que a auth do
      device rodou contra um servidor vivo. Corrigido no `secrets.h` local (gitignored, não é
      mudança de código) + rebuild com `--clean`.
      **Comandos rodados e resultado observado:**
      `arduino-cli compile --clean --fqbn esp32:esp32:esp32s3:PSRAM=opi,PartitionScheme=huge_app,CDCOnBoot=cdc`
      → **0 erros, 0 warnings**, 49% da flash (1.566.311 B), 17% da RAM. `--clean` obrigatório: o
      1.1 mostrou que sem ele o `secrets.h` velho fica no binário — e este item mudou o `secrets.h`.
      Placa real na COM3 + `uvicorn` real na LAN (192.168.0.7:8000), device `robot-382685`:
      - **Faixa inválida via `PUT` real** (o servidor aceita: `VadConfig` não tem `ge`/`le`) →
        `PUT {"vad":{"threshold":0}}` → HTTP 200 → serial:
        `[CFG] Campo "vad.threshold"=0 fora da faixa [50..10000] -> clampado para 50`.
        `silence_ms:99999999` → clampado para 10000. `silence_ms:1` → clampado para 200.
        `persona` de 3000 chars → `ignorado: 3000 chars excede o teto de 2000`.
        `moderation_level` de 100 chars → `ignorado: 100 chars excede o teto de 16`.
        Device seguiu em `IDLE`, heap estável (~92 KB), e um push válido seguinte
        (`volume:65, mod:teen`) **aplicou normalmente** — a validação não engessa config boa.
      - **Reboot com a config do servidor propositalmente envenenada** (`threshold:0`,
        `silence_ms:99999999` persistidos no `devices.json`) → `[CFG] Loaded: … vad(sil=1500,thr=500)`
        (o NVS tinha o último valor bom) → config-fetch do boot clampou para 10000/50 →
        `[STATE] SETUP -> IDLE`. **É o critério do item, observado ao vivo: config inválida não
        travou o device, e ele reverteu sozinho.**
      - **Tipo inválido:** não alcançável pelo servidor real — todo campo do `DeviceConfig` tem no
        Pydantic exatamente o tipo que o firmware espera, e `volume:"abc"` / `-5` / `150` são
        barrados com **422** (verificado; ou seja, para `volume` o device é mesmo defesa em
        profundidade). Para não deixar esse ramo verificado só por leitura, subi um **servidor de
        mentira** na mesma porta servindo `{"volume":"abc", "voice":12345,
        "persona":["nao","sou","string"], "moderation_level":true,
        "vad":{"silence_ms":"muito","threshold":3.7}}` no config-fetch e reiniciei o device →
        os 6 campos `ignorado: nao e um inteiro` / `nao e uma string`, **`Vol: 70%` intacto vindo
        do NVS** (antes do fix seria 0 = mudo), nenhum `Saved to NVS` (nada mudou → nenhuma escrita
        à toa, comportamento do 0.5 preservado), e o device chegou ao Stage 6. O float `3.7` foi
        recusado como "não é um inteiro", confirmando que `is<int64_t>()` não aceita float.
      - **Volta ao servidor real** → `[AUTH] 200`, `[CFG] 200` **sem nenhuma linha de clamp**
        (config válida passa intacta), `[WS] Connected`, `SETUP -> IDLE`, `Vol: 70%`.
      **Observações que não viraram mudança:** (a) o servidor persiste o valor inválido e o
      `push_config` reenvia o `DeviceConfig` inteiro a cada push, então o device re-clampa toda vez
      e servidor/device divergem em silêncio (servidor acha 1, device faz 200) — logado no serial,
      sem canal de report-back para corrigir; registrado dentro do **prd.md §14 item 11**, já que
      some sozinho quando o servidor validar na origem. (b) ao trocar o servidor de mentira pelo
      real, o device ficou preso em `[WS] Disconnected` + `403` reusando o token falso até um reset
      — é a dívida "reconexão sem reuso de JWT" herdada do v4, que **existia só no
      `ESTADO_E_ROADMAP.md` arquivado e num comentário de código, sem registro no prd.md**;
      reproduzida por acidente aqui e agora registrada como **prd.md §14 item 12**.
      **Fora de escopo, registrado e não feito:** o contador de N boots falhos (justificativa
      acima); e o buraco do lado servidor que este item expôs — `models.py` só limita `volume`,
      então `vad`/`persona`/`voice`/`moderation_level` continuam aceitos sem faixa nem tamanho pelo
      `PUT`, e uma `persona` de megabytes ainda é alocada em `http.getString()` **antes** da
      validação rodar (o teto protege o NVS, não o heap; o push WS já tem teto de 4096, o fetch REST
      não). Registrado como **prd.md §14 item 11** para resolver junto do 1.4/1.6. Também não
      exercitado: um **ciclo de voz completo** com a config clampada (exige alguém falando com a
      placa) — o item verifica rollback, não voz, e o 0.7 já cobre o ciclo.

- [x] **1.3 Servidor: auth de admin** — `ADMIN_PASSWORD` em `config.py`/`.env`,
      `POST /admin/login` → JWT com claim de admin real, `GET /devices` (lista via
      `DeviceStore`).
      Verificação: `curl -X POST /admin/login` com a senha certa retorna token; senha errada →
      401.
      Feito em 2026-07-17: `admin_password: str = ""` na seção Auth de `config.py` (espelhado em
      `.env.example` como `ADMIN_PASSWORD=`), `verify_admin_password()` em `auth.py`
      (`hmac.compare_digest`, mesmo padrão constante-no-tempo de `_secret_matches`),
      `AdminLoginRequest`/`DeviceSummary` em `models.py`, `list_devices()` na ABC `DeviceStore`
      e na `JSONDeviceStore`, e em `router.py`: `require_admin` (espelha `require_device`, exige
      `scope=="admin"`), `POST /admin/login` e `GET /devices`. `auth.py` **não** mudou de
      assinatura — o token de admin é só `create_token("admin", scope="admin")`, como o 0.1
      previa; `subject` fixo `"admin"` (single-admin no MVP; multi-tenant é o 2.5).
      **Decisões tomadas com o usuário (registradas no prd.md §14):** (1) **Fail-closed com
      `ADMIN_PASSWORD` vazio** — `verify_admin_password` retorna `False` de cara se a senha não
      foi configurada, então login com admin_password vazio **sempre** dá 401 (evita um admin com
      senha vazia por omissão de config), em vez de aceitar senha vazia. (2) **Senha em texto puro
      + `compare_digest`, sem hash** — coerente com o `DEVICE_SHARED_SECRET` em texto que o repo já
      usa; registrado como dívida nova (prd.md §14 item 13), some no 2.5 (contas de usuário).
      (3) `DeviceSummary{device_id, config}` **nunca** serializa o `secret` de pareamento — o
      campo não existe no modelo, então a omissão é por construção, não por filtragem manual.
      **Achado de contrato verificado de verdade (não assumido):** a verificação oficial diz "sem
      token → 401", mas o `HTTPBearer(auto_error=True)` histórico do FastAPI devolvia **403** com o
      header ausente. Conferido no fonte da versão instalada (`fastapi 0.139.0`,
      `security/http.py:89`): `make_not_authenticated_error` usa `HTTP_401_UNAUTHORIZED` — esta
      versão já corrige o comportamento antigo, então "sem token → 401" vale sem eu precisar mexer
      no `auto_error`. Os três status batem: sem token → 401 (bearer), token de device → 403
      (scope errado, no `require_admin`), token de admin → 200.
      **Dívida ampliada (não resolvida aqui):** o token de admin usa o **mesmo** `jwt_secret`
      fraco dos devices (prd.md §14 item 8), então o default `"change-me"` agora também protege o
      acesso a `GET /devices`. O `pytest` já mostra o sintoma: PyJWT emite `InsecureKeyLengthWarning`
      (o `JWT_SECRET` de dev tem 23 bytes < 32). Anotado no item 8; enforcement continua pendente.
      **TDD:** 6 testes em `server/tests/test_admin.py` (TestClient) escritos **antes** do código e
      vistos falhar primeiro — RED legítimo por feature ausente (`Settings` sem `admin_password`,
      rotas 404). Cobrem: login senha certa (200 + token que decodifica com `subject="admin"`,
      `scope="admin"` via `verify_token` real), senha errada (401), `admin_password` vazio (401,
      fail-closed, inclusive mandando senha vazia), `GET /devices` sem token (401), com token de
      device (403) e com token de admin (200 + shape com `device_id`/`config` e **sem `secret` em
      nenhum nível**). Técnica de settings: `settings` é singleton lido no import, mas
      `verify_admin_password` lê `settings.admin_password` em **runtime** (como `_secret_matches`
      lê `device_shared_secret`), e `device_store_path` é lido na lifespan — então
      `monkeypatch.setattr(settings, ...)` antes do `with TestClient(app)` é enxergado pela app
      (a lifespan recria o store a cada entrada).
      **Comandos rodados e resultado observado:** `python -m py_compile` nos 6 módulos tocados
      (`config`, `auth`, `models`, `router`, `devices/store`, `main`) → sem erro. `pytest` da
      pasta `server/` → **28 passed** (12 de sentences + 10 de transcode + 6 novos de admin; só
      os `InsecureKeyLengthWarning` da dívida do item 8). Servidor real de pé
      (`uvicorn server.app.main:app` a partir da raiz, com `ADMIN_PASSWORD` no `server/.env`
      gitignored) + curl reais contra o `devices.json` de dev (que tinha **5 devices com secret**):
      `POST /admin/login` senha certa → **200** + `access_token` cujo payload traz
      `"sub":"admin","scope":"admin"`; senha errada → **401** (`senha de admin inválida`);
      `GET /devices` sem token → **401** (`Not authenticated`); com o token do login → **200** com
      os **5 devices e nenhum campo `secret`** no JSON (5 secrets no arquivo, 0 vazados). É o
      critério oficial do item, observado ao vivo. `server/.env` local ganhou um
      `ADMIN_PASSWORD` de teste (gitignored, não commitado) — deixa o painel já habilitado para o
      1.5/1.6.

- [x] **1.4 Servidor: autorização mista** — trocar guarda `auth_id == device_id` por
      `require_admin_or_device` em `GET/PUT /devices/{id}/config`.
      Verificação: token de admin consegue `GET/PUT` em qualquer device; token de outro device
      continua bloqueado (403).
      Feito em 2026-07-17: novo dependency `require_admin_or_device(device_id, credentials)` em
      `router.py` (espelha `require_device`/`require_admin`), e os dois endpoints trocam
      `Depends(require_device)` + a checagem manual `if auth_id != device_id` por
      `Depends(require_admin_or_device)`. Só `router.py` mudou de código; `auth.py` (assinatura),
      `models.py` e `ws/` intactos.
      **Decisões tomadas com o usuário (registradas no plano
      `.claude/plans/vamos-planejar-ainda-n-o-cozy-cascade.md`):**
      (1) **A regra mora num dependency completo, não repetida nos handlers.** O FastAPI injeta o
      path param `{device_id}` no próprio dependency, então a decisão inteira (admin passa em
      qualquer device; device só no próprio id) fica num único ponto auditável e elimina o
      `if auth_id != device_id` que estava **duplicado idêntico** em GET e PUT (0.1). Alternativa
      descartada: dependency magro devolvendo `TokenPayload` + o match refeito em cada handler —
      mantinha a duplicação. Trade-off aceito: acopla ao nome do path param `device_id` (já é a
      convenção do repo; se um dia divergir, falha alto na **subida** do app, não em runtime
      silencioso).
      (2) **Scope desconhecido → 401, não 403** (divergência consciente da matriz do brief, que
      pedia 403). `verify_token` (`auth.py:55`) já rejeita qualquer scope fora de `(device,admin)`
      lançando `InvalidTokenError` (→ capturado como `PyJWTError` → 401), **antes** de o guard ver
      o payload. Forçar 403 exigiria contornar `verify_token` (decodificar sem o whitelist e
      refazer a checagem de scope no router), duplicando a validação de token com contratos
      divergentes — dívida, não robustez, para um caso **inalcançável** por `create_token` (tipado
      com `Scope`): quem forja um JWT com `scope="root"` já forjaria `scope="admin"`. Mantido
      `verify_token` como fonte única da verdade, seguindo o padrão do 1.3 (verificar o
      comportamento real e documentar a divergência da expectativa escrita).
      **TDD:** 10 testes em `server/tests/test_device_config_authz.py` (TestClient, dois devices no
      `store_file`) escritos **antes** e vistos falhar primeiro — RED legítimo: os dois testes de
      **admin** davam 403 (o `require_device` antigo recusava o scope admin); os de device-alheio
      já passavam por preservarem o comportamento existente, então o RED cobre exatamente a
      capacidade nova (admin em qualquer device). Cobrem a matriz: admin GET/PUT em device alheio →
      200; device GET/PUT no próprio id → 200 (blinda o auto-config do firmware, 0.5/1.2); device
      GET/PUT em outro id → 403; sem token → 401; Bearer lixo → 401; JWT forjado com `scope="root"`
      → 401 (docstring do teste explica a divergência).
      **Comandos rodados e resultado observado:** `python -m py_compile app/router.py` → sem erro.
      `pytest` da pasta `server/` → **38 passed** (28 anteriores + 10 novos; só os
      `InsecureKeyLengthWarning` da dívida do item 8). Servidor real de pé
      (`uvicorn app.main:app --port 8123`, `ADMIN_PASSWORD` + `DEVICE_STORE_PATH` para um
      `devices.json` isolado com dois devices `robot-aaa`/`robot-bbb`) + curls reais:
      - `admin` GET **e** PUT em `robot-bbb` (device que **não** é o dono do token) → **200**; o GET
        seguinte confirmou que o `PUT {"volume":88}` do admin **persistiu** em `robot-bbb`.
      - token de `robot-aaa` GET **e** PUT em `robot-bbb` → **403** (device alheio bloqueado).
      - token de `robot-aaa` GET **e** PUT no próprio `robot-aaa` → **200**.
      - sem token → **401**.
      É o critério oficial do item (admin em qualquer device = 200; outro device = 403), observado
      ao vivo. Nada de 1.5/1.6 foi tocado.
      **Fora de escopo, registrado e não feito:** o buraco de validação do lado servidor que o 1.2
      já apontou — `models.py` só limita `volume`, então `vad`/`persona`/`voice`/`moderation_level`
      seguem sem faixa/tamanho no `PUT`, e agora um **admin** também pode empurrar uma `persona` de
      megabytes para qualquer device (`http.getString()` aloca antes da validação). Continua sendo
      o **prd.md §14 item 11**, para o 1.6.

- [x] **1.5 Servidor: servir estáticos** — montar `StaticFiles` em `/app`.
      Verificação: `curl /app/` retorna HTML.
      Feito em 2026-07-17: `app.mount("/app", StaticFiles(directory=settings.static_dir,
      html=True), name="app")` em `main.py` (novo import `fastapi.staticfiles`), novo campo
      `static_dir` na seção HTTP/Estáticos de `config.py` (espelhado em `.env.example` como
      `STATIC_DIR=` comentado), e um `server/app/static/index.html` **placeholder** do 1.6.
      Só `main.py`/`config.py` mudaram de código; firmware, `ws/`, `auth.py` e `router.py`
      intactos; nenhuma dependência nova (`StaticFiles` já vem no fastapi/starlette).
      **Decisões:** (1) **Diretório em `server/app/static/`** — dentro do pacote `app/`. A URL
      `/app` e o pacote Python `app/` não têm relação (documentado em comentário para não
      confundir). (2) **`static_dir` virou `Settings`** no estilo 12-factor dos outros campos,
      mas com default **absoluto baseado no pacote** (`Path(__file__).resolve().parent /
      "static"`), **não** cwd-relativo como `device_store_path`: o `StaticFiles` checa a
      existência do diretório já na **construção** (na subida do app), e `uvicorn
      server.app.main:app` roda com cwd=raiz do repo — um relativo cairia fora, exatamente o
      bug de cwd do 0.3 (`env_file`). (3) **`html=True`** para `/app/` servir o `index.html`
      (requisito da verificação). (4) **Mount por último**, depois de `include_router`, do WS e
      de `/health`: `/app` é prefixo **disjunto** de todas as rotas (`/health`, `/auth/device`,
      `/devices`, `/devices/{id}/config`, `/admin/login`, `/esp32/voice`), então não há
      conflito — a ordem é só convenção do Starlette. Nenhum bug encontrado.
      **TDD:** 2 testes em `server/tests/test_static.py` (`TestClient`) escritos **antes** e
      vistos falhar primeiro — RED legítimo por feature ausente (`GET /app/` → 404 antes do
      mount; o teste de `/health` já passava, provando que o mount não introduziu conflito, não
      que ele já existia). Cobrem: `/app/` → 200 + `Content-Type` começando com `text/html`;
      `/health` → 200 + `{"status":"ok"}` (ausência de sombreamento). Sem fixture de settings/
      store — o teste não depende de `admin_password` nem do `DeviceStore`.
      **Comandos rodados e resultado observado:** `python -m py_compile server/app/config.py
      server/app/main.py` → sem erro. `pytest` da pasta `server/` → **40 passed** (38 anteriores
      + 2 novos; só os `InsecureKeyLengthWarning` da dívida do item 8). Servidor real de pé
      (`uvicorn server.app.main:app` a partir da raiz) + `curl -i http://localhost:8000/app/` →
      **200** com `content-type: text/html; charset=utf-8` e o HTML placeholder no corpo (é o
      critério oficial do item, observado ao vivo); `curl http://localhost:8000/health` →
      `{"status":"ok"}` seguindo vivo (mount não sombreou a API). Nada de 1.6/1.7 foi tocado.

- [x] **1.6 PWA de configuração** — login (senha → token no navegador), lista de devices
      (`GET /devices`), editor de config (voz/persona/volume/moderação via `GET/PUT
      /devices/{id}/config`), manifest + service worker, tema claro/escuro.
      Verificação: fluxo completo no navegador — login, listar, editar, salvar.
      Feito em 2026-07-17: HTML/CSS/JS vanilla em `server/app/static/` (substituindo o
      `index.html` placeholder do 1.5) + `app.js`, `styles.css`, `manifest.webmanifest`,
      `sw.js`, `icons/` e o gerador `server/scripts/gen_pwa_icons.py`. **Zero mudança em
      Python** (o `StaticFiles(html=True)` do 1.5 já serve tudo; `test_static.py` segue
      verde), **nenhuma dependência nova**, `archive/` intocado. Spec em
      `docs/superpowers/specs/2026-07-17-pwa-config-design.md` (brainstorming com o usuário).
      **Decisões tomadas com o usuário (via superpowers:brainstorming):**
      (1) **Token JWT em `localStorage`** (chave `robot_admin_token`) — melhor UX p/ admin único
      na LAN; trade-off de XSS aceito conscientemente e registrado como **prd.md §14 item 14**.
      (2) **Service worker: precache do shell (cache-first) + network-only na API** — SW em
      `/app/sw.js` (escopo `/app/`); `/admin/login`, `/devices`, `/devices/{id}/config` nunca
      cacheadas (POST/PUT saem cedo por método; os GET de API não estão sob `/app/`, logo não são
      interceptados). (3) **Campos: dropdowns + "Outra…" na voz** (moderação kids/teen/adult/off;
      voz = catálogo comum da OpenAI com escape de texto livre; persona em textarea com contador;
      volume em slider), espelhando os tetos do firmware (voz 32, mod 16, persona 2000 do item
      1.2) como **validação de UX/defesa em profundidade** — não substitui a validação do servidor
      (§14 item 11). (4) **VAD fora do editor** (escopo é voz/persona/volume/moderação); o `PUT`
      continua aceitando `vad`, só não é exposto. **Sem fontes/CDN externos** (o shell precisa
      funcionar offline no precache): tipografia do sistema, com **monospace p/ identidade de
      máquina** (device IDs, valores) pareado com sans; acento violeta ecoando o LED do device; o
      elemento-assinatura é um **medidor de nível (VU meter)** representando o volume, no card e no
      editor. Tema por `prefers-color-scheme` + toggle manual persistido.
      **Bug real encontrado e corrigido (1):** o comentário de bloco do `sw.js` continha a string
      `/devices/*/config` — a sequência `*/` **fechava o comentário de bloco mais cedo** e quebrava
      o parse do service worker inteiro (a PWA não registraria, sem funcionamento offline nem
      instalação). Pego pelo `node --check` (não seria visível sem executar/parsear o SW).
      Reescrito para `/devices/{id}/config`; `node --check` passou. É a mesma lição das rodadas
      anteriores — a verificação que executa de verdade acha o que a leitura não acha.
      **Comandos rodados e resultado observado** (servidor real `uvicorn server.app.main:app` a
      partir da raiz, `ADMIN_PASSWORD` no `server/.env` gitignored, `data/devices.json` com 5
      devices reais — cada um com `secret`):
      - Assets: `curl` em `/app/`, `/app/app.js`, `/app/styles.css`, `/app/manifest.webmanifest`,
        `/app/sw.js`, `/app/icons/icon-192.png` → todos **200**.
      - Contrato via curl: login senha errada → **401**; senha certa → token; `GET /devices` sem
        token → **401**; com token → **5 devices e 0 `secret`** no payload (5 secrets no arquivo,
        nenhum vazado). PUT parcial `{moderation_level:teen, voice:ash, volume:55}` → **200** com o
        `DeviceConfig` mesclado (**persona e vad preservados** — parcial não apaga o que não veio);
        `GET` seguinte **refletiu**; restaurado o original (kids/marin/70) → 200.
      - `node --check` em `app.js`/`sw.js` (após o fix) → OK; cruzamento dos **25 IDs** que o JS
        busca contra os do HTML → todos existem (sem `null.addEventListener`); manifest parseia
        (`scope /app/`, 3 ícones); ícones PNG válidos (conferidos visualmente).
      - **Confirmação no navegador (pelo usuário — a verificação oficial do item):** login errado
        → erro visível, certo → lista os robôs; editar voz/moderação/volume/persona → salvar →
        **persistiu inclusive após deslogar e logar de novo**; tema claro/escuro alternando; e a
        PWA apareceu como **instalável na barra de endereço** (navegador base Firefox). Fluxo
        completo (login → listar → editar → salvar) observado ao vivo.
      **Fora de escopo, registrado e não feito:** o buraco de validação server-side do `PUT`
      (`models.py` só limita `volume`) **segue aberto** — a PWA valida os tetos no browser, mas é
      defesa de UX, não de servidor; atualizado o **prd.md §14 item 11** com a nota do 1.6. Novas
      dívidas registradas: token em `localStorage`/XSS (**§14 item 14**). Também não feito (fora
      do escopo do item): adicionar `data/` ao `.gitignore` (a pasta `data/devices.json` com
      secrets está fora do `.gitignore` hoje — risco de commit acidental num `git add -A`, avisado
      ao usuário). O 1.7 (ponta-a-ponta com hardware: mudança na PWA chegando ao device via push
      WS e persistindo no reboot) é o próximo e não foi tocado.

- [x] **1.7 Teste ponta-a-ponta do plano de controle** — device novo sobe SoftAP → provisiona
      Wi-Fi pelo celular → conecta → admin loga na PWA → muda config → chega ao vivo no device
      (push WS) → persiste após reboot (config-fetch no boot).
      Verificação: roteiro manual completo com hardware real.
      Feito em 2026-07-17: roteiro dos 7 estágios rodado ao vivo na placa real (COM3, device
      robot-382685, MAC 44:1b:f6:85:26:38) contra o servidor real na LAN (`uvicorn
      server.app.main:app` a partir da raiz, `http://192.168.0.7:8000`, IP da LAN — não
      localhost). **Nenhuma mudança de código de feature** — o item é roteiro de integração;
      as únicas edições foram de ambiente/bootstrap (`secrets.h` gitignored) e esta
      documentação. `archive/` intocado; nada de Fase 2 tocado.
      **Decisões de ambiente (para não sujar estado real e exercitar o caminho de provisioning):**
      (1) **Store isolado, não o `data/devices.json` real.** Subi o servidor com
      `DEVICE_STORE_PATH` apontando para um `devices.json` vazio no scratchpad (via variável de
      ambiente, que o pydantic-settings prioriza sobre o `.env`). Motivo: o auto-pareamento
      grava o `secret` do device no store no primeiro `POST /auth/device` (`auth.py`); contra o
      store real de 5 devices isso adicionaria segredo de teste ao arquivo. Conferido ao fim: o
      `data/devices.json` real ficou intocado e o store de teste ganhou só `robot-382685`.
      (2) **`BOOT_WIFI_SSID` esvaziado no `secrets.h` + rebuild `--clean`.** O 1.1 provou que o
      fallback do `secrets.h` ganha do gatilho 1: com `BOOT_WIFI_SSID` preenchido, um NVS limpo
      entra direto na rede e pula o SoftAP. Para exercitar o Stage 1 (portal), zerei
      `BOOT_WIFI_SSID` e recompilei com `--clean` (obrigatório — sem ele o SSID velho fica no
      binário, lição do 1.1/1.2). Sem downside permanente: depois do Stage 2 a rede vive no NVS.
      `arduino-cli compile --clean ...,CDCOnBoot=cdc` → 0 erros, 49% da flash (1.566.243 B).
      **Roteiro validado ao vivo, estágio a estágio — critério definido ANTES e observado nos
      DOIS lados (serial do device + log do servidor):**
      - **1 (SoftAP em NVS limpo):** `esptool erase-flash` + upload → serial `[PROV] Entering
        PROVISIONING (NVS sem wifiSsid)` / `AP "Robot-382685" (aberto) no ar —
        http://192.168.4.1/`; SSID `Robot-382685` visível no celular. O ramo "NVS sem wifiSsid"
        só roda com `cfg.wifiSsid` vazio → prova de novo que o `--clean` tirou o SSID velho do
        binário.
      - **2 (provisiona pelo celular):** portal cativo abriu; rede + senha + URL
        (`http://192.168.0.7:8000`, pré-preenchida) submetidos → `[PROV] Saved: ... -> restarting`
        → reboot → `[CFG] Loaded: ... wifi=brisa-3729860` (rede persistida no NVS).
      - **3 (conecta → auth → WS → IDLE):** serial `[WIFI] Connected! IP: 192.168.0.10`,
        `[AUTH] Response code: 200`, `[CFG] Response code: 200`, `[WS] Connected`,
        `SETUP -> IDLE`. Servidor: `POST /auth/device 200`, `GET /devices/robot-382685/config
        200`, `[WS] robot-382685 conectado`. O device auto-pareou no store de teste (secret
        gravado). Observação (não-bug): o config-fetch trocou vol 70→80 e salvou no NVS — é só o
        default do servidor (`DEFAULT_VOLUME=80` no `.env`) ganhando do default do firmware
        (`VOLUME_DEFAULT=70`); de quebra já provou o config-fetch aplicando config remota.
      - **4 (admin loga na PWA e lista):** `http://192.168.0.7:8000/app/` (laptop na LAN), login
        com `ADMIN_PASSWORD` → lista mostrou `robot-382685` com a config atual. Servidor:
        `POST /admin/login 200` + `GET /devices 200` do IP do navegador.
      - **5 (muda config e salva):** editei volume e voz na PWA → `PUT
        /devices/robot-382685/config 200` (várias vezes); o store passou a guardar `volume=63,
        voice=echo, moderation_level=kids`, com `persona`/`vad` preservados (PUT parcial).
      - **6 (push WS ao vivo, SEM reboot) — o coração do item:** serial mostrou `[WS] Config
        push received` → `[VOL] Volume: 63%` → `[CFG] Saved to NVS` → `[WS] Config push applied
        & saved`, **sem nenhum banner de reboot entre as linhas**, pela conexão WS já aberta. O
        volume no heap log seguiu o valor da PWA (84 e depois 63), batendo com o `volume: 63` do
        store. Bônus: o usuário falou com o robô no meio (linhas `[TTS]`/`[SPK]`), provando que
        voz e push de config dividem o mesmo WS sem colidir.
      - **7 (persiste após reboot):** RST → boot novo: `[VOL] Volume: 63%` na init do codec
        (vindo do NVS) e config-fetch `[CFG] Response code: 200` seguido de `[CFG] Remote config
        applied` **sem nenhuma linha de clamp, sem `[VOL]` novo e sem `[CFG] Saved to NVS`** — a
        config do servidor bateu exatamente com o NVS (63/echo), então nada mudou. Isso prova as
        DUAS persistências de uma vez: NVS (volume 63 aplicado no boot) e servidor (config-fetch
        devolve 63/echo). Contraste com o Stage 3, onde o fetch logou `[VOL] Volume: 80%` +
        `Saved to NVS` justamente porque servidor≠NVS. Chegou a `SETUP -> IDLE`, heap `Vol: 63%`.
        Servidor: novo `POST /auth/device 200` + `GET /devices/robot-382685/config 200` a cada
        reboot.
      **Artefato de CDC observado (não é bug):** com `CDCOnBoot=cdc` o USB CDC re-enumera no
      reset, então o monitor perde ~1–2 s do topo do boot — as linhas `[ID] Device ID` e
      `[CFG] Loaded:` (Stage 1) às vezes não são capturadas. A persistência do NVS foi
      confirmada pela via alternativa `[VOL] Volume: 63%` na init do codec (Stage 2), que aplica
      `cfg.volume` vindo do NVS, mais o config-fetch no-op do Stage 7.
      **Bugs novos de integração: nenhum.** O roteiro passou limpo; as únicas edições foram de
      ambiente (`secrets.h`, env var do store), não de código — então não houve
      systematic-debugging nem correção mínima a registrar.
      **Dívidas conhecidas vigiadas e NÃO disparadas no caminho feliz (distinguidas de bug novo,
      como pedido):**
      - **prd.md §14 item 12** (reconexão reusa JWT → 403 preso): não apareceu. A cada RST o
        device re-autentica do zero (token novo por boot), então os ciclos
        desconectado/conectado no log são reconexões limpas, não o loop de 403 da dívida; o push
        do Stage 6 foi pela conexão já aberta, sem reconexão.
      - **prd.md §14 item 11** (device re-clampa e diverge do servidor; `PUT` não valida
        `vad`/`persona`/`voice`/`moderation_level`): não disparado porque o caminho feliz só
        empurrou valores válidos; segue aberto para o servidor validar na origem.
      **Fora de escopo, registrado e não feito:** nada de Fase 2. As mudanças não-commitadas em
      `server/app/pipeline/{llm,orchestrator}.py` e o novo `server/app/pipeline/cost.py` (de
      sessão anterior) não foram tocadas nem commitadas — o servidor importou e rodou (inclusive
      um turno de voz completo) sem que fossem relevantes ao plano de controle. `secrets.h` ficou
      com `BOOT_WIFI_SSID` vazio; a rede real segue no NVS do device, então a operação normal não
      depende de restaurar o campo.

## Fase 2 — Backlog (detalhar quando chegar a vez)

- [ ] 2.1 RAG real (`ContextProvider` concreto + storage de arquivos + vector store).
- [x] 2.2 ~~Upload streamado (chunks) +~~ TTS streamado — redução de latência.
      TTS streamado em 2026-07-15. **Upload streamado DESCARTADO em 2026-07-18 com
      número, não com intuição** — ver "Rodada de medição" no fim deste item.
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

      ---
      **Rodada de medição (2026-07-18) — fecha a metade pendente do 2.2.**

      **Problema:** o orçamento de latência nunca tinha sido medido. Os `[TIMING]`
      cobriam só LLM e TTS; VAD, upload e STT — justamente onde se suspeitava estar
      a maior parte do tempo — eram invisíveis. A decisão sobre o upload streamado
      vinha sendo adiada por falta de número.

      **Decisão de método:** medir primeiro, aplicar nesta rodada só os ganhos de
      servidor que não dependem do protocolo, e deixar a medição decidir o tamanho da
      rodada seguinte. Sem execução especulativa da LLM (nada de disparar sobre
      transcrição parcial e descartar): o ganho tem que vir de eliminar tempo morto,
      não de gastar chamadas.

      **Orçamento medido** (mediana; 6 turnos em `6baa112`, 3 em `03f09c0`, placa real
      na COM3 contra `uvicorn` na LAN). O orçamento **fecha**: em 9/9 turnos
      `STT + moderação + 1ª frase + TTS 1º áudio` bate com `WS primeiro PCM` dentro de
      ~40 ms, e `sendBIN fim + servidor + rede` bate com o `primeiro BINARY` do device.

      | Termo | Antes | Depois | % do total (depois) |
      |---|---:|---:|---:|
      | Espera de silêncio do VAD | 1500 ms | 1500 ms | 28% |
      | `audioBuildWav` | 5 ms | 5 ms | 0,1% |
      | `sendBIN` (upload) | 175 ms | 128 ms | 2,4% |
      | STT batch | 920 ms | 1100 ms | 20% |
      | Moderação | 320 ms | **0 ms** | 0% |
      | Contexto/RAG (no-op) | 0 ms | 0 ms | — |
      | LLM até a 1ª frase | 1220 ms | 730 ms | 14% |
      | TTS até o 1º áudio | 1870 ms | 1720 ms | 32% |
      | Rede (descida) | 80 ms | 120 ms | 2% |
      | **Time-to-first-audio** | **~6,9 s** | **~5,4 s** | |

      **Honestidade sobre o delta:** dos ~1,5 s de melhora, só os ~320 ms da moderação
      são atribuíveis com confiança. STT (0,59–2,15 s) e TTS (1,27–2,42 s) variam mais
      que isso entre turnos, então o resto está dentro do ruído. Pareando por pergunta:
      "rato roeu…" 5413/5096 ms → 4391 ms; "relatividade" 5598/3783 ms → 3314 ms.

      **DECISÃO — upload streamado descartado.** O upload roda a ~700 KB/s, inclinação
      de **1,7 ms/KB**; mediana 128 ms, e mesmo um WAV no teto do buffer (480 KB) custaria
      ~800 ms. São **2,4% do orçamento**. Mexer em firmware + protocolo + servidor para
      colher 2,4% é o pior negócio da lista, e por isso **não se abriu um item 2.2b**.
      O que o `prd.md §5` acertou foi o *bloco* VAD+upload+STT (38%) — mas quem paga esse
      bloco é a transcrição streamada, não o upload, que é só o carona barato dela. Isso
      empurra o próximo passo de latência para o **2.6 (VoiceEngine + Realtime)**.

      **Dois achados que ninguém tinha olhado:**
      (1) **TTS até o 1º byte é o maior termo isolado (1,72 s, 32%)** e não estava em
      nenhuma lista. É o TTFB da própria API — `stream_pcm16k` já acumula só ~300 ms, a
      espera não é nossa.
      (2) **A espera do VAD (1500 ms, 28%) é o ganho mais barato que existe** — é um campo
      de config (`models.py:10`), não protocolo. Baixar para 800–1000 ms, ou endpointing por
      estabilidade do parcial (ideia lida do DAZI-AI: N parciais idênticos → encerra), corta
      ~10% do orçamento sem tocar em arquitetura e sem custo extra por turno.

      **Ganhos de servidor aplicados** (`03f09c0`):
      - **(a) Moderação fora do caminho crítico.** Era um round-trip HTTP em série entre STT
        e LLM. O veredito não é insumo do prompt — é autorização para FALAR — então passa a
        ser disparado com `asyncio.create_task` e um portão (`_gate()`) segura qualquer saída
        derivada da resposta. Espera medida no portão: **0,00 s em 3/3 turnos**. Invariante
        fixado por 3 testes com moderação de latência controlada, sempre MAIS LENTA que o LLM
        (sem isso a corrida nunca acontece e o teste passa por acidente): bloqueando, nenhum
        `token`/`tts_start`/BINARY escapa e só a recusa é sintetizada; liberando, a sequência
        de eventos é idêntica à da moderação instantânea.
      - **(b) TTS desacoplado do consumo da LLM** por `asyncio.Queue`. Antes o `_speak` da
        frase N rodava DENTRO do laço de tokens, e o backpressure TCP do ESP32 congelava a
        geração. Efeito medido: `LLM stream completo` agora sai em **0,76–1,54 s**, enquanto
        antes o último `1a frase completa` de um turno longo saía em **9,45 s**. Não muda o
        time-to-first-audio, como previsto.
      - **(c) `_MIN_SENTENCE_CHARS` — NÃO aplicado.** A medição mostrou que a 1ª frase custa
        730 ms (14%), atrás de TTS (32%), VAD (28%) e STT (20%). Mexer aqui arriscaria áudio
        picotado por um termo que não é o gargalo.

      **Bugs reais encontrados:**
      (1) `[TIMING] LLM 1a frase completa` disparava em TODA frase apesar do nome — até 5×
      por turno, o que teria falseado a leitura da tabela.
      (2) Pendurar o log do 1º BINARY em `firstBinaryChunk` o deixaria mudo na maioria dos
      turnos: `tts_start` chega antes do 1º BINARY e já zera aquele flag (`net.cpp:262`)
      quando o estado ainda é PROCESSING. Daí o `latFirstBinLogged` próprio.
      (3) Na 1ª rodada de "depois", a placa foi regravada mas o `uvicorn` não foi reiniciado —
      e como `03f09c0` só toca arquivos do servidor, os 3 turnos eram "antes" disfarçados.
      Detectado por duas impressões digitais no log (formato antigo do `[TIMING] Moderação`
      e o "1a frase" repetindo). **Lição: ao medir antes/depois de mudança só de servidor,
      o que precisa reiniciar é o servidor, não o firmware.**
      (4) `[LAT] sendBIN fim: +1584 ms (47,7 KB/s)` num turno logo após `connection open` —
      10× fora da curva. Descartado da mediana, mas a 1ª mensagem após reconexão pode custar
      isso.

      **Comandos rodados:**
      `arduino-cli compile --clean --upload -p COM3 --fqbn esp32:esp32:esp32s3:PSRAM=opi,PartitionScheme=huge_app,CDCOnBoot=cdc robot_voice_assistant_v5`
      (0 erros, 49% da flash, 1.567.123 B) +
      `server\.venv\Scripts\python.exe -m uvicorn server.app.main:app --host 0.0.0.0 --port 8000`
      (`--host 0.0.0.0` é obrigatório: sem ele o uvicorn escuta só em 127.0.0.1 e o ESP32 não
      alcança) + `pytest` → 47 passed (40 antes + 7 novos).

      **Arquivos alterados:** `server/app/pipeline/cost.py` (novo), `config.py` (`brl_rate`),
      `llm.py`/`stt.py` (usage p/ custo), `orchestrator.py` (moderação concorrente + filas),
      `ws/voice.py` (`[TIMING]`), `robot_voice_assistant_v5/{audio.h,audio.cpp,net.cpp}`
      (só `Serial.printf`), `server/tests/pipeline/{fakes,test_orchestrator_moderation,test_orchestrator_events}.py`.
- [x] 2.3 `DeviceStore` de produção (SQLite/Postgres) substituindo `JSONDeviceStore`.
      Feito em 2026-07-18: `SqliteDeviceStore` em `server/app/devices/store.py` substituindo o
      `JSONDeviceStore` (removido), `server/scripts/migrate_devices_json_to_sqlite.py` novo,
      `server/tests/conftest.py` novo, e 23 testes novos. A ABC `DeviceStore` **não mudou** —
      os 5 métodos seguem sendo o contrato, como o briefing do item exigia. `DeviceSummary`
      segue sem `secret`. `archive/` e `robot_voice_assistant_v5/` intocados (`git status`
      confirmou 0 arquivos em ambos). Spec em
      `docs/superpowers/specs/2026-07-18-sqlite-device-store-design.md`.
      **Decisões tomadas com o usuário (via superpowers:brainstorming, 4 escolhas dele):**
      (1) **`sqlite3` da stdlib + `asyncio.to_thread`, SQL cru, WAL — ZERO dependência nova.**
      Postgres é servidor separado + `asyncpg` para 5 devices numa LAN (é a resposta do 2.5, não
      de hoje); SQLModel/SQLAlchemy traria ORM + `greenlet` + driver e um idioma que não existe
      em nenhum outro lugar do repo, para uma tabela de 3 colunas; **aiosqlite** foi descartado
      com o argumento mais específico: seu trabalho inteiro é embrulhar `sqlite3` num thread, que
      é exatamente o que `asyncio.to_thread` já faz — pagar uma dependência por açúcar sintático
      não passa no padrão do 0.2. O `server/.venv` é Python 3.14.0 com SQLite **3.50.4**
      embutido (conferido, não assumido).
      (2) **Migração por script one-shot**, não import automático no boot (deixaria um caminho
      que lê JSON vivo dentro do store para sempre) nem "nada + recadastro por auto-pareamento"
      — esta última é **impossível** aqui, e não por preferência: 3 dos 5 devices reais
      (`robot-f61b44`, `timing-test-1`, `timing-test-2`) carregam o `DEVICE_SHARED_SECRET`
      **antigo** (`2da859d6…`), que não bate mais com o `server/.env`, então eles nunca
      re-parearia; e `robot-382685` (a placa real) perderia sua config. `migrate()` é
      **importável**, para o teste exercitar a migração de verdade em vez de um subprocesso.
      (3) **`JSONDeviceStore` removido, sem dispatch** — sem campo novo em `Settings` e sem
      detecção por extensão de arquivo, porque com uma implementação só não há entre o que
      escolher. Duas vivas custariam dobrado a cada mudança na ABC, e um teste que passa contra
      JSON deixa de provar o caminho de produção. As fixtures de `test_admin.py`/
      `test_device_config_authz.py` passaram a semear pela **API do próprio store** (fixture
      `seed_store` em `tests/conftest.py`) em vez de escrever um `devices.json` literal — o
      teste passa a depender do contrato, não do formato em disco, e sobrevive à troca para
      Postgres no 2.5.
      (4) **`secret` em texto puro, `auth.py` intocado.** Hashear reescreveria
      `authenticate_device` e transformaria o 2.3 em "persistência + modelo de auth" num diff só;
      e compraria pouco, já que o mesmo segredo vive em claro no `secrets.h` da placa e no
      `DEVICE_SHARED_SECRET` do `.env` — hashear 1 de 3 cópias não é fronteira de segurança.
      Segue como dívida junto de prd.md §14 itens 8/13, a resolver no 2.5.
      **Schema:** `devices(device_id TEXT PRIMARY KEY, secret TEXT, config TEXT NOT NULL
      DEFAULT '{}')` + `PRAGMA user_version = 1` como seam de migração futura. `config` é blob
      JSON e **não** colunas explodidas: `DeviceConfig` (Pydantic) segue sendo a fonte única da
      verdade da forma, então um campo novo lá não exige `ALTER TABLE`, e nada consulta esses
      campos (o único padrão de acesso é por `device_id`). `secret` anulável preserva a
      semântica do store antigo (NULL = device conhecido e não pareado).
      **Concorrência — é o conteúdo real do item.** UMA conexão (`check_same_thread=False`,
      `isolation_level=None`) e um `asyncio.Lock` serializando **todo** acesso, leituras
      inclusive: não custa nada nesta escala e troca corretude sutil por corretude óbvia.
      `update_config` roda `BEGIN IMMEDIATE` → SELECT → merge → UPDATE → COMMIT como **uma**
      função passada ao `to_thread`. Também trocado `model_copy(update=patch)` por
      `model_validate({**current.model_dump(), **patch})`: o patch traz `vad` como dict e
      `model_copy` **não valida**, então o campo viraria um dict cru dentro do modelo.
      **BUGS REAIS ENCONTRADOS (2 de código, 1 de método):**
      (1) **A migração congelava os defaults de hoje nos devices sem config.** `"config": {}` no
      JSON significa "nada configurado, sirva os defaults do servidor **na leitura**" — e era
      assim que os 4 devices sem config se comportavam. A 1ª versão do `migrate()` usava
      `update_config(id, DeviceConfigUpdate())`, mas **`update_config` faz merge sobre um
      `DeviceConfig` completo**, então um patch vazio materializa os defaults vigentes na linha.
      Causa raiz: usar a API de *update parcial* para *importar*, sendo que ela tem semântica de
      merge, não de cópia. Efeito: os 4 devices ficariam pinados em `volume=80, voice=alloy` para
      sempre e um `DEFAULT_VOLUME` novo no `.env` deixaria de alcançá-los **em silêncio**. Pego
      inspecionando o banco migrado a partir do `data/devices.json` real (não por teste — o teste
      veio depois, como RED). Corrigido com `INSERT` direto preservando o `config` **verbatim**;
      confirmado no banco real: os 4 voltaram a `{}` e o `GET /devices` os serve com os defaults
      resolvidos na leitura.
      (2) **A suíte de testes materializava o banco de PRODUÇÃO dentro do repo.**
      `SqliteDeviceStore.__init__` cria o arquivo **avidamente** (`mkdir` + `CREATE TABLE`),
      diferente do `JSONDeviceStore`, que só escrevia no `_flush()`. `test_static.py` sobe
      `TestClient(app)` sem patchar `device_store_path` (não tem relação com o store), então a
      lifespan abria o **default empacotado** e criava `server/data/devices.db` a cada `pytest`.
      Causa raiz: a troca de "escrita preguiçosa" para "criação no construtor" mudou o efeito
      colateral de instanciar o store, e a suíte dependia da preguiça sem saber. Corrigido com o
      fixture **autouse** `isolate_device_store` (protege todo teste futuro, não só os de hoje)
      + 2 testes de guarda em `tests/test_store_isolation.py`.
      (3) **De método, e vale registrar:** a 1ª tentativa de provar que o teste de concorrência
      "morde" fez um patch que casou a **primeira** ocorrência de `async def update_config` no
      arquivo — que é a da **ABC**, não a da implementação concreta. Os testes seguiram verdes e
      isso quase virou "provado". Refeito ancorando a busca em `class SqliteDeviceStore`. Lição:
      um experimento de sabotagem que dá verde é suspeito por definição — verificar que a
      sabotagem pegou no alvo antes de acreditar no resultado.
      **Achado de ambiente (não é bug do código):** `server/.env` (gitignored) fixava
      `DEVICE_STORE_PATH=./data/devices.json`, que **sobrescreveria** o default novo e apontaria
      o SQLite para o arquivo JSON. Comentado no `.env` local. Confirmado o que acontece nesse
      caso, em vez de supor: `sqlite3.DatabaseError: file is not a database` **na construção**,
      ou seja, o servidor não sobe — falha alta e imediata, não corrupção silenciosa.
      **prd.md §14 item 9 resolvido aqui** (a própria dívida pedia "resolver antes de depender de
      persistência real", que é este item): `device_store_path` passa a ter default **absoluto
      ancorado em `Path(__file__)`** → `server/data/devices.db`. Um caminho de **banco** relativo
      ao cwd é pior que um JSON relativo — com o cwd errado o SQLite cria um banco **vazio em
      silêncio** e todo device re-pareia, em vez de só não achar o arquivo. Mesmo remédio do
      `_ENV_FILE` (0.3) e do `static_dir` (1.5).
      **TDD:** 23 testes escritos **antes** e vistos falhar primeiro. O 1º RED foi só
      `ImportError` na coleção, o que não prova que cada teste exercita algo — então subi um
      **stub** com `NotImplementedError` para obter RED **por teste**: 20 falhas individuais, 0
      passando. Cobrem os 5 métodos da ABC, update parcial preservando `persona`/`vad`,
      `get_config` de device inexistente devolvendo defaults, `list_devices` sem `secret`
      (conferido no payload **serializado**, não só no modelo), `asyncio.gather` sem perda de
      update, persistência entre fechar e reabrir o store, e 6 de migração com fixture.
      **Nenhum teste passou de primeira sem RED.** Dois deles tiveram o RED **provado por
      sabotagem**, não só por ausência de feature: (a) reescrevendo `update_config` na forma
      ingênua realista (read e write como duas idas ao `_run`, liberando o lock no meio) o teste
      de concorrência falha com `assert 80 == 11` — 3 dos 4 updates perdidos, só o último
      sobrevivendo; (b) desligando o fixture autouse, os 2 testes de isolamento falham. Sem isso
      eu não saberia se passavam por acidente, já que o `asyncio.Lock` sozinho poderia carregá-los.
      **Comandos rodados e resultado observado:**
      - `python -m py_compile` nos 8 módulos tocados → exit 0, sem erro.
      - `cd server && pytest` → **70 passed** (47 antes + 23 novos). Warnings: só os
        `InsecureKeyLengthWarning` pré-existentes (dívida §14 item 8) e a deprecação
        httpx/Starlette do `TestClient` — nenhum introduzido aqui.
      - Migração contra o `data/devices.json` **real** (5 devices) para um banco isolado no
        scratchpad → `OK: 5 device(s) migrado(s)`; `PRAGMA journal_mode` = **wal**,
        `user_version` = **1**, `integrity_check` = **ok**; `robot-382685` manteve
        `volume=71, voice=echo` e os outros 4 mantiveram `config={}` (verbatim, após o fix do bug 1).
      - Servidor real de pé (`server\.venv\Scripts\python.exe -m uvicorn server.app.main:app
        --host 0.0.0.0 --port 8000`) com `DEVICE_STORE_PATH` apontando para o banco isolado:
        `POST /admin/login` senha certa → **200** + token; senha errada → **401**.
        `GET /devices` → **200** com os **5 devices**, e **0 ocorrências** da substring `secret`
        ou de qualquer um dos dois segredos reais no payload — enquanto o banco tem **5 secrets
        não-nulos** (contados no SQLite), que é o que faz a checagem valer alguma coisa.
        `PUT /devices/robot-382685/config {"volume":42,"voice":"sage"}` (parcial) → **200**;
        `GET` seguinte refletiu **e** preservou `moderation_level=adult`, `vad` e `persona`.
      - **Restart real do processo** (kill + subir de novo) → `GET` devolveu `volume=42,
        voice=sage` — a config sobreviveu, que é o ponto do item. Original restaurado depois
        (`volume=71, voice=echo`, confirmado por `GET`).
      - `register()` ao vivo: `POST /auth/device` com um `device_id` novo → **200**, e o device
        apareceu no `GET /devices` seguinte (auto-pareamento gravando no store novo).
      - **`data/devices.json` real intocado:** SHA256 `a32b5792…35aa` **idêntico** antes e depois
        de tudo (migração leu, nunca escreveu). `git status` em `archive/` e
        `robot_voice_assistant_v5/` → 0 arquivos.
      **Fora de escopo, registrado e não feito:** nada de 2.1/2.4/2.5/2.6 nem firmware. O
      **prd.md §14 item 11** (`models.py` só valida `volume`; `vad`/`persona`/`voice`/
      `moderation_level` seguem sem faixa nem `max_length` no `PUT`) **continua aberto** — é
      validação de modelo, não de persistência, e o store novo persiste fielmente o que o
      Pydantic deixar passar. O hash do `secret` e o Postgres ficam para o 2.5. Também não
      feito: nenhum teste com a **placa real** contra o store SQLite — o item é de persistência
      de servidor e foi verificado por curl + restart; o ciclo com hardware é o 1.7, já fechado
      contra a interface que não mudou. E a migração **não foi rodada no banco de produção
      final** (`server/data/devices.db`): rodei só contra um destino isolado, para não criar
      estado real sem o usuário pedir — o comando está documentado no `.env.example` e no
      cabeçalho do script.
- [x] 2.4 Monitor de bateria. **Escopo renegociado com o usuário ANTES de qualquer código**
      (brainstorming). Os outros dois sub-itens do texto original foram derrubados/movidos, não
      implementados por estarem numa lista:
      • **App nativo + BLE: DERRUBADO.** prd.md §6.1/§15 já dizem "sem app nativo, sem BLE"; o
        provisioning por SoftAP+portal (1.1) e a PWA (1.6) fecham a ponta-a-ponta na placa real
        desde 1.7. App nativo/BLE não resolve nada que portal+PWA não resolvam hoje.
      • **Barge-in: MOVIDO para 2.6.** O bloqueio real não é só o "I2S half-duplex" do prd.md:170:
        é o gate de estado (`currentState != STATE_LISTENING` em taskMicrophone) MAIS a ausência de
        AEC (ES7210 a 30 dB no mesmo gabinete do alto-falante → barge-in por energia de mic se
        auto-dispararia). Barge-in de verdade depende do streaming full-duplex = 2.6 (VoiceEngine +
        Realtime). Fica lá.
      Sobrou "2.4 = monitor de bateria", decidido com o usuário.
      **O QUE FOI CONSTRUÍDO (software, tudo provado):** telemetria device→servidor como envelope
      genérico `{"type":"telemetry","battery_volts":<float>}` (1ª mensagem nesse sentido no
      projeto; 2.6 acrescenta campo, não inventa mensagem). Servidor: `TelemetryStore` in-memory
      (efêmero em `app.state`, NÃO no SQLite — separação durável/efêmero e evita a 1ª migração do
      projeto), `parse_battery_message` com guard de faixa, campo `battery` no `GET /devices`,
      indicador na PWA (texto em card-meta, "—" sem leitura). Firmware: módulo `battery.*` isolado
      (mediana-de-5 + EMA semeado com a 1ª mediana, sem amostrar durante TTS por causa do sag do
      PA), LED 1-de-5 vermelho para baixa, telemetria a cada 60 s só em IDLE. Decisões tomadas COM
      o usuário: só medição, sem corte automático (o pack tem PCM próprio); indicador na PWA + LED
      + WS/REST; 10 s / mediana+EMA; in-memory; LED 1-de-5 vermelho.
      **O ACHADO QUE DOMINOU O ITEM — o sense de bateria está DNP nesta placa (MEDIDO, não suposto).**
      A divergência 🔁 #1 do prd.md (GPIO1 do datasheet vs GPIO8 do MIGRATION_PLAN) era falsa
      dicotomia: **não é nem um nem outro**. Sequência empírica na placa real (COM3), toda pela
      telemetria WS (o serial USB-CDC estava mudo — bug 3):
      - Célula a **4,11 V** (multímetro). Um divisor 1/3 conectado daria **~1370 mV** no ADC.
      - GPIO8 (valor do demo do fabricante) lia ~3126 mV → `battery_volts` 9,4 V → servidor rejeita.
      - GPIO1 (valor do datasheet/refbat2) lia ~3154 mV constante → mesma coisa.
      - Varredura de TODO o ADC1 livre (GPIO 1,2,5,6,7,8,9), com e sem USB: 1/2/5/6/8 saturam em
        ~3154 mV (rail); 7 e 9 **flutuam derivando** (7: 2976→2408→2645; 9: 2354→2102→2218) —
        assinatura de pino desconectado, não de divisor (que seria estável em ~1370 mV).
      - Esquemático que o usuário forneceu (REFBAT1/2, Captura*.png na raiz) fecha: **R1, R53 e R78
        = NC** (os três jumpers do caminho de sense). BAT_ADC nem chega a um GPIO. E a doc do
        fabricante se **contradiz** sobre o pino: refbat2 diz "GPIO1 (BAT_ADC)", o bloco de config
        diz BAT_ADC→GPIO6 (via R78), o demo usa GPIO8. Registrado em pins.h e no spec.
      Conclusão: **software do monitor 100% correto e provado ponta-a-ponta; falta um componente na
      placa.** Degradação benigna e correta: leitura lixo (~9,5 V, ALTA) → guard `ge/le` do servidor
      rejeita → app mostra "—"; e como o lixo é alto, `batteryIsLow()` é sempre false → LED de baixa
      nunca acende por engano.
      **BUGS/DEAD-ENDS REAIS (com causa raiz):**
      (1) **Pino do BAT_ADC assumido do demo (GPIO8) estava errado para esta placa.** Causa raiz:
      confiar em fonte secundária (demo LVGL) em vez de medir. O demo tem I2S/I2C idênticos aos
      nossos, o que deu falsa confiança — mas o sense diverge. Só a medição pegou.
      (2) **`parse_battery_message` rejeitava a telemetria em silêncio — e estava CERTO.** `battery`
      ficava `null` sem erro. O guard `0 ≤ volts ≤ 6` (ge/le em `BatteryTelemetry`, de propósito) é
      exatamente o que impediu 9,4 V de vazar pro app. Não é bug do guard; é o guard trabalhando.
      Visibilidade obtida com print temporário no WS + uvicorn `-u` (stdout em pipe bufferizado
      escondia até o `[WS] conectado`).
      (3) **Serial USB-CDC nativo mudo → medição migrada para o canal WS.** `CDCOnBoot=cdc` joga o
      `Serial` no USB-OTG (HWCDC), mas o esptool reporta `USB mode: USB-Serial/JTAG` — o cabo/porta
      não entrega o HWCDC aqui, então nenhum `[BAT]`/`[MEM]` aparecia mesmo com a placa rodando
      (verde, WS-conectada). Contornado lendo os pinos crus PELA telemetria WS. Afeta qualquer debug
      de firmware desta placa.
      **Achados de ambiente (não são bug do código):**
      - **NVS com URL de servidor antiga → loop de auth.** Após reflashar, a placa (Wi-Fi OK,
        amarelo no stage 4) batia num IP velho e reiniciava a cada ~8 s. O gatilho de portal por
        botão está morto durante o boot travado, então precisou **apagar o NVS** (`esptool
        erase-region 0x9000 0x5000`, offset confirmado no huge_app.csv) para cair no SoftAP e
        reprovisionar apontando para 192.168.0.8:8000.
      - **Windows Firewall bloqueava a 8000 (perfil Public na Ethernet).** A placa não alcançava o
        uvicorn até uma regra inbound. Regra de teste a remover: `claude-test-uvicorn-8000`.
      **Comandos rodados e resultado observado:**
      - `arduino-cli compile ... CDCOnBoot=cdc` (firmware limpo, pós-revert) → exit 0, 1576159 bytes (50%).
      - `arduino-cli upload -p COM3` (após BOOT+RESET manual — o auto-reset por RTS não entra em
        download com o USB-OTG tomado pelo firmware) → `Hash of data verified`.
      - `cd server && pytest` → **103 passed** (após reverter o print de debug do `voice.py`).
      - Servidor `-u` + `DEVICE_STORE_PATH` isolado no scratchpad; placa na LAN (192.168.0.9 →
        192.168.0.8:8000, conexão TCP `Established` confirmada por `Get-NetTCPConnection`): telemetria
        chegou, os brutos dos 7 pinos do ADC1 todos ≠ 1370 mV. Multímetro na célula: **4,11 V**.
      **Fora de escopo, registrado e não feito:** app nativo + BLE (derrubado); barge-in (→ 2.6).
      **Mod de hardware NÃO feito** — popular R1/R78 (ou R53) para ligar o divisor a GPIO6/GPIO1 é
      solda SMD fina, fora de uma sessão de software e não pedido. Nenhum guard novo de firmware
      contra o lixo (ex.: não enviar telemetria se a leitura for implausível): o servidor já rejeita
      e o app mostra "—", então a degradação já está correta; seria feature nova, não pedida. A placa
      ficou com o **firmware de scan** de diagnóstico (inofensivo: manda campos extras que o servidor
      ignora e a leitura alta não acende LED); o firmware limpo está compilado e pronto — regravá-lo
      é opcional e custa outro ritual de download.
- [ ] 2.5 Contas de usuário (multi-tenant) substituindo senha admin única.
- [x] 2.6 Abstração `VoiceEngine` — seam para trocar o pipeline discreto pelo modo realtime da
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
      **Feito em 2026-07-20 (TDD, regressão comportamental zero):**
      **Decisões tomadas:**
      - Novo `server/app/pipeline/engine.py`: `VoiceEngine` como `Protocol`
        (`@runtime_checkable`, para o teste do seam checar `isinstance`) com `run_turn(...)` de
        assinatura IDÊNTICA ao `run_pipeline` (orchestrator.py:87). `context_provider`/`moderation`
        seguem na assinatura mas documentados como opcionais na semântica — um `RealtimeEngine`
        pode não usá-los da mesma forma.
      - `DiscretePipelineEngine.run_turn` ENVOLVE o `run_pipeline` (não move o código). O embrulho
        NÃO é o `async for ev in run_pipeline(...): yield ev` ingênuo: usei
        `inner = run_pipeline(...)` com `try/finally: await inner.aclose()`. Motivo real (não
        cosmético): um `async for` não fecha o iterador de origem quando o consumidor abandona o
        gerador de fora — o `GeneratorExit` do `aclose()` do `run_turn` interrompe o laço sem tocar
        o `inner`, e o `finally` do `run_pipeline` que cancela o `mod_task` (orchestrator.py:278-282)
        só rodaria na coleta de lixo (não-determinístico). Fechando o `inner` na mão, o cancelamento
        da moderação volta a disparar na hora, como acontecia sem o embrulho.
      - `get_engine(name)`: `"discrete"` → `DiscretePipelineEngine()`; nome desconhecido levanta
        `ValueError` claro (com o nome ruim na mensagem) na subida — nada de default silencioso.
      - Novo campo `Settings.voice_engine: str = "discrete"` (perto dos modelos), espelhado em
        `.env.example`. `app.state.engine = get_engine(settings.voice_engine)` na lifespan
        (main.py), junto das outras dependências singleton. `ws/voice.py` passou a chamar
        `app.state.engine.run_turn(...)` com os MESMOS argumentos; removido o import direto de
        `run_pipeline`. Nenhuma outra mudança de comportamento no handler.
      **Comandos rodados e resultado observado:**
      - Baseline `cd server && .venv/Scripts/python -m pytest -q` ANTES de mexer → **103 passed**
        (confirma o número do 2.4).
      - TDD: escrevi `tests/pipeline/test_engine.py` primeiro; rodei e vi falhar por
        `ModuleNotFoundError: No module named 'app.pipeline.engine'` (RED correto), depois criei o
        módulo (GREEN). O teste de `aclose` falhou na 1a versão por um motivo REAL do orquestrador
        (não bug meu): o `mod_task` só é criado em orchestrator.py:143, DEPOIS do evento
        `transcription`, e só começa a rodar quando o turno trava no portão de moderação — então
        abortar logo após a transcrição cancelava uma task que nunca rodou. Reescrevi o teste para
        um consumidor em background que corre até travar no portão (moderação lenta 5s), então
        abandona o gerador; aí o cancelamento é observável.
      - Migrei `test_orchestrator_events.py` e `test_orchestrator_moderation.py` para drenar via
        `DiscretePipelineEngine().run_turn(...)` em vez de `run_pipeline` direto — MESMAS asserções
        de sequência de eventos, continuam verdes (é a prova de que o embrulho não reordena nem
        perde evento).
      - `py_compile` nos módulos tocados → OK. Suíte completa → **106 passed** (103 + 3 do seam:
        `get_engine("discrete")`, `get_engine("inexistente")` levanta, e a propagação de `aclose`
        cancelando o `mod_task`). O teste de `aclose` roda em ~0.15s (cancelamento imediato, não
        espera os 5s da moderação — confirma que o fechamento propaga).
      **Bugs reais:** nenhum no orquestrador; a lição do teste de `aclose` (onde/quando o `mod_task`
      nasce e roda) era só sobre montar o teste no ponto certo.
      **Fora de escopo, registrado e não feito:** o `RealtimeEngine` — exige mudar o protocolo WS
      (hoje 1 WAV completo por turno; realtime é full-duplex com VAD no servidor) e o firmware; fica
      para quando o modo realtime for priorizado. Smoke ao vivo (uvicorn + `ws_voice_test_client.py`)
      não rodado: opcional, nenhum comportamento muda e exigiria chave OpenAI real.
- [x] 2.6.1 `RealtimeEngine` (half-duplex) + seleção de modo por device.
      Design em `docs/superpowers/specs/2026-07-20-realtime-engine-design.md` (fechado com o
      usuário). A renegociação de escopo derrubou a premissa cara do 2.6: a motivação do realtime
      é **latência/naturalidade, NÃO barge-in** — sem barge-in não há mic aberto durante a fala,
      logo nada de AEC/full-duplex. O robô mantém escuta→fala (1 WAV/turno) e o device continua
      **oblívio** a qual motor rodou. Firmware e protocolo WS **não mudam** — é exatamente o
      cenário do seam do 2.6.
      **Feito em 2026-07-20 (TDD, regressão comportamental zero):**
      **Superfície da Realtime API confirmada (WebFetch do design + código do SDK `openai==2.45.0`),
      não chutada:** `client.realtime.connect(model=...)` (GA, async CM; `beta.realtime` é o alias
      deprecado) → conexão com `session.update`, `conversation.item.create`,
      `input_audio_buffer.append/commit`, `response.create`, iterável via `async for event in conn`.
      Áudio: PCM é `{"type":"audio/pcm","rate":24000}` e **só 24 kHz é aceito**
      (`realtime_audio_formats_param.AudioPCM`) — confirma a premissa do design (entrada 16k→24k,
      saída 24k→16k). Eventos: entrada `conversation.item.input_audio_transcription.completed`
      (`.transcript`); texto da saída `response.output_audio_transcript.delta` (`.delta`); áudio da
      saída `response.output_audio.delta` (`.delta` base64); `response.done` (`.response.usage`);
      `error` (`.error`). Vozes incluem `marin`/`cedar`/`alloy`/… → `config.voice` mapeia direto.
      Modelos `gpt-realtime-2.1`/`-mini` presentes no Literal do SDK. **Nada divergiu do design.**
      **Decisões tomadas:**
      - Novo `server/app/pipeline/realtime.py`:`RealtimeEngine.run_turn(...)` com assinatura/eventos
        IDÊNTICOS ao seam. Por turno, stateless: abre a sessão em `config.realtime_model`,
        `session.update` (instructions=persona, voz=config.voice, transcrição da entrada ligada,
        saída PCM16 24 kHz, `turn_detection=None` — a resposta é disparada na mão porque o device
        manda 1 WAV/turno), re-injeta `history` como itens de TEXTO (input_text/output_text — nada
        de re-enviar áudio antigo), sobe o WAV (parse via `wave` da stdlib → 16k→24k → append+commit
        → response.create) e traduz os eventos de volta. `context_provider` fica na assinatura mas
        NÃO é usado (a Realtime tem contexto próprio).
      - **Portão de moderação (paridade com o discreto, só ENTRADA):** `moderation.check` dispara
        sobre a transcrição da entrada; os deltas de áudio/texto ficam GATED até o veredito.
        Bloqueado → descarta a resposta e fala a MESMA recusa do discreto via `_speak`/`stream_pcm16k`.
        O detalhe fino que os testes fixam: os deltas de áudio são bufferizados EM ORDEM DE CHEGADA
        e o resampler processa os mesmos bytes independentemente de quando o veredito chega, então o
        número de frames PCM (=ceil(total/`_PCM_CHUNK_BYTES`)) e a sequência observável são idênticos
        com moderação rápida (ao vivo) ou lenta (segura e libera no fim). Sem isso, o teste de
        "mesma sequência" flutuaria.
      - **Áudio:** reuso do caminho de saída do `_speak` (mesmo `tts_start`/PCM/`tts_done` que o
        firmware espera) e do `StreamingResampler` (24k→16k). Novo `resample_pcm16_to_24k` em
        `transcode.py` para a entrada (up=3/down=2), batch porque é 1 WAV/turno. Zero dependência nova.
      - **`aclose`:** o `run_turn` abre a sessão com `async with client.realtime.connect(...)`, então
        abandonar o gerador (GeneratorExit) fecha a conexão no `__aexit__`; um `finally` externo ainda
        cancela o `mod_task`, espelhando o cuidado do `DiscretePipelineEngine`.
      - **Seleção por device:** `get_engine("realtime")` → `RealtimeEngine`. O singleton
        `app.state.engine` virou o registro `app.state.engines` (dict nome→instância, montado no boot
        a partir de `VOICE_ENGINES`); `ws/voice.py` escolhe o motor POR TURNO por `config.voice_engine`
        (o `RealtimeEngine` lê `config.realtime_model` sozinho — trocar de modelo é só editar a config).
      - **Config/validação:** `Settings.realtime_model` (default `gpt-realtime-2.1-mini`) +
        allowlist `REALTIME_MODELS` (fonte única: valida o PUT e alimenta a PWA), espelhados no
        `.env.example`. `DeviceConfig` ganhou `voice_engine`/`realtime_model` (defaults de fábrica =
        Settings) e `DeviceConfigUpdate` os dois opcionais, com field validators (`voice_engine ∈
        {discrete,realtime}`, `realtime_model ∈ REALTIME_MODELS`) → PUT inválido devolve 422.
      - **PWA:** `<select>` "Modo de voz" + `<select>` "Modelo realtime" condicional (aparece só no
        modo Realtime, mesmo padrão do `voice-custom`), listando os modelos espelhando a allowlist;
        integrado ao openEditor/buildDiff/onSave no padrão diff-only (o modelo realtime só entra no
        diff quando o modo é Realtime).
      - **Custo:** `PRICES_REALTIME` + `log_realtime_cost_summary` em `cost.py`, com tarifa POR
        MODELO (mini $10/$20, full $32/$64 por 1M tokens de áudio in/out) — sem tentar encaixar na
        contabilidade STT+LLM+TTS. Tokens de texto entram só como informação.
      **Comandos rodados e resultado observado:**
      - Baseline `cd server && .venv/Scripts/python -m pytest -q` ANTES de mexer → **106 passed**
        (confirma o número do 2.6).
      - TDD: `test_transcode.py` (input 16k→24k) e `test_realtime.py` escritos primeiro; vistos
        falhar por `ImportError` (RED correto), depois GREEN. `test_realtime.py` cobre: seam
        (`get_engine("realtime")`), sequência `tts_start`→PCM→`tts_done`/`done` uma vez só, tokens
        reconstruindo a resposta, upload do áudio (append/commit/response.create) e leitura do
        `realtime_model` da config, portão bloqueando (nenhum áudio/token vaza, só a recusa) e
        liberando (mesma sequência), **a corrida real com áudio chegando ANTES da transcrição/veredito**
        (buffer do portão), propagação de `aclose` fechando a sessão, e memória multi-turno
        (re-injeção + crescimento do history). `test_device_config_realtime.py`: PUT válido persiste,
        inválido → 422.
      - `py_compile` nos módulos tocados → OK; `node --check app/static/app.js` → OK; import de
        `app.main` + resolução dos dois motores → OK. Suíte completa → **127 passed** (106 + 21:
        13 realtime, 5 config, 3 do resampler de entrada), zero regressão no discreto.
      **Bugs reais:** nenhum. O ponto de projeto que exigiu cuidado foi tornar o framing do PCM
      independente de quando o veredito chega (bufferizar em ordem e drenar só frames cheios no meio),
      senão moderação lenta vs rápida produziriam contagens de frame diferentes.
      **Fora de escopo (registrado no design, não feito no v1):** full-duplex/barge-in/AEC; uplink
      streamado (firmware — já descartado no commit `7555370`); moderação de saída; sessão Realtime
      por-conexão (memória nativa entre turnos). Smoke ao vivo (uvicorn + `ws_voice_test_client.py`
      com um device em `voice_engine=realtime`) não rodado: opcional, exigiria chave OpenAI real.
- [x] 2.6.2 Sessão Realtime **persistente por-conexão (gerenciada)** — reusa o socket entre turnos.
      Design em `docs/superpowers/specs/2026-07-21-realtime-persistent-session-design.md` (fechado
      com o usuário via brainstorming). **Motivação medida** (`[TIMING]` por-estágio, 2 turnos
      reais): o único custo grande que controlamos é o `connect` por-turno (0.59s warm / 2.27s cold);
      `session.update`+re-injeção+upload custam ~0.02s e a moderação **não** é o gargalo (o gate
      liberou em 2.08s, o 1º delta de áudio veio em 2.09s — nada a segurar). Objetivo: tirar o
      `connect` do caminho crítico **sem** aumentar o custo em conversas longas.
      **Feito em 2026-07-21 (TDD, seq. da §9 do spec):**
      **Superfície do SDK reconfirmada em `openai==2.45.0` (§8, não chutada):**
      `client.realtime.connect(model=...)` devolve `AsyncRealtimeConnectionManager` → aberto/fechado
      na mão (`__aenter__`/`__aexit__`) para durar entre turnos; loop por-turno via
      `conn.recv()` (primitivo do `async for`, determinístico numa conexão persistente);
      `input_audio_buffer.committed.item_id` e `response.output_item.done.item.id` dão os ids dos
      itens de ÁUDIO; `conversation.item.create` aceita **id do cliente**
      (`RealtimeConversationItemUserMessage.id`: "may be provided by the client") → geramos os ids dos
      itens de TEXTO e apagamos por eles sem observar `conversation.item.created`;
      `conversation.item.delete(item_id=...)` confirmado. Reconexão do SDK (`on_reconnecting`) só liga
      com o hook e ainda assim perde o contexto server-side → optamos pelo **retry manual único +
      re-hidratação** (fallback garantido do §5.5).
      **Decisões tomadas:**
      - `RealtimeEngine` virou **stateful**: `self._sessions: dict[device_id → _Session]` (uma
        `_Session` = mgr+conn vivos, `applied=(model,persona,voice)`, `ctx_item_ids: deque`, `lock`).
        Continua um singleton em `app.state.engines` (mesma instância entre turnos/conexões).
        `run_turn` mantém a **mesma assinatura/eventos** do seam — discreto, firmware, protocolo WS e
        moderação intocados.
      - **Ciclo do turno:** get-or-create da sessão; modelo mudou → reconecta (re-hidrata); só
        persona/voz mudou → `session.update` barato; nada mudou → pula (marco `RT 0.sessão reusada`).
        Consumo por `recv()` quebrando em `response.done`; **portão de moderação e tradução idênticos**.
      - **Memória Approach A (native trimada):** ao fim do turno apaga os 2 itens de ÁUDIO (usuário +
        resposta) e insere 2 itens de TEXTO transcrito, podando a janela em `max_history_turns*2`. O
        áudio (caro) nunca acumula → tokens de áudio In por turno não crescem numa conversa longa. A
        lista externa `history` (via `_remember`) segue como fonte-de-verdade durável e re-hidrata a
        sessão na reconexão. Ramo bloqueado: também apaga o áudio e guarda só o texto (pergunta+recusa).
      - **Reconexão/teardown:** operação de WS que estoura ANTES de qualquer saída → descarta sessão,
        reabre uma vez, re-injeta o `history` e refaz o turno; falha na 2ª (ou queda após já ter
        emitido) → `error`+`done` (um único retry, sem loop). `close_device(device_id)` fecha o socket
        e some do dict — chamado no `finally` do `voice_endpoint` por duck-typing sobre os engines
        (o discreto, stateless, não tem o método). `main.py` fecha as sessões vivas no shutdown.
      - **`aclose` INVERTIDO (§7 caso 7):** abandonar o gerador no meio **não** fecha mais a sessão
        persistente (ela sobrevive ao turno; só a `mod_task` é cancelada, via `inner.aclose()`
        determinístico) — a conexão só fecha no `close_device`.
      **Comandos rodados e resultado observado:**
      - Baseline `cd server && .venv/Scripts/python -m pytest tests/pipeline/ -q` ANTES → **48 passed**.
      - TDD: dublês estendidos em `fakes.py` (reuso multi-turno via `recv()` + `_TurnFeeder`,
        `item.delete`→`items_deleted`, ids em `rt_script`, modo de falha `fail_on`/`fail_count` p/
        reconexão); os 13 testes de contrato existentes seguiram verdes contra a produção antiga
        (prova que a extensão dos dublês preservou o contrato). 7 casos novos escritos **falhando**
        (RED correto: sem `close_device`, `connect` chamado 2× por reuso, sem trim, etc.), depois GREEN:
        reuso (`connect` 1×), trim (áudio apagado + janela ≤ max*2 + poda FIFO), config (voz→update /
        modelo→reconecta+re-injeta), reconexão (reabre+re-hidrata+completa; 2ª falha→degrada), teardown.
      - Suíte inteira do server → **134 passed** (`tests/pipeline/` 48→**55**), zero regressão no
        discreto. `[TIMING]` preservados + `RT 0.sessão reusada`/`RT 2.session.update (reconciliado)`.
      **Ganho esperado (a confirmar no smoke com device real):** `RT 1.connect pronto` só no 1º turno;
      `WS primeiro PCM enviado` de ~2.1s (warm)/~3.6s (cold) para ~1.5s; tokens de áudio In por turno
      estáveis ao longo da conversa (prova do trim).
      **Ajuste consciente de teste (além do caso 7):** `test_history_e_reinjetado_como_itens_de_texto`
      afrouxou de `len == 2` p/ `>= 2` (o trim insere itens por turno) — o intento (history vira
      `input_text`/`output_text`) segue verificado no prefixo.
      **Fora de escopo (registrado, não feito):** pré-aquecimento da sessão no `accept` do WS (§9.9,
      zeraria o `connect` frio do 1º turno também); uplink streamado/full-duplex; smoke ao vivo
      (exige chave OpenAI real + device).
- [ ] 2.7 **Versão offline: IA self-hosted, sem terceiros.** STT, LLM, TTS e moderação rodam num
      PC (o do usuário agora; nuvem depois) e a ESP acessa pela LAN, sem ngrok (URL continua
      configurável para ngrok/nuvem). Design em
      `docs/superpowers/specs/2026-12-09-offline-voice-pipeline-design.md` (plano de 2026-12-09).
      STT escolhido pelo usuário: **Cohere Transcribe 2.0 Nano**. Lista de LLM/TTS para testar em
      dois níveis (8 GB e 16–24 GB) no spec.
      - [ ] Benchmark dos modelos (`server/scripts/bench_local.py`, ~20 WAVs reais da ESP):
            WER, tempo até 1º áudio, VRAM de pico, qualidade da voz.
      - [ ] Engine `local` atrás do `VoiceEngine` (provedores injetáveis; Ollama via `base_url`).
      - [ ] Moderação local (Llama Guard 3 1B) no lugar do `omni-moderation-latest`.
      - [ ] Config por env (`LOCAL_*`) + vozes locais na PWA + custo zero no `cost.py`.
      - [ ] Servidor na LAN (`0.0.0.0:8000`, firewall, `.bat` sem ngrok).
      - [ ] (Opcional) Descoberta do servidor por mDNS (`zeroconf` no servidor, `ESPmDNS` no
            firmware com `serverUrl=auto`). Fora isso, **o firmware não precisa mudar**.
      - [ ] Verificado na placa: turno completo com a internet do PC desconectada.

- [x] **1.8 Estado "conectado" no painel + confirmação "aplicado no robô"** — (A) o app mostra por
      device se a conexão ao servidor está viva, atualizando sozinho; (B) o PUT de config espera o
      robô confirmar (config_ack) antes de declarar sucesso, com os estados applied / offline /
      no_ack. Fecha a lacuna do 1.2 (servidor e device podiam divergir em silêncio: o
      `hub.push_config` era dispara-e-esquece). Item de plano de controle (Fase 1); registrado aqui
      por ser a rodada mais recente (2026-07-21), depois do 2.6.x de realtime.
      Design em `docs/superpowers/specs/2026-07-21-online-status-and-config-ack-design.md` e plano em
      `docs/superpowers/plans/2026-07-21-online-status-and-config-ack.md` (ambos fechados com o
      usuário antes de tocar em código).
      **Premissa documentada (não resolvida):** `ConnectionHub` e o novo `AckWaiter` são singletons
      **em processo** — pressupõe servidor de processo único (`uvicorn server.app.main:app`). Com
      múltiplos workers o WS do device e o PUT REST caem em processos diferentes e tanto o "online"
      quanto a espera do ACK quebram. Multi-worker fica fora de escopo.
      **Servidor (TDD, RED visto antes de cada implementação):**
      - Bloco A: `ConnectionHub.is_online(device_id)` (True se há ≥1 WS registrado); `DeviceSummary`
        ganhou `online: bool = False`; `GET /devices` enriquece `online` a partir do hub **no mesmo
        ponto e estilo** do `battery` (o store durável não sabe o que é conexão viva; o enriquecimento
        mora no router). 3 testes em `test_devices_online.py` (offline sem conexão / online com WS
        aberta via TestClient / volta a offline ao fechar) — RED por `KeyError: 'online'`.
      - Bloco B: novo `AckWaiter` (responsabilidade única, separado do hub) casa PUT↔ACK por
        `(device_id, rev)` via `asyncio.Future`: `next_rev` (contador monotônico por device),
        `wait(…, timeout)` → `"applied"`/`"no_ack"` (sempre limpa o registro no finally, inclusive no
        timeout, para um ACK atrasado não resolver o Future de outro save), `resolve`. `push_config`
        passou a carregar o `rev` no payload do frame `config`. O `voice_endpoint` despacha os frames
        de texto do device por `type` (`_dispatch_device_text`): `telemetry` → bateria (como no 2.4),
        `config_ack` → `waiter.resolve`, resto ignorado em silêncio (lixo não derruba a voz). O PUT
        virou: persiste → offline (`is_online` False) responde na hora **sem** gerar rev nem esperar;
        online → `rev = next_rev`, `push_config(…, rev)`, `await wait(rev, config_ack_timeout_secs)` →
        applied/no_ack. Resposta virou o envelope `ConfigUpdateResult {config, apply_status}` (antes
        era o `DeviceConfig` cru; o firmware não lê essa resposta, só o app). Novo setting
        `config_ack_timeout_secs: float = 5.0` (config.py + .env.example), lido em **runtime** →
        injetável nos testes. 12 testes em `test_ack_waiter.py` (5, unidade) e `test_config_ack.py`
        (7: dispatch + applied via WS com thread de fundo + offline imediato + no_ack com timeout
        curto injetado); os 4 testes de PUT existentes (authz/realtime) migrados de `["volume"]` para
        `["config"]["volume"]`.
      **Decisões tomadas na execução (divergências do plano, para melhor):**
      (1) **Sem `pytest-asyncio`** — o `AckWaiter` é testado com `asyncio.run()` em função síncrona, o
      mesmo padrão que o `conftest.py` já usa; zero dependência nova. (2) **Teste de dispatch mais
      robusto** que o do plano (que usava `client.portal`, frágil): testei `_dispatch_device_text` via
      `waiter.wait`/dispatch concorrentes (API pública), deixando o round-trip real pelo WS para o
      teste `applied` da camada de PUT (thread de fundo dirigindo o lado-device enquanto o PUT
      bloqueia no await).
      **App (verificação manual no navegador, padrão do 1.6):** cada card mostra 🟢 **Conectado** /
      ⚪ **Offline** (texto + ícone, não só cor — mesma disciplina do símbolo de bateria baixa); a
      lista re-consulta `GET /devices` a cada 5 s com `setInterval`, sem skeleton (só o 1º load pisca)
      e com guard `listInFlight` contra requisições sobrepostas; o timer é criado ao entrar na lista e
      **limpo em `showView`** ao sair (editor/login/logout), sem vazar requisições; 401 numa
      re-consulta cai no logout existente. O cabeçalho do **editor** também mostra o selo (snapshot do
      `online` passado pelo card ao `openEditor`; no editor o Salvar já revela o estado real via
      `apply_status`). O `onSave` lê `resp.config` (envelope novo) e mostra os 3 estados: botão vira
      "Enviando ao robô…" → applied "✓ Aplicado no robô" / offline "Salvo. Robô offline — aplica
      quando reconectar" / no_ack "⚠ Salvo, mas o robô não confirmou".
      **Bug de cache encontrado no teste do usuário:** o selo não aparecia porque o **service worker**
      do 1.6 faz precache cache-first do shell — o navegador servia o `app.js` velho. O servidor já
      entregava o novo (confirmado por `curl`). Corrigido com o **bump do `CACHE` do sw.js** (v1 → v3,
      o mecanismo que o próprio autor do 1.6 documentou para trocar o shell num deploy). Lição: mexer
      no shell da PWA exige bump do cache do SW.
      **Firmware (`net.cpp`, branch `config` de `handleTextMessage`):** depois de `applyConfigJson` +
      `saveConfig`, envia `{"type":"config_ack","rev":<rev>}` por `webSocket.sendTXT`. **Sempre** —
      mesmo quando `applyConfigJson` retorna false (nada mudou): o admin quer confirmação de
      recepção/aplicação, não de "houve diferença". O `rev` vem de `doc["rev"]` (sentinela -1 se
      ausente → ACK sem rev, que o servidor trata como não-correlacionável). O ACK sai de dentro do
      handler do evento WS, não durante o `sendBIN` do WAV.
      **Comandos rodados e resultado observado:**
      - Servidor: `cd server && .venv/Scripts/python -m pytest -q` → **149 passed** (137 antes + 3
        online + 5 ack_waiter + 7 config_ack − reaproveitando; só os `InsecureKeyLengthWarning`/
        `StarletteDeprecationWarning` de dívida conhecida, nenhum novo). RED de cada task observado
        antes da implementação (`KeyError: 'online'`, `ImportError: AckWaiter`/`_dispatch_device_text`,
        `KeyError: apply_status`).
      - App: `node --check app.js` OK, CSS balanceado; **verificado no navegador pelo usuário** —
        selo da lista acende/apaga sozinho e os 3 estados do Salvar aparecem (o `no_ack` confirmado ao
        vivo com um robô conectado **sem** o firmware do ACK ainda, que é o comportamento correto
        antes da Parte 3). O selo do editor foi adicionado a pedido do usuário na mesma rodada.
      - Firmware: `arduino-cli compile --clean --fqbn esp32:esp32:esp32s3:PSRAM=opi,PartitionScheme=huge_app,CDCOnBoot=cdc`
        → **0 erros, 0 warnings**, 50% da flash (1.577.287 B), 17% da RAM. `--clean` obrigatório (o
        `secrets.h` entra no binário, lição do 1.1/1.2).
      **Verificado na placa real (2026-07-21):** flash na COM3 (device robot-382685, MAC
      44:1b:f6:85:26:38) via `arduino-cli upload` (hash verificado). Round-trip do ACK observado ao
      vivo, com a placa apontando para o servidor da LAN do usuário (já rodando o código novo): `PUT`
      pelo painel → serial `[WS] Config push applied & saved` →
      `[WS] config_ack enviado: {"type":"config_ack","rev":1}` (o `rev:1` prova o contador por
      device) → servidor `PUT /devices/robot-382685/config 200 OK` e o painel virou "✓ Aplicado no
      robô" (não mais `no_ack`). É o critério do item, observado no hardware — compilar não bastava.
      Não exercitado separadamente nesta sessão: um `config_ack` **no meio de um turno de áudio** (o
      ACK sai do handler do evento WS, não durante o `sendBIN` do WAV, então o risco é baixo, mas não
      foi estressado com fala simultânea).
      **Fora de escopo (registrado, não feito):** multi-worker (premissa acima); cancelar a espera do
      ACK na desconexão do device (YAGNI — o Future estoura no timeout → no_ack); canal ao vivo
      servidor→navegador (SSE/WS) — descartado em favor do PUT síncrono que espera o ACK; report-back
      de config-fetch no boot (o ACK cobre só o push ao vivo; o boot é REST, sem admin esperando).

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
