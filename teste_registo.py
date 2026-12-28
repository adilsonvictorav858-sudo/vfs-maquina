#!/usr/bin/env python3
"""Cria uma conta VFS nova (registration + ativação) e junta-a ao contas.json.

Uso:
  py -3.15 teste_registo.py vfs17@kupay.site            # usa config.json (password, proxy, rota)
  py -3.15 teste_registo.py vfs17@kupay.site --debug    # mostra os pedidos

Importante:
  - O email tem de ser uma caixa kupay.site legível com a password do config.json
    (é a mesma password para a conta VFS e para ler o email).
  - Usa um IP ISP LIMPO no config.json (senão apanhas o 429001 do CloudFront).
  - A password vem do config.json ('password'); muda-a lá se quiseres outra.
"""
import os
import sys
import json

from core import registo

AQUI = os.path.dirname(os.path.abspath(__file__))


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    debug = "--debug" in sys.argv
    if not args:
        print("Uso: py -3.15 teste_registo.py <email@kupay.site> [--debug]")
        return
    email = args[0].strip()

    cfg = json.load(open(os.path.join(AQUI, "config.json"), encoding="utf-8"))
    print(f"A registar {email} · proxy {cfg.get('proxy','(nenhum)')[:45]}…")

    r = registo.registar(cfg, email, log=print, debug=debug)
    print("\nresultado:", json.dumps(r, ensure_ascii=False)[:400])

    if not r.get("ok"):
        print("❌ registo falhou.")
        return

    # juntar ao contas.json (sem duplicar)
    cpath = os.path.join(AQUI, "contas.json")
    try:
        dc = json.load(open(cpath, encoding="utf-8"))
    except Exception:
        dc = {"contas": []}
    contas = dc.setdefault("contas", [])
    if not any((c.get("email") == email) for c in contas):
        label = email.split("@")[0]
        contas.append({"label": label, "email": email, "proxy": cfg.get("proxy", "")})
        json.dump(dc, open(cpath, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        print(f"✅ conta juntada ao contas.json ({label}).")
    else:
        print("ℹ️ já estava no contas.json.")

    if r.get("ativado"):
        print("🎉 conta ativada — pronta a usar.")
    else:
        print("⚠️ conta registada mas ativação não confirmada. "
              "Abre o email e confirma; se o link não ativar sozinho, manda-me "
              "um HAR do clique no link de ativação para eu ligar esse passo.")


if __name__ == "__main__":
    main()
