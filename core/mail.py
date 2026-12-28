"""Lê o OTP (6 dígitos) do email via API do mail.kupay.site.
A LISTA não traz o corpo — é preciso ABRIR cada mensagem (GET /api/messages/{id})."""
import re
import time
from curl_cffi import requests

BASE = "https://mail.kupay.site"
RX_ASSUNTO = re.compile(r"one time password|otp|verification|c[oó]digo|verifica", re.I)


def criar_caixa(email, password):
    """Cria a caixa no kupay: POST /api/mailboxes {email_address, password} -> 201.
    Sem auth. Se já existir, considera-se boa à mesma. Devolve True/False."""
    try:
        r = requests.post(BASE + "/api/mailboxes",
                          json={"email_address": email, "password": password}, timeout=20)
        if r.status_code in (200, 201):
            return True
        if r.status_code in (400, 409) or "exist" in (r.text or "").lower():
            return True  # já existe
        return False
    except Exception:
        return False


def _token(email, password):
    r = requests.post(BASE + "/api/mailboxes/login",
                      json={"email": email, "password": password}, timeout=20).json()
    if not r.get("access_token"):
        raise RuntimeError("mail: login falhou")
    return r["access_token"]


def _listar(tok):
    r = requests.get(BASE + "/api/messages?limit=20&offset=0",
                     headers={"Authorization": "Bearer " + tok}, timeout=20).json()
    if isinstance(r, list):
        return r
    return r.get("items") or r.get("data") or []


def _abrir(tok, mid):
    r = requests.get(BASE + f"/api/messages/{mid}",
                     headers={"Authorization": "Bearer " + tok}, timeout=20)
    return r.json() if r.status_code == 200 else None


def _extrair_otp(msg):
    t = "\n".join(filter(None, [
        msg.get("text_body"), msg.get("html_body_sanitized"),
        msg.get("html_body"), msg.get("body"),
    ]))
    m = re.search(r"\b(?:OTP|c[oó]digo|code|password)\b[^\d]{0,40}(\d{6})", t, re.I)
    if m:
        return m.group(1)
    m = re.search(r"(?:^|[^\d])(\d{6})(?:[^\d]|$)", t)
    return m.group(1) if m else None


def snapshot_caixa(email, password):
    try:
        return {str(m["id"]) for m in _listar(_token(email, password))}
    except Exception:
        return set()


# ── ativação de conta (link no email de registo) ────────────────────────────
RX_URL = re.compile(r"https?://[^\s\"'<>()]+", re.I)
RX_ASSUNTO_ATIVA = re.compile(r"activ|verif|confirm|registration|account|ativa|conta", re.I)


def _extrair_link_ativacao(msg):
    """Procura no corpo do email o link de ativação. Prefere URLs que cheirem a
    ativação/verificação; cai para o 1º link se não houver óbvio."""
    t = "\n".join(filter(None, [
        msg.get("html_body"), msg.get("html_body_sanitized"),
        msg.get("text_body"), msg.get("body"),
    ]))
    cands = [u.rstrip('">).,') for u in RX_URL.findall(t)]
    # descartar links de tracking/imagens/redes óbvios
    cands = [u for u in cands if not re.search(r"\.(png|jpg|jpeg|gif|svg|css)(\?|$)", u, re.I)]
    for u in cands:
        if re.search(r"activ|verif|confirm|register|account|setup|token=|verifyuser|activation", u, re.I):
            return u
    return cands[0] if cands else None


def esperar_link_ativacao(email, password, ids_antes, primeira=4, maximo=180, intervalo=4, log=None):
    """Como esperar_otp, mas devolve o LINK de ativação do email de registo."""
    t0 = time.time()
    time.sleep(primeira)
    assuntos = set()
    while time.time() - t0 < maximo:
        tok = _token(email, password)
        novas = [m for m in _listar(tok) if str(m["id"]) not in ids_antes]
        novas.sort(key=lambda m: m.get("received_at") or m.get("date") or "", reverse=True)
        for m in novas:
            assuntos.add((m.get("subject") or "(sem assunto)").strip())
        ordenadas = ([m for m in novas if RX_ASSUNTO_ATIVA.search(m.get("subject") or "")]
                     + [m for m in novas if not RX_ASSUNTO_ATIVA.search(m.get("subject") or "")])
        for m in ordenadas:
            d = _abrir(tok, m["id"])
            link = _extrair_link_ativacao(d) if d else None
            if link:
                return link
        time.sleep(intervalo)
    vistos = " | ".join(sorted(assuntos)) or "(nenhum email novo)"
    raise RuntimeError(f"email de ativação não chegou em {maximo}s. Assuntos vistos: {vistos}")


def esperar_otp(email, password, ids_antes, primeira=4, maximo=150, intervalo=4, log=None):
    t0 = time.time()
    time.sleep(primeira)
    assuntos_vistos = set()
    while time.time() - t0 < maximo:
        tok = _token(email, password)
        novas = [m for m in _listar(tok) if str(m["id"]) not in ids_antes]
        novas.sort(key=lambda m: m.get("received_at") or m.get("date") or "", reverse=True)
        for m in novas:
            assuntos_vistos.add((m.get("subject") or "(sem assunto)").strip())
        # 1º: emails cujo ASSUNTO parece de OTP. 2º: QUALQUER email novo (o mais recente
        # primeiro) — o OTP chega logo a seguir ao login, por isso é quase de certeza um deles.
        ordenadas = ([m for m in novas if RX_ASSUNTO.search(m.get("subject") or "")]
                     + [m for m in novas if not RX_ASSUNTO.search(m.get("subject") or "")])
        for m in ordenadas:
            d = _abrir(tok, m["id"])
            otp = _extrair_otp(d) if d else None
            if otp:
                return otp
        time.sleep(intervalo)
    vistos = " | ".join(sorted(assuntos_vistos)) or "(nenhum email novo chegou)"
    raise RuntimeError(f"OTP não chegou em {maximo}s. Emails novos vistos: {vistos}")


# ── referência EMIS / Multicaixa (email da VFS após confirmappointment) ──────
RX_ASSUNTO_EMIS = re.compile(r"appoint|agend|payment|pagamento|refer|emis|multicaixa|entidade|booking|vfs", re.I)


def _extrair_emis(msg):
    """Extrai entidade (5 díg.), referência (9 díg.) e montante do email EMIS."""
    t = "\n".join(filter(None, [
        msg.get("text_body"), msg.get("html_body_sanitized"),
        msg.get("html_body"), msg.get("body"),
    ]))
    if not t:
        return None
    out = {}
    m = re.search(r"entidade\D{0,25}(\d{5})", t, re.I)
    if m:
        out["entidade"] = m.group(1)
    m = re.search(r"refer[eê]ncia\D{0,25}([\d][\d\s]{7,16}\d)", t, re.I)
    if m:
        out["referencia"] = re.sub(r"\D", "", m.group(1))[:9]
    m = re.search(r"(?:montante|valor|amount|total)\D{0,20}([\d][\d.,]+)", t, re.I)
    if m:
        out["montante"] = m.group(1)
    # fallback: um par entidade(5)+referência(9) soltos no texto
    if not out.get("entidade") or not out.get("referencia"):
        ent = re.search(r"(?<!\d)(\d{5})(?!\d)", t)
        ref = re.search(r"(?<!\d)(\d{9})(?!\d)", t)
        if ent and not out.get("entidade"):
            out["entidade"] = ent.group(1)
        if ref and not out.get("referencia"):
            out["referencia"] = ref.group(1)
    return out if out.get("entidade") and out.get("referencia") else None


def esperar_referencia_emis(email, password, ids_antes, primeira=5, maximo=180, intervalo=5, log=None):
    """Lê o email com a entidade + referência EMIS/Multicaixa (como lê o OTP).
    Devolve {entidade, referencia, montante?} ou None se não chegar a tempo."""
    t0 = time.time()
    time.sleep(primeira)
    assuntos = set()
    while time.time() - t0 < maximo:
        try:
            tok = _token(email, password)
            novas = [m for m in _listar(tok) if str(m["id"]) not in ids_antes]
        except Exception:
            novas = []
        novas.sort(key=lambda m: m.get("received_at") or m.get("date") or "", reverse=True)
        for m in novas:
            assuntos.add((m.get("subject") or "(sem assunto)").strip())
        ordenadas = ([m for m in novas if RX_ASSUNTO_EMIS.search(m.get("subject") or "")]
                     + [m for m in novas if not RX_ASSUNTO_EMIS.search(m.get("subject") or "")])
        for m in ordenadas:
            d = _abrir(tok, m["id"])
            emis = _extrair_emis(d) if d else None
            if emis:
                if log:
                    log(f"   📧 EMIS lido: entidade {emis['entidade']} · ref {emis['referencia']}")
                return emis
        if log:
            log(f"   (à espera do email EMIS… {int(time.time() - t0)}s)")
        time.sleep(intervalo)
    return None
