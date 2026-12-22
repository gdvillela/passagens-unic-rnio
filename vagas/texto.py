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
_NAO_E_LUGAR = ABERTA_AO_BRASIL + ("remot*", "hibrid*", "hybrid", "presencial", "onsite", "on site")
# "#LI-Remote" e parecidas são etiquetas que as empresas põem no texto para o LinkedIn
_MODELO_NA_DESCRICAO = {
    "hibrido": ("#li hybrid", "modelo hibrido", "trabalho hibrido", "regime hibrido", "formato hibrido",
                "presencial hibrido", "presencial com flexibilidade"),
    "remoto": ("#li remote", "100 remot*", "totalmente remot*", "modelo remoto", "fully remote",
               "modelo remote first", "trabalho remote first", "remote first model"),
    # "totalmente presencial" fica de fora: a XP escreve "podendo ser totalmente presencial", conforme a função
    "presencial": ("#li onsite", "100 presencial", "modelo presencial", "regime presencial"),
}


def _palavras(texto, curinga=""):
    decomposto = unicodedata.normalize("NFKD", texto or "")
    sem_acento = "".join(c for c in decomposto if not unicodedata.combining(c))
    return re.findall(rf"[a-z0-9+#{curinga}]+", sem_acento.lower())


def normalizar(texto):
    return " ".join(_palavras(texto))


def descolar(texto):
    """Separa palavras que a fonte colou ao tirar o HTML: "Conceitos LeanPower BIDesejável"."""
    return re.sub(r"(?<=[a-zà-ú0-9])(?=[A-ZÀ-Ú])|(?<=[A-ZÀ-Ú])(?=[A-ZÀ-Ú][a-zà-ú])", " ", texto)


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
_CAPITAIS = {normalizar(capital): uf for uf, (_, capital) in UFS.items()}
_NO_BRASIL = ABERTA_AO_BRASIL + tuple(normalizar(nome) for par in UFS.values() for nome in par)


def sigla(estado):
    """"São Paulo" ou "sp" -> "SP"; desconhecido -> ""."""
    return _SIGLAS.get(normalizar(estado), "")


def no_brasil(local):
    """O local, em texto livre, é no Brasil ou aceita quem mora aqui?"""
    n = normalizar(local)
    return n in ("", "remote", "remoto") or algum(n, _NO_BRASIL)


def lugares(local):
    """[(cidade, estado)] de um local em texto livre.

    "Campinas, São Paulo, Brazil" -> [("Campinas", "SP")]; "Rio de Janeiro; São Paulo" -> as duas;
    "Brazil" ou "Remote" -> nenhuma."""
    achados = []
    for trecho in (local or "").split(";"):
        partes = [p.strip() for p in re.split(r"[,|/()]|\s[-–]\s", trecho)]
        partes = [p for p in partes if normalizar(p) and not algum(normalizar(p), _NAO_E_LUGAR)]
        if not partes:
            continue
        cidade, *resto = partes
        estado = next(filter(None, map(sigla, resto)), "") or _CAPITAIS.get(normalizar(cidade), "")
        if not estado and sigla(cidade):        # veio só o estado
            cidade, estado = "", sigla(cidade)
        achados.append((cidade, estado))
    return achados


def modelo_do_texto(titulo_e_local, descricao=""):
    """Modelo de trabalho quando a fonte não tem campo próprio. Na descrição só valem expressões
    fechadas: "remoto" e "home office" soltos aparecem em "suporte remoto" ou na lista de benefícios."""
    curto, longo = normalizar(titulo_e_local), normalizar(descricao)
    for modelo, termos in (("hibrido", ("hibrid*", "hybrid")), ("remoto", ("remot*", "home office"))):
        if algum(curto, termos):
            return modelo
    return next((modelo for modelo, termos in _MODELO_NA_DESCRICAO.items() if algum(longo, termos)), "")
