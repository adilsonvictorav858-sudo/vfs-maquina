# -*- coding: utf-8 -*-
"""Varre uma lista de proxies e diz quais estão LIMPOS para login — em paralelo
e SEM gastar CapSolver.

Como: faz um login com captcha FALSO. Um IP limpo passa o Cloudflare e chega à
app, que devolve 403201 (captcha inválido) ou 413/1041 — isso prova que o IP
serve. Um IP sujo é barrado antes: 403204/cf-mitigated (CF) ou 429 (rate).

Uso:
  py -3.15 scan_proxies.py                 # lê proxies.txt, 20 em paralelo
  py -3.15 scan_proxies.py proxies.txt 30  # ficheiro e nº de workers

Os LIMPOS vão para  proxies_boas.txt  (um URL http por linha), prontos a usar.
"""
import sys
import json
from concurrent.futures import ThreadPoolExecutor, as_completed

from core import crypto, captcha
from core.http import Sessao
from core.vfs import _corpo_login, VFS_BASE

FAKE_EMAIL = "scan_zzz_naoexiste@kupay.site"
FAKE_PASS = "SenhaErrada_123#"


def url_de(linha):
    p = linha.strip().split(":", 3)          # host:porta:user:pass(com_sessão)
    if len(p) != 4:
        return None
    host, porta, user, pw = p
    return f"http://{user}:{pw}@{host}:{porta}"


def classifica(status, body, cfmit):
    b = (body or "").lower()
    if cfmit or "just a moment" in b or "403204" in b:
        return "CF"
    if status == 429 or "429201" in b or "429001" in b:
        return "RATE"
    # chegou à app (qualquer resposta de aplicação) = IP LIMPO
    if ("403201" in b or "invalid logins" in b or "1041" in b
            or status in (200, 400, 401, 413) or '"code"' in b):
        return "LIMPO"
    return f"?{status}"


def testa(cfg_base, pub, route, linha):
    proxy = url_de(linha)
    if not proxy:
        return (linha, "MALFORMADO", proxy)
    cfg = dict(cfg_base); cfg["proxy"] = proxy
    try:
        sess = Sessao(proxy=proxy, debug=False)
        cs = crypto.gerar_client_source(pub)
        r = sess.req("POST", VFS_BASE + "/user/login", route=route, clientsource=cs,
                     content_type="application/x-www-form-urlencoded",
                     data=_corpo_login(cfg, pub, "x", None),   # captcha FALSO
                     extra_headers={"blackcarpet": " "}, tentativas=1)
        return (linha, classifica(r.status_code, r.text, r.headers.get("cf-mitigated")), proxy)
    except Exception as ex:
        return (linha, "ERRO", proxy)


def main():
    ficheiro = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].isdigit() else "proxies.txt"
    workers = next((int(a) for a in sys.argv[1:] if a.isdigit()), 20)

    cfg = json.load(open("config.json", encoding="utf-8"))
    cfg["email"] = FAKE_EMAIL
    cfg["password"] = FAKE_PASS
    pub = crypto.carregar_chave(cfg["cskStr"])
    route = cfg.get("route") or f"{cfg['countrycode']}/en/{cfg['missioncode']}"

    linhas = [l.strip() for l in open(ficheiro, encoding="utf-8") if l.strip()]
    print(f"A testar {len(linhas)} proxies ({workers} em paralelo, captcha falso = sem custo)…\n")

    limpos, contagem = [], {}
    feito = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(testa, cfg, pub, route, l) for l in linhas]
        for fut in as_completed(futs):
            linha, cat, proxy = fut.result()
            feito += 1
            contagem[cat] = contagem.get(cat, 0) + 1
            if cat == "LIMPO":
                limpos.append(proxy)
            tag = linha.split("session-")[-1].split("_")[0] if "session-" in linha else linha[:20]
            print(f"[{feito:3}/{len(linhas)}] {cat:10} {tag}")

    with open("proxies_boas.txt", "w", encoding="utf-8") as f:
        f.write("\n".join(limpos) + ("\n" if limpos else ""))

    print("\n" + "=" * 50)
    for k, v in sorted(contagem.items(), key=lambda x: -x[1]):
        print(f"  {k:10} {v}")
    print("=" * 50)
    print(f"LIMPOS: {len(limpos)} de {len(linhas)}  ->  gravados em proxies_boas.txt")


if __name__ == "__main__":
    main()
