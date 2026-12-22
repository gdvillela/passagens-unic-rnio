"""Relatório em Markdown e avisos: issue no GitHub e Telegram.

Título, empresa e link vêm de sites de terceiros, então passam por `md`, `_url` ou
`html.escape` antes de entrar em texto formatado.
"""
import html
import os
import re
import urllib.parse

from .filtro import SEM_TERMO
from .rede import http_json

MODELO = {"remoto": "remoto", "hibrido": "híbrido", "presencial": "presencial", "": "modelo não informado"}
MAX_ISSUE = 50          # vagas por issue
MAX_TELEGRAM = 3900     # caracteres por mensagem (o limite do Telegram é 4096)
MAX_FORA = 300          # linhas na tabela de vagas fora do perfil


def md(texto):
    """Texto de terceiros sem efeito de Markdown ou HTML e sem notificar ninguém (@nome, #123)."""
    texto = html.escape(" ".join(texto.split()), quote=False)
    texto = re.sub(r"([\\`*_\[\]|~])", r"\\\1", texto)
    return re.sub(r"([@#])(?=\w)", "\\1\u200b", texto)


def _url(link):
    """Só http(s), com parênteses e espaços codificados para não quebrar o link em Markdown."""
    link = link.strip()
    return urllib.parse.quote(link, safe=":/?#@!$&'*+,;=%~") if re.match(r"https?://", link) else ""


def _dia(data, hoje):
    ano, mes, dia = data.split("-")
    return f"{dia}/{mes}" if ano == hoje[:4] else f"{dia}/{mes}/{ano}"


def quantas(n):
    return f"{n} vaga nova" if n == 1 else f"{n} vagas novas"


def detalhes(v, hoje):
    return " · ".join(x for x in (
        v.onde or ("" if v.modelo == "remoto" else "local não informado"), MODELO[v.modelo], v.tipo,
        v.publicada and f"publicada {_dia(v.publicada, hoje)}",
        v.prazo and f"inscrições até {_dia(v.prazo, hoje)}") if x)


def pontos(r):
    """A conta à vista: "5 pontos: power bi (3), sql (2)"."""
    if not r.termos:
        return ""
    conta = ", ".join(f"{termo.replace('*', '').replace(' + ', ' e ')} ({peso})" for termo, peso in r.termos)
    return f"{r.pontos} ponto{'' if abs(r.pontos) == 1 else 's'}: {conta}"


def _item(r, hoje, caixa="", vista=""):
    url = _url(r.vaga.link)
    titulo = f"[{md(r.vaga.titulo)}]({url})" if url else md(r.vaga.titulo)
    desde = f" · vista desde {_dia(vista, hoje)}" if vista else ""
    linhas = (f"**{titulo}** — {md(r.vaga.empresa)}", md(detalhes(r.vaga, hoje)) + desde, md(pontos(r)))
    return f"- {caixa}" + "<br>".join(x for x in linhas if x)


def relatorio(no_perfil, fora, falhas, estado, minimo, hoje):
    alertaveis = [r for r in no_perfil if r.pontos >= minimo]
    fracas = [r for r in no_perfil if r.pontos < minimo]
    novas = [r for r in alertaveis if estado.vista_em(r.vaga) == hoje]
    vistas = [r for r in alertaveis if estado.vista_em(r.vaga) != hoje]
    linhas = [f"# Vagas em {_dia(hoje, '')}", ""]
    for f in falhas:
        linhas += [f"> ⚠️ Falhou nesta busca, e as vagas de lá não estão aqui: {md(f)}", ""]
    if no_perfil:
        linhas += ["Em ordem de pontos: cada termo do perfil que aparece no anúncio soma, uma vez, o peso entre parênteses.", ""]
    for titulo, grupo in ((f"Novas ({len(novas)})", novas), (f"Já vistas, ainda abertas ({len(vistas)})", vistas),
                          (f"No perfil, com menos de {minimo} pontos ({len(fracas)})", fracas)):
        if grupo:
            linhas += [f"## {titulo}", ""]
            linhas += [_item(r, hoje, vista="" if grupo is novas else estado.vista_em(r.vaga)) for r in grupo] + [""]
    if not no_perfil:
        linhas += ["Nenhuma vaga aberta no perfil.", ""]

    quase = sorted((r for r in fora if r.motivo != SEM_TERMO), key=lambda r: (r.motivo, r.vaga.titulo))
    linhas += [f"## Fora do perfil ({len(fora)})", "",
               f"{len(fora) - len(quase)} não têm termo de interesse no título. "
               f"{len(quase)} têm, mas caíram em outro filtro:", ""]
    if quase:
        linhas += ["<details><summary>Conferir se algum filtro está rígido demais</summary>", "",
                   "| Motivo | Vaga | Empresa |", "|---|---|---|"]
        for r in quase[:MAX_FORA]:
            url = _url(r.vaga.link)
            titulo = f"[{md(r.vaga.titulo)}]({url})" if url else md(r.vaga.titulo)
            linhas.append(f"| {md(r.motivo)} | {titulo} | {md(r.vaga.empresa)} |")
        if len(quase) > MAX_FORA:
            linhas.append(f"| … | mais {len(quase) - MAX_FORA} | |")
        linhas += ["", "</details>", ""]
    return "\n".join(linhas)


# --- GitHub ---

def _github(caminho, body=None):
    return http_json(f"https://api.github.com/repos/{caminho}", body=body, headers={
        "Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}", "Accept": "application/vnd.github+json"})


def repositorio_privado(repo):
    return _github(repo)["private"] is True


def criar_issue(repo, novas, hoje, caminho_relatorio):
    """Abre uma issue com as vagas novas. O dono do repositório é o responsável e recebe a notificação."""
    corpo = [_item(r, hoje, caixa="[ ] ") for r in novas[:MAX_ISSUE]]
    if len(novas) > MAX_ISSUE:
        corpo += ["", f"E mais {len(novas) - MAX_ISSUE} no relatório."]
    corpo += ["", f"Lista completa: `{caminho_relatorio}`. Para mudar o que aparece aqui, edite `vagas/perfil.toml`."]
    _github(f"{repo}/issues", {"title": f"{quantas(len(novas))} ({_dia(hoje, hoje)})", "body": "\n".join(corpo),
                               "assignees": [repo.split("/")[0]]})


# --- Telegram ---

def telegram_configurado():
    return bool(os.getenv("TELEGRAM_BOT_TOKEN") and os.getenv("TELEGRAM_CHAT_ID"))


def texto_telegram(novas, hoje):
    texto = f"<b>{quantas(len(novas))}</b>"
    for n, r in enumerate(novas):
        url, titulo = _url(r.vaga.link), html.escape(r.vaga.titulo)
        linhas = (f'<a href="{html.escape(url)}">{titulo}</a>' if url else titulo,
                  html.escape(f"{r.vaga.empresa} · {detalhes(r.vaga, hoje)}"), html.escape(pontos(r)))
        bloco = "\n\n" + "\n".join(x for x in linhas if x)
        if len(texto) + len(bloco) > MAX_TELEGRAM:
            return texto + f"\n\nE mais {len(novas) - n} no relatório."
        texto += bloco
    return texto


def enviar_telegram(novas, hoje):
    http_json(f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/sendMessage", body={
        "chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": texto_telegram(novas, hoje), "parse_mode": "HTML",
        "link_preview_options": {"is_disabled": True}})
