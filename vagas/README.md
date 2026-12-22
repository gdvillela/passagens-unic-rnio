# Monitor de vagas

Busca vagas de emprego todo dia, separa as que combinam com o seu perfil, ordena por pontos e avisa só das novas.

Python 3.11+, só biblioteca padrão (sem `pip install`).

```bash
cp vagas/perfil.exemplo.toml vagas/perfil.toml    # edite com o seu interesse
python -m vagas                                   # mostra as novas e grava dados/vagas/relatorio.md
python -m unittest                                # testes, sem rede
```

## Como decide

1. **Filtro**, com o que está em `perfil.toml`: termos no título, tipo de contrato, prazo de inscrição, modelo (remoto, híbrido, presencial) e cidade ou estado. Remota entra de qualquer lugar. Quando a vaga não informa o local, ela passa e o relatório diz "local não informado".
2. **Pontos**: soma os pesos dos termos que aparecem no título ou na descrição. Servem para ordenar e para definir o mínimo que gera aviso.

O relatório também lista as vagas que tinham o título certo mas caíram em outro filtro, com o motivo. É por ali que se descobre um filtro rígido demais.

## Fontes

| Fonte | O que cobre | Precisa de |
|---|---|---|
| **Gupy** | Empresas brasileiras que usam a Gupy, principal plataforma de seleção do país | Nada |
| **Greenhouse** | Empresas escolhidas por você que publicam vagas por lá | Nome da empresa em `greenhouse = [...]` |
| **Adzuna** | Agregador de vários sites brasileiros | Chave grátis em developer.adzuna.com, nas variáveis `ADZUNA_APP_ID` e `ADZUNA_APP_KEY` |
| **Remotive** | Vagas remotas internacionais, em inglês | `remotive = true` e termos em inglês |

LinkedIn, Indeed e Catho ficaram de fora porque não têm API aberta e proíbem coleta automática. Para eles, use o alerta por e-mail do próprio site.

A API da Gupy é a que o portal dela usa; não tem documentação oficial e pode mudar. Se isso acontecer, a execução termina com erro em vez de parecer um dia sem vagas.

## Rodar todo dia no GitHub

O agendamento está em `.github/workflows/vagas.yml` e avisa abrindo uma issue com as vagas novas, que o GitHub manda para o seu e-mail. Se os secrets `TELEGRAM_BOT_TOKEN` e `TELEGRAM_CHAT_ID` existirem, avisa também no Telegram.

**O repositório precisa ser privado.** O perfil, as issues e o relatório mostram que você está procurando emprego e onde. Em repositório público o programa para antes de buscar ou gravar qualquer coisa.

1. Torne o repositório privado: Settings > General > Danger Zone > Change visibility.
2. Crie `vagas/perfil.toml` com o seu perfil: Add file > Create new file.
3. Rode a primeira vez em Actions > monitor-vagas > Run workflow. Depois é automático.
