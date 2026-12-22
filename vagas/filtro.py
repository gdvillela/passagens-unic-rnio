"""Decide se uma vaga interessa e quanto.

Duas etapas, para o resultado ser fácil de explicar:
  1. Filtro: título, tipo de contrato, prazo, modelo e local. Reprovou, fica fora com o motivo.
  2. Pontos: soma os pesos dos termos do perfil que aparecem no título ou na descrição.
"""
from dataclasses import dataclass, field

from .texto import algum, contem, descolar, normalizar, sigla

SEM_TERMO = "título sem termo de interesse"


@dataclass
class Resultado:
    vaga: object
    motivo: str = ""                                # por que ficou fora; vazio = no perfil
    pontos: int = 0
    termos: list = field(default_factory=list)      # os que somaram, do maior peso para o menor


def avaliar(vaga, perfil, hoje):
    motivo = _titulo(vaga, perfil) or _prazo(vaga, hoje) or _local(vaga, perfil)
    if motivo:
        return Resultado(vaga, motivo)
    # O original fica junto porque descolar também parte nomes como "JavaScript"
    texto = normalizar(f"{vaga.titulo} {vaga.descricao} {descolar(vaga.descricao)}")
    achados = sorted(((peso, termo) for termo, peso in perfil.pontos.items() if contem(texto, termo)),
                     key=lambda x: -x[0])
    return Resultado(vaga, "", sum(p for p, _ in achados), [t if p >= 0 else f"menos {t}" for p, t in achados])


def _titulo(v, p):
    titulo, tipo = normalizar(v.titulo), normalizar(v.tipo)
    if not algum(titulo, p.precisa):
        return SEM_TERMO
    for termo in p.descarta:
        if contem(titulo, termo) or contem(tipo, termo):
            return f"tem “{termo}”"
    return ""


def _prazo(v, hoje):
    return "inscrições encerradas" if v.prazo and v.prazo < hoje else ""


def _local(v, p):
    perto = any(normalizar(cidade) in p.cidades or sigla(estado) in p.estados for cidade, estado in v.locais)
    if not perto and not v.brasil:
        return f"fora do Brasil ({v.onde})"
    if v.modelo == "remoto":
        return "" if "remoto" in p.modelos else "é remota"
    if p.modelos == {"remoto"}:
        return "não é remota" if v.modelo else "não informa se é remota"
    if v.modelo and v.modelo not in p.modelos:
        return f"é {v.modelo}"
    # Sem lista de lugares vale o país todo; local não informado passa, e o relatório avisa
    if perto or not v.locais or not (p.cidades or p.estados):
        return ""
    return f"fica em {v.onde}"
