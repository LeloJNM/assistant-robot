# Archive — versões antigas

Todo o trabalho anterior foi movido para cá em 2026-07-13: o projeto está sendo refeito do zero.
Nada nesta pasta é ativo — mantido só como referência histórica.

| Pasta / arquivo | O que era |
|---|---|
| `README_v2_firmware.md` | README raiz anterior — documentava o firmware v2 em detalhe (protocolo WS, pinout, etc.) |
| `IMPLEMENTATION_CHECKLIST.md` | Checklist de progresso da rodada de replanejamento anterior |
| `prd.md` | PRD/análise da rodada de replanejamento anterior |
| `robot_voice_assistant/` | Firmware v1 (DevKit + INMP441/MAX98357A, pré-Waveshare) |
| `robot_voice_assistant_v2/` | Firmware v2 — thin client WebSocket na Waveshare (Whisper + Kokoro local) |
| `robot_voice_assistant_v3/` | Cópia de trabalho anterior ao `v3REST/` (mesmos arquivos, `.ino` com outro nome) |
| `robot_voice_assistant_v4/` | Cópia de trabalho anterior ao `v3Realtime/` (mesmos arquivos, `.ino` com outro nome) |
| `v3REST/` | Firmware — Plano A (REST + SSE, LLM streaming + TTS por frase) |
| `v3Realtime/` | Firmware — Plano B (OpenAI Realtime API sobre WebSocket) |
| `server/` | Backend Python (greenfield, pipeline OpenAI: STT → LLM → TTS) |
