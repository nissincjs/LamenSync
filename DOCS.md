# LamenSync 🍜 — Documentação Completa

**Rápido. Fiel. Instantâneo.**

LamenSync é uma ferramenta para espelhar canais do Telegram. Copia mensagens, mídias e menus de um canal de origem para um canal de destino automaticamente, com download resumível, thumbnails automáticas e interface de terminal completa.

---

## Índice

1. [Visão Geral](#1-visão-geral)
2. [Arquitetura do Projeto](#2-arquitetura-do-projeto)
3. [Instalação](#3-instalação)
4. [Uso — Linha de Comando (CLI)](#4-uso--linha-de-comando)
5. [Uso — Interface Gráfica (GUI)](#5-uso--interface-gráfica)
6. [Referência de Módulos](#6-referência-de-módulos)
7. [Funcionalidades Avançadas](#7-funcionalidades-avançadas)
8. [Configuração Avançada](#8-configuração-avançada)
9. [Solução de Problemas](#9-solução-de-problemas)
10. [Desenvolvimento](#10-desenvolvimento)

---

## 1. Visão Geral

### O que é o LamenSync?

LamenSync é um clonador/espelhador de canais do Telegram escrito em Python. Ele se conecta à API do Telegram via [Telethon](https://github.com/LonamiWebs/Telethon) e copia todas as mensagens (texto, fotos, vídeos, áudios, documentos, stickers) de um canal de origem para um canal de destino.

### Funcionalidades principais

- **Cópia completa** — texto, fotos, vídeos, áudios, documentos, stickers e menus
- **Download resumível** — se a conexão cair, retoma o download de onde parou
- **Thumbnails automáticas** — gera thumb via ffmpeg para vídeos sem thumbnail nativa
- **Streaming** — vídeos são enviados com suporte a streaming (assistir sem baixar)
- **Delays inteligentes** — 2s para texto, 3s para mídia (zero FloodWait)
- **Retomada de sessão** — estado salvo após cada mensagem, retoma exatamente de onde parou
- **Ctrl+C seguro** — interrompe graciosamente, limpa o terminal, salva progresso
- **Interface colorida** — barra de progresso, ETA, contadores, cores
- **GUI opcional** — interface gráfica com PyQt6, tema escuro, exportação CSV

### Limitações

- Requer que o canal de origem tenha "Restringir salvamento de conteúdo" **desativado**
- Canais com proteção de conteúdo ativada exigem download local antes do reenvio
- Velocidade limitada pelo rate limiting do Telegram (~20 msg/min)

---

## 2. Arquitetura do Projeto

```
LamenSync/
├── lamensync.py              # Script principal (CLI)
├── requirements.txt          # Dependências Python
├── config.json               # Credenciais do Telegram (auto-gerado)
├── resume_state.json         # Estado de retomada (auto-gerado)
├── erros.log                 # Log de erros (auto-gerado)
├── temp_media/               # Diretório temporário de mídias
├── lamensync_core/           # Módulos principais
│   ├── __init__.py
│   ├── config.py             # Configurações, delays, credenciais
│   ├── cloner.py             # Download resumível, thumbnails, retry
│   ├── content_handler.py    # Seleção de conteúdo, criação de canal
│   ├── client_manager.py     # Reconexão, sessão, proteção
│   ├── progress_renderer.py  # Barra de progresso, callbacks
│   ├── state_manager.py      # Save/load/delete de estado
│   ├── time_estimator.py     # Estimativa de tempo restante
│   ├── ui_helpers.py         # Cores, header, terminal
│   └── menu_finder.py        # Detecção de menu do canal
└── gui/                      # Interface gráfica (opcional)
    ├── main_window.py        # Janela principal PyQt6
    ├── clonador_gui.py       # Lógica de clonagem para GUI
    ├── theme_manager.py      # Temas da interface
    ├── components/
    │   └── progress_bar.py   # Barra de progresso da GUI
    └── views/
        └── history_view.py   # Histórico de clonagens
```

### Fluxo de execução

1. **Bootstrap** — `lamensync.py` verifica/ativa `.venv`, instala dependências
2. **Conexão** — Autentica no Telegram via Telethon (`session_name.session`)
3. **Configuração** — Pede ID do canal de origem, seleção de conteúdo, destino
4. **Verificação** — Checa proteção de conteúdo (`GetFullChannelRequest`)
5. **Clonagem** — Loop principal:
   - Busca mensagens em lotes de 100 (`iter_messages`)
   - Para cada mensagem: detecta tipo → baixa (se necessário) → envia → salva estado
   - Barra de progresso atualiza a cada 5 msgs ou 0.25s
6. **Finalização** — Limpa temp, deleta estado, exibe resumo

---

## 3. Instalação

### Pré-requisitos

- Python 3.8 ou superior
- Conta no Telegram
- API ID e API Hash (obtidos em [my.telegram.org](https://my.telegram.org/))

### Passo a passo

```bash
# 1. Clone o repositório
git clone https://github.com/nissincjs/LamenSync.git
cd LamenSync

# 2. Instale as dependências
pip install -r requirements.txt
```

### Dependências

| Pacote | Versão | Uso |
|--------|--------|-----|
| telethon | 1.27.0 | API do Telegram |
| colorama | 0.4.6 | Cores no terminal |
| tqdm | 4.65.0 | Barras de progresso |

### Credenciais do Telegram

1. Acesse [https://my.telegram.org/](https://my.telegram.org/)
2. Faça login com seu número de telefone
3. Vá em **API development tools**
4. Crie um novo aplicativo (nome livre, ex: "LamenSync")
5. Copie o `api_id` (número) e `api_hash` (string)

Na primeira execução, o LamenSync pede essas credenciais e as salva em `config.json`.

---

## 4. Uso — Linha de Comando (CLI)

### Execução básica

```bash
python lamensync.py
```

### Fluxo interativo

1. **Header** — Exibe o banner LamenSync com cores laranja
2. **Credenciais** — Na primeira execução, pede API ID e API Hash
3. **Conexão** — Autentica no Telegram (código enviado via app)
4. **Chat de origem** — Digite o ID numérico do canal (ex: `-1001234567890`)
5. **Tópico** — Opcional, para grupos com tópicos
6. **Conteúdo** — Selecione o que copiar:
   ```
   1 - Tudo (texto, imagens, vídeos, áudios, documentos, stickers)
   2 - Apenas imagens
   3 - Apenas vídeos
   4 - Apenas áudios
   5 - Apenas documentos
   6 - Apenas texto
   7 - Apenas stickers
   ```
7. **Destino** — Criar novo canal ou usar existente
8. **Clonagem** — Barra de progresso com:
   - Total processado (X/Y)
   - Clonados (C:), Ignorados (I:), Erros (E:)
   - Velocidade (msg/s)
   - ETA (tempo estimado)
9. **Download** — Durante downloads grandes, mostra:
   ```
   [Msg 15/200][Download] 32.5MB / 58.4MB (55.7%) @ 5.81 Mbps
   ```

### Atalhos

| Tecla | Ação |
|-------|------|
| Ctrl+C | Interrompe graciosamente, salva progresso |

### Retomada

Se o script for interrompido (Ctrl+C, queda de rede, FloodWait), execute novamente:

```
=== ESTADO SALVO ENCONTRADO ===
Canal de origem: -1001967325997
Última mensagem processada: 42
Total processado: 42 mensagens
Clonadas: 40 | Ignoradas: 1 | Erros: 1
==============================

Deseja retomar a clonagem de onde parou?
1 - Sim, retomar
2 - Não, começar nova clonagem
```

---

## 5. Uso — Interface Gráfica (GUI)

### Como iniciar

```bash
python -m gui.main_window
```

### Elementos da interface

- **Campo "Canal de origem"** — ID numérico do canal
- **Campo "Canal de destino"** — ID do canal (opcional, senão cria automaticamente)
- **Botão "Iniciar Clonagem"** — Inicia o processo em thread separada
- **Barra de progresso** — Atualização em tempo real com porcentagem e status
- **Histórico** — Lista de clonagens anteriores com data, origem, destino, status
- **Exportação CSV** — Salva histórico para análise

### Temas

A GUI usa `qt-material` com tema `dark_teal.xml` por padrão, customizável via `theme_manager.py`.

---

## 6. Referência de Módulos

### `lamensync_core/config.py`

**Configurações centrais do projeto.**

```python
TEMP_DIR = "temp_media"          # Diretório temporário para mídias
RESUME_FILE = "resume_state.json" # Arquivo de estado para retomada

MESSAGE_DELAY_TEXT  = 2.0  # Delay entre mensagens de texto (segundos)
MESSAGE_DELAY_MEDIA = 3.0  # Delay entre mensagens com mídia (segundos)
BATCH_SIZE          = 100  # Mensagens por lote
BATCH_DELAY         = 0.3  # Pausa entre lotes (segundos)
RECONNECT_EVERY_N   = 500  # Reconectar a cada N mensagens

PROGRESS_UPDATE_EVERY_MSGS = 5     # Atualizar barra a cada N msgs
PROGRESS_UPDATE_EVERY_SECS = 0.25  # Ou a cada N segundos
```

**Variáveis de ambiente** — Todas as constantes podem ser sobrescritas:
```bash
MESSAGE_DELAY_MEDIA=5.0 BATCH_SIZE=50 python lamensync.py
```

**`get_api_credentials()`** — Busca credenciais de:
1. Variáveis de ambiente (`TELEGRAM_API_ID`, `TELEGRAM_API_HASH`)
2. Arquivo `config.json`
3. Input interativo do usuário (e salva em `config.json`)

---

### `lamensync_core/cloner.py`

**Funções principais de download/upload.**

#### `clean_temp_dir()`
Limpa o diretório `temp_media/` removendo todos os arquivos.

#### `get_messages_safely(client, origin_chat, topic_id, last_id, limit)`
Busca mensagens em lotes com retry automático (3 tentativas, backoff exponencial).

#### `send_with_retries(send_callable, max_tries=3)`
Envia mensagens com retry automático. Trata `FloodWaitError` (espera o tempo que o servidor mandar).

#### `download_media_resumable(client, message_id, media_attr, progress_callback=None)`
**Download com resume automático.** Nomeia o arquivo como `msg_{id}_{nome_original}.mp4`. Se o arquivo já existir parcialmente no disco, usa `iter_download(offset=...)` para continuar de onde parou.

- **Resume:** Abre o arquivo em modo `ab` (append binary), calcula `offset` pelo tamanho atual
- **Nome original:** Preserva `file_name` do Telegram para manter a extensão correta
- **Fallback de extensão:** Se não houver nome original, deriva de `mime_type` (ex: `video/mp4` → `.mp4`)

#### `extract_telegram_thumb(client, message_id, video_attr)`
Tenta extrair a thumbnail nativa do vídeo em 3 estratégias:
1. `PhotoSize` com `type='m'` (320px) — download via API
2. `PhotoStrippedSize.bytes` — bytes JPEG em memória (>500 bytes)
3. Qualquer thumb com `location` — download via API

Retorna `None` se nenhuma funcionar (comum em canais protegidos).

#### `generate_video_thumbnail(video_path, message_id)`
Gera thumbnail via ffmpeg como fallback:
1. Tenta extrair keyframe em 0s, 1s, 5s (input seeking)
2. Se todas falharem, gera placeholder preto 320x180 (sempre funciona)
3. Tempo típico: ~100ms

---

### `lamensync_core/content_handler.py`

#### `get_chat_input()`
Solicita ID do chat de origem e opcionalmente ID do tópico.

#### `create_destination_channel(client, origin_chat_id, topic_id=None)`
Cria automaticamente um canal de destino com nome baseado no canal original.

#### `select_content_type()`
Menu interativo para selecionar tipos de conteúdo a clonar (7 opções).

---

### `lamensync_core/client_manager.py`

#### `safe_reconnect(client, max_attempts=3)`
Reconecta o cliente Telegram com backoff exponencial (máx 30s).

#### `delete_session_files(session_name)`
Remove arquivos `.session` e `.session-journal`.

#### `is_content_protected(client, origin_chat_id)`
Verifica se o canal tem proteção de conteúdo ativada via `GetFullChannelRequest`.

---

### `lamensync_core/progress_renderer.py`

#### `render_progress(scanned, total, cloned, ignored, errors, start_ts, status, estimator)`
Renderiza a barra de progresso principal no terminal:
```
[=======---------------] 42/138 (30.4%) C:40 I:1 E:1 2.1/s ETA 01:23
```
Adapta-se automaticamente à largura do terminal.

#### `count_to_process(client, origin_chat, topic_id, last_id)`
Conta o total de mensagens a processar.

#### `create_progress_callback(action_name, context="")`
Cria callback de progresso para download/upload:
```
[Msg 15/200][Download] 32.5MB / 58.4MB (55.7%) @ 5.81 Mbps
```
O parâmetro `context` insere um prefixo como `[Msg X/Y]` para identificar qual mensagem está sendo transferida.

---

### `lamensync_core/state_manager.py`

#### `save_resume_state(state)`
Salva o dicionário de estado em `resume_state.json`.

#### `load_resume_state()`
Carrega e valida o estado salvo.

#### `delete_resume_state()`
Remove o arquivo de estado ao finalizar com sucesso.

#### `display_resume_state(state)`
Exibe um resumo do estado salvo para o usuário decidir se retoma.

#### `get_destination_option(client, origin_chat, topic_id, state)`
Menu para escolher canal de destino (criar novo, usar existente, ou retomar).

---

### `lamensync_core/time_estimator.py`

Estima tempo restante baseado no histórico de mensagens processadas, ponderando por tipo (texto é mais rápido que vídeo).

#### `format_hms(seconds)`
Formata segundos em `HH:MM:SS` ou `MM:SS`.

---

### `lamensync_core/ui_helpers.py`

#### Classe `Colors`
Cores ANSI para terminal: `HEADER`, `BLUE`, `CYAN`, `GREEN`, `WARNING`, `FAIL`, `BOLD`, etc.

#### `color_print(text, color)`
Imprime texto colorido (com fallback para terminais sem suporte).

#### `print_header()`
Exibe o banner LamenSync:
```
                           LAMENSYNC
                    Rápido. Fiel. Instantâneo.
                            v1.4.0
                    ═══════════════════
```
Em laranja (#FF5F00) quando suportado.

#### `print_info()`
Mensagem de início com instruções.

#### `get_term_cols()`
Retorna largura do terminal (fallback 80 colunas).

#### `center_text(text, width)`
Centraliza texto no terminal.

---

### `lamensync_core/menu_finder.py`

Detecta e extrai o menu (mensagem fixada) do canal de origem para adicionar ao canal de destino ao final da clonagem.

---

## 7. Funcionalidades Avançadas

### Download Resumível

Se o script for interrompido durante o download de um arquivo grande (vídeo de 300MB+), o arquivo parcial permanece em `temp_media/`. Na próxima execução:

1. O script detecta o arquivo existente
2. Lê o tamanho atual como `offset`
3. Abre o arquivo em modo append (`ab`)
4. Usa `iter_download(offset=...)` para continuar de onde parou
5. Exibe: `[RESUME] Continuando download de msg_42_video.mp4 a partir de 170.5 MB`

### Thumbnails de Vídeo

Para vídeos sem thumbnail nativa (canais protegidos/privados), o LamenSync:

1. Tenta extrair a thumbnail nativa do Telegram (3 estratégias)
2. Se falhar, usa ffmpeg para extrair um keyframe do vídeo
3. Se o ffmpeg falhar (vídeo corrompido), gera um placeholder preto 320x180
4. Envia a thumbnail junto com o vídeo (`supports_streaming=True`)

### Delays Inteligentes

| Tipo de mensagem | Delay | Motivo |
|-----------------|-------|--------|
| Texto puro | 2.0s | Não consome banda do servidor |
| Foto/Vídeo/Áudio/Documento/Sticker | 3.0s | Limite seguro ~20 msg/min |
| Entre lotes (modo download) | 0.3s | Pausa leve, não afeta rate limit |

### Proteção contra FloodWait

O `send_with_retries` captura `FloodWaitError` automaticamente e espera o tempo exato que o Telegram determinar. O handler global também trata `FloodWait` durante o loop principal.

### Ctrl+C Seguro

- `except KeyboardInterrupt` limpa a linha do terminal e exibe "Interrompido. Progresso salvo."
- `colorama.init(autoreset=True)` evita vazamento de códigos ANSI
- `atexit.register()` garante limpeza mesmo em saídas abruptas

---

## 8. Configuração Avançada

### Variáveis de ambiente

Todas as constantes de `config.py` podem ser sobrescritas via variáveis de ambiente:

```bash
# Exemplo: delays customizados para servidores lentos
export MESSAGE_DELAY_MEDIA=5.0
export BATCH_SIZE=50
export RECONNECT_EVERY_N=200
python lamensync.py
```

### Configuração manual de credenciais

```bash
export TELEGRAM_API_ID=12345678
export TELEGRAM_API_HASH="abcdef1234567890abcdef1234567890"
python lamensync.py
```

### Personalização de cores

Edite `lamensync_core/ui_helpers.py`:
```python
class Colors:
    HEADER = '\033[95m'    # Roxo
    GREEN = '\033[92m'     # Verde
    # ... adicione suas cores
```

---

## 9. Solução de Problemas

### "You can't forward messages from a protected chat"

O canal de origem tem **proteção de conteúdo** ativada. O LamenSync tenta baixar e reenviar as mídias localmente, o que é mais lento mas funciona.

**Solução ideal:** Desative "Restringir salvamento de conteúdo" nas configurações do canal de origem.

### "Could not find the input entity"

O ID do canal está incorreto ou sua conta não tem acesso. Verifique:
- IDs de canais públicos **não** precisam de `-100` (use `@username`)
- IDs de canais privados precisam de `-100` (ex: `-1001234567890`)
- Sua conta precisa ser membro do canal

### FloodWait (aguardando X segundos)

O Telegram impôs um limite de taxa. O script espera automaticamente o tempo necessário. Para reduzir ocorrências:
- Aumente `MESSAGE_DELAY_MEDIA` (ex: `export MESSAGE_DELAY_MEDIA=5.0`)
- Reduza `BATCH_SIZE` (ex: `export BATCH_SIZE=30`)

### "Auth key duplicated"

A sessão está sendo usada em múltiplos dispositivos/IPs. O script automaticamente recria a sessão (até 3 tentativas).

### Thumbnails pretas em alguns vídeos

Vídeos muito curtos (<1s) ou com keyframes esparsos podem não gerar thumbnail. O fallback de placeholder preto garante que o envio não falhe.

### Logs de erro

Todos os erros são registrados em `erros.log` no diretório do projeto.

---

## 10. Desenvolvimento

### Estrutura de código

O projeto segue uma arquitetura modular:
- **`lamensync.py`** — ponto de entrada, fluxo principal (CLI)
- **`lamensync_core/`** — módulos reutilizáveis com responsabilidades únicas
- **`gui/`** — interface gráfica independente (PyQt6)

### Convenções

- **Idioma:** Código em português (docstrings, comentários, mensagens)
- **Logging:** Todos os erros via `logging.error()` → `erros.log`
- **Tipos:** Type hints nas funções públicas
- **Resiliência:** Toda operação de rede tem retry com backoff exponencial

### Adicionando um novo tipo de mídia

1. Adicione a opção em `content_handler.py` → `select_content_type()`
2. Adicione o bloco de processamento em `lamensync.py` (dentro de `if will_clone:`)
3. Use `should_download` para decidir se baixa ou reenvia direto
4. Use `_cb("Download")` e `_cb("Upload")` para callbacks com contexto

### Testando

```bash
# Teste de importação
python -c "import lamensync; print('OK')"

# Teste de thumbnail
python -c "
from lamensync_core.cloner import generate_video_thumbnail
thumb = generate_video_thumbnail('video.mp4', 123)
print(f'Thumb: {thumb}')
"
```

### Contribuindo

1. Fork do repositório
2. Crie uma branch (`git checkout -b feature/minha-feature`)
3. Commit (`git commit -m 'Adiciona minha feature'`)
4. Push (`git push origin feature/minha-feature`)
5. Abra um Pull Request

---

## 📄 Licença

MIT License — Copyright (c) 2026 nissincjs

---

⭐ **LamenSync** — Rápido. Fiel. Instantâneo.