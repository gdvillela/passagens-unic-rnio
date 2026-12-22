"""Testes do monitor de vagas, sem rede. Rodar: python -m unittest"""
import contextlib
import io
import json
import os
import re
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

from vagas import cli, fontes, rede, saida
from vagas.filtro import SEM_TERMO, Resultado, avaliar
from vagas.fontes import Adzuna, Greenhouse, Gupy, InHire, Vaga, sem_repetidas
from vagas.perfil import ErroPerfil, carregar, montar
from vagas.texto import contem, descolar, lugares, modelo_do_texto, no_brasil, normalizar, sigla

HOJE = "2026-12-22"
PERFIL = {
    "buscas": ["analista de dados"],
    "titulo": {"precisa": ["analista + dados", "bi"], "descarta": ["estagi*", "banco de talentos"]},
    "local": {"modelos": ["remoto", "hibrido", "presencial"], "cidades": ["Campinas/SP"], "estados": ["SC"]},
    "pontos": {"power bi": 3, "sql": 2, "ingles fluente": -1},
    "avisar": {"minimo": 2},
}


def vaga(**k):
    base = dict(fonte="gupy", id="1", titulo="Analista de Dados", empresa="ACME", link="https://acme.gupy.io/job/1",
                locais=[("Campinas", "São Paulo")], modelo="hibrido", tipo="efetivo", descricao="SQL e Power BI")
    return Vaga(**{**base, **k})


def gupy(id=1, **k):
    """Registro no formato da API da Gupy."""
    return {"id": id, "name": "Analista de Dados", "jobUrl": f"https://acme.gupy.io/job/{id}", "careerPageName": "ACME",
            "city": "Campinas", "state": "São Paulo", "workplaceType": "hybrid",
            "type": "vacancy_type_effective", "publishedDate": "2026-12-20T12:00:00.000Z",
            "applicationDeadline": "2027-01-05T00:00:00.000Z", "description": "SQL e Power&nbsp;BI", **k}


def inhire(id="1", **k):
    """Registro da lista de uma empresa na InHire."""
    return {"jobId": id, "displayName": "Analista de Dados", "status": "published", "workplaceType": "Hybrid",
            "location": "Campinas, SP, BR", "locationCity": "Campinas", "locationState": "SP", **k}


def pagina(*registros):
    return {"data": list(registros), "pagination": {"total": len(registros), "limit": 100, "offset": 0}}


class Texto(unittest.TestCase):
    def test_termos(self):
        t = normalizar("Analista de Gestão • BI/SQL•Python (C++)")
        for termo in ("gestao", "GESTÃO", "bi", "sql", "python", "c++", "analista de gestão", "sql + analista", "analist*"):
            self.assertTrue(contem(t, termo), termo)
        for termo in ("gest", "analista gestao", "c", "sql + java", "nalista*"):
            self.assertFalse(contem(t, termo), termo)
        self.assertFalse(contem(normalizar("Biologia"), "bi"))
        self.assertTrue(contem(normalizar("Engenheira de Processos"), "engenheir* de processo*"))

    def test_palavras_coladas_pela_gupy(self):
        self.assertEqual(descolar("Conceitos LeanPower BIDesejável: PowerBI"), "Conceitos Lean Power BI Desejável: Power BI")
        r = avaliar(vaga(descricao="Excel intermediárioPower BIDomínio de JavaScript"),
                    montar({"buscas": ["dados"], "pontos": {"power bi": 1, "javascript": 1}}), HOJE)
        self.assertEqual(r.pontos, 2)

    def test_lugares(self):
        self.assertEqual([sigla(x) for x in ("São Paulo", "sp", "Santa Catarina", "Bavaria", "")], ["SP", "SP", "SC", "", ""])
        for texto, esperado in (        # formatos vistos nas páginas do C6 Bank, Stone, QuintoAndar, VTEX, Wildlife e GitLab
            ("Campinas, São Paulo, Brazil", [("Campinas", "SP")]),
            ("São Paulo, Brazil", [("São Paulo", "SP")]),
            ("São Paulo - SP", [("São Paulo", "SP")]),
            ("Brasília, Federal District, Brazil", [("Brasília", "DF")]),
            ("Rio de Janeiro; São Paulo, Sao Paulo, Brazil", [("Rio de Janeiro", "RJ"), ("São Paulo", "SP")]),
            ("Santa Catarina, Brasil", [("", "SC")]),
            ("Ji-Paraná/RO", [("Ji-Paraná", "RO")]),
            ("Remote, Canada; Remote, United States", [("Canada", ""), ("United States", "")]),
            ("Brasil", []), ("Remoto", []), ("Remote - Brazil", []), (None, []),
        ):
            self.assertEqual(lugares(texto), esperado, texto)
        for local in ("Remote - Brazil", "LATAM", "Curitiba", "Worldwide", "Remote", ""):
            self.assertTrue(no_brasil(local), local)
        for local in ("Remote - US", "Berlin, Germany", "North America", "USA Only"):
            self.assertFalse(no_brasil(local), local)

    def test_modelo(self):
        self.assertEqual(modelo_do_texto("Analista (Híbrido)"), "hibrido")
        self.assertEqual(modelo_do_texto("Analista - Remote, Brazil"), "remoto")
        self.assertEqual(modelo_do_texto("Analista", "Vaga 100% remota"), "remoto")
        self.assertEqual(modelo_do_texto("Analista", "Atuação 100% presencial no escritório"), "presencial")
        self.assertEqual(modelo_do_texto("Analista", "Auxílio home office para contratos híbridos ou remotos. #LI-Onsite"), "presencial")
        self.assertEqual(modelo_do_texto("Analista", "atuar no modelo presencial híbrido, de três a cinco vezes por semana"), "hibrido")
        for solto in ("Prestar suporte remoto", "Auxílio home office para contratos híbridos ou remotos", "Nuvem híbrida",
                      "Presencial Flexível: varia com a função, podendo ser totalmente presencial para frentes de negócio"):
            self.assertEqual(modelo_do_texto("Analista", solto), "", solto)


class PerfilTest(unittest.TestCase):
    def test_exemplo_do_repositorio_e_valido(self):
        self.assertIn("campinas", carregar("vagas/perfil.exemplo.toml").cidades)

    def test_padroes(self):
        p = montar({"buscas": ["analista de dados"]})
        self.assertEqual((p.precisa, p.modelos, p.minimo, p.gupy), (["analista de dados"], {"remoto", "hibrido", "presencial"}, 0, True))

    def test_erros_sao_apontados(self):
        b = {"buscas": ["x"]}
        for dados, trecho in (
            ({}, "falta a lista buscas"),
            ({**b, "local": {"cidade": ["Campinas"]}}, "local.cidade"),
            ({"local": {"buscas": ["x"]}}, "local.buscas"),
            ({**b, "local": {"modelos": ["remota"]}}, "local.modelos"),
            ({**b, "local": {"estados": ["XX"]}}, "XX"),
            ({"buscas": "analista"}, "lista de textos"),
            ({"buscas": ["***"]}, "lista de textos"),
            ({**b, "pontos": {"sql": "3"}}, "sql"),
            ({**b, "pontos": {"sql": True}}, "sql"),
            ({**b, "avisar": {"minimo": "3"}}, "avisar.minimo"),
            ({**b, "fontes": {"gupy": "sim"}}, "fontes.gupy"),
            ({**b, "fontes": {"inhire": "cielo"}}, "fontes.inhire"),
        ):
            with self.assertRaisesRegex(ErroPerfil, trecho):
                montar(dados)

    def test_arquivo(self):
        with tempfile.TemporaryDirectory() as d:
            arq = os.path.join(d, "p.toml")
            with open(arq, "w", encoding="utf-8-sig") as f:        # Bloco de Notas grava com BOM
                f.write('buscas = ["ação"]')
            self.assertEqual(carregar(arq).buscas, ["ação"])
            with open(arq, "w", encoding="utf-8") as f:
                f.write('buscas = ["a"]\n[pontos]\npower bi = 3')
            with self.assertRaisesRegex(ErroPerfil, "aspas"):
                carregar(arq)
            with self.assertRaisesRegex(ErroPerfil, "perfil.exemplo.toml"):
                carregar(os.path.join(d, "nao_existe.toml"))


class Filtro(unittest.TestCase):
    def motivo(self, perfil=None, **k):
        return avaliar(vaga(**k), montar(perfil or PERFIL), HOJE).motivo

    def test_titulo_e_tipo(self):
        self.assertEqual(self.motivo(), "")
        self.assertEqual(self.motivo(titulo="Analista Sênior de Dados"), "")
        self.assertEqual(self.motivo(titulo="Analista Fiscal"), SEM_TERMO)
        self.assertIn("estagi*", self.motivo(titulo="Analista de Dados - Estágio"))
        self.assertIn("banco de talentos", self.motivo(tipo="banco de talentos"))

    def test_prazo(self):
        self.assertEqual(self.motivo(prazo=HOJE), "")
        self.assertIn("encerradas", self.motivo(prazo="2026-12-21"))

    def test_local(self):
        longe = dict(locais=[("Manaus", "Amazonas")])
        self.assertIn("Manaus", self.motivo(**longe))
        self.assertIn("Manaus", self.motivo(modelo="", **longe))
        self.assertEqual(self.motivo(modelo="remoto", **longe), "")
        self.assertEqual(self.motivo(locais=[("Joinville", "Santa Catarina")]), "")
        self.assertEqual(self.motivo(locais=[("Manaus", "AM"), ("Campinas", "SP")]), "")        # basta uma das cidades
        self.assertEqual(self.motivo(locais=[]), "")                                    # na dúvida, mostra
        self.assertIn("fora do Brasil (Bogotá)", self.motivo(modelo="remoto", locais=[("Bogotá", "")], brasil=False))
        self.assertEqual(self.motivo({"buscas": ["analista de dados"]}, **longe), "")   # sem lista: país todo

    def test_so_remoto(self):
        p = {"buscas": ["analista de dados"], "local": {"modelos": ["remoto"]}}
        self.assertEqual(self.motivo(p, modelo="remoto"), "")
        self.assertEqual(self.motivo(p, modelo="hibrido"), "não é remota")
        self.assertEqual(self.motivo(p, modelo=""), "não informa se é remota")

    def test_sem_remoto(self):
        p = {"buscas": ["analista de dados"], "local": {"modelos": ["híbrido"], "cidades": ["Campinas"]}}
        self.assertEqual(self.motivo(p), "")
        self.assertEqual(self.motivo(p, modelo="remoto"), "é remota")
        self.assertEqual(self.motivo(p, modelo="presencial"), "é presencial")

    def test_pontos(self):
        r = avaliar(vaga(descricao="Inglês fluente, SQL, Power BI, SQL"), montar(PERFIL), HOJE)
        self.assertEqual((r.pontos, r.termos), (4, [("power bi", 3), ("sql", 2), ("ingles fluente", -1)]))


class Fontes(unittest.TestCase):
    def ler(self, fonte, *respostas):
        with mock.patch.object(fontes, "http_json", side_effect=list(respostas)) as h:
            with contextlib.redirect_stdout(io.StringIO()) as tela:
                vagas = fonte.buscar(fonte.alvos[0])
        self.chamadas, self.tela = h.call_args_list, tela.getvalue()
        return vagas

    def test_gupy(self):
        v = self.ler(Gupy(["x"]), pagina(gupy()))[0]
        self.assertEqual((v.uid, v.titulo, v.empresa, v.modelo, v.tipo, v.publicada, v.prazo),
                         ("gupy:1", "Analista de Dados", "ACME", "hibrido", "efetivo", "2026-12-20", "2027-01-05"))
        self.assertEqual((v.onde, v.brasil), ("Campinas/SP", True))
        self.assertEqual(normalizar(v.descricao), "sql e power bi")
        vazia = self.ler(Gupy(["x"]), pagina(gupy(city="", state="", description=None, applicationDeadline=None,
                                                  workplaceType="remote", type="vacancy_type_talent_pool")))[0]
        self.assertEqual((vazia.brasil, vazia.locais, vazia.modelo, vazia.tipo, vazia.prazo), (True, [], "remoto", "banco de talentos", ""))

    def test_gupy_cidade_sem_estado(self):      # valores vistos na API
        for cidade, brasil, onde in (("Bogotá, D.c.", False, "Bogotá, D.c."), ("Lima", False, "Lima"),
                                     ("Belo Horizonte Mg", True, "Belo Horizonte/MG"), ("Curitiba", True, "Curitiba")):
            v = self.ler(Gupy(["x"]), pagina(gupy(city=cidade, state="")))[0]
            self.assertEqual((v.brasil, v.onde), (brasil, onde))

    def test_gupy_pagina_ate_o_fim_e_avisa_quando_corta(self):
        # Como na API real: a primeira página diz "total: 100" mesmo havendo mais
        p1, p2 = [gupy(i) for i in range(100)], [gupy(i) for i in range(100, 130)]
        self.assertEqual(len(self.ler(Gupy(["x"]), pagina(*p1), pagina(*p2))), 130)
        self.assertEqual([c.args[1]["offset"] for c in self.chamadas], [0, 100])
        self.assertEqual(len(self.ler(Gupy(["x"]), pagina(*p1), pagina())), 100)
        self.assertEqual(self.tela, "")
        with mock.patch.object(Gupy, "MAX_PAGINAS", 1):
            self.assertEqual(len(self.ler(Gupy(["x"]), pagina(*p1))), 100)
        self.assertIn("mais de 100 resultados", self.tela)

    def test_greenhouse(self):
        v = self.ler(Greenhouse(["acme"]), {"jobs": [{
            "id": 7, "title": "BI Analyst", "absolute_url": "https://boards.greenhouse.io/acme/jobs/7", "company_name": "Acme",
            "location": {"name": "Remote - Brazil"}, "updated_at": "2026-12-01T00:00:00-05:00",
            "content": "&lt;p&gt;SQL &amp;amp; Power BI&lt;/p&gt;"}]})[0]
        self.assertEqual((v.empresa, v.modelo, v.brasil, v.publicada), ("Acme", "remoto", True, "2026-12-01"))
        self.assertEqual(v.descricao.strip(), "SQL & Power BI")

    ANUNCIO = {"description": "<p>SQL &amp; Power BI</p>", "publishedAt": "2026-12-01T10:00:00.000Z", "contractType": ["CLT"]}

    def test_inhire(self):
        cozinha = inhire("2", displayName="Cozinheiro", workplaceType="On-site", location="Bogotá, Bogotá, CO", locationCity="Bogotá", locationState="Bogotá")
        remota = inhire("3", workplaceType="Remote", location="BR", locationCity=None, locationState=None)
        v, outra, da_area = self.ler(
            InHire(["acme"], lambda v: v.titulo == "Analista de Dados"),
            {"tenantName": "ACME", "jobsPage": [inhire(), cozinha], "otherCareerPages": [{"careerPage": "ti", "name": "TI"}]},
            {"tenantName": "ACME", "jobsPage": [inhire(), remota]}, self.ANUNCIO, {**self.ANUNCIO, "contractType": None})
        # As duas listas e o anúncio só das duas que interessam; a vaga repetida nas duas páginas é lida uma vez
        self.assertEqual([c.args[0].removeprefix(InHire.URL) for c in self.chamadas], ["", "/careerPage/ti", "/1", "/3"])
        self.assertTrue(all(c.kwargs["headers"] == {"X-Tenant": "acme"} for c in self.chamadas))
        self.assertEqual((v.uid, v.empresa, v.link, v.onde, v.brasil, v.modelo, v.tipo, v.publicada),
                         ("inhire:1", "ACME", "https://acme.inhire.app/vagas/1/vaga", "Campinas/SP", True, "hibrido", "CLT", "2026-12-01"))
        self.assertEqual(normalizar(v.descricao), "sql power bi")
        self.assertEqual((outra.brasil, outra.modelo, outra.descricao), (False, "presencial", ""))
        self.assertEqual((da_area.locais, da_area.brasil, da_area.modelo, da_area.tipo), ([], True, "remoto", ""))

    def test_inhire_vaga_que_saiu_do_ar(self):
        lista = {"tenantName": "ACME", "jobsPage": [inhire("1"), inhire("2")]}      # sem páginas por área, o campo não vem
        fonte = InHire(["acme"], lambda v: True)
        fechada = RuntimeError('HTTP 404: {"message":"Job page not found"}')
        self.assertEqual([v.id for v in self.ler(fonte, lista, fechada, self.ANUNCIO)], ["2"])
        with self.assertRaisesRegex(RuntimeError, "HTTP 500"):
            self.ler(fonte, lista, RuntimeError("HTTP 500: x"))

    def test_adzuna(self):
        with mock.patch.dict(os.environ, {"ADZUNA_APP_ID": "a", "ADZUNA_APP_KEY": "b"}):
            v = self.ler(Adzuna(["x"]), {"results": [{
                "id": "9", "title": "<strong>Analista</strong> de Dados", "redirect_url": "https://www.adzuna.com.br/9",
                "company": {"display_name": "ACME"}, "created": "2026-12-19T10:00:00Z", "description": "SQL",
                "location": {"display_name": "Campinas, São Paulo", "area": ["Brasil", "São Paulo", "Campinas"]}}]})[0]
        self.assertEqual((v.titulo, v.onde, v.modelo), ("Analista de Dados", "Campinas/SP", ""))

    def test_falha_nao_derruba_as_outras_e_aparece(self):
        def responder(url, params=None, **_):
            if params["jobName"] == "a":
                raise RuntimeError("HTTP 500: x")
            return pagina(gupy()) if params["jobName"] == "b" else pagina({"id": 1})
        with mock.patch.object(fontes, "http_json", side_effect=responder):
            vagas, falhas = fontes.coletar([Gupy(["a", "b", "c"])], log=lambda *_: None)
        self.assertEqual(len(vagas), 1)
        self.assertEqual(falhas, ["gupy (a): HTTP 500: x", "gupy (c): campo 'name' não veio na resposta (a API mudou?)"])

    def test_gupy_sem_nenhum_resultado_e_falha(self):
        with mock.patch.object(fontes, "http_json", return_value=pagina()):
            _, falhas = fontes.coletar([Gupy(["a"])], log=lambda *_: None)
        self.assertIn("nenhuma vaga", falhas[0])

    def test_repetidas(self):
        g, a = vaga(id="1"), vaga(fonte="adzuna", id="8", empresa="Acme", titulo="ANALISTA DE DADOS")
        outra = vaga(id="2")                                # mesma empresa e cargo, outra vaga
        copia = vaga(fonte="adzuna", id="9", titulo="BI"), vaga(fonte="adzuna", id="10", titulo="BI")
        self.assertEqual([v.uid for v in sem_repetidas([g, vaga(id="1"), outra, a, *copia])], ["gupy:1", "gupy:2", "adzuna:9"])


class Saida(unittest.TestCase):
    RUIM = dict(titulo="Analista [x](http://mal.com) <img src=x> @fulano #12 | a*b", empresa="A & B <script>",
                link="https://x.io/job/(1) a?b=c%20d")

    def test_texto_de_fora_nao_vira_formatacao(self):
        with mock.patch.object(saida, "http_json") as h, mock.patch.dict(os.environ, {"GITHUB_TOKEN": "t"}):
            saida.criar_issue("dona/repo", [Resultado(vaga(**self.RUIM))], HOJE, "r.md")
        corpo = h.call_args.kwargs["body"]
        self.assertEqual(corpo["assignees"], ["dona"])
        self.assertEqual(corpo["title"], "1 vaga nova (22/12)")
        for proibido in ("<img", "<script", "@fulano", "#12", " | a*b"):
            self.assertNotIn(proibido, corpo["body"])
        self.assertNotRegex(corpo["body"], r"(?<!\\)\]\(http://mal")
        self.assertIn("](https://x.io/job/%281%29%20a?b=c%20d)", corpo["body"])

    def test_link_que_nao_e_http_some(self):
        self.assertNotIn("javascript", saida._item(Resultado(vaga(link="javascript:alert(1)")), HOJE))

    def test_telegram_cabe_no_limite(self):
        novas = [Resultado(vaga(id=str(i), titulo="Analista de Dados <Sr> " + "x" * 80), pontos=5, termos=[("sql", 5)]) for i in range(60)]
        texto = saida.texto_telegram(novas, HOJE)
        self.assertLess(len(texto), 4096)
        self.assertIn("&lt;Sr&gt;", texto)
        mostradas = texto.count("<a href")
        self.assertIn(f"E mais {60 - mostradas} no relatório", texto)

    def test_pontos_mostram_a_conta(self):
        self.assertEqual(saida.pontos(Resultado(vaga(), pontos=1, termos=[("kaizen*", 1)])), "1 ponto: kaizen (1)")
        self.assertEqual(saida.pontos(Resultado(vaga(), pontos=2, termos=[("mapear + processo*", 3), ("sql", -1)])),
                         "2 pontos: mapear e processo (3), sql (-1)")
        self.assertEqual(saida.pontos(Resultado(vaga(), pontos=0)), "")

    def test_datas_de_outro_ano(self):
        d = saida.detalhes(vaga(publicada="2026-12-20", prazo="2027-01-05"), HOJE)
        self.assertEqual(d, "Campinas/SP · híbrido · efetivo · publicada 20/12 · inscrições até 05/01/2027")


class Ciclo(unittest.TestCase):
    """O programa inteiro, com a rede simulada."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pasta, self.perfil = os.path.join(tmp.name, "saida"), os.path.join(tmp.name, "p.toml")
        self.escrever_perfil("")
        limpo = mock.patch.dict(os.environ)
        limpo.start()
        self.addCleanup(limpo.stop)
        for v in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "ADZUNA_APP_ID", "ADZUNA_APP_KEY"):
            os.environ.pop(v, None)
        os.environ.update(GITHUB_REPOSITORY="dona/repo", GITHUB_TOKEN="t")

    def escrever_perfil(self, resto):
        with open(self.perfil, "w", encoding="utf-8") as f:
            f.write('buscas = ["analista de dados"]\n[pontos]\nsql = 2\n[avisar]\nminimo = 2\n' + resto)

    def rodar(self, *registros, issue=False, dia=HOJE, privado=True, github=None, erro_fonte=None, opcoes=()):
        """Devolve (código de saída, corpos das issues criadas, tela)."""
        issues = []

        def api_github(url, body=None, **_):
            if body is None:
                return {"private": privado}
            if github:
                raise RuntimeError(github)
            issues.append(body["body"])
        fonte = {"side_effect": RuntimeError(erro_fonte)} if erro_fonte else {"return_value": pagina(*registros)}
        args = ["--perfil", self.perfil, "--pasta", self.pasta, *opcoes] + (["--issue"] if issue else [])
        with mock.patch.object(fontes, "http_json", **fonte) as self.busca, \
                mock.patch.object(saida, "http_json", side_effect=api_github), \
                contextlib.redirect_stdout(io.StringIO()) as tela:
            codigo = cli.main(args, hoje=dia)
        return codigo, issues, tela.getvalue()

    def relatorio(self):
        with open(os.path.join(self.pasta, "relatorio.md"), encoding="utf-8") as f:
            return f.read()

    def test_avisa_uma_vez_so(self):
        codigo, issues, _ = self.rodar(gupy(1), gupy(2, name="Cozinheiro"), issue=True)
        self.assertEqual((codigo, len(issues)), (0, 1))
        self.assertIn("job/1", issues[0])
        self.assertNotIn("Cozinheiro", issues[0])
        self.assertIn("## Novas (1)", self.relatorio())
        codigo, issues, _ = self.rodar(gupy(1), gupy(3), issue=True, dia="2026-12-23")
        self.assertEqual(len(issues), 1)
        self.assertNotIn("job/1)", issues[0])
        self.assertIn("job/3)", issues[0])
        self.assertIn("vista desde 22/12", self.relatorio())
        self.assertEqual(self.rodar(gupy(1), gupy(3), issue=True, dia="2026-12-24")[1], [])

    def test_dias_nao_repete_nem_perde_vaga_sem_o_registro(self):
        registros = [gupy(int(d), publishedDate=f"2026-12-{d}T12:00:00.000Z") for d in ("18", "19", "20", "21", "22")]
        vistas = []
        for dia, dias in (("2026-12-21", "3"), ("2026-12-22", "1"), ("2026-12-23", "1")):     # segunda, terça e quarta
            tela = self.rodar(*registros, gupy(99, publishedDate=None), dia=dia, opcoes=["--dias", dias])[2]
            vistas += re.findall(r"job/(\d+)", tela)
            os.remove(os.path.join(self.pasta, "estado.json"))
        self.assertEqual(sorted(vistas), ["18", "19", "20", "21", "22"])

    def test_aviso_que_nao_chegou_volta_no_dia_seguinte(self):
        codigo, _, tela = self.rodar(gupy(1), issue=True, github="HTTP 403: sem permissão")
        self.assertEqual(codigo, 1)
        self.assertIn("::error::aviso por issue: HTTP 403", tela)
        codigo, issues, _ = self.rodar(gupy(1), issue=True, dia="2026-12-23")
        self.assertEqual((codigo, len(issues)), (0, 1))

    def test_repositorio_publico_nao_busca_nem_grava(self):
        with self.assertRaisesRegex(SystemExit, "é público"):
            self.rodar(gupy(1), issue=True, privado=False)
        self.busca.assert_not_called()
        self.assertFalse(os.path.exists(self.pasta))

    def test_issue_sem_as_variaveis_nao_pula_a_trava(self):
        for falta in ("GITHUB_REPOSITORY", "GITHUB_TOKEN"):
            with mock.patch.dict(os.environ, {falta: ""}), self.assertRaisesRegex(SystemExit, "precisa das variáveis"):
                self.rodar(gupy(1), issue=True)
            self.busca.assert_not_called()
            self.assertFalse(os.path.exists(self.pasta))

    def test_fonte_fora_do_ar_termina_com_erro_e_sai_no_relatorio(self):
        self.rodar(gupy(1))
        codigo, _, tela = self.rodar(erro_fonte="HTTP 403: Monthly usage hard limit exceeded", dia="2026-12-23")
        self.assertEqual(codigo, 1)
        self.assertIn("FALHA: gupy", tela)
        self.assertIn("Falhou nesta busca", self.relatorio())
        self.assertEqual(self.rodar(gupy(1), dia="2026-12-24")[2].count("job/1"), 0)     # não esqueceu o que já avisou

    def test_poucos_pontos_vai_so_para_o_relatorio(self):
        _, issues, _ = self.rodar(gupy(1, description="nada"), issue=True)
        self.assertEqual(issues, [])
        self.assertIn("menos de 2 pontos (1)", self.relatorio())

    def test_mesma_vaga_em_outro_site_nao_avisa_de_novo(self):
        self.escrever_perfil('[fontes]\ngupy = false\ngreenhouse = ["acme"]\n')
        gh = {"id": 5, "title": "Analista de Dados", "absolute_url": "https://gh.io/5", "company_name": "ACME",
              "location": {"name": "Campinas, Brazil"}, "content": "SQL"}
        with mock.patch.object(fontes, "http_json", return_value={"jobs": [gh]}), contextlib.redirect_stdout(io.StringIO()) as t:
            cli.main(["--perfil", self.perfil, "--pasta", self.pasta], hoje=HOJE)
        self.assertIn("1 para avisar", t.getvalue())
        self.escrever_perfil("")
        self.assertIn("0 para avisar", self.rodar(gupy(1), dia="2026-12-23")[2])

    def test_inhire_le_so_os_anuncios_que_passam_no_filtro_da_lista(self):
        self.escrever_perfil('[titulo]\ndescarta = ["estagi*"]\n[local]\nmodelos = ["hibrido"]\n[fontes]\ngupy = false\ninhire = ["acme"]\n')
        anuncio = {"description": "SQL", "publishedAt": "2026-12-01T10:00:00.000Z", "contractType": ["CLT"]}
        respostas = {"": {"tenantName": "ACME", "jobsPage": [
                        inhire("a"), inhire("b", displayName="Cozinheiro"), inhire("c", workplaceType="On-site"), inhire("d")]},
                     "/a": anuncio, "/d": {**anuncio, "contractType": ["Estágio"]}}       # ler "b" ou "c" daria erro
        with mock.patch.object(fontes, "http_json", side_effect=lambda url, **_: respostas[url.removeprefix(InHire.URL)]), \
                contextlib.redirect_stdout(io.StringIO()) as t:
            codigo = cli.main(["--perfil", self.perfil, "--pasta", self.pasta], hoje=HOJE)
        self.assertEqual(codigo, 0, t.getvalue())
        self.assertIn("4 vagas lidas, 1 no perfil, 1 para avisar", t.getvalue())
        self.assertIn("2 pontos: sql (2)", t.getvalue())

    def test_estado_esquece_so_o_que_saiu_do_ar(self):
        self.rodar(gupy(1), gupy(2), dia="2026-01-01")
        self.rodar(gupy(1), dia="2026-12-22")
        with open(os.path.join(self.pasta, "estado.json"), encoding="utf-8") as f:
            self.assertEqual(list(json.load(f)), ["gupy:1"])

    def test_perfil_ausente(self):
        with self.assertRaisesRegex(SystemExit, "perfil.exemplo.toml"):
            cli.main(["--perfil", self.perfil + "x", "--pasta", self.pasta], hoje=HOJE)


class Rede(unittest.TestCase):
    """http_json contra um servidor local de verdade."""

    def setUp(self):
        self.respostas, self.pedidos = [], []
        teste = self

        class H(BaseHTTPRequestHandler):
            def responder(self):
                corpo = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                teste.pedidos.append((self.command, self.path, corpo))
                codigo, texto = teste.respostas.pop(0)
                self.send_response(codigo)
                self.end_headers()
                self.wfile.write(texto.encode())
            do_GET = do_POST = responder

            def log_message(self, *_):
                pass
        srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.url = f"http://127.0.0.1:{srv.server_port}/v"
        for alvo in (mock.patch.object(rede.time, "sleep"), mock.patch.dict(os.environ, {"no_proxy": "127.0.0.1"})):
            alvo.start()
            self.addCleanup(alvo.stop)

    def test_tenta_de_novo_so_quando_adianta(self):
        self.respostas = [(503, "fora"), (429, "calma"), (200, '{"ok": "ção"}')]
        self.assertEqual(rede.http_json(self.url, {"q": "a b"}), {"ok": "ção"})
        self.assertEqual(self.pedidos[0][1], "/v?q=a+b")
        self.respostas, self.pedidos[:] = [(403, "limite")], []
        with self.assertRaisesRegex(RuntimeError, "HTTP 403: limite"):
            rede.http_json(self.url)
        self.assertEqual(len(self.pedidos), 1)

    def test_envio_nao_e_repetido(self):
        self.respostas = [(503, "fora")]
        with self.assertRaisesRegex(RuntimeError, "HTTP 503"):
            rede.http_json(self.url, body={"a": 1})
        self.assertEqual(self.pedidos, [("POST", "/v", b'{"a": 1}')])

    def test_token_com_quebra_de_linha_nao_aparece_no_erro(self):
        self.respostas = [(404, "Not Found")]
        with self.assertRaises(RuntimeError) as e:
            rede.http_json(f"{self.url}/botSEGREDO\n/sendMessage", body={})
        self.assertEqual(str(e.exception), "HTTP 404: Not Found")
        self.assertEqual(self.pedidos[0][1], "/v/botSEGREDO%0A/sendMessage")

    def test_pagina_de_bloqueio(self):
        self.respostas = [(200, "<html>")] * 3
        with self.assertRaisesRegex(RuntimeError, "não é JSON"):
            rede.http_json(self.url)


if __name__ == "__main__":
    unittest.main()
