#!/usr/bin/env python3
"""Testa SÓ o facial (a parte de risco), isolado, numa pasta de cliente.

Faz: login -> application -> upload/OCR -> applicants (cria o aurn) -> FACIAL.
NÃO agenda nada (pára depois do facial). Serve para afinar a liveness da Azure
sem gastar vagas nem o resto do fluxo.

Uso:
  python teste_facial.py passaportes/schengen/<cliente>          # usa o config.json (1 conta)
  python teste_facial.py passaportes/schengen/<cliente> --debug  # mostra os logs do browser

Dica: se a Azure não passar, experimenta:
  - apontar config.json -> facial.sdkUrl para o MESMO .js que a VFS carrega
    (vê no DevTools/HAR do site, procura 'azure-ai-vision-face-ui')
  - pôr facial.debug = true no config.json para veres a consola do browser
  - trocar a cara (face2.*, face3.*) na pasta
"""

import os
import sys
import json
import asyncio

from core import vfs, fluxo, facial as FA
from core import fila as F

AQUI = os.path.dirname(os.path.abspath(__file__))
CATEGORIAS = {"schengen": "SCH", "nacional": "LONG"}


async def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    debug = "--debug" in sys.argv
    if not args:
        print("Uso: python teste_facial.py passaportes/schengen/<cliente> [--debug]")
        return
    pasta_cli = os.path.abspath(args[0])
    if not os.path.isdir(pasta_cli):
        print("❌ pasta não existe:", pasta_cli); return

    cfg = json.load(open(os.path.join(AQUI, "config.json"), encoding="utf-8"))
    if debug:
        cfg.setdefault("facial", {})["debug"] = True

    # descobre categoria + ficheiros pela estrutura da pasta
    pasta_cat = os.path.basename(os.path.dirname(pasta_cli))
    categoria = CATEGORIAS.get(pasta_cat, "SCH")
    ficheiros = [f for f in os.listdir(pasta_cli) if os.path.isfile(os.path.join(pasta_cli, f))]
    pp = F._achar_passaporte(ficheiros)
    faces = F._achar_faces(ficheiros, pp)
    if not pp:
        print("❌ sem passaporte na pasta"); return
    if not faces:
        print("❌ sem cara (face.*) na pasta"); return
    job = F.Job(id=f"{pasta_cat}/{os.path.basename(pasta_cli)}", categoria=categoria,
                pasta_categoria=pasta_cat, pasta=pasta_cli,
                passaporte=os.path.join(pasta_cli, pp),
                faces=[os.path.join(pasta_cli, x) for x in faces])
    print(f"Cliente: {job.id} · categoria {categoria} · {len(faces)} cara(s)")

    print("🔑 login…")
    login_res = await asyncio.to_thread(vfs.login, cfg, print, debug)
    if not login_res.get("ok"):
        print("❌ login falhou:", login_res.get("erro")); return
    print("✅ login OK")

    print("📄 application -> upload/OCR -> applicants…")
    prep = await asyncio.to_thread(fluxo.preparar, login_res, cfg, job, print)
    if not prep["ok"]:
        print("❌ preparar falhou:", prep["classe"], "-", prep["erro"]); return
    print(f"✅ URN {prep['urn']} · aurn {prep['aurn']}")

    print("🙂 FACIAL (Azure liveness headless)…")
    r = await FA.verificar(login_res, cfg, prep, job, print)
    if r["ok"]:
        print("\n🎉 FACIAL APROVADO — a máquina pode agendar a seguir.")
    else:
        print(f"\n❌ facial não passou: {r['erro']}" + (" (fatal)" if r.get("fatal") else ""))


if __name__ == "__main__":
    asyncio.run(main())
