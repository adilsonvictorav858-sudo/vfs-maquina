#!/usr/bin/env python3
"""REGISTADOR DE CONTAS — projeto à parte (não se mistura com a máquina).

Fabrica N contas VFS com um nome base, todas @kupay.site, com a password que
defines. Para cada conta: cria a caixa kupay -> regista na VFS -> ativa pelo
link do email -> escreve no CSV de saída.

Uso:
  py -3.15 registrador.py Adilson 10
  py -3.15 registrador.py Adilson 10 --inicio 1 --pass "MinhaPass1#" --debug

  Adilson 10  -> cria Adilson1@kupay.site … Adilson10@kupay.site
  --inicio N  -> começa o número em N (por omissão 1)
  --pass XXX  -> password das contas (por omissão a 'password' do config.json)

Lê proxy/missioncode/countrycode/cskStr/captcha do config.json (reutiliza as peças
da máquina: RSA, captcha, kupay). Usa SEMPRE um IP ISP LIMPO no config.json,
senão apanhas o 429001 do CloudFront.

NOTA sobre o SMS-OTP: o /user/registration do HAR NÃO leva OTP e a ativação é pelo
LINK do email. Por isso este registador tenta primeiro o caminho SEM números de
telefone. Se a VFS recusar a exigir verificação por SMS, aí ligamos o passo do
número (SMS-Activate) — mas só se for mesmo preciso.
"""
import os
import sys
import csv
import json
import time

from core import registo

AQUI = os.path.dirname(os.path.abspath(__file__))


def main():
    pos = [a for a in sys.argv[1:] if not a.startswith("--")]
    debug = "--debug" in sys.argv
    if len(pos) < 2:
        print("Uso: py -3.15 registrador.py <nomeBase> <quantas> [--inicio N] [--pass XXX] [--debug]")
        return
    nome_base = pos[0]
    try:
        quantas = int(pos[1])
    except ValueError:
        print("❌ <quantas> tem de ser um número"); return

    def opt(flag, default=None):
        if flag in sys.argv:
            i = sys.argv.index(flag)
            if i + 1 < len(sys.argv):
                return sys.argv[i + 1]
        return default

    inicio = int(opt("--inicio", "1"))
    cfg = json.load(open(os.path.join(AQUI, "config.json"), encoding="utf-8"))
    senha = opt("--pass", cfg.get("password"))
    cfg = dict(cfg); cfg["password"] = senha  # a password das contas (e da caixa kupay)

    os.makedirs(os.path.join(AQUI, "saida"), exist_ok=True)
    csv_path = os.path.join(AQUI, "saida", f"contas_{nome_base}.csv")
    novo = not os.path.exists(csv_path)
    f = open(csv_path, "a", newline="", encoding="utf-8")
    w = csv.writer(f)
    if novo:
        w.writerow(["email", "password", "ativado", "estado", "quando"])

    print(f"Registador: {quantas} contas '{nome_base}<n>@kupay.site' (início {inicio}) · "
          f"proxy {cfg.get('proxy','(nenhum)')[:40]}")
    ok = 0
    for n in range(inicio, inicio + quantas):
        email = f"{nome_base}{n}@kupay.site"
        print(f"\n──────── {email} ({n-inicio+1}/{quantas}) ────────")
        try:
            r = registo.registar(cfg, email, log=print, debug=debug)
        except Exception as e:
            r = {"ok": False, "erro": f"exceção: {e}"}
        estado = r.get("erro") or r.get("nota") or ("ativado" if r.get("ativado") else "registado")
        w.writerow([email, senha, bool(r.get("ativado")), estado, time.strftime("%Y-%m-%d %H:%M:%S")])
        f.flush()
        if r.get("ok"):
            ok += 1
            print(f"   ✅ {email} — {estado}")
        else:
            print(f"   ❌ {email} — {estado}")
            # 429 do CloudFront = IP queimado: não vale a pena insistir
            if "429" in str(r.get("erro", "")):
                print("   ⛔ 429 do CloudFront — IP queimado. Troca de ISP e recomeça neste número.")
                break
        time.sleep(float(opt("--pausa", "6")))  # respiro entre contas

    f.close()
    print(f"\nFeito: {ok}/{quantas} contas. CSV: {csv_path}")


if __name__ == "__main__":
    main()
