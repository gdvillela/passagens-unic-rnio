"""Testes do monitor de vagas, sem rede. Rodar: python -m unittest"""
import contextlib
import io
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

from vagas import cli, fontes, rede, saida
from vagas.filtro import SEM_TERMO, Resultado, avaliar
from vagas.fontes import Adzuna, Greenhouse, Gupy, Remotive, Vaga, sem_repetidas
from vagas.perfil import ErroPerfil, carregar, montar
from vagas.texto import cidade_de, contem, modelo_do_texto, no_brasil, normalizar, sigla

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
                cidade="Campinas", estado="São Paulo", modelo="hibrido", tipo="efetivo", descricao="SQL e Power BI")
    return Vaga(**{**base, **k})


def gupy(id=1, **k):
    """Registro no formato da API da Gupy."""
    return {"id": id, "name": "Analista de Dados", "jobUrl": f"https://acme.gupy.io/job/{id}", "careerPageName": "ACME",
            "city": "Campinas", "state": "São Paulo", "country": "Brasil", "workplaceType": "hybrid", "isRemoteWork": False,
            "type": "vacancy_type_effective", "publishedDate": "2026-12-20T12:00:00.000Z",
            "applicationDeadline": "2027-01-05", "description": "<p>SQL e <b>Power&nbsp;BI</b></p>", **k}


def pagina(*registros, total=None):
    return {"data": list(registros), "pagination": {"total": len(registros) if total is None else total}}


class Texto(unittest.TestCase):
    def test_termos(self):
        t = normalizar("Analista de Gestão • BI/SQL•Python (C++)")
        for termo in ("gestao", "GESTÃO", "bi", "sql", "python", "c++", "analista de gestão", "sql + analista", "analist*"):
            self.assertTrue(contem(t, termo), termo)
        for termo in ("gest", "analista gestao", "c", "sql + java", "nalista*"):
            self.assertFalse(contem(t, termo), termo)
        self.assertFalse(contem(normalizar("Biologia"), "bi"))
        self.assertTrue(contem(normalizar("Engenheira de Processos"), "engenheir* de processo*"))

    def test_lugares(self):
        self.assertEqual([sigla(x) for x in ("São Paulo", "sp", "Santa Catarina", "Bavaria", "")], ["SP", "SP", "SC", "", ""])
        self.assertEqual([cidade_de(x) for x in ("São Paulo, Brazil", "Brazil, São Paulo", "Remote - Brazil", "Ji-Paraná/RO", None)],
                         ["São Paulo", "São Paulo", "", "Ji-Paraná", ""])
        for local in ("Remote - Brazil", "LATAM", "Curitiba", "Worldwide", "Remote", ""):
            self.assertTrue(no_brasil(local), local)
        for local in ("Remote - US", "Berlin, Germany", "North America", "USA Only"):
            self.assertFalse(no_brasil(local), local)

    def test_modelo(self):
        self.assertEqual(modelo_do_texto("Analista (Híbrido)"), "hibrido")
        self.assertEqual(modelo_do_texto("Analista - Remote, Brazil"), "remoto")
        self.assertEqual(modelo_do_texto("Analista", "Vaga 100% remota"), "remoto")
        self.assertEqual(modelo_do_texto("Analista", "Prestar suporte remoto aos clientes"), "")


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
        longe = dict(cidade="Manaus", estado="Amazonas")
        self.assertIn("Manaus", self.motivo(**longe))
        self.assertIn("Manaus", self.motivo(modelo="", **longe))
        self.assertEqual(self.motivo(modelo="remoto", **longe), "")
        self.assertEqual(self.motivo(cidade="Joinville", estado="Santa Catarina"), "")
        self.assertEqual(self.motivo(cidade="", estado=""), "")                         # na dúvida, mostra
        self.assertIn("fora do Brasil", self.motivo(modelo="remoto", cidade="USA Only", estado="", brasil=False))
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
        self.assertEqual((r.pontos, r.termos), (4, ["power bi", "sql", "menos ingles fluente"]))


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
        self.assertEqual(normalizar(v.descricao), "sql e power bi")
        nulos = self.ler(Gupy(["x"]), pagina(gupy(city=None, state=None, description=None, applicationDeadline=None,
                                                  workplaceType=None, isRemoteWork=True, type="vacancy_type_talent_pool")))[0]
        self.assertEqual((nulos.cidade, nulos.modelo, nulos.tipo, nulos.prazo), ("", "remoto", "banco de talentos", ""))

    def test_gupy_pagina_ate_o_fim_e_avisa_quando_corta(self):
        p1, p2 = [gupy(i) for i in range(100)], [gupy(i) for i in range(100, 130)]
        self.assertEqual(len(self.ler(Gupy(["x"]), pagina(*p1, total=130), pagina(*p2, total=130))), 130)
        self.assertEqual([c.args[1]["offset"] for c in self.chamadas], [0, 100])
        with mock.patch.object(Gupy, "MAXIMO", 100):
            self.assertEqual(len(self.ler(Gupy(["x"]), pagina(*p1, total=130))), 100)
        self.assertIn("130 resultados", self.tela)

    def test_greenhouse(self):
        v = self.ler(Greenhouse(["acme"]), {"jobs": [{
            "id": 7, "title": "BI Analyst", "absolute_url": "https://boards.greenhouse.io/acme/jobs/7", "company_name": "Acme",
            "location": {"name": "Remote - Brazil"}, "updated_at": "2026-12-01T00:00:00-05:00",
            "content": "&lt;p&gt;SQL &amp;amp; Power BI&lt;/p&gt;"}]})[0]
        self.assertEqual((v.empresa, v.modelo, v.brasil, v.publicada), ("Acme", "remoto", True, "2026-12-01"))
        self.assertEqual(v.descricao.strip(), "SQL & Power BI")

    def test_adzuna(self):
        with mock.patch.dict(os.environ, {"ADZUNA_APP_ID": "a", "ADZUNA_APP_KEY": "b"}):
            v = self.ler(Adzuna(["x"]), {"results": [{
                "id": "9", "title": "<strong>Analista</strong> de Dados", "redirect_url": "https://www.adzuna.com.br/9",
                "company": {"display_name": "ACME"}, "created": "2026-12-19T10:00:00Z", "description": "SQL",
                "location": {"display_name": "Campinas, São Paulo", "area": ["Brasil", "São Paulo", "Campinas"]}}]})[0]
        self.assertEqual((normalizar(v.titulo), v.cidade, v.estado, v.modelo), ("analista de dados", "Campinas", "São Paulo", ""))

    def test_remotive(self):
        base = {"title": "BI Analyst", "url": "https://remotive.com/1", "company_name": "Acme",
                "publication_date": "2026-12-18T00:00:00", "description": "<p>SQL</p>"}
        aqui, la = self.ler(Remotive(), {"jobs": [{**base, "id": 1, "candidate_required_location": "LATAM"},
                                                   {**base, "id": 2, "candidate_required_location": "USA"}]})
        self.assertEqual((aqui.brasil, la.brasil, aqui.modelo), (True, False, "remoto"))

    def test_falha_nao_derruba_as_outras_e_aparece(self):
        def responder(url, params=None, **_):
            if params["jobName"] == "a":
                raise RuntimeError("HTTP 500: x")
            return pagina(gupy()) if params["jobName"] == "b" else {"data": [{"id": 1}], "pagination": {"total": 1}}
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
        novas = [Resultado(vaga(id=str(i), titulo="Analista de Dados <Sr> " + "x" * 80), pontos=5, termos=["sql"]) for i in range(60)]
        texto = saida.texto_telegram(novas, HOJE)
        self.assertLess(len(texto), 4096)
        self.assertIn("&lt;Sr&gt;", texto)
        mostradas = texto.count("<a href")
        self.assertIn(f"E mais {60 - mostradas} no relatório", texto)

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

    def rodar(self, *registros, issue=False, dia=HOJE, privado=True, github=None, erro_fonte=None):
        """Devolve (código de saída, corpos das issues criadas, tela)."""
        issues = []

        def api_github(url, body=None, **_):
            if body is None:
                return {"private": privado}
            if github:
                raise RuntimeError(github)
            issues.append(body["body"])
        fonte = {"side_effect": RuntimeError(erro_fonte)} if erro_fonte else {"return_value": pagina(*registros)}
        args = ["--perfil", self.perfil, "--pasta", self.pasta] + (["--issue"] if issue else [])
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

    def test_pagina_de_bloqueio(self):
        self.respostas = [(200, "<html>")] * 3
        with self.assertRaisesRegex(RuntimeError, "não é JSON"):
            rede.http_json(self.url)


if __name__ == "__main__":
    unittest.main()
