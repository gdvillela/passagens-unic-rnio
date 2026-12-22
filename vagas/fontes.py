"""Fontes de vagas: APIs públicas em JSON. Só a Adzuna pede chave (grátis).

Cada fonte tem `alvos` (termos de busca ou empresas) e `buscar(alvo)`, que devolve uma
lista de Vaga. Os campos essenciais são lidos direto (`d["name"]`): se a API mudar de
formato, a leitura falha e o erro aparece, em vez de virar "nenhuma vaga nova".
"""
import html
import os
import re
from dataclasses import dataclass, field

from .filtro import avaliar
from .rede import http_json
from .texto import lugares, modelo_do_texto, no_brasil, normalizar, sigla


@dataclass
class Vaga:
    fonte: str
    id: str
    titulo: str
    empresa: str
    link: str
    locais: list = field(default_factory=list)      # [(cidade, estado)]; vazia = não informado
    brasil: bool = True         # fica no Brasil ou aceita quem mora aqui
    modelo: str = ""            # remoto | hibrido | presencial | "" (a fonte não informa)
    tipo: str = ""              # efetivo, estágio, banco de talentos...
    publicada: str = ""         # AAAA-MM-DD
    prazo: str = ""             # AAAA-MM-DD
    descricao: str = ""         # texto sem HTML

    def __post_init__(self):
        self.titulo, self.empresa = " ".join(self.titulo.split()), " ".join(self.empresa.split())

    @property
    def uid(self):
        return f"{self.fonte}:{self.id}"

    @property
    def chave(self):
        """Igual para a mesma vaga anunciada em sites diferentes."""
        return "|".join(normalizar(x) for x in (self.empresa, self.titulo, " ".join(c for c, _ in self.locais)))

    @property
    def onde(self):
        return ", ".join("/".join(x for x in (cidade, sigla(estado)) if x) for cidade, estado in self.locais)


def sem_html(texto):
    return html.unescape(re.sub(r"<[^>]+>", " ", texto or ""))


class Gupy:
    """API interna do portal.gupy.io, sem documentação oficial. Mudou de endereço em 30/09/2026
    e pode mudar de novo; quando isso acontece, o antigo responde HTTP 404."""
    nome = "gupy"
    vazia_e_suspeita = True
    URL = "https://portal.gupy.io/api/job-search/jobs"
    POR_PAGINA = 100            # máximo aceito
    MAX_PAGINAS = 10            # por termo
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
        for n in range(self.MAX_PAGINAS):
            pagina = http_json(self.URL, {"jobName": termo, "limit": self.POR_PAGINA, "offset": n * self.POR_PAGINA})["data"]
            vagas += [self._vaga(d) for d in pagina]
            if len(pagina) < self.POR_PAGINA:   # o "total" da resposta não serve: com limit=100 ele para em 100
                return vagas
        print(f"  aviso: “{termo}” tem mais de {len(vagas)} resultados; li os mais recentes. Use um termo mais específico.")
        return vagas

    def _vaga(self, d):
        tipo = (d.get("type") or "").removeprefix("vacancy_type_")
        cidade, estado = d.get("city") or "", d.get("state") or ""
        junto = None if estado else re.fullmatch(r"(.+?)[\s,/-]+([A-Za-z]{2})", cidade)
        if junto and sigla(junto[2]):       # digitado à mão pela empresa: "Belo Horizonte Mg"
            cidade, estado = junto[1], junto[2]
        return Vaga(
            fonte=self.nome, id=str(d["id"]), titulo=d["name"], link=d["jobUrl"],
            empresa=d.get("careerPageName") or "",
            locais=[(cidade, estado)] if cidade or estado else [],
            brasil=bool(estado) or no_brasil(cidade),       # em vaga de outro país o estado vem vazio
            modelo=self.MODELOS.get(d.get("workplaceType"), ""),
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
            locais=lugares(local), brasil=no_brasil(local),
            modelo=modelo_do_texto(f"{d['title']} {local}", descricao),
            publicada=(d.get("first_published") or d.get("updated_at") or "")[:10],
            descricao=descricao,
        )


class InHire:
    """Páginas de carreiras de empresas que usam a InHire, pela API que essas páginas usam (sem documentação).
    A lista traz só título, modelo e local. O resto vem do anúncio, lido apenas nas vagas que `interessa` aprova."""
    nome = "inhire"
    vazia_e_suspeita = False
    URL = "https://api.inhire.app/job-posts/public/pages"
    MODELOS = {"Remote": "remoto", "Hybrid": "hibrido", "On-site": "presencial"}

    def __init__(self, empresas, interessa):
        self.alvos, self.interessa = empresas, interessa

    def buscar(self, empresa):
        principal = self._ler(empresa)
        registros = list(principal["jobsPage"])
        # Páginas por área. A principal não repete o que está nelas: na Cielo, mostrava 18 de 176 vagas
        for pagina in principal.get("otherCareerPages") or []:
            registros += self._ler(empresa, f"/careerPage/{pagina['careerPage']}")["jobsPage"]
        vagas = []
        for d in {d["jobId"]: d for d in registros}.values():
            v = self._vaga(d, empresa, principal["tenantName"])
            if not self.interessa(v) or self._completar(v, empresa):
                vagas.append(v)
        return vagas

    def _ler(self, empresa, caminho=""):
        return http_json(self.URL + caminho, headers={"X-Tenant": empresa})

    def _vaga(self, d, empresa, nome):
        cidade, estado = d.get("locationCity") or "", d.get("locationState") or ""
        return Vaga(
            fonte=self.nome, id=d["jobId"], titulo=d["displayName"], empresa=nome,
            link=f"https://{empresa}.inhire.app/vagas/{d['jobId']}/vaga",    # sem nada depois do código, o site diz "link inválido"
            locais=[(cidade, estado)] if cidade or estado else [],
            brasil=(d.get("location") or "").split(",")[-1].strip() in ("", "BR", "Brasil"),
            modelo=self.MODELOS.get(d.get("workplaceType"), ""),
        )

    def _completar(self, v, empresa):
        """Lê o anúncio. Devolve False se a vaga saiu do ar depois da lista."""
        try:
            d = self._ler(empresa, f"/{v.id}")
        except RuntimeError as e:
            if str(e).startswith("HTTP 404"):
                return False
            raise
        v.descricao, v.publicada = sem_html(d["description"]), (d.get("publishedAt") or "")[:10]
        v.tipo = ", ".join(d.get("contractType") or [])
        return True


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
        return Vaga(
            fonte=self.nome, id=str(d["id"]), titulo=titulo, link=d["redirect_url"],
            empresa=(d.get("company") or {}).get("display_name") or "",
            locais=lugares((d.get("location") or {}).get("display_name")),
            modelo=modelo_do_texto(titulo, descricao),
            publicada=(d.get("created") or "")[:10], descricao=descricao,
        )


def criar(perfil):
    """Fontes ligadas, da mais direta para a mais indireta: a primeira fica com a vaga repetida."""
    fontes = []
    if perfil.gupy:
        fontes.append(Gupy(perfil.buscas))
    if perfil.greenhouse:
        fontes.append(Greenhouse(perfil.greenhouse))
    if perfil.inhire:
        fontes.append(InHire(perfil.inhire, lambda v: not avaliar(v, perfil, hoje="").motivo))
    if os.getenv("ADZUNA_APP_ID") and os.getenv("ADZUNA_APP_KEY"):
        fontes.append(Adzuna(perfil.buscas))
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
