# -*- coding: utf-8 -*-
"""SCANNER de IPs — mede a verdade sobre o Cloudflare, SEM gastar contas/OTP/CapSolver.
Para cada proxy em contas.json, faz UM GET a um endpoint PÚBLICO do lift-api
(master/visacategory, que não precisa de login) e diz se:
  PASS      -> passou (lift-api respondeu normal)
  CHALLENGE -> Cloudflare desafiou (cf-mitigated / 403) = IP/impressão marcada
  ERRO      -> rede/proxy
Assim vemos, com dados, se o problema é dos IPs (uns passam, outros não)
ou da nossa impressão (NENHUM passa).
Uso:  py -3.15 teste_edge.py          (todas as contas)
      py -3.15 teste_edge.py 5        (só as 5 primeiras)
"""
import sys, json
from core.http import Sessao

VFS = "https://lift-api.vfsglobal.com"


def carregar_contas():
    try:
        d = json.load(open("contas.json", encoding="utf-8"))
    except Exception as e:
        print("Não li contas.json:", e); return []
    if isinstance(d, dict):
        d = d.get("contas") or d.get("accounts") or []
    return d or []


def main():
    cfg = json.load(open("config.json", encoding="utf-8"))
    route = cfg.get("route") or f"{cfg['countrycode']}/en/{cfg['missioncode']}"
    center = cfg.get("centerCode", "POLU")
    # endpoint público: categorias de visto desta rota (o HAR mostra-o a dar 200)
    url = f"{VFS}/master/visacategory/{cfg['missioncode']}/{cfg['countrycode']}/{center}/en-US"

    contas = carregar_contas()
    if len(sys.argv) > 1 and sys.argv[1].isdigit():
        contas = contas[:int(sys.argv[1])]
    if not contas:
        print("Sem contas em contas.json."); return

    print(f"Endpoint público testado: {url}")
    print(f"Total de IPs a testar: {len(contas)}\n")
    print(f"{'#':3} {'CONTA':14} {'RESULTADO':10} detalhe")
    print("-" * 70)

    passou = challenge = erro = 0
    for i, c in enumerate(contas, 1):
        label = (c.get("label") or c.get("email") or f"conta{i}")[:14]
        proxy = c.get("proxy")
        sess = Sessao(proxy=proxy, debug=False)
        try:
            r = sess.req("GET", url, route=route, tentativas=1)
            mit = r.headers.get("cf-mitigated")
            txt = r.text or ""
            is_chal = bool(mit) or r.status_code == 403 or "just a moment" in txt.lower()
            if is_chal:
                challenge += 1
                print(f"{i:3} {label:14} {'CHALLENGE':10} status={r.status_code} cf-mitigated={mit}")
            else:
                passou += 1
                amostra = txt[:50].replace("\n", " ")
                print(f"{i:3} {label:14} {'PASS':10} status={r.status_code} body={amostra!r}")
        except Exception as ex:
            erro += 1
            print(f"{i:3} {label:14} {'ERRO':10} {str(ex)[:50]}")

    print("-" * 70)
    tot = len(contas)
    print(f"PASS={passou}  CHALLENGE={challenge}  ERRO={erro}   (de {tot})")
    print()
    if passou and challenge:
        print("➡️  Uns IPs passam e outros não → é (também) REPUTAÇÃO DE IP.")
        print("    Os que deram PASS são os bons; usa esses para o fluxo real.")
    elif challenge and not passou:
        print("➡️  NENHUM passou → NÃO é só o IP; é a nossa IMPRESSÃO (TLS/UA) ou")
        print("    a VFS endureceu o edge. Aí o caminho é browser-híbrido (Playwright).")
    elif passou and not challenge:
        print("➡️  TODOS passaram o edge! Então o 403 do login vinha doutro lado")
        print("    (ritmo/headers do POST) e o 422 do applicants é validação — investigamos isso.")


if __name__ == "__main__":
    main()
