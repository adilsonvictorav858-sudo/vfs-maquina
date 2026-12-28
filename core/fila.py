"""Fila de trabalhos da máquina.

Cada CLIENTE é uma pasta dentro de uma pasta de categoria:

    passaportes/
      schengen/
        celestino_abel_vunge/
            passaporte.png        <- vai para o OCR
            face.mp4  (ou face.jpg / face1.mp4 face2.mp4 ...)  <- vai para o facial
      nacional/
        joao_pedro/
            passaporte.png
            face.jpg

- A CATEGORIA vem da pasta-mãe (schengen -> SCH, nacional -> LONG), via config.
- O passaporte e a cara estão na MESMA pasta -> nunca se trocam.
- Pode haver várias caras (face1, face2, ...) para o facial tentar outra se a Azure recusar.

A fila é atómica: dois agentes nunca pegam o mesmo cliente (asyncio.Lock).
O estado é gravado em disco (estado.json) para a máquina retomar se reiniciar:
só volta à fila o que NÃO está 'feito'.
"""

import os
import json
import asyncio
from dataclasses import dataclass, field, asdict

IMG_EXT = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")
VID_EXT = (".mp4", ".mov", ".webm", ".y4m", ".avi", ".mkv")


@dataclass
class Job:
    id: str                       # ex.: "schengen/celestino_abel_vunge"
    categoria: str                # visaCategoryCode, ex.: "SCH" ou "LONG"
    pasta_categoria: str          # "schengen" / "nacional"
    pasta: str                    # caminho absoluto da pasta do cliente
    passaporte: str               # caminho da imagem do passaporte
    faces: list = field(default_factory=list)  # caminhos das caras (ordem de tentativa)
    tentativas: int = 0
    estado: str = "pendente"      # pendente | em_curso | feito | falhou
    erro: str = ""
    resultado: dict = None        # {urn, emisRef, amount, currency, data, hora, conta}

    def resumo(self):
        return f"{self.id} [{self.categoria}] faces={len(self.faces)}"


def _achar_passaporte(ficheiros):
    # 1) ficheiro chamado 'passaporte.*'
    for f in ficheiros:
        base = os.path.splitext(f)[0].lower()
        if base == "passaporte" and f.lower().endswith(IMG_EXT):
            return f
    # 2) qualquer imagem que NÃO comece por 'face'
    for f in ficheiros:
        if f.lower().endswith(IMG_EXT) and not f.lower().startswith("face"):
            return f
    return None


def _achar_faces(ficheiros, passaporte):
    faces = []
    for f in ficheiros:
        if f == passaporte:
            continue
        low = f.lower()
        if low.startswith("face") and low.endswith(IMG_EXT + VID_EXT):
            faces.append(f)
    # A liveness tem DUAS etapas: "hold still" + flash, e depois "smile" + "turn
    # your face". Um VÍDEO real da própria pessoa passa ambas de forma robusta (tem
    # movimento natural p/ as etapas activas) E bate com o passaporte (face verify).
    # Por isso preferimos vídeo/gif; foto parada só se não houver vídeo.
    _MOV = VID_EXT + (".gif",)
    faces.sort(key=lambda x: (0 if x.lower().endswith(_MOV) else 1, x.lower()))
    # se não houver nada 'face*', aceita qualquer vídeo/imagem restante como cara
    if not faces:
        for f in ficheiros:
            if f == passaporte:
                continue
            if f.lower().endswith(IMG_EXT + VID_EXT):
                faces.append(f)
    return faces


class Fila:
    def __init__(self, base, mapa_categoria, estado_path=None):
        """base = pasta 'passaportes/'.
        mapa_categoria = {'schengen': 'SCH', 'nacional': 'LONG'} (de config.json)."""
        self.base = base
        self.mapa = mapa_categoria
        self.estado_path = estado_path or os.path.join(os.path.dirname(base.rstrip("/")) or ".", "estado.json")
        self.jobs = {}            # id -> Job
        self._lock = asyncio.Lock()
        self._pendentes = []      # lista de ids por pegar (ordem)

    # ---- montagem ----------------------------------------------------------
    def carregar(self, max_tentativas=6):
        """Lê as pastas e monta os jobs. Funde com o estado gravado (retoma)."""
        gravado = self._ler_estado()
        achados = []
        avisos = []
        for pasta_cat, cat_code in self.mapa.items():
            dir_cat = os.path.join(self.base, pasta_cat)
            if not os.path.isdir(dir_cat):
                continue
            for nome in sorted(os.listdir(dir_cat)):
                pasta_cli = os.path.join(dir_cat, nome)
                if not os.path.isdir(pasta_cli):
                    continue
                ficheiros = [f for f in os.listdir(pasta_cli) if os.path.isfile(os.path.join(pasta_cli, f))]
                pp = _achar_passaporte(ficheiros)
                if not pp:
                    avisos.append(f"{pasta_cat}/{nome}: sem imagem de passaporte — ignorado")
                    continue
                faces = _achar_faces(ficheiros, pp)
                if not faces:
                    avisos.append(f"{pasta_cat}/{nome}: sem cara (face.*) — vai falhar no facial")
                jid = f"{pasta_cat}/{nome}"
                job = Job(
                    id=jid, categoria=cat_code, pasta_categoria=pasta_cat, pasta=pasta_cli,
                    passaporte=os.path.join(pasta_cli, pp),
                    faces=[os.path.join(pasta_cli, x) for x in faces],
                )
                g = gravado.get(jid)
                if g:
                    job.tentativas = g.get("tentativas", 0)
                    job.estado = g.get("estado", "pendente")
                    job.erro = g.get("erro", "")
                    job.resultado = g.get("resultado")
                    # retomar: tudo o que não está 'feito' volta a 'pendente'
                    if job.estado != "feito":
                        job.estado = "pendente"
                self.jobs[jid] = job
                achados.append(jid)
        self.max_tentativas = max_tentativas
        self._pendentes = [j for j in achados if self.jobs[j].estado == "pendente"]
        return avisos

    # ---- claim atómico -----------------------------------------------------
    async def pegar(self):
        """Devolve o próximo job pendente (marca em_curso), ou None quando REALMENTE
        não há mais trabalho (nenhum pendente E nenhum em_curso).

        Se a fila está vazia MAS há jobs em_curso que podem falhar e voltar, ESPERA
        — assim os agentes extra (06-09) não saem cedo demais quando os outros ainda
        estão a processar. Só devolve None quando todos os jobs são 'feito' ou 'falhou'.
        """
        while True:
            async with self._lock:
                while self._pendentes:
                    jid = self._pendentes.pop(0)
                    job = self.jobs[jid]
                    if job.estado == "pendente":
                        job.estado = "em_curso"
                        job.tentativas += 1
                        return job
                # fila vazia. Há jobs em_curso que podem falhar e voltar?
                em_curso = sum(1 for j in self.jobs.values() if j.estado == "em_curso")
                if em_curso == 0:
                    return None   # acabou mesmo
            # há jobs em_curso — espera que algum caia de volta à fila
            await asyncio.sleep(1)

    async def concluir(self, job, resultado):
        async with self._lock:
            job.estado = "feito"
            job.resultado = resultado
            job.erro = ""
            self._persistir()

    async def devolver(self, job, erro, fatal=False):
        """Falha: volta à fila para outro agente tentar, ou marca 'falhou' se esgotou/fatal."""
        async with self._lock:
            job.erro = str(erro)[:300]
            if fatal or job.tentativas >= self.max_tentativas:
                job.estado = "falhou"
            else:
                job.estado = "pendente"
                self._pendentes.append(job.id)   # vai para o fim da fila
            self._persistir()

    def ha_trabalho(self):
        return any(j.estado in ("pendente", "em_curso") for j in self.jobs.values())

    # ---- estado em disco ---------------------------------------------------
    def _ler_estado(self):
        try:
            with open(self.estado_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def _persistir(self):
        dados = {}
        for jid, j in self.jobs.items():
            dados[jid] = {"estado": j.estado, "tentativas": j.tentativas,
                          "erro": j.erro, "resultado": j.resultado}
        tmp = self.estado_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(dados, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.estado_path)

    def resumo(self):
        c = {"pendente": 0, "em_curso": 0, "feito": 0, "falhou": 0}
        for j in self.jobs.values():
            c[j.estado] = c.get(j.estado, 0) + 1
        return c
