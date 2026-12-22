"""Leitura de texto livre: termos do perfil, lugares e modelo de trabalho.

A comparação ignora acento e maiúscula e vale por palavra inteira: "gestao" casa com
"Gestão", mas "bi" não casa com "biologia".
"""
import re
import unicodedata
from functools import lru_cache

# sigla: (estado, capital)
UFS = {
    "AC": ("Acre", "Rio Branco"), "AL": ("Alagoas", "Maceió"), "AP": ("Amapá", "Macapá"),
    "AM": ("Amazonas", "Manaus"), "BA": ("Bahia", "Salvador"), "CE": ("Ceará", "Fortaleza"),
    "DF": ("Distrito Federal", "Brasília"), "ES": ("Espírito Santo", "Vitória"), "GO": ("Goiás", "Goiânia"),
    "MA": ("Maranhão", "São Luís"), "MT": ("Mato Grosso", "Cuiabá"), "MS": ("Mato Grosso do Sul", "Campo Grande"),
    "MG": ("Minas Gerais", "Belo Horizonte"), "PA": ("Pará", "Belém"), "PB": ("Paraíba", "João Pessoa"),
    "PR": ("Paraná", "Curitiba"), "PE": ("Pernambuco", "Recife"), "PI": ("Piauí", "Teresina"),
    "RJ": ("Rio de Janeiro", "Rio de Janeiro"), "RN": ("Rio Grande do Norte", "Natal"),
    "RS": ("Rio Grande do Sul", "Porto Alegre"), "RO": ("Rondônia", "Porto Velho"), "RR": ("Roraima", "Boa Vista"),
    "SC": ("Santa Catarina", "Florianópolis"), "SP": ("São Paulo", "São Paulo"), "SE": ("Sergipe", "Aracaju"),
    "TO": ("Tocantins", "Palmas"),
}
# Palavras que, no campo de local, indicam que dá para trabalhar do Brasil
ABERTA_AO_BRASIL = ("brasil", "brazil", "latam", "latin america", "america latina", "south america",
                    "americas", "worldwide", "anywhere", "global")


def _palavras(texto, curinga=""):
    decomposto = unicodedata.normalize("NFKD", texto or "")
    sem_acento = "".join(c for c in decomposto if not unicodedata.combining(c))
    return re.findall(rf"[a-z0-9+#{curinga}]+", sem_acento.lower())


def normalizar(texto):
    return " ".join(_palavras(texto))


@lru_cache(maxsize=None)
def _padroes(termo):
    partes = [_palavras(p, "*") for p in termo.split(" + ")]
    return [re.compile(r"(?<!\S)" + " ".join(re.escape(w).replace(r"\*", r"\S*") for w in p) + r"(?!\S)")
            for p in partes]


def contem(texto, termo):
    """`texto` já normalizado. No termo, "*" vale por qualquer terminação ("estagi*") e
    " + " exige todas as partes, em qualquer ordem ("analista + processos")."""
    return all(p.search(texto) for p in _padroes(termo))


def algum(texto, termos):
    return any(contem(texto, t) for t in termos)


_SIGLAS = {normalizar(nome): uf for uf, (nome, _) in UFS.items()} | {uf.lower(): uf for uf in UFS}


def sigla(estado):
    """"São Paulo" ou "sp" -> "SP"; desconhecido -> ""."""
    return _SIGLAS.get(normalizar(estado), "")


_LUGARES_DO_BRASIL = ABERTA_AO_BRASIL + tuple(normalizar(x) for par in UFS.values() for x in par)


def no_brasil(local):
    """O local, em texto livre, é no Brasil ou aceita quem mora aqui?"""
    n = normalizar(local)
    return n in ("", "remote", "remoto") or algum(n, _LUGARES_DO_BRASIL)


def cidade_de(local):
    """Primeiro pedaço de "São Paulo, Brazil" ou "Remote - Brazil" que seja uma cidade."""
    for parte in re.split(r"[,;|/()]|\s[-–]\s", local or ""):
        n = normalizar(parte)
        if n and not algum(n, ABERTA_AO_BRASIL + ("remot*", "hibrid*", "hybrid", "presencial", "onsite", "on site")):
            return parte.strip()
    return ""


def modelo_do_texto(titulo_e_local, descricao=""):
    """Modelo de trabalho quando a fonte não tem campo próprio. Na descrição só valem
    expressões fechadas: "remoto" solto aparece em "suporte remoto", "acesso remoto"..."""
    curto, longo = normalizar(titulo_e_local), normalizar(descricao)
    if algum(curto, ("hibrid*", "hybrid")):
        return "hibrido"
    if algum(curto, ("remot*", "home office")):
        return "remoto"
    if algum(longo, ("modelo hibrido", "trabalho hibrido", "regime hibrido", "formato hibrido", "hybrid work*")):
        return "hibrido"
    if algum(longo, ("100 remot*", "totalmente remot*", "modelo remoto", "trabalho 100 home office", "fully remote")):
        return "remoto"
    return ""
