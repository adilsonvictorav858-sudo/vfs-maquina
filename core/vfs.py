"""Núcleo VFS: login por código (2 POSTs + OTP) + chamadas lift-api autenticadas.
Tudo disfarçado de Chrome (curl_cffi), através do proxy da conta."""
import json
from urllib.parse import urlencode
from . import crypto, captcha, mail
from .http import Sessao

VFS_BASE = "https://lift-api.vfsglobal.com"


def _corpo_login(cfg, pub, token, otp=None):
    p = {
        "username": cfg["email"],
        "password": crypto.rsa_encrypt(pub, cfg["password"]),
        "missioncode": cfg["missioncode"],
        "countrycode": cfg["countrycode"],
        "languageCode": "en-US",
        "captcha_version": "cloudflare-v1",
        "captcha_api_key": token,
    }
    if otp:
        p["otp"] = otp
    return urlencode(p)


def login(cfg, log=print, debug=False):
    """Devolve dict: ok, accessToken, loginUser, sessao, pub, route, dados | erro."""
    pub = crypto.carregar_chave(cfg["cskStr"])
    route = cfg.get("route") or f"{cfg['countrycode']}/en/{cfg['missioncode']}"
    sess = Sessao(proxy=cfg.get("proxy"), debug=debug)

    # cf_clearance: o cookie que o browser ganha ao resolver o desafio do Cloudflare.
    # Com ele, QUALQUER IP passa o CF (é o que o bot faz com credentials:'include').
    # Resolvido pelo MESMO proxy da conta. Desligar com captcha.cf_clearance=false.
    if cfg.get("captcha", {}).get("cf_clearance", True):
        log("🛡️ A obter cf_clearance (passe do Cloudflare)…")
        cf, ua = captcha.resolver_cf_clearance(cfg)
        if cf:
            sess.aplicar_cf(cf, ua)
            log("   cf_clearance aplicado ✓" + (f" (UA do solver)" if ua else ""))
        else:
            log("   sem cf_clearance — só passa se o IP já for limpo")

    def post_login(token, otp=None):
        cs = crypto.gerar_client_source(pub)
        # tentativas=1: o login NUNCA repete. O token do captcha é de uso único e cada
        # tentativa dispara um OTP novo + conta para o rate-limit. Repetir só fazia mal.
        return sess.req("POST", VFS_BASE + "/user/login", route=route, clientsource=cs,
                        content_type="application/x-www-form-urlencoded",
                        data=_corpo_login(cfg, pub, token, otp),
                        extra_headers={"blackcarpet": " "}, tentativas=1)  # blackcarpet SÓ no login

    # A password da CAIXA (kupay) pode ser diferente da password do SITE (VFS).
    # Se 'mailPassword' existir no config, usa-a para ler o email; senão usa a mesma.
    mail_pw = cfg.get("mailPassword") or cfg["password"]
    ids_antes = mail.snapshot_caixa(cfg["email"], mail_pw)

    log("🔑 1º POST (password + captcha)…")
    r1 = post_login(captcha.resolver_turnstile(cfg))
    raw1 = r1.text
    if r1.status_code == 403 or any(k in raw1.lower() for k in ("cloudflare", "attention required", "cf-mitigated")):
        return {"ok": False, "etapa": "1ºPOST", "erro": "CLOUDFLARE_BLOQUEOU", "status": r1.status_code, "raw": raw1[:300]}
    if r1.status_code != 200:
        return {"ok": False, "etapa": "1ºPOST", "erro": "login 1 falhou", "status": r1.status_code, "raw": raw1[:300]}
    d1 = r1.json()
    if d1.get("error"):
        e = d1["error"]
        return {"ok": False, "etapa": "1ºPOST", "erro": f"{e.get('description')} (code {e.get('code')})", "status": 200, "raw": raw1[:300]}
    if d1.get("enableOTPAuthentication") is False:
        return {"ok": False, "etapa": "OTP", "erro": "CONTA_SEM_OTP: enableOTPAuthentication=false", "status": 200}

    log("📧 À espera do OTP no email…")
    otp = mail.esperar_otp(cfg["email"], mail_pw, ids_antes)
    log("   OTP recebido: " + otp)

    log("🔑 2º POST (OTP + captcha novo)…")
    r2 = post_login(captcha.resolver_turnstile(cfg), otp)
    d2 = r2.json() if r2.status_code == 200 else {}
    if d2.get("isAuthenticated") and d2.get("accessToken"):
        return {"ok": True, "accessToken": d2["accessToken"], "loginUser": d2.get("loginUser") or cfg["email"],
                "sessao": sess, "pub": pub, "route": route, "dados": d2}
    err = (d2.get("error") or {}).get("description") if isinstance(d2.get("error"), dict) else None
    return {"ok": False, "etapa": "2ºPOST", "erro": err or "login 2 falhou", "status": r2.status_code, "raw": r2.text[:300]}


def api_call(sess_login, metodo, path, obj=None):
    """Chamada autenticada. sess_login = resultado do login()."""
    sess = sess_login["sessao"]
    cs = crypto.gerar_client_source(sess_login["pub"])
    data = json.dumps(obj or {}) if metodo.upper() == "POST" else None
    r = sess.req(metodo, VFS_BASE + path, route=sess_login["route"], clientsource=cs,
                 authorize=sess_login["accessToken"],
                 content_type="application/json;charset=utf-8" if data else None, data=data)
    try:
        return {"status": r.status_code, "data": r.json(), "raw": r.text}
    except Exception:
        return {"status": r.status_code, "data": None, "raw": r.text}
