#!/usr/bin/env python3
"""CAMINHO A — teste: Chrome NORMAL (subprocess) + página auto-executável.

Python faz login+OCR+URN+idnfytoken, serve a página local, lança o Chrome como
quem abre uma janela à mão (sem Playwright/CDP), a página corre a liveness
sozinha e devolve o veredicto. Depois idnfystatus da VFS.

Uso:
  py -3.15 teste_facial_local.py passaportes/schengen/teste1
"""
import os, sys, json, time, re, asyncio
from core import vfs, fluxo, payloads as P, fila as F
from core import facial_local as FL
from core import agendar as AG, mail as M

AQUI = os.path.dirname(os.path.abspath(__file__))

CONTAS = [
    ("kazolau06@kupay.site", "Adilson1#", None),
    ("kazolau07@kupay.site", "Adilson1#", None),
    ("kazolau08@kupay.site", "Adilson1#", None),
    ("kazolau09@kupay.site", "Adilson1#", None),
]
ISP_PROXIES = [
    "http://adilson:adilson_country-pt_city-cantanhede_session-p1220app_lifetime-59m@ultra.marsproxies.com:44443",
    "http://adilson:adilson_country-pt_city-cantanhede_session-4odzrsja_lifetime-59m@ultra.marsproxies.com:44443",
    "http://adilson:adilson_country-pt_city-cantanhede_session-k00tesdf_lifetime-59m@ultra.marsproxies.com:44443",
    "http://adilson:adilson_country-pt_city-cantanhede_session-7jn9zniz_lifetime-59m@ultra.marsproxies.com:44443",
]


def _idnfytoken(login_res, c, aurn):
    r = vfs.api_call(login_res, "POST", "/appointment/idnfytoken", P.p_idnfy_token(login_res["loginUser"], c, aurn))
    d = r.get("data") or {}
    if isinstance(d.get("error"), dict):
        e = d["error"]; return None, None, {"fatal": True, "erro": "idnfytoken: " + str(e.get("description") or e.get("code"))}
    ref = d.get("requestRefNumber") or d.get("requestrefnumber")
    tok = d.get("redirectUrl") or d.get("redirecturl")
    if not ref or not tok:
        return None, None, {"fatal": False, "erro": "idnfytoken sem ref/tok"}
    return ref, tok, None


def _idnfystatus(login_res, c, aurn, ref):
    r = vfs.api_call(login_res, "POST", "/appointment/idnfystatus", P.p_idnfy_status(login_res["loginUser"], c, aurn, ref))
    d = r.get("data") or {}
    return str(d.get("status") or "").upper(), (d if isinstance(d, dict) else {})


async def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print("Uso: py -3.15 teste_facial_local.py passaportes/schengen/teste1"); return
    pasta_cli = os.path.abspath(args[0])
    if not os.path.isdir(pasta_cli):
        print("❌ pasta inválida"); return

    base = json.load(open(os.path.join(AQUI, "config.json"), encoding="utf-8"))
    base["countrycode"] = "moz"; base["route"] = "moz/en/prt"; base["missioncode"] = "prt"; base["centerCode"] = "POMP"
    base.setdefault("captcha", {})["cfURL"] = "https://visa.vfsglobal.com/moz/en/prt/login"
    base.setdefault("facial", {})["debug"] = True
    base["facial"]["timeout_ms"] = 120000
    base["facial"]["headless"] = ("--headless" in sys.argv)   # --headless = sem janela (escala)
    if base["facial"]["headless"]:
        print("MODO HEADLESS (sem janela) — teste de escala\n")

    pasta_cat = os.path.basename(os.path.dirname(pasta_cli))
    categoria = "Schengen "
    ficheiros = [f for f in os.listdir(pasta_cli) if os.path.isfile(os.path.join(pasta_cli, f))]
    pp = F._achar_passaporte(ficheiros); faces = F._achar_faces(ficheiros, pp)
    if not pp or not faces:
        print("❌ falta passaporte ou cara"); return
    job = F.Job(id="local_test", categoria=categoria, pasta_categoria=pasta_cat, pasta=pasta_cli,
                passaporte=os.path.join(pasta_cli, pp),
                faces=[os.path.join(pasta_cli, x) for x in faces])
    print(f"Rota: {base['route']} · cara: {faces[0]}\n")

    for i, (email, pw, mailpw) in enumerate(CONTAS):
        proxy = ISP_PROXIES[i % len(ISP_PROXIES)]
        cfg = dict(base); cfg["email"] = email; cfg["password"] = pw; cfg["proxy"] = proxy
        if mailpw: cfg["mailPassword"] = mailpw
        print(f"[{i+1}] {email} @ {proxy.split('@')[1].split(':')[0]}")
        try:
            login_res = await asyncio.to_thread(vfs.login, cfg, print, True)
        except Exception as e:
            print(f"   ⚠ login excepção: {str(e)[:100]}"); continue
        if not login_res.get("ok"):
            print(f"   ⚠ login falhou: {login_res.get('erro')}"); continue
        print("   ✅ LOGIN OK")
        prep = await asyncio.to_thread(fluxo.preparar, login_res, cfg, job, print)
        if not prep.get("ok"):
            print(f"   ❌ preparar falhou: {prep.get('erro')}"); return
        print(f"   ✅ URN {prep['urn']}\n")

        c = prep["c"]; aurn = prep["aurn"]
        ref, tok, err = _idnfytoken(login_res, c, aurn)
        if err:
            print(f"   ❌ idnfytoken: {err['erro']}")
            if err.get("fatal"): return
            continue
        print(f"   🙂 FACIAL LOCAL (Chrome normal, sem controlo)…")
        liv = FL._correr_liveness_local(tok, job.faces[0], cfg, print)
        if liv.get("fatal"):
            print(f"   ❌ {liv['erro']}"); return

        print("   facial: a aguardar veredicto da VFS (idnfystatus)…")
        t0 = time.time(); veredicto = None
        while time.time() - t0 < 70:
            time.sleep(2.5)
            status, full = _idnfystatus(login_res, c, aurn, ref)
            print(f"   [vfs-status] {json.dumps(full, ensure_ascii=False)[:300]}")
            if re.search(r"APPROV|SUCCESS|VERIFIED|ACCEPT", status) and not re.search(r"NOT|FAIL|DENY|REJECT", status):
                veredicto = "APPROVED"; break
            if re.search(r"DENIED|DENY|REJECT|FAIL", status):
                veredicto = "DENIED"; break
        if veredicto != "APPROVED":
            print(f"\n❌ facial: {veredicto or 'timeout'}")
            return
        print("\n🎉 FACIAL APROVADO — a agendar vaga real em moz…")

        # ── AGENDAMENTO REAL: calendar → slot → schedule → EMIS ──
        mailpw_cur = cfg.get("mailPassword") or cfg["password"]
        ids_mail = await asyncio.to_thread(M.snapshot_caixa, email, mailpw_cur)
        res = await asyncio.to_thread(AG.agendar, login_res, cfg, prep, print)
        if not res.get("ok"):
            print(f"\n⚠ agendamento: {res.get('classe')} — {res.get('erro')}")
            print("   (o facial PASSOU; só não havia vaga agora — isso é normal, a máquina tenta até haver)")
            return
        print(f"\n🎉🎉🎉 MARCAÇÃO COMPLETA REAL EM MOZ:")
        print(f"     Data/hora: {res.get('data')} {res.get('hora')}")
        print(f"     Cliente:   {res.get('cliente')}  Passaporte: {res.get('passaporte')}")

        # ── Referência EMIS/Multicaixa (lida do email) ──
        if res.get("emisEstado"):
            print(f"   EMIS: {res['emisEstado']} · a ler a referência do email…")
            emis = await asyncio.to_thread(M.esperar_referencia_emis, email, mailpw_cur, ids_mail, 5, 180, 5, print)
            if emis:
                print("\n✅ REFERÊNCIA PARA PAGAR (Multicaixa/EMIS):")
                print(f"     Entidade:   {emis['entidade']}")
                print(f"     Referência: {emis['referencia']}")
                print(f"     Montante:   {emis.get('montante') or res.get('amount')} {res.get('currency')}")
        print("\n🏁 SEQUÊNCIA COMPLETA REAL: login → OCR → URN → FACIAL → agendamento → EMIS.")
        return

    print("❌ nenhuma conta conseguiu login")


if __name__ == "__main__":
    asyncio.run(main())
