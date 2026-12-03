# Hetzner VPS Monitor — Bot do Telegram

Bot do Telegram em Python que consulta a **API oficial da Hetzner Cloud** (`https://api.hetzner.cloud/v1/server_types`) e envia alertas assim que um servidor VPS desejado (ex: `cax11`, `cx22`, `cpx21`, `ccx13`) fica disponível em uma localização específica ou em qualquer datacenter.

## Recursos

- **Consulta em tempo real** via API oficial da Hetzner Cloud (usando o campo atual `locations[].available` com paginação automática)
- **Comandos interativos no Telegram** (`/watch`, `/unwatch`, `/list`, `/status`, `/types`, `/locations`)
- **Persistência em SQLite** — seus monitoramentos sobrevivem a reinicializações
- **Alertas sem spam** — notifica apenas na transição para disponível (e opcionalmente quando volta a ficar sem estoque)
- **Economia de rate limit** — faz apenas 1 chamada à API por ciclo de verificação (e nenhuma se não houver monitoramentos ativos)
- **Controle de acesso opcional** via `ALLOWED_CHAT_IDS`

## Pré-requisitos

1. **Token do Telegram:** crie um bot com o [@BotFather](https://t.me/BotFather) usando `/newbot` e copie o token.
2. **Token da API Hetzner Cloud:** acesse o [Hetzner Cloud Console](https://console.hetzner.cloud/), entre em um projeto → **Security** → **API Tokens** → **Generate API Token** (permissão **Read** é suficiente).

## Como rodar localmente

```powershell
# 1. Criar e ativar ambiente virtual
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Instalar dependências
pip install -r requirements.txt

# 3. Configurar variáveis de ambiente
Copy-Item .env.example .env
# Edite o arquivo .env com seu TELEGRAM_BOT_TOKEN e HETZNER_API_TOKEN

# 4. Iniciar o bot
python -m bot.main
```

## Como rodar com Docker

```bash
cp .env.example .env
# Edite o .env com seus tokens
docker compose up -d --build
```

## Comandos do Bot

| Comando | Descrição | Exemplo |
| --- | --- | --- |
| `/watch <tipo> [local]` | Inicia monitoramento de uma VPS (sem `[local]`, monitora qualquer localização) | `/watch cax11 fsn1` ou `/watch cpx21` |
| `/unwatch <id \| tipo [local]>` | Remove um monitoramento | `/unwatch 1` ou `/unwatch cax11 fsn1` |
| `/list` | Lista seus monitoramentos ativos e o último status | `/list` |
| `/status <tipo> [local]` | Consulta disponibilidade e preço em tempo real | `/status cax11` |
| `/types [filtro]` | Lista os tipos de VPS disponíveis na Hetzner | `/types cax` |
| `/locations` | Lista as localizações (`fsn1`, `nbg1`, `hel1`, `ash`, `hil`, `sin`, etc.) | `/locations` |
| `/help` | Exibe a ajuda | `/help` |

## Testes

```powershell
.\.venv\Scripts\python -m pytest -v
```
