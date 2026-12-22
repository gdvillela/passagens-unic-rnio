"""Lê e confere o perfil de busca (TOML).

A conferência é rígida de propósito: uma chave com nome errado ("cidade" em vez de
"cidades") seria ignorada em silêncio, e o filtro deixaria de valer sem ninguém notar.
"""
import re
import tomllib
from dataclasses import dataclass

from .texto import normalizar, sigla

MODELOS = ("remoto", "hibrido", "presencial")

ESQUEMA = {
    "buscas": list,
    "titulo": {"precisa": list, "descarta": list},
    "local": {"modelos": list, "cidades": list, "estados": list},
    "pontos": "termo = peso",
    "avisar": {"minimo": int},
    "fontes": {"gupy": bool, "greenhouse": list, "remotive": bool},
}


class ErroPerfil(ValueError):
    pass


@dataclass
class Perfil:
    buscas: list
    precisa: list
    descarta: list
    modelos: set
    cidades: set        # normalizadas
    estados: set        # siglas
    pontos: dict
    minimo: int
    gupy: bool
    greenhouse: list
    remotive: bool


def _conferir(dados, esquema, onde=""):
    for chave, valor in dados.items():
        nome = onde + chave
        if chave not in esquema:
            raise ErroPerfil(f"chave desconhecida: {nome}. Aqui valem: {', '.join(esquema)}")
        tipo = esquema[chave]
        if isinstance(tipo, dict):
            if not isinstance(valor, dict):
                raise ErroPerfil(f"{nome} deve ser uma seção: [{nome}]")
            _conferir(valor, tipo, nome + ".")
        elif tipo is list:
            if not isinstance(valor, list) or not all(_termo_ok(x) for x in valor):
                raise ErroPerfil(f'{nome} deve ser uma lista de textos, como ["um", "dois"]')
        elif chave == "pontos":
            if not isinstance(valor, dict):
                raise ErroPerfil("pontos deve ser uma seção: [pontos]")
            for termo, peso in valor.items():
                if not _termo_ok(termo) or type(peso) is not int:
                    raise ErroPerfil(f'em [pontos], use "termo" = número inteiro (confira: {termo})')
        elif type(valor) is not tipo:
            raise ErroPerfil(f"{nome} deve ser {'true ou false' if tipo is bool else 'um número inteiro'}")


def _termo_ok(termo):
    return isinstance(termo, str) and all(normalizar(parte) for parte in termo.split(" + "))


def montar(dados):
    _conferir(dados, ESQUEMA)
    titulo, local = dados.get("titulo", {}), dados.get("local", {})
    fontes = dados.get("fontes", {})
    buscas = dados.get("buscas")
    if not buscas:
        raise ErroPerfil("falta a lista buscas, no começo do arquivo (antes de qualquer [seção])")

    modelos = {normalizar(m) for m in local.get("modelos", MODELOS)}
    if not modelos or modelos - set(MODELOS):
        raise ErroPerfil(f"local.modelos aceita: {', '.join(MODELOS)}")
    estados = {e: sigla(e) for e in local.get("estados", [])}
    if "" in estados.values():
        raise ErroPerfil(f"estado desconhecido: {next(e for e, s in estados.items() if not s)}")

    perfil = Perfil(
        buscas=buscas,
        precisa=titulo.get("precisa") or buscas,
        descarta=titulo.get("descarta", []),
        modelos=modelos,
        cidades={normalizar(re.sub(r"\s*[-/,]\s*[A-Z]{2}$", "", c.strip()))      # "Campinas/SP" -> "campinas"
                 for c in local.get("cidades", [])},
        estados=set(estados.values()),
        pontos=dados.get("pontos", {}),
        minimo=dados.get("avisar", {}).get("minimo", 0),
        gupy=fontes.get("gupy", True),
        greenhouse=fontes.get("greenhouse", []),
        remotive=fontes.get("remotive", False),
    )
    return perfil


def carregar(caminho):
    try:
        with open(caminho, encoding="utf-8-sig") as f:
            dados = tomllib.loads(f.read())
    except FileNotFoundError:
        raise ErroPerfil(f"não achei {caminho}. Copie vagas/perfil.exemplo.toml para vagas/perfil.toml "
                         "e ajuste ao seu interesse.") from None
    except ValueError as e:         # TOML inválido ou arquivo que não está em UTF-8
        raise ErroPerfil(f"erro de formato em {caminho}: {e}. Termo com espaço precisa de aspas.") from None
    return montar(dados)
