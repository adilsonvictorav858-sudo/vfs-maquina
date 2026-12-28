"""Painel ao vivo — grava o estado de cada conta e cliente em /tmp/vfs_dash.json
para ser lido pelo scripts/dashboard.py (servidor web).

Integração:
  from core.dash import DASH
  DASH.conta_fase("kazolau01", "login")
  DASH.conta_fase("kazolau01", "OTP", msg="recebido: 123456")
  DASH.cliente_estado("schengen/cliente1", "em_curso", conta="kazolau01")
  DASH.cliente_estado("schengen/cliente1", "feito", resultado={...})
  DASH.banco("kazolau01", 1800)  # 30 min
  DASH.log("mensagem livre")

Estrutura do JSON gravado:
  {
    "iniciado": <ts>,
    "metricas": {"feitos": N, "falhou": N, "em_curso": N},
    "contas": {
       "kazolau01": {"fase": "login", "cliente": "schengen/cliente1",
                     "msg": "OTP recebido", "ts": <ts>, "no_banco_ate": null},
       ...
    },
    "clientes": {
       "schengen/cliente1": {"estado": "em_curso", "conta": "kazolau01",
                              "inicio": <ts>, "tentativas": 2, "ultimo_erro": null},
       ...
    },
    "log": [ {"ts": <ts>, "msg": "..."}, ... últimas 200 ]
  }
"""
import os
import json
import time
import threading


class _Dash:
    def __init__(self, path=None):
        self.path = path or "/tmp/vfs_dash.json"
        self.iniciado = time.time()
        self.contas = {}
        self.clientes = {}
        self.log_buf = []
        self.metricas = {"feitos": 0, "falhou": 0, "em_curso": 0}
        self._lock = threading.Lock()
        self._dirty = True
        # grava periodicamente para reduzir I/O
        self._grav_thread = threading.Thread(target=self._loop_grav, daemon=True)
        self._grav_thread.start()

    def _loop_grav(self):
        while True:
            time.sleep(0.5)
            if self._dirty:
                self._persistir()
                self._dirty = False

    def _persistir(self):
        dados = {
            "iniciado": self.iniciado,
            "agora": time.time(),
            "metricas": dict(self.metricas),
            "contas": {k: dict(v) for k, v in self.contas.items()},
            "clientes": {k: dict(v) for k, v in self.clientes.items()},
            "log": list(self.log_buf[-200:]),
        }
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(dados, f, ensure_ascii=False)
            os.replace(tmp, self.path)
        except Exception:
            pass

    def conta_fase(self, nome, fase, cliente=None, msg=None):
        with self._lock:
            c = self.contas.setdefault(nome, {"fase": "idle", "cliente": None, "msg": None,
                                              "ts": time.time(), "no_banco_ate": None})
            c["fase"] = fase
            if cliente is not None:
                c["cliente"] = cliente
            c["msg"] = msg
            c["ts"] = time.time()
            self._dirty = True

    def banco(self, nome, segundos):
        with self._lock:
            c = self.contas.setdefault(nome, {"fase": "idle", "cliente": None, "msg": None,
                                              "ts": time.time(), "no_banco_ate": None})
            c["no_banco_ate"] = time.time() + segundos
            c["fase"] = "banco"
            c["msg"] = f"pausa {segundos//60} min"
            c["ts"] = time.time()
            self._dirty = True

    def cliente_estado(self, id, estado, conta=None, erro=None, resultado=None, tentativas=None):
        with self._lock:
            c = self.clientes.setdefault(id, {"estado": "pendente", "conta": None, "inicio": time.time(),
                                              "tentativas": 0, "ultimo_erro": None, "resultado": None})
            c["estado"] = estado
            if conta is not None:
                c["conta"] = conta
            if erro is not None:
                c["ultimo_erro"] = str(erro)[:300]
            if resultado is not None:
                c["resultado"] = resultado
            if tentativas is not None:
                c["tentativas"] = tentativas
            if estado == "em_curso":
                c["inicio"] = time.time()
            # actualizar métricas
            m = {"feitos": 0, "falhou": 0, "em_curso": 0}
            for cli in self.clientes.values():
                if cli["estado"] == "feito": m["feitos"] += 1
                elif cli["estado"] == "falhou": m["falhou"] += 1
                elif cli["estado"] == "em_curso": m["em_curso"] += 1
            self.metricas = m
            self._dirty = True

    def log(self, msg):
        with self._lock:
            self.log_buf.append({"ts": time.time(), "msg": str(msg)[:500]})
            if len(self.log_buf) > 400:
                self.log_buf = self.log_buf[-200:]
            self._dirty = True


# singleton (usado pelo orquestrador)
DASH = _Dash()
