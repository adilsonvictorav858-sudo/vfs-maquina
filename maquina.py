#!/usr/bin/env python3
"""A MÁQUINA — ponto de entrada.

Lê:
  config.json   -> base partilhada (password, cskStr, captcha, centro, missao/pais/rota)
  contas.json   -> uma linha por conta (label, email, proxy)  [1 conta = 1 proxy]
  passaportes/  -> schengen/<cliente>/  e  nacional/<cliente>/  (passaporte.png + face.*)

Corre todos os agentes até TODOS os passaportes estarem marcados.
A CATEGORIA vem da pasta (schengen->SCH, nacional->LONG) — nunca se edita à mão.

Uso:
  python maquina.py                 # corre a máquina a sério (com facial, quando o Bloco 3 estiver ligado)
  python maquina.py --sem-facial    # testa TODO o resto sem o facial (encanamento ponta-a-ponta)
  python maquina.py --max 30        # até 30 contas em simultâneo (governador de ritmo)
  python maquina.py --pasta ./passaportes
"""

import os
import sys
import json
import asyncio

from core import fila as F
from core import orquestrador as O

AQUI = os.path.dirname(os.path.abspath(__file__))

# Mapas de categorias por rota (schengen vs nacional). Default em uso só se
# o config.json não especificar via "categorias".
#   moz/prt → Schengen=" Schengen ", Nacional="LONG"
#   ago/prt → Schengen="0001",       Nacional="PLLS"
CATEGORIAS_DEFAULT = {
    "moz/prt": {"schengen": "Schengen ", "nacional": "LONG"},
    "ago/prt": {"schengen": "0001", "nacional": "PLLS"},
}


def categorias_para(base):
    """Devolve o mapa {pasta_cat: codigo_vfs} a usar conforme o config."""
    # 1) se o config.json tem um "categorias" explícito, usa esse
    if isinstance(base.get("categorias"), dict):
        return dict(base["categorias"])
    # 2) senão, deriva da rota
    rota = base.get("route") or f"{base.get('countrycode','')}/en/{base.get('missioncode','')}"
    # rota pode ser "moz/en/prt" ou "ago/en/prt"; chave = "<country>/<mission>"
    cc = base.get("countrycode") or rota.split("/")[0]
    mc = base.get("missioncode") or rota.split("/")[-1]
    chave = f"{cc}/{mc}"
    return dict(CATEGORIAS_DEFAULT.get(chave, {"schengen": "Schengen ", "nacional": "LONG"}))


def carregar_json(nome):
    with open(os.path.join(AQUI, nome), "r", encoding="utf-8") as f:
        return json.load(f)


def montar_contas(base):
    """Funde config.json (base) com cada conta de contas.json."""
    try:
        raw = carregar_json("contas.json")
        linhas = raw.get("contas", raw if isinstance(raw, list) else [])
    except FileNotFoundError:
        linhas = [{"label": base.get("email", "conta").split("@")[0],
                   "email": base["email"], "proxy": base.get("proxy")}]
    contas = []
    for ln in linhas:
        if not ln.get("email") or "SUBSTITUI" in str(ln.get("proxy", "")):
            print(f"⚠️  conta ignorada (falta email/proxy): {ln.get('label') or ln.get('email')}")
            continue
        c = dict(base)
        c["label"] = ln.get("label") or ln["email"].split("@")[0]
        c["email"] = ln["email"]
        c["proxy"] = ln.get("proxy") or base.get("proxy")
        c["route"] = base.get("route") or f"{base['countrycode']}/en/{base['missioncode']}"
        contas.append(c)
    return contas


def main():
    args = sys.argv[1:]
    sem_facial = "--sem-facial" in args
    pasta = AQUI + "/passaportes"
    max_sim = 20
    if "--pasta" in args:
        pasta = args[args.index("--pasta") + 1]
    if "--max" in args:
        max_sim = int(args[args.index("--max") + 1])

    base = carregar_json("config.json")
    contas = montar_contas(base)
    if not contas:
        print("❌ Sem contas válidas. Preenche o contas.json.")
        return

    if not os.path.isdir(pasta):
        print(f"❌ Pasta de passaportes não existe: {pasta}")
        print("   Cria:  passaportes/schengen/<cliente>/passaporte.png (+ face.mp4 ou face.jpg)")
        return

    categorias = categorias_para(base)
    print(f"🗂  categorias para a rota {base.get('countrycode','?')}/{base.get('missioncode','?')}: {categorias}")
    fila = F.Fila(pasta, categorias, estado_path=os.path.join(AQUI, "estado.json"))
    # max_tentativas = pelo menos 1 por cada conta + 50% de margem (p/ caras alternativas)
    _mt = max(8, int(len(contas) * 1.5))
    avisos = fila.carregar(max_tentativas=_mt)
    print(f"🧪 cada cliente pode ser tentado até {_mt} vezes (contas={len(contas)})")
    for a in avisos:
        print("⚠️ ", a)
    if not fila.jobs:
        print("❌ Nenhum cliente encontrado em", pasta)
        return

    # facial: Caminho A — Chrome local por subprocess (sem Playwright/CDP).
    # MODO DA JANELA (por omissão: "fantasma" — janela real transparente, no fundo,
    # sem taskbar. O Chrome pensa que está visível e renderiza a 100%, mas tu não vês):
    #   --visivel      → janela no ecrã (debug)
    #   --minimizada   → barra de tarefas (⚠ Chrome reduz framerate → risco DENIED)
    #   --headless     → NÃO USAR (Azure deteta → DENIED)
    #   (default)      → FANTASMA (transparente + fundo + sem taskbar, render REAL)
    if "--visivel" in args:
        modo_janela = "visivel"
    elif "--minimizada" in args:
        modo_janela = "minimizada"
    elif "--fantasma" in args:
        modo_janela = "fantasma"
    elif "--xvfb" in args:
        modo_janela = "xvfb"
    elif "--headless" in args:
        modo_janela = "headless"
    else:
        # Auto-detect por SO:
        #  - Linux   → xvfb   (display virtual real, invisível, render 100%)
        #  - Windows → visivel (único que GARANTIDAMENTE passa a Azure sem hardware)
        if os.name == "nt":
            modo_janela = "visivel"
        else:
            modo_janela = "xvfb"
    base.setdefault("facial", {})["modo_janela"] = modo_janela
    for c in contas:
        c.setdefault("facial", {})["modo_janela"] = modo_janela
    facial_fn = None
    if not sem_facial:
        try:
            from core import facial_local as _FL
            from core.facial_local import verificar as facial_fn  # noqa
            # quantas liveness ao mesmo tempo (default 1 = serializado, como o que passa)
            fac_par = 1
            if "--facial" in args:
                fac_par = int(args[args.index("--facial") + 1])
            _FL._FACIAL_MAX = fac_par
            print(f"🙂 facial: Chrome local · janela={modo_janela} · {fac_par} liveness em simultâneo")
        except Exception as e:
            print(f"❌ facial_local não carregou: {e}")
            return

    opts = {"sem_facial": sem_facial, "max_simultaneos": max_sim, "intervalo_arranque": 0.4}
    # log dual: stdout + DASH
    from core.dash import DASH
    def _log(m):
        print(m)
        DASH.log(m)
    try:
        asyncio.run(O.correr(contas, fila, facial_fn=facial_fn, opts=opts, log=_log))
    except KeyboardInterrupt:
        print("\n⏹ parado pelo utilizador. O estado ficou gravado (estado.json) — podes retomar.")


if __name__ == "__main__":
    main()
