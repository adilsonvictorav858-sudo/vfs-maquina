"""Fluxo de um cliente SEM browser: application -> upload/OCR -> applicants.

Devolve urn + aurn (para o facial) ou um erro CLASSIFICADO para o
orquestrador decidir o que fazer (pôr a conta de lado, voltar à fila, etc.).

Classes de erro:
  limite_conta   -> a conta esgotou uploads hoje (4905/4910): pôr conta de lado, job volta à fila
  conta_bloqueada-> conta por pagar / bloqueada (1101/429001): pôr conta de lado, job volta
  sessao         -> 403, sessão caiu: re-login, job volta
  sem_vagas      -> 10673: NÃO é culpa da conta; job volta à fila (abrem a intervalos)
  ja_agendado    -> 1037: este passaporte JÁ tem marcação futura -> job é dado como FEITO
  dados          -> OCR não leu dados essenciais / datas inválidas: job FALHA (fatal)
  outro          -> erro genérico: job volta à fila
"""

import os
import re
import time
import base64
import random

from . import vfs, payloads as P

try:
    from PIL import Image
    import io
    _TEM_PIL = True
except Exception:
    _TEM_PIL = False


def codes(cfg, categoria):
    """Monta o dict `c` dos payloads, com a categoria DO JOB (SCH/LONG)."""
    return {
        "missionCode": cfg["missioncode"], "countryCode": cfg["countrycode"],
        "centerCode": cfg["centerCode"], "visaCategoryCode": categoria,
        "languageCode": "en-US",
    }


def _b64_imagem(path, max_lado=1600, qualidade=80, max_bytes=1_500_000):
    """base64 da imagem. Comprime para JPEG se for grande e houver Pillow."""
    with open(path, "rb") as f:
        bruto = f.read()
    if _TEM_PIL and (len(bruto) > max_bytes or not path.lower().endswith((".jpg", ".jpeg"))):
        try:
            im = Image.open(io.BytesIO(bruto))
            if im.mode not in ("RGB", "L"):
                im = im.convert("RGB")
            w, h = im.size
            if max(w, h) > max_lado:
                r = max_lado / float(max(w, h))
                im = im.resize((int(w * r), int(h * r)))
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=qualidade)
            bruto = buf.getvalue()
        except Exception:
            pass
    return base64.b64encode(bruto).decode("ascii")


# ── OCR: achatar + escolher campos (porta de aplicarOCR do bot) ─────────────
def _flat(d, out=None, pref=""):
    if out is None:
        out = {}
    if isinstance(d, dict):
        for k, v in d.items():
            _flat(v, out, k)
    elif isinstance(d, list):
        for v in d:
            _flat(v, out, pref)
    else:
        if pref and pref not in out:
            out[pref] = d
    return out


def _pick(m, chaves):
    low = {str(k).lower(): v for k, v in m.items()}
    for k in chaves:
        v = low.get(k.lower())
        if v not in (None, "", "null"):
            return v
    return None


def _norm_data(s):
    """Normaliza datas variadas para DD/MM/YYYY (applicants exige isto)."""
    if not s:
        return s
    s = str(s).strip()
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)            # 2005-05-30
    if m:
        return f"{m.group(3)}/{m.group(2)}/{m.group(1)}"
    m = re.match(r"^(\d{2})[/-](\d{2})[/-](\d{4})$", s)     # 30/05/2005 ou 30-05-2005
    if m:
        return f"{m.group(1)}/{m.group(2)}/{m.group(3)}"
    m = re.match(r"^(\d{2})(\d{2})(\d{2})$", s)             # MRZ YYMMDD -> assume 19/20
    if m:
        yy = int(m.group(1)); ano = 2000 + yy if yy < 50 else 1900 + yy
        return f"{m.group(3)}/{m.group(2)}/{ano}"
    return s


def aplicar_ocr(cli, data):
    """Preenche cli com os dados lidos. Devolve nº de campos preenchidos."""
    if not data:
        return 0
    m = _flat(data)
    n = 0
    fn = _pick(m, ["firstName", "givenName", "givenNames", "forename", "firstNameEn", "nameEn"])
    ln = _pick(m, ["lastName", "surname", "familyName", "secondName", "surnameEn", "lastNameEn"])
    if not fn and not ln:
        full = _pick(m, ["fullName", "name", "holderName", "nameOfHolder", "passportHolderName"])
        if full:
            partes = str(full).split()
            if len(partes) >= 2:
                fn, ln = partes[0], " ".join(partes[1:])
            elif partes:
                fn = partes[0]
    gd = _pick(m, ["gender", "sex"])
    dob = _pick(m, ["dateOfBirth", "dob", "birthDate"])
    pp = _pick(m, ["passportNumber", "documentNumber", "passportNo", "docNumber", "number", "mrzNumber"])
    ppx = _pick(m, ["passportExpiryDate", "passportExpirtyDate", "passportExpiry", "expiryDate", "dateOfExpiry", "validUntil"])
    nat = _pick(m, ["nationalityCode", "nationality"])
    guid = _pick(m, ["uploadDocumentGUID", "documentGUID", "GUID"])
    if fn:
        cli["firstName"] = str(fn).strip(); n += 1
    if ln:
        cli["lastName"] = str(ln).strip(); n += 1
    if gd in (1, 2, "1", "2"):
        cli["gender"] = "Male" if str(gd) == "1" else "Female"; n += 1
    elif isinstance(gd, str) and gd.strip()[:1].upper() == "M":
        cli["gender"] = "Male"; n += 1
    elif isinstance(gd, str) and gd.strip()[:1].upper() == "F":
        cli["gender"] = "Female"; n += 1
    if dob:
        cli["dateOfBirth"] = _norm_data(dob); n += 1
    if pp:
        cli["passportNumber"] = str(pp).strip().upper(); n += 1
    if ppx:
        cli["passportExpiry"] = _norm_data(ppx); n += 1
    if nat:
        cli["nationalityCode"] = nat; n += 1
    if guid:
        cli["GUID"] = guid
    return n


def _erro_corpo(r):
    d = r.get("data") or {}
    if isinstance(d.get("error"), dict) and d["error"]:
        return d["error"]
    # Alguns erros NÃO vêm aninhados; vêm no TOPO do corpo, ex.:
    #   {"code":32,"description":"Repeated Delay"}
    # Antes isto passava despercebido e dava "applicants não devolveu URN".
    cod = d.get("code")
    if not d.get("urn") and cod not in (None, 0, 200, "0", "200") \
            and (d.get("description") or isinstance(cod, int)):
        return {"code": cod, "description": d.get("description") or d.get("type") or ""}
    return None


def _bloqueado(r):
    """True se o Cloudflare/rate-limit bloqueou (403204 cf-mitigated ou 429201).
    Isto NÃO é culpa da imagem nem da conta — é o IP/proxy marcado. Trocar de proxy."""
    st = r.get("status")
    raw = r.get("raw", "") or ""
    if st in (403, 429):
        return True
    return ("403204" in raw[:120]) or ("429201" in raw[:120])


def obter_ip_publico(sess, log=print):
    """Obtém o IP público do PROXY (pedido feito PELO proxy a um echo de IP).
    O site da VFS mete este IP no campo applicants.ipAddress; sem ele dá 422
    'Invalid request'. O bot captura-o do próprio site; nós obtemo-lo nós mesmos."""
    if not sess:
        return ""
    for url in ("https://api.ipify.org", "https://ipv4.icanhazip.com", "https://ifconfig.me/ip"):
        try:
            ok, status, _url, texto = sess.get_bruto(url, timeout=15)
            ip = (texto or "").strip()
            if re.match(r"^\d{1,3}(\.\d{1,3}){3}$", ip):
                return ip
        except Exception:
            continue
    return ""


def preparar(login_res, cfg, job, log=print):
    """application -> upload/OCR -> applicants. Devolve:
       {ok:True, urn, aurn, cli}  OU  {ok:False, classe, erro}."""
    c = codes(cfg, job.categoria)
    lu = login_res["loginUser"]
    prefixo = {"ago": "244", "moz": "258"}.get(cfg["countrycode"], "244")
    cli = {
        "firstName": "", "lastName": "", "gender": "Female", "dateOfBirth": "",
        "nationalityCode": "", "passportNumber": "", "passportExpiry": "",
        "phonePrefix": prefixo, "phoneNumber": "", "email": login_res["loginUser"],
        "GUID": "", "applicantImage": os.path.basename(job.passaporte),
    }

    # 1) application (confirma sessão viva)
    rApp = vfs.api_call(login_res, "POST", "/appointment/application", P.p_application(lu, c))
    if _bloqueado(rApp):
        return {"ok": False, "classe": "bloqueado",
                "erro": f"application bloqueado pelo Cloudflare/rate-limit (HTTP {rApp['status']}) — trocar de proxy"}

    # 2) upload do passaporte -> OCR + GUID
    b64 = _b64_imagem(job.passaporte)
    rUp = vfs.api_call(login_res, "POST", "/appointment/UploadApplicantDocument", P.p_upload(lu, c, b64, ""))
    if _bloqueado(rUp):
        return {"ok": False, "classe": "bloqueado",
                "erro": f"upload bloqueado pelo Cloudflare/rate-limit (HTTP {rUp['status']}) — NÃO é a imagem nem a conta; trocar de proxy"}
    eUp = _erro_corpo(rUp)
    if eUp:
        cod = eUp.get("code"); desc = (eUp.get("description") or "")
        if cod in (4905, 4910) or re.search(r"maximum (number of upload|upload limit)", desc, re.I):
            return {"ok": False, "classe": "limite_conta", "erro": f"limite de uploads ({cod})"}
        if cod == 1037 or re.search(r"future appointment already exists", desc, re.I):
            # passaporte já tem marcação futura: o OCR vem na mesma, mas não vale remarcar
            aplicar_ocr(cli, rUp.get("data"))
            return {"ok": False, "classe": "ja_agendado", "erro": "passaporte já tem marcação futura (1037)", "cli": cli}
        if eUp.get("type") not in ("Information", "Warning"):
            return {"ok": False, "classe": "outro", "erro": "upload recusado: " + (desc or str(cod))}
    if rUp.get("data"):
        aplicar_ocr(cli, rUp["data"])

    if not cli.get("firstName") or not cli.get("passportNumber"):
        return {"ok": False, "classe": "dados", "erro": "OCR não leu nome/passaporte (imagem má?)"}
    log(f"   OCR: {cli['firstName']} {cli['lastName']} · {cli['passportNumber']} · nasc {cli.get('dateOfBirth','?')}")

    # telefone aleatório (não está no passaporte; igual ao bot)
    if not cli.get("phoneNumber"):
        cli["phoneNumber"] = "3" + "".join(str(random.randint(0, 9)) for _ in range(8))

    # ipAddress: a VFS exige o IP público do cliente no applicants (senão 422).
    # Obtemo-lo PELO proxy, para ser o mesmo IP que faz o pedido.
    cli["ipAddress"] = obter_ip_publico(login_res.get("sessao"))
    log(f"   ipAddress: {cli.get('ipAddress') or '(não obtido — applicants pode dar 422)'}")

    # 2.5) IMPORTANTE: o site faz upload -> application -> applicants (nesta ordem).
    # O application chamado DEPOIS do upload "prepara" a aplicação com o GUID acabado de
    # carregar. Sem isto o applicants dá "Invalid request" (422). Pequena pausa para o
    # servidor processar o documento antes.
    time.sleep(6)
    vfs.api_call(login_res, "POST", "/appointment/application", P.p_application(lu, c))

    # 3) applicants -> cria o URN.
    # O 422 "Invalid request" pode ser (a) reputação do IP, ou (b) TIMING (o applicants
    # chega antes de o servidor processar o GUID). Para o caso (b), repetimos SÓ o
    # applicants (NÃO a application, que provocaria "Repeated Delay" 409/31), com espera
    # maior. Se for IP, falha na mesma e o orquestrador troca; se for timing, vira URN
    # e não gastamos OTP.
    r1 = None
    for tent in range(4):
        if tent > 0:
            et = _erro_corpo(r1)
            ct = et.get("code") if et else None
            dt = (et.get("description") or "") if et else ""
            rep = ct in (31, 32) or re.search(r"repeated delay", dt, re.I)
            # "Repeated Delay" = o servidor pede para ABRANDAR -> espera MAIOR e repete
            # (desistir era o erro: o delay passa se esperarmos). 422 = timing/IP.
            espera = (18 + 12 * tent) if rep else (5 + 3 * tent)
            log(f"   applicants {'Repeated Delay — abrando' if rep else '422 — timing'}: espero +{espera}s e repito…")
            time.sleep(espera)
        r1 = vfs.api_call(login_res, "POST", "/appointment/applicants", P.p_applicants(lu, c, cli))
        et = _erro_corpo(r1)
        ct = et.get("code") if et else None
        dt = (et.get("description") or "") if et else ""
        # repetir enquanto for Repeated Delay (31/32) ou 422 (timing/IP); sair noutro caso
        if not (ct in (31, 32) or re.search(r"repeated delay", dt, re.I)
                or ct == 422 or re.search(r"invalid request", dt, re.I)):
            break
    if _bloqueado(r1):
        return {"ok": False, "classe": "bloqueado",
                "erro": f"applicants bloqueado (HTTP {r1['status']}) — trocar de proxy"}
    if r1["status"] == 500 and re.search(r"DateTime", r1.get("raw", ""), re.I):
        return {"ok": False, "classe": "dados", "erro": "datas inválidas (nascimento/validade)"}
    e1 = _erro_corpo(r1)
    if e1:
        cod = e1.get("code"); desc = (e1.get("description") or "")
        if cod == 10673 or re.search(r"no appointment slots|slots are currently available", desc, re.I):
            return {"ok": False, "classe": "sem_vagas", "erro": "sem vagas agora (10673)"}
        if cod == 1101:
            return {"ok": False, "classe": "conta_bloqueada", "erro": "conta com marcação por pagar (1101)"}
        if cod in (31, 32) or re.search(r"repeated delay", desc, re.I):
            return {"ok": False, "classe": "bloqueado", "erro": "Repeated Delay (409) — mesmo após esperas; espaçar mais / trocar de proxy"}
        if cod == 422 or re.search(r"invalid request", desc, re.I):
            # IP marcado -> o orquestrador troca de proxy/conta (uns IPs residenciais
            # passam, outros não). NÃO é código nem conta.
            return {"ok": False, "classe": "bloqueado",
                    "erro": "applicants 422 (Invalid request) — este IP está marcado; trocar de proxy/conta"}
        return {"ok": False, "classe": "outro", "erro": "applicants: " + (desc or str(cod))}
    urn = (r1.get("data") or {}).get("urn")
    if not urn:
        return {"ok": False, "classe": "outro", "erro": "applicants não devolveu URN"}
    aurn = urn + "/1"
    log(f"   URN {urn}")
    return {"ok": True, "urn": urn, "aurn": aurn, "cli": cli, "c": c}
