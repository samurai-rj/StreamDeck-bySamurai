# Stream Deck caseiro (celular Android + PC Windows)

> [!WARNING]
> **Projeto descontinuado.** O StreamDeck-bySamurai não recebe mais atualizações nem correções, e não há previsão de voltar.
> O código fica aqui só para consulta, do jeito que está. Para gravar clipes, limpar o microfone e cuidar do áudio do PC,
> use o **[Katana](https://github.com/samurai-rj/Katana)**, que é onde o desenvolvimento continua.

Transforma um celular Android velho num **console de controle** para o PC, pelo Wi-Fi, direto no navegador (sem instalar app no celular).

| Aba | O que faz |
|---|---|
| **MIX** | Volume e mudo de cada programa (jogo, Discord, Spotify…) e do microfone. Ordem fixa e canais fixáveis, para nunca mutar o app errado. |
| **DECK** | Botões de efeitos sonoros que tocam **no Discord e no jogo** (e no seu fone). Botão **REC**: grava um som do microfone, do celular ou os **últimos 10/30/60 s do PC** (replay) e vira botão novo. |
| **VOZ** | Efeitos de voz ao vivo (robô, grave, esquilo, demônio, rádio de polícia, eco), cada um com ajuste fino, e o botão **ESTOURAR** (voz saturada). |
| **PC** | CPU, GPU, RAM, temperaturas, consumo, **FPS / 1% low / frametime** do jogo. |
| **DISC** | Espelha a janela do **Discord** (no 2º monitor) na tela do celular, com toque e digitação. |

Roda escondido com um ícone perto do relógio do Windows, religa sozinho se cair e pode iniciar com o Windows.

---

## Como fica (prints reais, celular deitado)

**MIX**: um canal por programa, com ícone, volume e mudo
![Aba MIX](docs/mix.png)

**DECK**: efeitos sonoros, volume para o Discord e para o fone, botão REC
![Aba DECK](docs/deck.png)

**REC**: grava do replay do PC, do seu microfone ou do microfone do celular
![Gravar um som](docs/gravar.png)

**VOZ**: botão ESTOURAR, efeitos de voz, ajuste fino, ganho do mic e retorno
![Aba VOZ](docs/voz.png)

**PC**: CPU (temperatura via LibreHardwareMonitor), GPU NVIDIA e FPS (PresentMon)
![Aba PC](docs/pc.png)

**DISC**: Discord espelhado, com toque e teclado (borrado no print por privacidade)
![Aba DISC](docs/discord.png)

---

## Como funciona (resumo)

```
microfone real ─► efeitos de voz ─┐
                                  ├─► CABLE Input ══(VB-Cable)══► CABLE Output ─► Discord / jogo
efeitos sonoros ──────────────────┘
celular (Chrome) ◄══ Wi-Fi / HTTPS :8765 ══► servidor Python no PC
```

O deck pega o seu microfone, aplica os efeitos, mistura os sons e joga tudo num cabo de áudio virtual (VB-Cable). O Discord e os jogos escutam esse cabo como se fosse o microfone.
**Por isso o deck precisa estar rodando para o Discord/jogo ouvir sua voz.**

---

## Requisitos

- **Windows 10 ou 11** (64 bits)
- **Python 3.12 ou mais novo** (testado no 3.15), em https://www.python.org/downloads/
- **VB-Cable** (grátis), em https://vb-audio.com/Cable/
- Celular **Android com Chrome**, na **mesma rede Wi-Fi** do PC
- Opcionais:
  - **Placa NVIDIA**: dados da GPU (uso, temperatura, VRAM, consumo). Sem NVIDIA, essa parte fica vazia.
  - **LibreHardwareMonitor**: temperatura, clock e consumo do processador
  - **PresentMon**: FPS do jogo
  - **Discord no 2º monitor**: aba DISC

---

## Instalação passo a passo

### 1. Baixe o projeto
Botão verde **Code → Download ZIP** aqui no GitHub (ou `git clone`).
Extraia numa pasta simples, por exemplo **`C:\StreamDeck`**.

> Evite **Documentos**, **Área de Trabalho** e **Downloads**: se a *Proteção contra ransomware* (Acesso Controlado a Pastas) do Windows estiver ligada, ela impede o deck de salvar arquivos lá.

### 2. Instale o VB-Cable
1. Baixe em https://vb-audio.com/Cable/ e extraia o zip.
2. Clique com o botão direito em **`VBCABLE_Setup_x64.exe`** e escolha **Executar como administrador**, depois **Install Driver**.
3. **Reinicie o PC.**

### 3. Instale o Python
No instalador, **marque "Add python.exe to PATH"** na primeira tela, depois *Install Now*.

### 4. Rode o instalador do deck
Dê dois cliques em **`instalar.bat`**. Ele:
1. cria um ambiente Python isolado (pasta `.venv`);
2. instala as bibliotecas (`requirements.txt`);
3. confere se o VB-Cable está instalado e pergunta **qual é o seu microfone de verdade**.

> Trocou de microfone depois? Rode `.venv\Scripts\python.exe server\escolher_mic.py`.

### 5. Configure o som do Windows e do Discord
1. **Windows**: *Configurações → Sistema → Som → Entrada*, escolha **CABLE Output** como dispositivo padrão.
   Assim **todo** programa (Discord, jogo, FiveM…) ouve a voz com efeitos e os sons do deck.
2. **Discord**: *Configurações → Voz e Vídeo → Dispositivo de entrada*, escolha **CABLE Output** (ou "Padrão").
3. Se os efeitos sonoros chegarem cortados no Discord, desligue a **Supressão de ruído (Krisp)** dele: ela pode confundir os sons com barulho.

> O deck captura do microfone escolhido no passo 4, **nunca** do CABLE. Por isso dá para deixar o CABLE como padrão sem eco.

### 6. Inicie o deck
Dê dois cliques em **`Iniciar Stream Deck.bat`**.
- Aparece um **ícone perto do relógio** (pode estar escondido na setinha **^**).
- Na primeira vez, o Windows pergunta sobre o **Firewall**: permita em **Redes privadas**.
- Clique duas vezes no ícone para ver o **QR Code**.
- No menu do ícone (botão direito), ligue **Iniciar com o Windows** se quiser.

### 7. Conecte o celular
1. Leia o QR Code com a câmera do celular (ou digite o endereço `https://IP-DO-PC:8765` no Chrome).
2. O Chrome avisa **"Sua conexão não é particular"**. É esperado: o certificado é gerado no seu próprio PC. Toque em **Avançado → Ir para … (não seguro)**.
3. No menu do Chrome (⋮), toque em **Adicionar à tela inicial**. O deck abre em tela cheia, como um app.
4. Use o celular **deitado** (paisagem): o layout foi feito para essa posição.

> O PC precisa estar em **rede privada** (*Configurações → Rede → Wi-Fi → Perfil de rede: Privada*), senão o firewall bloqueia o celular.

---

## Opcionais

### Temperatura do processador (LibreHardwareMonitor)
1. Baixe em https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases e extraia **dentro da pasta `tools\`** do deck.
2. Abra o `tools\LibreHardwareMonitor.exe` **como administrador** (sem admin ele não lê a temperatura).
   O `LibreHardwareMonitor.config` que já vem em `tools\` liga o *Remote Web Server* na porta **8085**, que é de onde o deck lê os sensores.
3. Para abrir sozinho: no LibreHardwareMonitor, *Options → **Run On Windows Startup***.

### FPS do jogo (PresentMon)
1. Baixe o **`PresentMon-x.y.z-x64.exe`** (versão de linha de comando) em https://github.com/GameTechDev/PresentMon/releases e coloque em **`tools\`**.
2. Rode **`liberar-fps.bat`** uma vez (pede administrador). Ele coloca o seu usuário no grupo *Usuários de log de desempenho*, então o deck lê o FPS **sem** rodar como admin.
3. **Saia e entre de novo no Windows** (ou reinicie).

O FPS mostrado é sempre o do **programa em primeiro plano**.

### Espelho do Discord (aba DISC)
- Deixe o Discord aberto **num monitor** (de preferência o 2º), **sem minimizar**. Pode ficar atrás de outras janelas.
- Toque e digitação vão para o Discord **sem roubar o foco do jogo**.

---

## Uso rápido

- **Sons novos**: jogue arquivos `.wav`, `.mp3`, `.ogg` ou `.flac` na pasta `sounds\` (aparecem sozinhos) ou use o botão **REC** na aba DECK. Toque e segure um botão para renomear, trocar a cor ou remover.
- **Mixer**: toque e segure o nome de um canal para **fixar** ou mudar a posição.
- **Voz**: o slider **AJUSTE** muda a intensidade do efeito escolhido. **ESTOURAR** funciona enquanto você segura.
- **Ícone da bandeja**: Mostrar QR, Abrir no PC, Ver log, Reiniciar servidor, Iniciar com o Windows, Sair.
- **Sem bandeja (debug)**: `Stream Deck (modo janela).bat` abre o servidor numa janela preta, com o log na tela.

---

## Estrutura

```
instalar.bat                 instalação (venv + bibliotecas + microfone)
Iniciar Stream Deck.bat      abre o deck escondido (ícone na bandeja)
Stream Deck (modo janela).bat  servidor com janela, para ver erros
liberar-fps.bat              permissão do FPS sem admin (opcional)
requirements.txt
server/
  main.py          servidor web (HTTPS :8765 p/ celular, HTTP :8766 só no PC)
  tray.py          ícone da bandeja, religa o servidor se cair
  audio.py         mixer de volumes (Windows Core Audio / pycaw)
  engine.py        motor de áudio: mic → efeitos → VB-Cable
  voicefx.py       efeitos de voz e "estourar"
  sounds.py        biblioteca de efeitos sonoros
  recorder.py      gravação (mic, celular, replay do PC)
  replay_capture.py  captura contínua do som do PC (últimos 60 s)
  telemetry.py     CPU/GPU/RAM + LibreHardwareMonitor
  fps.py           FPS via PresentMon
  mirror.py        espelho e toque da janela do Discord
  certs.py         certificado HTTPS autoassinado (gerado na 1ª vez)
  escolher_mic.py  assistente de microfone
web/               app do celular (HTML/CSS/JS puro)
docs/              prints usados neste README
sounds/            efeitos sonoros
tools/             LibreHardwareMonitor e PresentMon (você baixa)
```

Criados na primeira execução (não vão para o Git): `config.json`, `certs/`, `logs/`, `recordings/`.

### config.json (principais opções)
| Chave | Padrão | O que é |
|---|---|---|
| `engine.mic_device` | `""` | Nome (ou parte do nome) do microfone físico. Vazio usa o padrão do Windows, mas **não pode** ser o CABLE. |
| `engine.cable_device` | `"CABLE Input"` | Saída que vai para o Discord. |
| `engine.monitor_device` | `""` | Onde **você** ouve os sons. Vazio usa a saída padrão. |
| `engine.mic_gain` | `1.0` | Ganho do microfone. |
| `soundboard.gain_cable` / `gain_monitor` | `0.8` / `0.6` | Volume dos sons para o Discord / no seu fone. |

Edite com o deck **fechado** (ele regrava o arquivo).

---

## Problemas comuns

| Sintoma | Solução |
|---|---|
| Celular não abre a página | Mesma Wi-Fi? Rede do PC como **Privada**? Firewall liberado para o Python? Use o endereço do QR Code (o IP pode mudar; o QR sempre mostra o atual). |
| "Sua conexão não é particular" | Normal, veja o passo 7. |
| Discord/jogo não ouve minha voz | O deck está rodando? O dispositivo de entrada é **CABLE Output**? Krisp desligado? |
| Ouço eco / microfonia | `engine.mic_device` está apontando para o CABLE. Rode `escolher_mic.py` e escolha o microfone real. |
| Erro "dispositivo 'CABLE Input' não encontrado" | VB-Cable não instalado, ou PC não reiniciado depois de instalar. |
| Aba PC: temperatura da CPU vazia | O LibreHardwareMonitor está aberto **como admin** e com o Remote Web Server (porta 8085) ligado? |
| Aba PC: FPS "SEM PERMISSÃO" | Rode `liberar-fps.bat` e saia/entre no Windows. |
| Aba PC: "FPS DESLIGADO" | Falta o `PresentMon-*.exe` em `tools\`. |
| Aba DISC preta | Discord minimizado. Deixe aberto em algum monitor. |
| Botão novo não aparece no celular | O app se atualiza sozinho em alguns segundos; se não, feche e abra de novo. |
| Deck caiu / comportamento estranho | Menu do ícone → **Ver log** (`logs\servidor.log`). Quedas ficam em `quedas.log`. |

---

## Segurança

- O deck **não tem senha**: qualquer aparelho **na mesma rede** que souber o endereço consegue controlá-lo. Use em casa, não em Wi-Fi pública.
- O certificado HTTPS é criado no seu PC (`certs/`). **Não publique essa pasta.** O `.gitignore` já a deixa de fora.
- Nada sai da sua rede: o servidor não conversa com a internet.

---

## Créditos

Feito com [aiohttp](https://github.com/aio-libs/aiohttp), [pycaw](https://github.com/AndreMiras/pycaw), [sounddevice](https://python-sounddevice.readthedocs.io/), [SoundCard](https://github.com/bastibe/SoundCard), [pystray](https://github.com/moses-palmer/pystray), [VB-Cable](https://vb-audio.com/Cable/), [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) e [PresentMon](https://github.com/GameTechDev/PresentMon).
