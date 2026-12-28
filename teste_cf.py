# -*- coding: utf-8 -*-
"""Testa o cf_clearance SEM gastar contas/OTP.
Faz 2 coisas:
  1) Pede o cf_clearance ao CapSolver (AntiCloudflareTask) pelo proxy da conta.
  2) Usa esse cf_clearance para abrir a PÁGINA PÚBLICA da VFS e ver se o
     Cloudflare deixa passar (sem precisar de login).
Uso:  py -3.15 teste_cf.py            (usa o proxy do 1º item de contas.json, ou config.json)
      py -3.15 teste_cf.py 3          (usa o proxy do item nº 3 de contas.json, base 1)
"""
import sys, json
from curl_cffi import requests as creq
from core import captcha

IMPERSONATE = "chrome131"
PAGINA = "https://visa.vfsglobal.com/ago/en/prt/login"


def carregar():
    cfg = json.load(open("config.json", encoding="utf-8"))
    proxy = cfg.get("proxy")
    label = "config.json"
    try:
        contas = json.load(open("contas.json", encoding="utf-8"))
        if isinstance(contas, dict):
            contas = contas.get("contas") or contas.get("accounts") or []
        if contas:
            idx = 0
            if len(sys.argv) > 1 and sys.argv[1].isdigit():
                idx = max(0, int(sys.argv[1]) - 1)
            idx = min(idx, len(contas) - 1)
            c = contas[idx]
            proxy = c.get("proxy") or proxy
            label = c.get("label") or c.get("email") or f"conta[{idx+1}]"
    except Exception as e:
        print("(sem contas.json utilizável:", e, "— uso o proxy do config)")
    cfg["proxy"] = proxy
    return cfg, proxy, label


def main():
    cfg, proxy, label = carregar()
    key = cfg.get("captcha", {}).get("key")
    print("=" * 60)
    print("Conta/proxy :", label)
    print("Proxy       :", (proxy[:60] + "…") if proxy and len(proxy) > 60 else proxy)
    print("Saldo CapSolver:", captcha.saldo(key))
    print("=" * 60)

    print("\n[1] A pedir cf_clearance ao CapSolver (AntiCloudflareTask)…")
    cf, ua = captcha.resolver_cf_clearance(cfg, tentativas=1)
    if not cf:
        print("\n❌ O CapSolver NÃO devolveu cf_clearance (ver erro acima).")
        print("   → Se o erro for tipo 'invalid task'/'not supported', o AntiCloudflareTask")
        print("     não cobre este site; passamos ao plano IPs limpos ou browser-híbrido.")
        return
    print("   cf_clearance:", cf[:48] + "…")
    print("   user-agent  :", ua or "(o solver não devolveu UA)")

    print("\n[2] A abrir a página pública da VFS com esse cf_clearance (sem login)…")
    proxies = {"http": proxy, "https": proxy} if proxy else None
    headers = {
        "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "accept-language": "en-US,en;q=0.9",
        "upgrade-insecure-requests": "1",
    }
    if ua:
        headers["user-agent"] = ua
    s = creq.Session()
    try:
        s.cookies.set("cf_clearance", cf, domain=".vfsglobal.com", path="/")
    except Exception:
        s.cookies.set("cf_clearance", cf)
    try:
        r = s.get(PAGINA, headers=headers, proxies=proxies, impersonate=IMPERSONATE,
                  timeout=60, allow_redirects=True)
    except Exception as e:
        print("   ❌ erro de rede no GET:", e)
        return

    mit = r.headers.get("cf-mitigated")
    bloqueado = bool(mit) or ("just a moment" in r.text.lower()) or ("challenges.cloudflare.com" in r.text.lower())
    print("   status        :", r.status_code)
    print("   cf-mitigated  :", mit)
    print("   cf-ray        :", r.headers.get("cf-ray"))
    print("   tamanho body  :", len(r.text), "bytes")
    print("-" * 60)
    if bloqueado:
        print("❌ AINDA bloqueado pelo Cloudflare.")
        print("   O cf_clearance do CapSolver NÃO foi aceite neste pedido.")
        print("   Causa provável: a 'impressão digital' TLS (JA3) do curl_cffi não bate")
        print("   com a do browser que o CapSolver usou para gerar o cf_clearance.")
        print("   → Decisão: ou IPs limpos (ISP static), ou browser-híbrido para o login.")
    else:
        print("✅ PASSOU o Cloudflare! A página carregou SEM desafio.")
        print("   O cf_clearance funciona — o problema no fluxo era só o solve a falhar.")
        print("   → Próximo passo: garantir que o login usa este mesmo caminho.")


if __name__ == "__main__":
    main()
