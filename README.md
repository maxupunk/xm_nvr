# XM NVR

<img src="custom_components/xm_nvr/brand/icon.png" alt="Ícone do XM NVR" width="96">

Integração do Home Assistant que recebe, em tempo real, as **detecções nativas** de gravadores
Xiongmai/XMEye (protocolo DVRIP, porta 34567). A análise é feita pelo NVR e pelas câmeras: não há
vídeo decodificado nem IA rodando no servidor do Home Assistant.

## O que ela cria

- Um dispositivo do NVR, com o sensor **Conexão**.
- Um dispositivo por canal, com um sensor para cada detecção que o canal informa suportar:
  **Movimento**, **Pessoa**, **Rosto** e **Veículo**.
- Um **Alto-falante** em cada câmera que aceita voz, e **Todas as câmeras** no dispositivo do NVR.

Os sensores ficam indisponíveis se a conexão cair e voltam sozinhos quando ela é restabelecida.

> **O NVR detecta que existe um rosto, mas não diz de quem é.** Para saber quem é, use o blueprint
> abaixo com o [HA Vision](../ha-vision/README.md).

## Instalação

Pelo HACS: **⋮ > Repositórios personalizados**, adicione `https://github.com/maxupunk/xm_nvr` como
**Integração**, baixe e reinicie o Home Assistant. Ou copie `custom_components/xm_nvr` para
`config/custom_components/` e reinicie.

Depois:

1. No NVR, crie um usuário só para o Home Assistant.
2. Em **Configurações > Dispositivos e serviços > Adicionar integração**, procure **XM NVR**.

A integração só altera a configuração do NVR quando você muda o **Volume da câmera**. Sensibilidade, áreas e ativação das detecções continuam no NVR: um sensor
cuja detecção está desligada no NVR fica sempre em "não detectado".

## Login único com o HA Vision

O HA Vision usa o usuário e a senha desta integração nas câmeras do mesmo gravador. Ao mudar a senha no
NVR, atualize só aqui, em **Reconfigurar**. O usuário precisa ter permissão de visualização ao vivo.

## Falar pelas câmeras

Cada alto-falante é um reprodutor de mídia comum: aceita voz (TTS), áudios da biblioteca de mídia e
URLs, com volume próprio.

```yaml
action: tts.speak
target:
  entity_id: tts.google_translate_pt_br
data:
  media_player_entity_id: media_player.nvr_recepcao_speaker
  message: Bem-vindo! Já vamos atender você.
```

- O usuário do NVR precisa de permissão de voz (intercomunicador).
- A qualidade é de telefone (8 kHz, mono): ideal para avisos, não para música.
- As câmeras falam uma de cada vez. Para o mesmo aviso em todas, use **Todas as câmeras**.
- O áudio é reforçado para perto do máximo sem distorcer; o volume vale a partir da próxima reprodução.
- **Volume da câmera** ajusta o alto-falante na própria câmera. Só aparece se o NVR informar esse valor.
- Só aparecem as câmeras que informam ao NVR suportar voz.

## Ouvir pelas câmeras

A ação **Ouvir a câmera** (`xm_nvr.listen`) toca um sinal, ouve até a pessoa parar de falar e devolve o
que foi dito, usando o serviço de fala (STT) que você escolher, local ou na nuvem.

```yaml
action: xm_nvr.listen
target:
  entity_id: media_player.nvr_recepcao_speaker
data:
  duration: 8  # tempo máximo
  stt_entity_id: stt.faster_whisper
response_variable: escuta
```

- O texto fica em `escuta['media_player.nvr_recepcao_speaker'].text`.
- Só ouve quando a ação é chamada, e a gravação nunca é guardada.
- O microfone precisa estar ligado na câmera, e o usuário do NVR, ter visualização ao vivo.
- Se ninguém falar, o texto volta vazio e nada é enviado para a transcrição.
- O microfone também capta o alto-falante: espere a câmera terminar um aviso antes de chamar a ação.

## Comando de voz pela câmera

O blueprint **Comando de voz pela câmera** (`blueprints/automation/xm_nvr/comando_por_voz.yaml`) atende
quem o [HA Vision](https://github.com/maxupunk/ha-vision) conhece:

1. A pessoa olha para a câmera por cerca de 1 segundo, com **Detectar olhar** ligado no HA Vision.
2. A câmera reconhece quem é, abre o microfone e toca um sinal: pode falar.
3. A pessoa diz o comando: **"Acenda a luz da sala"** ou **"Master, acenda a luz da sala"**. O nome só é
   obrigatório em frases que não começam com um comando claro; a lista é configurável.
4. A câmera executa e responde. Se não entender, ou se ouvir só o nome, toca o sinal e ouve mais uma
   vez.
5. Se o sinal tocou por engano, basta dizer **"Não estou falando com você"**. A foto do momento fica
   guardada no HA Vision, junto com exemplos de olhares certos, para ajustar a detecção. Requer o HA
   Vision 0.6.

> **Uma foto pode enganar o reconhecimento de rosto.** Por isso só valem os assuntos permitidos (de
> fábrica, luzes e perguntas), e portas, fechaduras e alarmes ficam bloqueados. Libere ao Assist apenas
> o que você aceita controlar assim.

## Luz por presença

O blueprint **Luz por presença** (`blueprints/automation/xm_nvr/luz_por_presenca.yaml`) apaga a luz
quando o ambiente fica vazio e, opcionalmente, acende quando alguém aparece. Aceita qualquer sensor de
presença e condições extras, como acender só à noite. Crie uma automação por ambiente.

## Identificar quem apareceu

Copie `blueprints/automation/xm_nvr` para `config/blueprints/automation/` e crie uma automação com
**XM NVR - Identificar quem apareceu**. Quando o NVR vê alguém, o HA Vision analisa a câmera por
alguns segundos e a automação segue um de três caminhos: pessoa conhecida, desconhecida ou sem rosto
visível. As ações podem usar `{{ pessoa }}` e `{{ confianca }}`.

Funciona com a detecção contínua do HA Vision desligada, o que poupa CPU e GPU em câmeras de pouco
movimento.

## Eventos ainda não mapeados

`VideoMotion` e `appEventHumanDetectAlarm` foram confirmados em um NBD80N32RA-KL. Os nomes dos
eventos de rosto e de veículo vêm do aplicativo oficial e ainda não foram vistos ao vivo. Se um
desses sensores não reagir, baixe o **diagnóstico** da integração e veja `unknown_events`: basta
incluir o nome em `EVENT_KINDS` (`dvrip/models.py`).

## Desenvolvimento

`dvrip/` é o cliente do protocolo e não depende do Home Assistant; o restante apenas o adapta.

```bash
docker build -t xm-nvr-test -f Dockerfile.test .
docker run --rm -v "$PWD:/app:ro" xm-nvr-test
```
