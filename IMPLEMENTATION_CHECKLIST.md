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

- [ ] **0.5 Firmware `robot_voice_assistant_v5/`** — portar drivers de HW
      (`I2C_Driver`, `TCA9555*`, `es7210`, `es8311`) e pinagem confirmada de
      `archive/robot_voice_assistant_v2/robot_voice_assistant_v2.ino` (I2C 10/11, I2S
      12/13/14/16/15, PA EXIO8, LEDs GPIO38×5); reimplementar setup/loop, config NVS,
      `robot-XXXXXX`, `POST /auth/device`, fetch/push de config.
      Verificação: leitura de código / revisão manual (sem toolchain ainda nesta etapa).

- [ ] **0.6 Compilar firmware** — `arduino-cli` com ESP32 core 3.x, PSRAM OPI, partição Huge APP.
      Verificação: `arduino-cli compile` sem erros.

- [ ] **0.7 Flash + ciclo de voz ponta-a-ponta na placa real** — mic → servidor → alto-falante.
      Verificação: teste manual com a placa física, monitor serial sem erros fatais.

## Fase 1 — Plano de controle (coração do PRD)

- [ ] **1.1 Firmware: estado `PROVISIONING`** — SoftAP `Robot-XXXXXX` + `DNSServer` (captive
      portal) + `WebServer` mínimo servindo página de setup (scan de redes, senha, URL do
      servidor). Gatilhos: NVS sem `wifiSsid`; N falhas de boot; long-press dedicado (estende o
      padrão de ISR do botão BOOT já existente no v4 arquivado, hoje só usado para deep sleep).
      Verificação: device novo sem NVS sobe AP visível; celular conecta e vê a página.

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
- [ ] 2.2 Upload streamado (chunks) + TTS streamado — redução de latência.
- [ ] 2.3 `DeviceStore` de produção (SQLite/Postgres) substituindo `JSONDeviceStore`.
- [ ] 2.4 App nativo + BLE provisioning; barge-in; monitor de bateria (🔁 resolver GPIO do
      BAT_ADC quando o datasheet voltar).
- [ ] 2.5 Contas de usuário (multi-tenant) substituindo senha admin única.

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
