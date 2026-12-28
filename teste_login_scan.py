# -*- coding: utf-8 -*-
"""Procura um IP BOM para login — SEM gastar OTP nem contas.
Para cada IP (sessão MarsProxies aleatória de Lisboa) faz um login com email
FALSO + password errada. Classifica a resposta:
  PRONTO    -> 'Invalid Logins' (413) ou 200: captcha OK e IP OK -> usar este IP
  RATE      -> 429201: IP rate-limited (não serve agora)
  CAPTCHA   -> 403201: token recusado (não devia acontecer com a chave nova)
  CF        -> cf-mitigated: desafio Cloudflare
  ERRO      -> rede/proxy
Imprime no fim os proxies PRONTOS para usares no teste_rotativo.
Uso:  py -3.15 teste_login_scan.py          (testa 10 IPs)
      py -3.15 teste_login_scan.py 20        (testa 20 IPs)
"""
import sys, json, random, string
from core import crypto, captcha
from core.http import Sessao
from core.vfs import _corpo_login, VFS_BASE

FAKE_EMAIL = "scan_zzz_naoexiste@kupay.site"   # conta FALSA: nada para trancar, nada de OTP


CIDADE = "braga"      # muda aqui se quiseres outra cidade (lisbon, porto, braga…)
LIFETIME = "59m"


def sessao_marsproxies():
    sid = "".join(random.choices(string.ascii_lowercase + string.digits, k=8))
    user = f"adilson_country-pt_city-{CIDADE}_session-{sid}_lifetime-{LIFETIME}"
    return sid, f"http://adilson:{user}@ultra.marsproxies.com:44443"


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
    global CIDADE
    # 2º argumento opcional = cidade (ex.: py -3.15 teste_login_scan.py 10 lisbon)
    for a in sys.argv[2:]:
        if not a.isdigit():
            CIDADE = a
    print(f"(cidade: {CIDADE}, lifetime: {LIFETIME})")
    n = 10
    if len(sys.argv) > 1 and sys.argv[1].isdigit():
        n = int(sys.argv[1])
    cfg = json.load(open("config.json", encoding="utf-8"))
    cfg["email"] = FAKE_EMAIL
    cfg["password"] = "SenhaErrada_123#"
    pub = crypto.carregar_chave(cfg["cskStr"])
    route = cfg.get("route") or f"{cfg['countrycode']}/en/{cfg['missioncode']}"

    print(f"A testar {n} IPs frescos de Lisboa (sem gastar OTP)…\n")
    print(f"{'#':3} {'SESSÃO':10} {'RESULTADO':9} detalhe")
    print("-" * 60)
    prontos = []
    for i in range(1, n + 1):
        sid, proxy = sessao_marsproxies()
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
            print(f"{i:3} {sid:10} {cat:9} status={r.status_code}")
            if cat == "PRONTO":
                prontos.append(proxy)
        except Exception as ex:
            print(f"{i:3} {sid:10} {'ERRO':9} {str(ex)[:40]}")

    print("-" * 60)
    print(f"IPs PRONTOS para login: {len(prontos)} de {n}\n")
    if prontos:
        print("Usa um destes no contas.json (campo proxy):")
        for p in prontos[:5]:
            print("  ", p)
    else:
        print("Nenhum IP pronto nesta ronda. Corre outra vez (são aleatórios),")
        print("ou os IPs de Lisboa do MarsProxies estão quase todos rate-limited.")


if __name__ == "__main__":
    main()
