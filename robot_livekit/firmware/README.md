# Firmware do robô com LiveKit (item 2.8)

Substitui o v5 na placa Waveshare ESP32-S3-AUDIO-Board. O botão abre uma conversa em uma sala
do LiveKit; o agente (`../agent`) escuta e responde. **Compila, mas ainda não rodou na placa.**

Parte do exemplo `custom_hardware` do `livekit/client-sdk-esp32` 0.3.13, sem a PMU.

## Compilar

Só precisa do Docker. Nada do ESP-IDF é instalado no PC. No Git Bash:

```bash
cp sdkconfig.local.example sdkconfig.local   # preencha Wi-Fi, servidor e segredo
./compilar.sh          # gera saida/
./compilar.sh testes   # testes da lógica, no PC
```

A imagem `espressif/idf:v5.5.7` ocupa 13 GB. O `sdkconfig.local` e a pasta `saida/` guardam a
senha do Wi-Fi e ficam fora do git.

## Como funciona

| Botão | Efeito |
|---|---|
| BOOT, externo do IO3 ou KEY2 | começa a conversa; de novo, encerra |
| KEY2 segurada ao ligar | modo de diagnóstico |

| Olhos | Estado |
|---|---|
| respiram devagar | parado, esperando o botão |
| piscam devagar | conectando ou reconectando |
| acesos | ouvindo |
| piscam rápido | pensando |
| piscada dupla de tempos em tempos | falando |
| três piscadas curtas | erro; aperte de novo |

Opções em `main/Kconfig.projbuild`, todas ajustáveis no `sdkconfig.local`. As principais:

- `CONFIG_ROBO_FECHAR_MICROFONE=y`: fecha o microfone enquanto o robô fala, e por mais 0,5 s.
  Não dá para interromper por voz com ela ligada, só pelo botão.
- `CONFIG_ROBO_SLOT_MIC` e `CONFIG_ROBO_SLOT_REFERENCIA`: de onde vêm o microfone e o retorno
  do alto-falante.
- `CONFIG_ROBO_GANHO_REFERENCIA`: ganho desse retorno.

Fora desta versão, e presentes no v5: portal de Wi-Fi pelo celular, busca do servidor na rede,
teclas de volume, deep sleep e LEDs internos. O volume vem do painel a cada conversa.

## Roteiro de teste na placa

### 1. Preparar o PC

Troque `192.168.0.10` pelo IP do PC na rede local, e libere as portas no firewall do Windows
(TCP 7880, 7881 e 8000; UDP 7882).

```powershell
docker run --rm -p 7880:7880 -p 7881:7881 -p 7882:7882/udp livekit/livekit-server:v1.14.1 --dev --bind 0.0.0.0 --node-ip 192.168.0.10
```

No `server/.env`: `LIVEKIT_URL=ws://192.168.0.10:7880`, `LIVEKIT_API_KEY=devkey`,
`LIVEKIT_API_SECRET=secret` e um `AGENT_SECRET` qualquer. No `agent/.env`: os mesmos três,
`OPCAO_DE_VOZ`, `PAINEL_URL=http://127.0.0.1:8000` e `PAINEL_SEGREDO` igual ao `AGENT_SECRET`.
Suba o servidor com `--host 0.0.0.0` e o agente com `python atender.py dev`.

`devkey` e `secret` são chaves públicas de desenvolvimento: use só na rede de casa.

### 2. Gravar

```powershell
py -m pip install esptool
cd robot_livekit\firmware\saida
py -m esptool --chip esp32s3 -p COMx write-flash 0x0 bootloader.bin 0x8000 partition-table.bin 0x10000 robo_livekit.bin
```

Não use `erase-flash`: a configuração do v5 fica guardada na placa. Para ver as mensagens:
`py -m serial.tools.miniterm COMx 115200`.

### 3. Observar

| Teste | Certo | Se der errado |
|---|---|---|
| **Diagnóstico:** segure KEY2, aperte RESET e leia a tabela | posição 1 (MIC3) quieta no silêncio e bem mais alta com o tom, sem passar de -3 dB; posições 0 e 2 reagem à sua voz | outra posição se comporta assim: ajuste os `SLOT`. Perto de 0 dB: baixe o ganho da referência. Abaixo de -50 dB com o tom: aumente |
| **Ligar:** RESET normal | olhos respirando; "Pronto" no monitor | olhos piscando devagar: Wi-Fi ou senha |
| **Conversar:** botão, e "quanto é sete vezes oito?" | olhos acesos, rápidos, piscada dupla; responde com uma dica | três piscadas: veja no monitor qual endereço falhou |
| **Eco:** peça uma explicação longa e fique calado | fala até o fim sozinho | ele se interrompe ou responde a si mesmo: ligue `FECHAR_MICROFONE` |
| **Interromper:** fale por cima | cala em cerca de 1 s | confira o ganho da referência |
| **Reconectar:** desligue o Wi-Fi do roteador por 5 s | olhos piscam devagar e a conversa volta | anote o motivo que aparece no monitor |
| **Encerrar na queda:** aperte o botão com o Wi-Fi desligado e religue | fica parado; `Sala: Connected` não aparece de novo | não use com crianças até corrigir |
| **Fim:** 60 s calado | olhos voltam a respirar, sem piscadas de erro | |
| **Privacidade:** diga nome, idade e escola com uma pergunta | só a pergunta aparece no "Resumo da turma" | não use com crianças; guarde a frase usada |
| **Resistência:** 10 min de conversa | sem travar nem reiniciar | copie o monitor desde o último "Sala:" |

### 4. Voltar para o v5

Na raiz do repositório:

```powershell
arduino-cli compile --clean --fqbn esp32:esp32:esp32s3:PSRAM=opi,PartitionScheme=huge_app,CDCOnBoot=cdc robot_voice_assistant_v5
arduino-cli upload -p COMx --fqbn esp32:esp32:esp32s3:PSRAM=opi,PartitionScheme=huge_app,CDCOnBoot=cdc robot_voice_assistant_v5
```

O Wi-Fi, o servidor e o volume que o v5 tinha devem continuar lá: as duas versões usam o mesmo
espaço de configuração, com nomes diferentes.
