"""TESTE do core em Python — login completo + 1 chamada lift-api.
Uso:  python test_login.py
Prova que o core (login por código + agendamento) funciona igual ao Node."""
import json
import sys
import time
from core import vfs, payloads

cfg = json.load(open("config.json", encoding="utf-8"))
mask = lambda s: (s[:8] + "…" + s[-6:]) if s else s

print("═" * 60)
print(f"Conta: {cfg['email']} | rota: {cfg['countrycode']}/{cfg['missioncode']} | proxy: {'sim' if cfg.get('proxy') else 'NÃO'}")
print("═" * 60)

t0 = time.time()
r = vfs.login(cfg, debug=("--debug" in sys.argv))

if not r["ok"]:
    print(f"\n❌ LOGIN FALHOU (etapa {r.get('etapa')}): {r.get('erro')} | HTTP {r.get('status')}")
    if r.get("raw"):
        print("   resposta:", r["raw"])
    sys.exit(2)

print(f"\n✅ LOGIN OK em {time.time()-t0:.1f}s")
print("   accessToken:", mask(r["accessToken"]))
print("   loginUser  :", r["loginUser"])

print("\n🔎 A testar /appointment/application …")
resp = vfs.api_call(r, "POST", "/appointment/application",
                    payloads.p_application(r["loginUser"], {"countryCode": cfg["countrycode"], "missionCode": cfg["missioncode"]}))
print("   HTTP", resp["status"])
if resp["status"] == 200:
    print("\n🎉 PASSOU! Core em Python: login + lift-api por código, sem browser.")
    d = resp["data"]
    d0 = d["data"][0] if isinstance(d.get("data"), list) and d["data"] else d
    if isinstance(d0, dict) and d0.get("urn"):
        print("   URN de exemplo:", d0["urn"])
else:
    print("   resposta:", (resp.get("raw") or "")[:250])
