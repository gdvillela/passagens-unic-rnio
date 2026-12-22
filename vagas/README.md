# Monitor de vagas

Busca vagas de emprego todo dia, separa as que combinam com o seu perfil, ordena por pontos e avisa só das novas.

Python 3.11+, só biblioteca padrão (sem `pip install`).

```bash
cp vagas/perfil.exemplo.toml vagas/perfil.toml    # edite com o seu interesse
python -m vagas                                   # mostra as novas e grava dados/vagas/relatorio.md
python -m vagas --dias 1                          # só as publicadas ontem
python -m unittest                                # testes, sem rede
```

## Como decide

1. **Filtro**, com o que está em `perfil.toml`: termos no título, tipo de contrato, prazo de inscrição, modelo (remoto, híbrido, presencial) e cidade ou estado. Remota entra de qualquer lugar. Quando a vaga não informa o local, ela passa e o relatório diz "local não informado".
2. **Pontos**: soma os pesos dos termos que aparecem no título ou na descrição, uma vez cada. Servem para ordenar e para definir o mínimo que gera aviso. O aviso mostra a conta: `6 pontos: power bi (3), sql (3)`.

O relatório também lista as vagas que tinham o título certo mas caíram em outro filtro, com o motivo. É por ali que se descobre um filtro rígido demais.

## Fontes

| Fonte | O que cobre | Precisa de |
|---|---|---|
| **Gupy** | Empresas brasileiras que usam a Gupy, uma das principais plataformas de seleção do país | Nada |
| **Greenhouse** | Empresas que publicam por lá, como C6 Bank, Stone, QuintoAndar e VTEX | Nome da empresa em `greenhouse = [...]` |
| **InHire** | Empresas que publicam por lá, como Cielo, KPMG, Magalu e Riachuelo | Nome da empresa em `inhire = [...]`: o de `cielo.inhire.app` é `cielo` |
| **Adzuna** | Agregador de vários sites brasileiros | Chave grátis em developer.adzuna.com, nas variáveis `ADZUNA_APP_ID` e `ADZUNA_APP_KEY`. Escrita pela documentação; ainda não testada com chave real |

LinkedIn, Indeed e Catho ficaram de fora: não têm API aberta de busca, e LinkedIn e Catho proíbem robôs. Para eles, use o alerta por e-mail do próprio site.

As APIs da Gupy e da InHire são as que os sites delas usam; não têm documentação oficial e podem mudar. Se isso acontecer, a execução termina com erro em vez de parecer um dia sem vagas.

Greenhouse e InHire não têm busca geral: só aparecem as empresas que estão na lista. Para achar outras, pesquise no Google `site:inhire.app analista de dados` e copie o começo do endereço.

## Rodar todo dia em outro lugar

O programa guarda em `dados/vagas/estado.json` o que já avisou, para não repetir. Se a pasta não fica guardada de um dia para o outro, use `--dias N`: ele mostra só as publicadas nos N dias antes de hoje (1 para rodar todo dia; 3 na segunda-feira, se não roda no fim de semana). As publicadas hoje ficam para a próxima busca, e as sem data aparecem só no relatório.

## Rodar todo dia no GitHub

O agendamento está em `.github/workflows/vagas.yml`: uma vez por dia, de madrugada. O horário varia, porque o GitHub costuma atrasar as execuções agendadas em várias horas.

O aviso é uma issue com as vagas novas, que o GitHub manda para o seu e-mail. Se os secrets `TELEGRAM_BOT_TOKEN` e `TELEGRAM_CHAT_ID` existirem, avisa também no Telegram.

**O repositório precisa ser privado.** O perfil, as issues e o relatório mostram que você está procurando emprego e onde. Em repositório público o programa para antes de buscar ou gravar qualquer coisa. Se ele voltar a ser público um dia, tudo o que já foi gravado (commits, issues e logs) fica visível.

1. Torne o repositório privado: Settings > General > Danger Zone > Change visibility.
2. Crie `vagas/perfil.toml` com o seu perfil: Add file > Create new file.
3. Rode a primeira vez em Actions > monitor-vagas > Run workflow. Depois é automático.
