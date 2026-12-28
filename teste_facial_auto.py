#!/usr/bin/env python3
"""Testa o FACIAL com ROTAÇÃO AUTOMÁTICA de IP (e conta).

Problema: a CloudFront limita cada IP a ~1 pedido — reusar um IP (mesmo "limpo"
no scanner) dá 429001 no login real. Solução: gerar um IP NOVO EM FOLHA a cada
tentativa (sessão rotativa única = 0 pedidos anteriores) até um passar o login.
Se o login passar mas o OTP não chegar (throttle diário da conta), troca de conta
e continua. Assim que um par (IP novo + conta com OTP) passa, corre o facial.

Uso:
  py -3.15 teste_facial_auto.py passaportes/schengen/teste1 --debug
  py -3.15 teste_facial_auto.py passaportes/schengen/teste1 --debug --tentativas 60

Edita CONTAS em baixo se quiseres rodar várias contas (todas têm de usar a mesma
password base, ou mete pares email:password).
"""

import os
import sys
import json
import time
import random
import string
import asyncio

from core import vfs, fluxo, facial as FA
from core import fila as F
from core import agendar as AG, mail as M

AQUI = os.path.dirname(os.path.abspath(__file__))
CATEGORIAS = {"schengen": "Schengen ", "nacional": "LONG"}  # moz: código exacto 'Schengen ' (com espaço)

# ── CONTAS a rodar (email, password_VFS, password_kupay). Troca-se de conta
#    quando o OTP não chega (throttle diário). O 3º campo é a pass do mailbox
#    kupay; se for None, usa a mesma password do VFS. Edita à vontade. ─────────
CONTAS = [
    ("kazolau06@kupay.site", "Adilson1#",   None),   # NOVAS primeiro (pedido)
    ("kazolau07@kupay.site", "Adilson1#",   None),
    ("kazolau08@kupay.site", "Adilson1#",   None),
    ("kazolau09@kupay.site", "Adilson1#",   None),
    ("kazolau01@kupay.site", "Adilson1#",   None),
    ("kazolau02@kupay.site", "Adilson1#",   None),
    ("kazolau03@kupay.site", "Adilson1#",   None),
    ("kazolau04@kupay.site", "Adilson1#",   None),
    ("kazolau05@kupay.site", "Adilson1#",   None),
    ("adilson01@kupay.site", "Adilson1#",   None),
    ("adilson02@kupay.site", "Adilson1#",   None),
    ("cuna1@kupay.site",     "Cunacuna1#",  "Cunacuna1#"),
]

# ── IPs ISP DEDICADOS (só teus, mais limpos que os rotativos residenciais).
#    O script roda por estes, dando tempo a cada um para arrefecer entre usos. ──
ISP_PROXIES = [
    # NOVOS: marsproxies Portugal (Cantanhede), sessões fixas 59m — vamos testar se passam
    "http://adilson:adilson_country-pt_city-cantanhede_session-p1220app_lifetime-59m@ultra.marsproxies.com:44443",
    "http://adilson:adilson_country-pt_city-cantanhede_session-4odzrsja_lifetime-59m@ultra.marsproxies.com:44443",
    "http://adilson:adilson_country-pt_city-cantanhede_session-k00tesdf_lifetime-59m@ultra.marsproxies.com:44443",
    "http://adilson:adilson_country-pt_city-cantanhede_session-7jn9zniz_lifetime-59m@ultra.marsproxies.com:44443",
    "http://adilson:adilson_country-pt_city-cantanhede_session-4nq8bzgj_lifetime-59m@ultra.marsproxies.com:44443",
    "http://adilson:adilson_country-pt_city-cantanhede_session-lncq3f7y_lifetime-59m@ultra.marsproxies.com:44443",
    "http://adilson:adilson_country-pt_city-cantanhede_session-jrl5qvlo_lifetime-59m@ultra.marsproxies.com:44443",
    "http://adilson:adilson_country-pt_city-cantanhede_session-jt7rpbtu_lifetime-59m@ultra.marsproxies.com:44443",
    "http://adilson:adilson_country-pt_city-cantanhede_session-0c7ovgee_lifetime-59m@ultra.marsproxies.com:44443",
    "http://adilson:adilson_country-pt_city-cantanhede_session-l246nu3a_lifetime-59m@ultra.marsproxies.com:44443",
]

CIDADES = ["coimbra", "porto", "lisbon", "braga", "aveiro"]


def proxy_fresco():
    """Gera uma sessão rotativa MarsProxies única (fallback se os ISP falharem)."""
    sess = "".join(random.choices(string.ascii_lowercase + string.digits, k=8))
    cidade = random.choice(CIDADES)
    return (f"http://adilson:adilson_country-pt_city-{cidade}_session-{sess}"
            f"_lifetime-59m@ultra.marsproxies.com:44443")


def _e_rate_ou_cf(login_res):
    st = login_res.get("status")
    err = (login_res.get("erro") or "") + " " + (login_res.get("raw") or "")
    return (st == 429 or "429001" in err or "429201" in err or "CLOUDFLARE" in err
            or "403204" in err or "403212" in err or "cf-mitigated" in err.lower())


async def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    debug = "--debug" in sys.argv
    # por omissão: UMA passagem pelos IPs ISP (não faz sentido repetir os mesmos
    # IPs dezenas de vezes — se estão quentes, repetir só os esquenta mais).
    max_tent = len(ISP_PROXIES)
    if "--tentativas" in sys.argv:
        max_tent = int(sys.argv[sys.argv.index("--tentativas") + 1])
    if not args:
        print("Uso: py -3.15 teste_facial_auto.py passaportes/schengen/teste1 [--debug] [--tentativas N]")
        return
    pasta_cli = os.path.abspath(args[0])
    if not os.path.isdir(pasta_cli):
        print("❌ pasta não existe:", pasta_cli); return

    base = json.load(open(os.path.join(AQUI, "config.json"), encoding="utf-8"))
    base.setdefault("facial", {})["debug"] = True          # logs máximos sempre
    base.setdefault("facial", {})["timeout_ms"] = 120000   # 120s como o bot
    # MODO CAPTURA: queremos agarrar os bytes CRUS dos 3 POSTs à Azure para analisar
    # o formato do blob proprietário (x-ms-faceliveness-payload-v2). Clone local é o
    # único modo que consegue abrir o SDK sem 403201; mesmo que o nosso blob seja
    # rejeitado pela Azure, intercepta-se via pg.route antes do envio e guarda-se
    # intacto em _debug_facial/_captura/ para engenharia reversa.
    base.setdefault("facial", {})["realPage"] = False      # clone local (consegue falar c/ Azure, SEM 403201)
    base.setdefault("facial", {})["new_headless"] = False
    base.setdefault("facial", {})["headful"] = True        # janela visível p/ veres
    base.setdefault("facial", {})["connectCDP"] = "http://localhost:9222"  # ★ LIGA AO TEU CHROME REAL
    base.setdefault("facial", {})["captureAzure"] = True   # captura p/ comparar blob

    pasta_cat = os.path.basename(os.path.dirname(pasta_cli))
    categoria = CATEGORIAS.get(pasta_cat, "SCH")
    ficheiros = [f for f in os.listdir(pasta_cli) if os.path.isfile(os.path.join(pasta_cli, f))]
    pp = F._achar_passaporte(ficheiros)
    faces = F._achar_faces(ficheiros, pp)
    if not pp:
        print("❌ sem passaporte na pasta"); return
    if not faces:
        print("❌ sem cara (face.*) na pasta"); return
    job = F.Job(id=f"{pasta_cat}/{os.path.basename(pasta_cli)}", categoria=categoria,
                pasta_categoria=pasta_cat, pasta=pasta_cli,
                passaporte=os.path.join(pasta_cli, pp),
                faces=[os.path.join(pasta_cli, x) for x in faces])
    print(f"Cliente: {job.id} · categoria {categoria} · {len(faces)} cara(s)")
    print(f"Rotação automática: {len(ISP_PROXIES)} IPs ISP · {len(CONTAS)} conta(s) · {max_tent} tentativa(s)\n")

    contas_queimadas = set()   # emails cujo OTP está esgotado / login inválido

    for tent in range(1, max_tent + 1):
        # roda CONTA e IP ao mesmo tempo (varia os dois a cada tentativa)
        vivas = [c for c in CONTAS if c[0] not in contas_queimadas]
        if not vivas:
            print("❌ todas as contas queimadas (OTP/login inválido). Mete contas novas em CONTAS[].")
            return
        email, pw, mailpw = vivas[(tent - 1) % len(vivas)]
        cfg = dict(base)
        cfg["email"] = email
        cfg["password"] = pw
        if mailpw:
            cfg["mailPassword"] = mailpw
        else:
            cfg.pop("mailPassword", None)
        proxy = ISP_PROXIES[(tent - 1) % len(ISP_PROXIES)]
        cfg["proxy"] = proxy
        tag_ip = proxy.split("@")[1].split(":")[0]   # o host/IP
        print(f"[{tent:2}/{max_tent}] {email:22} IP ISP {tag_ip} …")

        # ── LOGIN (pode falhar por 429 do IP, ou por OTP throttle da conta) ──
        try:
            login_res = await asyncio.to_thread(vfs.login, cfg, (print if debug else (lambda *a, **k: None)), debug)
        except Exception as e:
            msg = str(e)
            if "OTP" in msg or "otp" in msg:
                print(f"        ⚠ OTP não chegou (throttle) — conta {email} FORA (não repito nela)")
                contas_queimadas.add(email)
            else:
                print(f"        ⚠ erro inesperado: {msg[:120]}")
            continue

        if not login_res.get("ok"):
            if _e_rate_ou_cf(login_res):
                print(f"        · IP barrado (429/CF/403212) — próximo IP (a arrefecer)")
                time.sleep(4.0)   # espaça o reuso para cada IP ISP arrefecer
                continue
            # outro erro (password errada, etc.) — mostra e tenta na mesma com novo IP
            print(f"        ⚠ login falhou: {login_res.get('erro')} (status {login_res.get('status')})")
            # se for erro de conta (410/413 invalid logins), marca a conta como fora
            err = (login_res.get("erro") or "") + (login_res.get("raw") or "")
            if "410" in str(login_res.get("status")) or "Invalid Logins" in err or "413" in err:
                print(f"        ⚠ conta {email} inválida (410/413) — FORA")
                contas_queimadas.add(email)
            continue

        # ── LOGIN PASSOU! ──
        print(f"        ✅ LOGIN OK — {email} @ {tag_ip}")
        print("📄 application -> upload/OCR -> applicants…")
        prep = await asyncio.to_thread(fluxo.preparar, login_res, cfg, job, print)
        if not prep["ok"]:
            print(f"❌ preparar falhou: {prep['classe']} - {prep['erro']}")
            # se foi 1037 (passaporte já com agendamento) ou algo da conta, pára
            return
        print(f"✅ URN {prep['urn']} · aurn {prep['aurn']}")

        print("🙂 FACIAL (Azure liveness headless)…")
        r = await FA.verificar(login_res, cfg, prep, job, print)
        if not r["ok"]:
            print(f"\n❌ facial não passou: {r['erro']}" + (" (fatal)" if r.get("fatal") else ""))
            return
        print("\n🎉 FACIAL APROVADO — a agendar…")

        # ── AGENDAMENTO: calendar → slot → schedule → EMIS ──
        mailpw_cur = cfg.get("mailPassword") or cfg["password"]
        ids_mail = await asyncio.to_thread(M.snapshot_caixa, email, mailpw_cur)
        res = await asyncio.to_thread(AG.agendar, login_res, cfg, prep, print)
        if not res.get("ok"):
            print(f"\n❌ agendamento falhou: {res.get('classe')} — {res.get('erro')}")
            return
        print(f"\n🎉 AGENDADO: {res.get('data')} {res.get('hora')} · {res.get('cliente')} · {res.get('passaporte')}")

        # ── REFERÊNCIA EMIS/Multicaixa (Angola) — lida do email, como o OTP ──
        if res.get("emisEstado"):
            print(f"   EMIS: {res['emisEstado']} · a ler a referência do email…")
            emis = await asyncio.to_thread(M.esperar_referencia_emis, email, mailpw_cur, ids_mail, 5, 180, 5, print)
            if emis:
                print("\n✅ REFERÊNCIA PARA PAGAR (Multicaixa/EMIS):")
                print(f"     Entidade:   {emis['entidade']}")
                print(f"     Referência: {emis['referencia']}")
                print(f"     Montante:   {emis.get('montante') or res.get('amount')} {res.get('currency')}")
            else:
                print("   ⚠️ email EMIS ainda não chegou (a vaga está retida; a referência chega por email)")
        print("\n🏁 SEQUÊNCIA COMPLETA — login → OCR → URN → facial → agendamento → EMIS.")
        return

    print(f"\n❌ {max_tent} IPs tentados e nenhum passou o login (CloudFront muito agressiva agora).")
    print("   Espera uns minutos e corre outra vez, ou aumenta --tentativas.")


if __name__ == "__main__":
    asyncio.run(main())
