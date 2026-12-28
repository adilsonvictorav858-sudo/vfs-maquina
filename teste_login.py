# -*- coding: utf-8 -*-
"""Testa se o LOGIN passa o edge do Cloudflare — SEM gastar OTP.
Usa password ERRADA de propósito: o servidor responde "Invalid Logins" e
NÃO manda OTP. Assim vemos se o POST /user/login é desafiado pelo Cloudflare
ou se chega à aplicação (com a assinatura limpa, sem cf_clearance).
Uso:  py -3.15 teste_login.py host:port:user:pass      (um proxy marsproxies cru)
      py -3.15 teste_login.py http://user:pass@host:porta
      py -3.15 teste_login.py                            (usa o proxy do config.json)
"""
import sys, json
from core import crypto, captcha
from core.http import Sessao
from core.vfs import _corpo_login, VFS_BASE


def proxy_do_arg(a):
    if a.startswith("http"):
        return a
    p = a.strip().split(":")
    if len(p) == 4:
        host, port, user, pw = p
        return f"http://{user}:{pw}@{host}:{port}"
    return a


def main():
    cfg = json.load(open("config.json", encoding="utf-8"))
    if len(sys.argv) > 1:
        cfg["proxy"] = proxy_do_arg(sys.argv[1])
    # conta REAL mas password ERRADA -> não manda OTP, não gasta nada
    cfg["email"] = cfg.get("email", "vfs36@kupay.site")
    cfg["password"] = "SenhaErradaDeProposito_123#"

    print("Proxy :", cfg.get("proxy"))
    pub = crypto.carregar_chave(cfg["cskStr"])
    route = cfg.get("route") or f"{cfg['countrycode']}/en/{cfg['missioncode']}"
    sess = Sessao(proxy=cfg.get("proxy"), debug=False)

    print("A resolver Turnstile…")
    token = captcha.resolver_turnstile(cfg)
    cs = crypto.gerar_client_source(pub)
    print("A fazer POST /user/login (password errada de propósito)…\n")
    r = sess.req("POST", VFS_BASE + "/user/login", route=route, clientsource=cs,
                 content_type="application/x-www-form-urlencoded",
                 data=_corpo_login(cfg, pub, token, None),
                 extra_headers={"blackcarpet": " "}, tentativas=1)

    mit = r.headers.get("cf-mitigated")
    txt = r.text or ""
    desafiado = bool(mit) or r.status_code == 403 or "just a moment" in txt.lower()
    print("status      :", r.status_code)
    print("cf-mitigated:", mit)
    print("cf-ray      :", r.headers.get("cf-ray"))
    print("-" * 60)
    if desafiado:
        print("❌ O LOGIN foi DESAFIADO pelo Cloudflare neste IP/assinatura.")
        print("   Se o scanner (teste_edge) passou mas isto não, o endpoint de")
        print("   login é mais protegido → login via browser-híbrido.")
    else:
        print("✅ O LOGIN PASSOU o edge! (resposta da aplicação, não do Cloudflare)")
        print("   Esperado: 'Invalid Logins' porque a password está errada de propósito.")
        print("   → Significa que, com cf_clearance DESLIGADO, o login funciona.")
    print("\nresposta (início):", txt[:180].replace("\n", " "))


if __name__ == "__main__":
    main()
