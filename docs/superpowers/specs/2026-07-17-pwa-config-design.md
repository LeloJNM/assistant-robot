# Design — PWA de configuração (checklist 1.6)

> Item 1.6 do `IMPLEMENTATION_CHECKLIST.md`. Herda as convenções das rodadas 1.3–1.5
> (contrato REST) e a filosofia MVP + dívida registrada do repo.

## Objetivo

Painel web (PWA instalável) para o admin único configurar os robôs na LAN:
login por senha, lista de devices, e editor de config por device
(voz / persona / volume / moderação). Servido pelo próprio servidor em `/app/`
(mesma origem, sem CORS).

## Restrições herdadas / decididas

- **Sem build step.** HTML/CSS/JS vanilla em `server/app/static/`, servido pelo
  `StaticFiles(html=True)` já montado no `/app` (checklist 1.5). Nenhuma dependência
  npm/framework.
- **Zero mudança em Python.** `main.py`/`config.py`/`router.py` já servem tudo. O
  único arquivo substituído é o `index.html` placeholder do 1.5.
- **Sem fontes/CDN externos.** O shell precisa funcionar offline (precache do SW) e
  sem dependência de rede — só stacks de fonte do sistema.
- **`archive/` é leitura.** Não tocado.

## Contrato REST consumido (conferido no código nesta rodada)

Mesma origem (`/app/…`).
- `POST /admin/login` body `{"password"}` → 200 `{"access_token","token_type":"bearer"}`;
  senha errada → 401.
- `GET /devices` (Bearer admin) → `[{"device_id","config": DeviceConfig}]`; sem token
  → 401; token de device → 403. **Nunca traz `secret`** (não existe no `DeviceSummary`).
- `GET /devices/{id}/config` (Bearer) → `DeviceConfig`.
- `PUT /devices/{id}/config` (Bearer) body = `DeviceConfigUpdate` **parcial** → 200 com o
  `DeviceConfig` mesclado. O PUT também faz push WS ao vivo.

`DeviceConfig = {volume:int(0..100), voice:str, persona:str, moderation_level:str,
vad:{silence_ms:int, threshold:int}}`. Só `volume` tem faixa validada no servidor.

## Decisões de produto (fechadas com o usuário nesta rodada)

1. **Token JWT em `localStorage`** (chave `robot_admin_token`). Persiste entre refresh e
   reinício — melhor UX p/ admin único na LAN. Trade-off consciente: exposto a roubo via
   XSS enquanto válido (TTL 7 dias). **Registrar como dívida** (prd.md §14), no mesmo
   espírito das dívidas MVP existentes (senha em texto, secret compartilhado).
2. **Service worker: precache do shell (cache-first) + network-only na API.** SW em
   `/app/sw.js` (escopo `/app/`). Precache: `/app/`, `index.html`, `styles.css`,
   `app.js`, `manifest.webmanifest`, ícones. `/admin/login`, `/devices`,
   `/devices/*/config` **sempre pela rede, nunca cacheadas** (POST/PUT saem cedo por
   método; os GET de API não estão sob `/app/`, então não são interceptados).
3. **Campos: dropdowns + "Outra…" na voz**, com validação-espelho dos tetos do firmware.
4. **VAD fora do editor** (escopo). O PUT continua aceitando `vad`; só não é exposto.

## Arquitetura de arquivos

```
server/app/static/
  index.html            app shell: 3 telas (login / lista / editor) num só documento
  styles.css            tokens de tema + layout
  app.js                store / api / views / render / PUT por diff
  manifest.webmanifest  PWA (scope /app/, start_url /app/, standalone)
  sw.js                 service worker (precache shell + network-only API)
  icons/icon-192.png
  icons/icon-512.png
  icons/icon-512-maskable.png
server/scripts/
  gen_pwa_icons.py      gera os PNGs só com stdlib (zlib+struct); sem PIL/deps novas
```

## Componentes do `app.js` (unidades isoladas, interface clara)

- **`store`** — token em `localStorage`; `get()/set(t)/clear()`.
- **`api`** — wrapper de `fetch` mesma-origem: injeta `Authorization: Bearer`, parseia
  JSON/erro, e em **401 → `logout()` + tela de login** (cobre o TTL vencido). Métodos:
  `login(password)`, `listDevices()`, `getConfig(id)`, `putConfig(id, partial)`.
- **`views`** — mostra uma `<section>` por vez (login | lista | editor); sem router.
- **login** → `api.login` → `store.set` → lista. 401 → erro visível "Senha incorreta".
- **lista** → `api.listDevices` → cartões (device_id em mono, badge de moderação, voz,
  medidor de volume). Nunca renderiza `secret`.
- **editor** → `api.getConfig(id)` (busca fresca) → popula form → salva enviando **só os
  campos alterados** (diff contra o snapshot carregado) via `api.putConfig` → usa o
  `DeviceConfig` mesclado da resposta para reidratar o form + toast de sucesso.

## Fluxo de dados

1. Boot: token presente → `api.listDevices()` valida de fato; 401 → limpa + login. Sem
   token → login.
2. Login → token → lista.
3. Card → editor → carrega config → edita → salva (diff PUT) → merged reflete na UI.

## Campos do editor (validação client = defesa em profundidade)

| campo | UI | validação client |
|---|---|---|
| volume | medidor/slider 0–100 | servidor já valida `ge=0/le=100` |
| voice | dropdown vozes comuns OpenAI + "Outra…" (texto) | ≤ 32 chars, não-vazio |
| moderation_level | dropdown kids/teen/adult/off | ≤ 16 chars |
| persona | textarea com contador vivo | ≤ 2000 chars, não-vazio |

Submit bloqueado + mensagem inline se estourar teto. Vozes comuns semeadas do catálogo
OpenAI (marin, alloy, ash, ballad, coral, echo, sage, shimmer, verse); "Outra…" abre um
campo de texto para vozes novas (o servidor aceita string livre).

## Service worker (detalhe)

- `install`: `caches.open('robot-pwa-v1')` + `addAll(SHELL)`; `skipWaiting()`.
- `activate`: apaga caches != `robot-pwa-v1`; `clients.claim()`.
- `fetch`: se `method !== 'GET'` → não intercepta (login/PUT vão à rede). Se o path é do
  shell ou está sob `/app/` → **cache-first** (`caches.match || fetch`). Caso contrário
  (GET de API) → não intercepta → rede. Bump de `robot-pwa-v1` troca o shell num deploy.

## Identidade visual

Direção: **painel de instrumento de um robô de oficina** — não admin genérico.

- **Tipografia (stack do sistema, sem CDN):** sans do sistema para rótulos humanos;
  **monospace do sistema (`ui-monospace`) para identidade de máquina** — device IDs,
  valores numéricos, contadores. O pareamento sans×mono é fundamentado: device IDs
  (`robot-382685`) são tokens de máquina; mostrá-los em mono liga a UI ao mundo do
  firmware/hardware. Personalidade vem de peso/tracking/caixa, não de fonte importada.
- **Cor:** acento **violeta-elétrico** (`#6D3BF5` claro / `#8B62FF` escuro) que ecoa o
  LED do device; superfícies neutras frias (não o cream+terracotta nem o preto+verde-ácido
  dos defaults de IA). Teal de sinal (`#12B3A6`/`#2DD4BF`) para o medidor de volume;
  vermelho (`#E5484D`) para erro/danger.
- **Elemento-assinatura:** um **medidor de nível segmentado (VU meter)** representando o
  volume — o traço mais característico do mundo do robô (voz). Aparece compacto no card e
  como o controle de volume no editor (range real por baixo, segmentos por cima; acessível).
  A boldness fica concentrada aqui; o resto é quieto e disciplinado.
- **Tema:** variáveis CSS + `@media (prefers-color-scheme)` **e** override `[data-theme]`;
  toggle manual persistido em `localStorage`. Requisito de verificação é o auto; o toggle
  é cortesia de baixo custo.
- **Motion:** discreto — transição suave entre telas, segmentos do medidor animam.
  `prefers-reduced-motion` respeitado.

## Copy (PT-BR, voz da interface)

Rótulos pelo que o admin controla ("Volume", "Voz", "Personalidade", "Moderação"), não
por como o sistema é feito. Ações dizem o que fazem: botão "Salvar" → toast "Salvo".
Erros explicam e não pedem desculpa ("Senha incorreta.", "Sem conexão com o servidor.").
Estado vazio da lista convida à ação ("Nenhum robô pareado ainda.").

## Tratamento de erros

- 401 em qualquer chamada → limpa token + volta ao login (com aviso se foi sessão expirada).
- Erro de rede → banner visível; nada de falha silenciosa.
- 403 (não deve ocorrer com admin) → mensagem genérica de permissão.

## Verificação (evidência real, não asserção — checklist e verification-before-completion)

Subir `uvicorn server.app.main:app` da raiz com `ADMIN_PASSWORD` setado e dirigir um
navegador de verdade:
1. Senha errada → erro visível; senha certa → entra e lista os devices reais do
   `devices.json` (confirmar que **nenhum `secret`** aparece na UI nem no Network tab).
2. Abrir um device, mudar moderação/voz, salvar → **200 no PUT** e o **GET seguinte reflete**.
3. Tema reagindo a `prefers-color-scheme`.
4. PWA: manifest sem erro e SW "activated" no DevTools → Application.

## Fora de escopo (registrar, não fazer)

- Buraco de validação server-side do `PUT` (`persona`/`voice`/`vad` sem teto no
  `models.py`; `http.getString()` aloca antes de validar) segue como **prd.md §14 item
  11**. A validação da PWA é UX, não substitui a do servidor.
- VAD no editor; contas multi-usuário (2.5); hash da senha de admin (§14 item 13).
