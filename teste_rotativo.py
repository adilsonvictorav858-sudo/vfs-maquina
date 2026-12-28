#!/usr/bin/env python3
"""Testa o FACIAL rodando por várias contas+IPs até uma passar o applicants.

Em vez de escolher 1 conta + 1 IP à mão (lento e azarento), este script faz o que
a máquina faz: tenta conta após conta (cada uma com o seu proxy/IP) até uma chegar
ao URN; aí corre o FACIAL e PÁRA (não agenda — seguro para testar).

- Lê config.json (password, cskStr, captcha, centro, missao/pais/rota).
- Lê contas.json (cada linha: label, email, proxy).  1 conta = 1 IP.
- Para cada conta: login -> preparar. Se bloquear (IP mau / 422) -> próxima.
  Se o OTP não chegar / Invalid Logins -> próxima. Se der URN -> FACIAL -> pára.

Uso:
  python teste_rotativo.py passaportes/schengen/teste1
  python teste_rotativo.py passaportes/schengen/teste1 --debug
"""

import os
import sys
import json
import asyncio

from core import vfs, fluxo, facial as FA
from core import fila as F

AQUI = os.path.dirname(os.path.abspath(__file__))
CATEGORIAS = {"schengen": "SCH", "nacional": "LONG"}


def montar_job(pasta_cli):
    pasta_cat = os.path.basename(os.path.dirname(pasta_cli))
    categoria = CATEGORIAS.get(pasta_cat, "SCH")
    fich = [f for f in os.listdir(pasta_cli) if os.path.isfile(os.path.join(pasta_cli, f))]
    pp = F._achar_passaporte(fich)
    faces = F._achar_faces(fich, pp)
    if not pp or not faces:
        return None
    return F.Job(id=f"{pasta_cat}/{os.path.basename(pasta_cli)}", categoria=categoria,
                 pasta_categoria=pasta_cat, pasta=pasta_cli,
                 passaporte=os.path.join(pasta_cli, pp),
                 faces=[os.path.join(pasta_cli, x) for x in faces])


async def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    debug = "--debug" in sys.argv
    if not args:
        print("Uso: python teste_rotativo.py passaportes/schengen/<cliente> [--debug]")
        return
    pasta_cli = os.path.abspath(args[0])
    if not os.path.isdir(pasta_cli):
        print("❌ pasta não existe:", pasta_cli); return

    base = json.load(open(os.path.join(AQUI, "config.json"), encoding="utf-8"))
    if debug:
        base.setdefault("facial", {})["debug"] = True
    raw = json.load(open(os.path.join(AQUI, "contas.json"), encoding="utf-8"))
    contas = raw.get("contas", raw if isinstance(raw, list) else [])

    job = montar_job(pasta_cli)
    if not job:
        print("❌ pasta sem passaporte.png ou sem face.*"); return
    print(f"Cliente: {job.id} · categoria {job.categoria} · {len(job.faces)} cara(s)")
    print(f"Vou rodar por {len(contas)} conta(s) até uma passar o applicants…\n")

    for i, ln in enumerate(contas, 1):
        if not ln.get("email") or "SUBSTITUI" in str(ln.get("proxy", "")):
            continue
        cfg = dict(base)
        cfg["email"] = ln["email"]
        cfg["proxy"] = ln.get("proxy") or base.get("proxy")
        cfg["route"] = base.get("route") or f"{base['countrycode']}/en/{base['missioncode']}"
        lbl = ln.get("label") or ln["email"].split("@")[0]
        print(f"── [{i}/{len(contas)}] {lbl} ──────────────────")
        try:
            login_res = await asyncio.to_thread(vfs.login, cfg, lambda m: print("  " + m), debug)
        except Exception as e:
            print(f"  ⚠ login rebentou: {str(e)[:80]} — próxima"); continue
        if not login_res.get("ok"):
            print(f"  ⏭ login falhou: {login_res.get('erro')} — próxima"); continue
        print("  ✅ login OK")

        prep = await asyncio.to_thread(fluxo.preparar, login_res, cfg, job, lambda m: print("  " + m))
        if not prep["ok"]:
            cl = prep.get("classe")
            if cl == "ja_agendado":
                print("  ℹ️ este passaporte já tem marcação — usa outro cliente para testar o facial"); return
            print(f"  ⏭ {cl}: {prep['erro']} — próxima")
            continue

        # chegámos ao URN! corre o facial e pára.
        print(f"\n  🎯 URN {prep['urn']} nesta conta/IP! A correr o FACIAL…")
        r = await FA.verificar(login_res, cfg, prep, job, lambda m: print("  " + m))
        if r["ok"]:
            print("\n🎉🎉 FACIAL APROVADO — máquina completa de ponta a ponta!")
        else:
            print(f"\n⚠️ Facial não passou: {r['erro']}" + (" (fatal)" if r.get("fatal") else ""))
            print("   (Mas chegámos ao facial — agora é afinar essa última peça.)")
        return

    print("\n❌ Nenhuma conta passou. Provável: OTP esgotado nas contas de hoje, ou IPs todos marcados.")
    print("   Tenta com contas frescas (OTP por gastar) e/ou mais sessões do MarsProxies.")


if __name__ == "__main__":
    asyncio.run(main())
