"""O que já foi visto e avisado, para não repetir aviso. Um JSON pequeno, que só muda
quando há vaga nova (bom para guardar no git)."""
import json
import os
from datetime import date, timedelta

GUARDAR_DIAS = 180


class Estado:
    def __init__(self, caminho):
        self.caminho = caminho
        self.vagas = {}             # uid -> {vista, avisada, chave}
        if os.path.exists(caminho):
            with open(caminho, encoding="utf-8") as f:
                self.vagas = json.load(f)

    def registrar(self, vaga, hoje):
        self.vagas.setdefault(vaga.uid, {"vista": hoje, "avisada": "", "chave": vaga.chave})

    def vista_em(self, vaga):
        return self.vagas[vaga.uid]["vista"]

    def ja_avisada(self, vaga):
        """Avisada antes, por este anúncio ou pelo da mesma vaga em outro site."""
        if self.vagas[vaga.uid]["avisada"]:
            return True
        return any(x["avisada"] and x["chave"] == vaga.chave and not uid.startswith(vaga.fonte + ":")
                   for uid, x in self.vagas.items())

    def marcar_avisada(self, vaga, hoje):
        self.vagas[vaga.uid]["avisada"] = hoje

    def limpar(self, abertas, hoje):
        """Esquece vagas antigas que saíram do ar."""
        limite = (date.fromisoformat(hoje) - timedelta(days=GUARDAR_DIAS)).isoformat()
        self.vagas = {uid: x for uid, x in self.vagas.items() if uid in abertas or x["vista"] >= limite}

    def salvar(self):
        temporario = f"{self.caminho}.tmp"
        with open(temporario, "w", encoding="utf-8") as f:
            json.dump(self.vagas, f, ensure_ascii=False, indent=1, sort_keys=True)
        os.replace(temporario, self.caminho)
