"""Chamada HTTP em JSON, com nova tentativa quando o erro é passageiro."""
import http.client
import json
import time
import urllib.error
import urllib.parse
import urllib.request

AGENTE = "monitor-vagas/1.0"


def http_json(url, params=None, headers=None, body=None, tentativas=3):
    # Sem codificar, um token colado com quebra de linha daria um erro que mostra o endereço inteiro, token incluso
    url = urllib.parse.quote(url, safe=":/")
    if params:
        url += "?" + urllib.parse.urlencode(params)
    cabecalhos = {"User-Agent": AGENTE, "Accept": "application/json", **(headers or {})}
    dados = None
    if body is not None:
        dados = json.dumps(body).encode()
        cabecalhos["Content-Type"] = "application/json"
        tentativas = 1                      # repetir um envio poderia duplicar o aviso
    for n in range(1, tentativas + 1):
        time.sleep(0.3)                     # pausa entre chamadas, para não pesar nos sites
        try:
            req = urllib.request.Request(url, data=dados, headers=cabecalhos)
            with urllib.request.urlopen(req, timeout=40) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            erro = f"HTTP {e.code}: {e.read().decode(errors='replace')[:200]}"
            if e.code != 429 and e.code < 500:
                break
        except ValueError:
            erro = "a resposta não é JSON (bloqueio ou manutenção?)"
        except (OSError, http.client.HTTPException) as e:   # sem rede, timeout, conexão caída
            erro = f"sem conexão: {getattr(e, 'reason', None) or e}"
        if n < tentativas:
            time.sleep(4 * n)
    raise RuntimeError(erro)
