"""Criar contas VFS por código — a partir do HAR de registo real (ago/prt).

Fluxo observado no HAR:
  (1) POST /user/generateuserotp  -> manda OTP de verificação ao email.
      Corpo: {req, hmac, missionCode, countryCode, languageCode, captcha}. O `req`
      é um ENVELOPE cifrado (RSA de 1 bloco) + `hmac` — esquema DIFERENTE do login,
      que precisa do JS da VFS para replicar. NÃO está implementado aqui.
      Pista: o /user/registration NÃO leva OTP nem envelope (ver abaixo), por isso
      o generateuserotp parece ser só verificação de email do UI. Testamos sem ele.
  (2) POST /user/registration -> cria a conta. Corpo (JSON):
      {emailid (texto), password+confirmPassword (RSA-OAEP como no login),
       processPerDataAgreed/intTransPerDataAgreed/termAndConditionAgreed: true,
       missioncode, countrycode, languageCode:"en", dialcode:"244", contact, captcha}
      Resposta 200: "registration completed… click the link in the email to activate".
  (3) Ativação: abrir o link que chega ao email (mail.kupay.site) -> conta ativa.

Notas honestas (a confirmar quando os IPs arrefecerem do 429):
  - Pode ser que o servidor exija o generateuserotp antes do registration. Se o
    registration devolver erro a pedir OTP/verificação, é esse o caminho e aí é
    preciso o JS da VFS para o envelope req/hmac.
  - A caixa kupay.site do email novo tem de existir/ser legível com a password.
  - O passo de ativação (3) pode ser um link do Angular que por sua vez chama um
    endpoint lift-api de verificação — se o GET ao link não ativar, é preciso 1 HAR
    do clique no link de ativação para ligar o passo final.
"""
import json

from . import crypto, captcha, mail
from .http import Sessao
from .vfs import VFS_BASE


def _corpo_registo(pub, cfg, email, token, contact, dialcode):
    return json.dumps({
        "emailid": email,
        "password": crypto.rsa_encrypt(pub, cfg["password"]),
        "confirmPassword": crypto.rsa_encrypt(pub, cfg["password"]),
        "processPerDataAgreed": True,
        "intTransPerDataAgreed": True,
        "termAndConditionAgreed": True,
        "missioncode": cfg["missioncode"],
        "countrycode": cfg["countrycode"],
        "languageCode": "en",
        "dialcode": dialcode,
        "contact": contact,
        "captcha_version": "cloudflare-v1",
        "captcha_api_key": token,
    })


def registar(cfg, email, log=print, debug=False, contact=None, dialcode="244"):
    """Regista UMA conta. Devolve dict com ok/ativado/erro.
    A password usada é a cfg['password'] (a mesma para a conta e para ler o email)."""
    pub = crypto.carregar_chave(cfg["cskStr"])
    route = cfg.get("route") or f"{cfg['countrycode']}/en/{cfg['missioncode']}"
    sess = Sessao(proxy=cfg.get("proxy"), debug=debug)
    contact = str(contact or cfg.get("contact") or "936298294")

    # garantir a caixa kupay (tem de existir para lermos o email de ativação)
    log(f"📬 A criar/garantir a caixa kupay {email}…")
    if not mail.criar_caixa(email, cfg["password"]):
        log("   ⚠️ não consegui criar a caixa kupay (sigo na mesma)")

    # snapshot da caixa ANTES, para distinguir o email de ativação que vai chegar
    try:
        ids_antes = mail.snapshot_caixa(email, cfg["password"])
    except Exception:
        ids_antes = set()

    log(f"🧾 POST /user/registration  ({email})…")
    cs = crypto.gerar_client_source(pub)
    r = sess.req("POST", VFS_BASE + "/user/registration", route=route, clientsource=cs,
                 content_type="application/json;charset=UTF-8",
                 data=_corpo_registo(pub, cfg, email, captcha.resolver_turnstile(cfg), contact, dialcode),
                 tentativas=1)
    raw = r.text
    if r.status_code != 200:
        # 429001 = rate-limit do CloudFront (IP); outros podem indicar OTP em falta
        return {"ok": False, "erro": f"registration HTTP {r.status_code}", "raw": raw[:300]}
    try:
        d = r.json()
    except Exception:
        d = {}
    if isinstance(d.get("error"), dict) and d["error"]:
        e = d["error"]
        return {"ok": False, "erro": f"{e.get('description')} (code {e.get('code')})", "raw": raw[:300]}
    log("   " + (d.get("message") or raw[:140]))

    # ── ativação por link no email ──
    log("📧 À espera do email de ativação…")
    try:
        link = mail.esperar_link_ativacao(email, cfg["password"], ids_antes, log=log)
    except Exception as e:
        return {"ok": True, "ativado": False, "email": email,
                "erro_ativacao": str(e),
                "nota": "conta registada, mas não encontrei o link de ativação no email"}
    log("   link: " + link[:100])
    ra = sess.req("GET", link, route=route, tentativas=2)
    ativado = ra.status_code in (200, 302)
    return {"ok": True, "ativado": ativado, "status_ativacao": ra.status_code,
            "email": email, "link": link}
