# -*- coding: utf-8 -*-
"""Testa os IPs ISP static — SEM gastar OTP (email falso + password errada).
Diz quais estão PRONTO para login. Depois metemos os bons no contas.json.
Uso:  py -3.15 teste_isp.py
"""
import json
from core import crypto, captcha
from core.http import Sessao
from core.vfs import _corpo_login, VFS_BASE

# ISP static (ip:porta:user:pass) -> URL
RAW = [
    "92.61.107.199:44444:adilson:adilson",
    "185.106.193.244:44444:adilson:adilson",
    "92.61.97.246:44444:adilson:adilson",
    "102.212.56.128:44444:adilson:adilson",
    "185.106.192.14:44444:adilson:adilson",
    "185.106.193.242:44444:adilson:adilson",
    "92.61.97.51:44444:adilson:adilson",
    "102.212.56.155:44444:adilson:adilson",
]
FAKE_EMAIL = "scan_zzz_naoexiste@kupay.site"


def url(raw):
    ip, porta, user, pw = raw.split(":")
    return f"http://{user}:{pw}@{ip}:{porta}"


def classifica(status, body, cfmit):
    b = (body or "").lower()
    if cfmit or "just a moment" in b:
        return "CF"
    if "429201" in b or status == 429:
        return "RATE"
    if "403201" in b:
        return "CAPTCHA"
    if "invalid logins" in b or "413" in b or status == 200:
        return "PRONTO"
    return f"? ({status})"


def main():
    cfg = json.load(open("config.json", encoding="utf-8"))
    cfg["email"] = FAKE_EMAIL
    cfg["password"] = "SenhaErrada_123#"
    pub = crypto.carregar_chave(cfg["cskStr"])
    route = cfg.get("route") or f"{cfg['countrycode']}/en/{cfg['missioncode']}"

    print(f"A testar {len(RAW)} IPs ISP static (sem gastar OTP)…\n")
    print(f"{'#':3} {'IP':20} {'RESULTADO':9} detalhe")
    print("-" * 60)
    prontos = []
    for i, raw in enumerate(RAW, 1):
        ip = raw.split(":")[0]
        proxy = url(raw)
        cfg["proxy"] = proxy
        sess = Sessao(proxy=proxy, debug=False)
        try:
            token = captcha.resolver_turnstile(cfg)
            cs = crypto.gerar_client_source(pub)
            r = sess.req("POST", VFS_BASE + "/user/login", route=route, clientsource=cs,
                         content_type="application/x-www-form-urlencoded",
                         data=_corpo_login(cfg, pub, token, None),
                         extra_headers={"blackcarpet": " "}, tentativas=1)
            cat = classifica(r.status_code, r.text, r.headers.get("cf-mitigated"))
            print(f"{i:3} {ip:20} {cat:9} status={r.status_code}")
            if cat == "PRONTO":
                prontos.append((raw, proxy))
        except Exception as ex:
            print(f"{i:3} {ip:20} {'ERRO':9} {str(ex)[:40]}")

    print("-" * 60)
    print(f"ISP PRONTOS para login: {len(prontos)} de {len(RAW)}\n")
    for raw, proxy in prontos:
        print("  ", proxy)


if __name__ == "__main__":
    main()
