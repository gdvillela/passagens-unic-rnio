"""Fontes de vagas: APIs públicas em JSON. Só a Adzuna pede chave (grátis).

Cada fonte tem `alvos` (termos de busca ou empresas) e `buscar(alvo)`, que devolve uma
lista de Vaga. Os campos essenciais são lidos direto (`d["name"]`): se a API mudar de
formato, a leitura falha e o erro aparece, em vez de virar "nenhuma vaga nova".
"""
import html
import os
import re
from dataclasses import dataclass

from .rede import http_json
from .texto import cidade_de, modelo_do_texto, no_brasil, normalizar, sigla


@dataclass
class Vaga:
    fonte: str
    id: str
    titulo: str
    empresa: str
    link: str
    cidade: str = ""
    estado: str = ""
    brasil: bool = True         # fica no Brasil ou aceita quem mora aqui
    modelo: str = ""            # remoto | hibrido | presencial | "" (a fonte não informa)
    tipo: str = ""              # efetivo, estágio, banco de talentos...
    publicada: str = ""         # AAAA-MM-DD
    prazo: str = ""             # AAAA-MM-DD
    descricao: str = ""         # texto sem HTML

    @property
    def uid(self):
        return f"{self.fonte}:{self.id}"

    @property
    def chave(self):
        """Igual para a mesma vaga anunciada em sites diferentes."""
        return "|".join(normalizar(x) for x in (self.empresa, self.titulo, self.cidade))


def sem_html(texto):
    return html.unescape(re.sub(r"<[^>]+>", " ", texto or ""))


class Gupy:
    """API que o próprio portal.gupy.io usa. Não tem documentação oficial."""
    nome = "gupy"
    vazia_e_suspeita = True
    URL = "https://employability-portal.gupy.io/api/v1/jobs"
    POR_PAGINA = 100            # máximo aceito
    MAXIMO = 1000               # por termo
    MODELOS = {"remote": "remoto", "hybrid": "hibrido", "on-site": "presencial"}
    TIPOS = {"effective": "efetivo", "talent_pool": "banco de talentos", "internship": "estágio",
             "apprentice": "jovem aprendiz", "trainee": "trainee", "temporary": "temporário",
             "outsource": "terceirizado", "freelancer": "freelancer", "autonomous": "autônomo",
             "associate": "associado", "summer": "estágio de férias", "volunteer": "voluntário",
             "lecturer": "docente", "vacancy_legal_entity": "PJ"}

    def __init__(self, buscas):
        self.alvos = buscas

    def buscar(self, termo):
        vagas = []
        while True:
            js = http_json(self.URL, {"jobName": termo, "limit": self.POR_PAGINA, "offset": len(vagas)})
            pagina = js["data"]
            vagas += [self._vaga(d) for d in pagina]
            total = js["pagination"]["total"]
            if not pagina or len(vagas) >= min(total, self.MAXIMO):
                break
        if total > len(vagas):
            print(f"  aviso: “{termo}” tem {total} resultados; li os {len(vagas)} primeiros. Use um termo mais específico.")
        return vagas

    def _vaga(self, d):
        tipo = (d.get("type") or "").removeprefix("vacancy_type_")
        return Vaga(
            fonte=self.nome, id=str(d["id"]), titulo=d["name"], link=d["jobUrl"],
            empresa=d.get("careerPageName") or "",
            cidade=d.get("city") or "", estado=d.get("state") or "",
            brasil=no_brasil(d.get("country") or ""),
            modelo="remoto" if d.get("isRemoteWork") else self.MODELOS.get(d.get("workplaceType"), ""),
            tipo=self.TIPOS.get(tipo, tipo.replace("_", " ")),
            publicada=(d.get("publishedDate") or "")[:10], prazo=(d.get("applicationDeadline") or "")[:10],
            descricao=sem_html(d.get("description")),
        )


class Greenhouse:
    """Página de carreiras de empresas que usam o Greenhouse. Uma chamada por empresa."""
    nome = "greenhouse"
    vazia_e_suspeita = False
    URL = "https://boards-api.greenhouse.io/v1/boards/{}/jobs"

    def __init__(self, empresas):
        self.alvos = empresas

    def buscar(self, empresa):
        js = http_json(self.URL.format(empresa), {"content": "true"})
        return [self._vaga(d, empresa) for d in js["jobs"]]

    def _vaga(self, d, empresa):
        local = (d.get("location") or {}).get("name") or ""
        descricao = sem_html(html.unescape(d.get("content") or ""))     # o HTML vem escapado
        return Vaga(
            fonte=self.nome, id=str(d["id"]), titulo=d["title"], link=d["absolute_url"],
            empresa=d.get("company_name") or empresa,
            cidade=cidade_de(local) or local, brasil=no_brasil(local),
            modelo=modelo_do_texto(f"{d['title']} {local}", descricao),
            publicada=(d.get("first_published") or d.get("updated_at") or "")[:10],
            descricao=descricao,
        )


class Adzuna:
    """Agregador de vários sites de vagas. A descrição vem cortada, então os pontos saem menores."""
    nome = "adzuna"
    vazia_e_suspeita = True
    URL = "https://api.adzuna.com/v1/api/jobs/br/search/1"

    def __init__(self, buscas):
        self.alvos = buscas

    def buscar(self, termo):
        js = http_json(self.URL, {
            "app_id": os.environ["ADZUNA_APP_ID"], "app_key": os.environ["ADZUNA_APP_KEY"],
            "what": termo, "results_per_page": 50, "max_days_old": 30, "sort_by": "date"})
        return [self._vaga(d) for d in js["results"]]

    def _vaga(self, d):
        titulo, descricao = sem_html(d["title"]), sem_html(d.get("description"))
        local = d.get("location") or {}
        return Vaga(
            fonte=self.nome, id=str(d["id"]), titulo=titulo, link=d["redirect_url"],
            empresa=(d.get("company") or {}).get("display_name") or "",
            cidade=cidade_de(local.get("display_name")),
            estado=next((a for a in local.get("area") or [] if sigla(a)), ""),
            modelo=modelo_do_texto(titulo, descricao),
            publicada=(d.get("created") or "")[:10], descricao=descricao,
        )


class Remotive:
    """Vagas remotas internacionais, em inglês. Uma chamada só, com a lista inteira: a
    Remotive pede poucas consultas por dia."""
    nome = "remotive"
    vazia_e_suspeita = True
    URL = "https://remotive.com/api/remote-jobs"
    alvos = ["todas"]

    def buscar(self, _):
        return [self._vaga(d) for d in http_json(self.URL)["jobs"]]

    def _vaga(self, d):
        onde = d.get("candidate_required_location") or ""
        return Vaga(
            fonte=self.nome, id=str(d["id"]), titulo=d["title"], link=d["url"],
            empresa=d.get("company_name") or "",
            cidade=onde, brasil=no_brasil(onde), modelo="remoto",
            publicada=(d.get("publication_date") or "")[:10], descricao=sem_html(d.get("description")),
        )


def criar(perfil):
    """Fontes ligadas, da mais direta para a mais indireta: a primeira fica com a vaga repetida."""
    fontes = []
    if perfil.gupy:
        fontes.append(Gupy(perfil.buscas))
    if perfil.greenhouse:
        fontes.append(Greenhouse(perfil.greenhouse))
    if os.getenv("ADZUNA_APP_ID") and os.getenv("ADZUNA_APP_KEY"):
        fontes.append(Adzuna(perfil.buscas))
    if perfil.remotive:
        fontes.append(Remotive())
    return fontes


def coletar(fontes, log=print):
    """Consulta tudo. Devolve (vagas, falhas); uma consulta que falha não derruba as outras."""
    vagas, falhas = [], []
    for fonte in fontes:
        achou = falhou = False
        for alvo in fonte.alvos:
            try:
                lidas = fonte.buscar(alvo)
            except Exception as e:
                erro = f"campo {e} não veio na resposta (a API mudou?)" if isinstance(e, KeyError) else str(e)
                falhas.append(f"{fonte.nome} ({alvo}): {erro}")
                log(f"  ERRO {falhas[-1]}")
                falhou = True
                continue
            log(f"  {fonte.nome} · {alvo}: {len(lidas)} vagas")
            vagas += lidas
            achou = achou or bool(lidas)
        if fonte.vazia_e_suspeita and not achou and not falhou:
            falhas.append(f"{fonte.nome}: nenhuma vaga em nenhuma busca (termos errados ou a API mudou?)")
            log(f"  ERRO {falhas[-1]}")
    return vagas, falhas


def sem_repetidas(vagas):
    """Tira a vaga que veio em mais de uma busca ou em mais de um site.

    Dois anúncios iguais na mesma fonte direta são duas vagas de verdade e ficam; num
    agregador são o mesmo anúncio copiado de sites diferentes."""
    vistas, dona, unicas = set(), {}, []
    for v in vagas:
        if v.uid in vistas:
            continue
        vistas.add(v.uid)
        if v.chave in dona and (dona[v.chave] != v.fonte or v.fonte == Adzuna.nome):
            continue
        dona[v.chave] = v.fonte
        unicas.append(v)
    return unicas
