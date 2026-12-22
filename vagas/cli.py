"""Linha de comando.

  python -m vagas             # busca, mostra as vagas novas e grava o relatório
  python -m vagas --dias 1    # só as publicadas ontem
  python -m vagas --issue     # no GitHub Actions: também avisa abrindo uma issue

Termina com código 1 se alguma fonte ou aviso falhar, para a execução agendada aparecer
como falha no GitHub em vez de parecer um dia sem vagas.
"""
import argparse
import os
import sys
from datetime import date, datetime, timedelta, timezone

from . import saida
from .estado import Estado
from .filtro import avaliar
from .fontes import coletar, criar, sem_repetidas
from .perfil import ErroPerfil, carregar

BRASILIA = timezone(timedelta(hours=-3))
NO_TERMINAL = 30


def main(argv=None, hoje=None):
    p = argparse.ArgumentParser(prog="vagas", description="Monitora vagas de emprego que combinam com o seu perfil.")
    p.add_argument("--perfil", default="vagas/perfil.toml")
    p.add_argument("--pasta", default="dados/vagas", help="onde ficam o relatório e o registro do que já foi avisado")
    p.add_argument("--issue", action="store_true",
                   help="avisa por issue; usa GITHUB_REPOSITORY e GITHUB_TOKEN e só roda se o repositório for privado")
    p.add_argument("--dias", type=int, metavar="N",
                   help="só as publicadas nos N dias antes de hoje; para rodar onde o registro de avisos não fica guardado")
    a = p.parse_args(argv)
    hoje = hoje or datetime.now(BRASILIA).date().isoformat()

    # Antes de qualquer outra coisa: em repositório público, issue, relatório e log expõem a busca de emprego
    repo = os.getenv("GITHUB_REPOSITORY") if a.issue else None
    if a.issue and not (repo and os.getenv("GITHUB_TOKEN")):
        sys.exit("--issue precisa das variáveis GITHUB_REPOSITORY e GITHUB_TOKEN; no GitHub Actions, veja vagas.yml.")
    if repo and not saida.repositorio_privado(repo):
        sys.exit(f"{repo} é público, e qualquer pessoa veria a sua busca de emprego. Nada foi buscado nem gravado. "
                 "Torne o repositório privado em Settings > General > Danger Zone > Change visibility.")
    try:
        perfil = carregar(a.perfil)
    except ErroPerfil as e:
        sys.exit(f"Perfil: {e}")
    fontes = criar(perfil)
    if not fontes:
        sys.exit("Perfil: nenhuma fonte ligada em [fontes].")

    vagas, falhas = coletar(fontes)
    resultados = [avaliar(v, perfil, hoje) for v in sem_repetidas(vagas)]
    no_perfil = sorted((r for r in resultados if not r.motivo), key=lambda r: (r.pontos, r.vaga.publicada), reverse=True)
    fora = [r for r in resultados if r.motivo]

    os.makedirs(a.pasta, exist_ok=True)
    estado = Estado(os.path.join(a.pasta, "estado.json"))
    for r in no_perfil:
        estado.registrar(r.vaga, hoje)
    novas = [r for r in no_perfil if r.pontos >= perfil.minimo and not estado.ja_avisada(r.vaga)]
    if a.dias:      # as de hoje ficam para a próxima busca: assim nenhuma repete nem se perde
        desde = (date.fromisoformat(hoje) - timedelta(days=a.dias)).isoformat()
        novas = [r for r in novas if desde <= r.vaga.publicada < hoje]
    print(f"{len(resultados)} vagas lidas, {len(no_perfil)} no perfil, {len(novas)} para avisar")
    mostrar(novas, hoje)

    caminho = os.path.join(a.pasta, "relatorio.md")
    if novas and avisar(novas, hoje, repo, caminho, falhas):
        for r in novas:
            estado.marcar_avisada(r.vaga, hoje)
    if not falhas:      # com fonte fora do ar não dá para saber quais vagas saíram
        estado.limpar({r.vaga.uid for r in no_perfil}, hoje)
    estado.salvar()
    with open(caminho, "w", encoding="utf-8") as f:
        f.write(saida.relatorio(no_perfil, fora, falhas, estado, perfil.minimo, hoje))
    print(f"\nRelatório: {caminho}")

    for f in falhas:
        print(f"{'::error::' if repo else 'FALHA: '}{' '.join(f.split())}")
    return 1 if falhas else 0


def mostrar(novas, hoje):
    for r in novas[:NO_TERMINAL]:
        print(f"\n  {r.vaga.titulo} — {r.vaga.empresa}\n  {saida.detalhes(r.vaga, hoje)}")
        if r.termos:
            print(f"  {saida.pontos(r)}")
        print(f"  {r.vaga.link}")
    if len(novas) > NO_TERMINAL:
        print(f"\n  … e mais {len(novas) - NO_TERMINAL} no relatório")


def avisar(novas, hoje, repo, caminho, falhas):
    """Envia por todos os canais ligados. Devolve se chegou por algum; se não chegou, a vaga
    continua como não avisada e volta na próxima busca. Sem canal, o terminal é o aviso."""
    canais = []
    if repo:
        canais.append(("issue", lambda: saida.criar_issue(repo, novas, hoje, caminho)))
    if saida.telegram_configurado():
        canais.append(("Telegram", lambda: saida.enviar_telegram(novas, hoje)))
    entregues = 0
    for nome, enviar in canais:
        try:
            enviar()
            entregues += 1
        except Exception as e:
            falhas.append(f"aviso por {nome}: {e}")
    return entregues > 0 or not canais
