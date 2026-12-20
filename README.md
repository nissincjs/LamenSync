# LamenSync 🍜

**Rapido. Fiel. Instantaneo.**

LamenSync e uma ferramenta para espelhar canais do Telegram. Copia mensagens, midias (fotos, videos, audios, documentos, stickers) e menus de um canal de origem para um canal de destino automaticamente.

## ⚠️ Aviso Legal

**Esta ferramenta deve ser utilizada exclusivamente para canais dos quais voce e proprietario ou possui autorizacao expressa do titular.**

### Base Legal Brasileira

| Lei | Artigo | Aplicacao |
|-----|--------|-----------|
| **Marco Civil da Internet** (Lei 12.965/2014) | Art. 19 | O provedor de aplicacoes (GitHub) nao e responsavel por conteudo gerado por terceiros. A responsabilidade pelo uso da ferramenta e exclusivamente do usuario. |
| **LGPD** (Lei 13.709/2018) | Art. 4, III | A ferramenta nao coleta, armazena ou compartilha dados pessoais de terceiros. Opera localmente, sem intermediacao de servidores externos. |
| **Direitos Autorais** (Lei 9.610/98) | Art. 46, II | A reproducao de obras para uso privado e exclusivo do copista, sem finalidade comercial, nao constitui violacao de direitos autorais. |
| **Codigo Penal** (Decreto-Lei 2.848/40) | Art. 154-A | A invasao de dispositivo informatico alheio e crime. Esta ferramenta NAO realiza invasao, hacking ou quebra de protecoes — apenas interage com a API oficial do Telegram. |

### Isencao de Responsabilidade

> O autor **NAO** se responsabiliza pelo uso indevido desta ferramenta. Como uma faca — que pode ser usada para cozinhar ou ferir — o LamenSync e uma ferramenta que depende da intencao de quem a utiliza. O usuario e o unico responsavel por garantir que possui os direitos necessarios sobre o conteudo que esta espelhando.
>
> Esta ferramenta nao viola os Termos de Servico do Telegram, pois utiliza exclusivamente a API oficial (Telethon/MTProto) e requer autenticacao legitima do usuario.

### Uso Permitido ✅

- Backup de canais próprios
- Migracao de conteudo entre canais do mesmo proprietario
- Arquivamento de conteudo autorizado pelo titular
- Ferramenta de produtividade para administradores de canais

### Uso NAO Permitido ❌

- Copiar conteudo de terceiros sem autorizacao
- Violar direitos autorais ou propriedade intelectual
- Distribuir conteudo protegido sem licenca
- Qualquer finalidade que infrinja leis brasileiras ou internacionais

---

## ✨ Funcionalidades

- 📝 Copia mensagens de texto, fotos, videos, audios e documentos
- 🖼️ Mantem as legendas associadas as midias
- 📋 Adiciona automaticamente o menu existente no canal original
- 🎯 Gera automaticamente um canal de destino com nome baseado no canal original
- ⏱️ Respeita limites do Telegram para evitar bans, com intervalo configuravel
- 🔄 Suporte a diferentes tipos de conteudo (texto, midia, stickers)
- 📊 Barra de progresso em tempo real
- 🎨 Interface colorida no terminal
- 🔄 Download resumivel — se cair a conexao, retoma de onde parou
- 🖼️ Thumbnails de videos geradas automaticamente

## 🚀 Pre-requisitos

- Python 3.8 ou superior
- Conta no Telegram
- API ID e API Hash do Telegram

## 📦 Instalacao

1. Clone este repositorio:
```bash
git clone https://github.com/nissincjs/LamenSync.git
cd LamenSync
```

2. Instale as dependencias:
```bash
pip install -r requirements.txt
```

3. Obtenha suas credenciais do Telegram:
   - Acesse https://my.telegram.org/
   - Faca login com seu numero de telefone
   - Va em "API development tools"
   - Crie um novo aplicativo
   - Copie o `api_id` e `api_hash`

## 💻 Uso

1. Execute o script:
```bash
python lamensync.py
```

2. Na primeira execucao, insira suas credenciais do Telegram (API ID e API Hash)

3. Digite o ID do canal de origem

4. Selecione o tipo de conteudo que deseja copiar:
   - Tudo (texto, imagens, videos, audios, documentos, stickers)
   - Apenas imagens
   - Apenas videos
   - Apenas audios
   - Apenas documentos
   - Apenas texto
   - Apenas stickers

5. Aguarde a conclusao do processo

### Modo CLI (comandos e flags)

Sem argumentos, abre o assistente interativo. Com comandos, vira um CLI scriptavel (o que faltar ele pergunta):

```bash
python lamensync.py                                  # assistente interativo
python lamensync.py clone -o 2068756234              # ID com ou sem -100
python lamensync.py clone -o -1002068756234 \
  -t 1,151368,171408 -c all -d new --mode forum -y
python lamensync.py resume --yes
python lamensync.py topics -o 2068756234 --search jogos
python lamensync.py update --check
python lamensync.py doctor
```

- `-t/--topics`: IDs separados por virgula ou `all`.
- `-c/--content`: `all` ou `text,photo,video,audio,document,sticker` (tambem aceita 1-7).
- `-d/--destination`: `new` ou ID de um canal existente.
- `--mode`: `forum` (supergrupo com topicos), `channels` (um canal por topico) ou `manual`.
- `-y/--yes`: aceita os padroes recomendados sem perguntar.
- `--no-update`: nao verifica atualizacoes ao iniciar.

Em Linux/macOS/Termux tambem existe o launcher `./lamensync` (ex.: `./lamensync clone ...`).

### Termux e instalacao automatica

O script instala sozinho as dependencias do `requirements.txt` ao iniciar (tenta `.venv`; se nao for possivel, usa `pip --user`/Termux). No Termux:

```bash
pkg install python git
git clone https://github.com/nissincjs/LamenSync.git
cd LamenSync
./lamensync doctor
./lamensync
```

O `ffmpeg` e opcional (miniaturas de video); no Termux o script oferece instalar via `pkg install ffmpeg`.

## 🖥️ Interface Grafica (GUI)

- Interface moderna com tema escuro
- Barra de progresso em tempo real
- Exportacao de historico de clonagens em CSV
- Exibicao de nome e link do canal de destino ao final
- Totalmente integrada com a logica do terminal (CLI)

### Como usar a GUI

1. Instale as dependencias:
   ```bash
   pip install -r requirements.txt
   ```
2. Execute a interface grafica:
   ```bash
   python -m gui.main_window
   ```
3. Preencha o ID do canal de origem e, se quiser, o canal de destino.
4. Clique em "Iniciar Clonagem" e acompanhe o progresso em tempo real.
5. Ao final, exporte o historico se desejar.

## ⚠️ Consideracoes Importantes

- O script respeita os limites do Telegram com intervalo de 2s para texto e 3s para midia
- Evite clonar canais com grandes volumes de dados em curto intervalo
- Mantenha suas credenciais do Telegram seguras
- O script salva logs de erros em `erros.log`
- **Atencao:** Para clonar midias (fotos, videos, audios, documentos), e necessario que a opcao "Restringir salvamento de conteudo" esteja DESATIVADA no canal de origem. Caso contrario, o Telegram bloqueia o acesso via API, mesmo para administradores.
- Se o canal for privado, sua conta precisa ser administradora ou membro antigo para acessar todo o historico.
- O script possui uma verificacao inteligente e avisa caso a protecao de conteudo esteja ativada ou sua conta nao tenha permissao suficiente.
- Pressione Ctrl+C a qualquer momento para interromper com seguranca. O progresso e salvo automaticamente.

## 👨‍💻 Autor

nissincjs

---
⭐️ Se este projeto te ajudou, considere dar uma estrela!