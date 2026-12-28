"""Descobre os códigos da rota (centro / categoria / subcategoria).
Uso:
  python listar_codigos.py            → lista os CENTROS
  python listar_codigos.py <CENTRO>   → lista CATEGORIAS e SUBCATEGORIAS desse centro
O 'code' da SUBCATEGORIA é o que vai para 'visaCategoryCode' no config.json.
"""
import json
import sys
from core import vfs, masters

cfg = json.load(open("config.json", encoding="utf-8"))
mc, cc = cfg["missioncode"], cfg["countrycode"]

print(f"A entrar na conta {cfg['email']} para descobrir os códigos de {cc}/{mc}…")
r = vfs.login(cfg)
if not r["ok"]:
    print("❌ login falhou:", r.get("erro"))
    sys.exit(1)
print("✅ login OK\n")

if len(sys.argv) < 2:
    centros = masters.listar_centros(r, mc, cc)
    print(f"CENTROS ({len(centros)}):")
    for c in centros:
        print(f"   {c['code']:12}  {c['name']}")
    print("\n→ Corre outra vez com um centro, ex.:  python listar_codigos.py", (centros[0]["code"] if centros else "<CENTRO>"))
else:
    centro = sys.argv[1]
    cats = masters.listar_categorias(r, mc, cc, centro)
    print(f"CATEGORIAS do centro {centro} ({len(cats)}):")
    for cat in cats:
        print(f"   {cat['code']:14}  {cat['name']}")
        subs = masters.listar_subcategorias(r, mc, cc, centro, cat["code"])
        for s in subs:
            print(f"        └─ SUB: {s['code']:16}  {s['name']}  (máx {s['maxApplicants']} aplicantes)")
    print("\n→ No config.json mete:  centerCode = <o centro>,  visaCategoryCode = <o code da SUB que queres>")
