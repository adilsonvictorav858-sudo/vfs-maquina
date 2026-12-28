"""Camada HTTP disfarçada de Chrome (curl_cffi) — vence o Cloudflare sem browser.
Cada conta usa uma Sessao própria (mantém cookies e o proxy fixo)."""
import uuid
import time
import random
from curl_cffi import requests

# Erros de rede transitórios que valem repetir (proxy a cair, reset, timeout).
_TRANSITORIO = ("tunnel", "reset", "timed out", "timeout", "could not resolve",
                "connection", "recv failure", "send failure", "eof")

IMPERSONATE = "chrome131"

# Headers iguais aos que o login verdadeiro da VFS envia (do HAR).
BASE_HEADERS = {
    "origin": "https://visa.vfsglobal.com",
    "referer": "https://visa.vfsglobal.com/",
    "accept": "application/json, text/plain, */*",
    "accept-language": "en-US,en;q=0.9",
    # NÃO forçar o user-agent: o curl_cffi (chrome131) já manda um user-agent de Mac
    # coerente com o seu fingerprint TLS (que também é de Mac). Forçar Windows criava
    # contradição TLS(Mac)+UA(Windows) → Cloudflare bloqueava (403204).
    # A platform TEM de ser macOS, para bater com o user-agent e o TLS. Antes estava
    # "Windows" (contradição UA-Mac + platform-Windows) e era isso que o /applicants
    # recusava com "Invalid request" (422).
    "sec-ch-ua": '"Google Chrome";v="131", "Chromium";v="131", "Not_A Brand";v="24"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"macOS"',
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-site",
    "priority": "u=1, i",
    # NOTA: o header 'blackcarpet' NÃO entra aqui. O site só o envia no /user/login.
    # Enviá-lo nas chamadas autenticadas faz a VFS responder "Invalid request" (422).
    # Por isso é passado à parte, só no login (ver extra_headers / vfs.login).
}


class Sessao:
    """Uma sessão HTTP por conta: proxy fixo + cookies persistentes + disfarce de Chrome."""

    def __init__(self, proxy=None, debug=False):
        self.s = requests.Session()
        self.proxy = proxy
        self.debug = debug
        # x-journey-id: UMA jornada por sessão/conta, reutilizada em TODAS as chamadas
        # (é assim que o site faz). Gerar um novo por chamada faz o /applicants dar
        # "Invalid request" (422) — o servidor liga o pedido à jornada do login.
        self.journey_id = str(uuid.uuid4())
        self.user_agent = None      # definido pelo cf_clearance (tem de bater com o cookie)
        self.sec_ch_platform = None # a plataforma do sec-ch-ua TEM de bater com o UA

    def aplicar_cf(self, cf_clearance, user_agent=None):
        """Anexa o cookie cf_clearance (do CapSolver) à sessão, como o browser teria.
        Com ele, o Cloudflare deixa passar mesmo em IPs sujos. O user-agent TEM de ser
        o mesmo com que o cf_clearance foi gerado, senão o Cloudflare rejeita."""
        if cf_clearance:
            try:
                self.s.cookies.set("cf_clearance", cf_clearance, domain=".vfsglobal.com", path="/")
            except Exception:
                try:
                    self.s.cookies.set("cf_clearance", cf_clearance)
                except Exception:
                    pass
        if user_agent:
            self.user_agent = user_agent
            # manter o sec-ch-ua-platform coerente com o UA (senão o CF marca como bot)
            u = user_agent.lower()
            if "windows" in u:
                self.sec_ch_platform = '"Windows"'
            elif "mac os" in u or "macintosh" in u:
                self.sec_ch_platform = '"macOS"'
            elif "android" in u:
                self.sec_ch_platform = '"Android"'
            elif "linux" in u:
                self.sec_ch_platform = '"Linux"'

    def _proxies(self):
        return {"http": self.proxy, "https": self.proxy} if self.proxy else None

    def req(self, method, url, route=None, clientsource=None, authorize=None,
            content_type=None, data=None, extra_headers=None, tentativas=4):
        h = dict(BASE_HEADERS)
        h["x-journey-id"] = self.journey_id
        if route:
            h["route"] = route
        if clientsource:
            h["clientsource"] = clientsource
        if authorize:
            h["authorize"] = authorize
        if content_type:
            h["content-type"] = content_type
        if extra_headers:
            h.update(extra_headers)   # ex.: blackcarpet, só no login
        if self.user_agent:
            # o cf_clearance está ligado a este user-agent exato; tem de ir em TODOS
            # os pedidos, senão o Cloudflare invalida o passe.
            h["user-agent"] = self.user_agent
        if self.sec_ch_platform:
            h["sec-ch-ua-platform"] = self.sec_ch_platform

        if self.debug:
            print("\n┌─ REQUEST ──────────────────────────────")
            print(f"│ {method.upper()} {url}")
            for k, v in h.items():
                print(f"│    {k}: {v}")
            if data:
                print(f"│ body: {data if isinstance(data, str) else '<bytes>'}")
            print("└────────────────────────────────────────")

        # ── RETRY ROBUSTO ──────────────────────────────────────────────────
        # O Cloudflare bloqueia uma FRAÇÃO dos pedidos (403204 'cf-mitigated')
        # mesmo com tudo certo — é probabilístico. Repetir resolve a maioria.
        # 429201 (rate-limit do IP) NÃO se resolve repetindo no mesmo IP: sai
        # rápido para o orquestrador trocar de proxy.
        r = None
        for tent in range(1, tentativas + 1):
            try:
                r = self.s.request(
                    method, url, headers=h, data=data, proxies=self._proxies(),
                    impersonate=IMPERSONATE, timeout=60,
                )
            except Exception as e:
                msg = str(e).lower()
                transit = any(t in msg for t in _TRANSITORIO)
                # 403 no túnel do proxy (ex.: alvo bloqueado) não se resolve repetindo
                if "tunnel failed, response 403" in msg:
                    raise
                if tent < tentativas and transit:
                    if self.debug:
                        print(f"│ ⟳ tentativa {tent}: erro de rede ({str(e)[:50]}) — repito")
                    time.sleep(1.3 * tent + random.random())
                    continue
                raise

            headers_low = {k.lower() for k in r.headers}
            corpo_ini = (r.text or "")[:80]
            cf_block = r.status_code == 403 and ("cf-mitigated" in headers_low or "403204" in corpo_ini)
            rate = r.status_code == 429 or "429201" in corpo_ini
            if cf_block and tent < tentativas:
                if self.debug:
                    print(f"│ ⟳ tentativa {tent}: 403 Cloudflare (bloqueio probabilístico) — repito com backoff")
                time.sleep(1.6 * tent + random.random() * 1.5)
                continue
            if rate:
                # rate-limit do IP: repetir aqui não ajuda. Devolve já (o orquestrador troca de proxy).
                if self.debug:
                    print(f"│ ⚠ 429 rate-limit do IP — não repito (trocar de proxy)")
                break
            break

        if self.debug:
            print("┌─ RESPONSE ─────────────────────────────")
            print(f"│ HTTP {r.status_code}")
            for k, v in r.headers.items():
                print(f"│    {k}: {v}")
            print(f"│ body: {r.text[:1200]}")
            print("└────────────────────────────────────────\n")

        return r

    def get_bruto(self, url, timeout=45):
        """GET simples pelo proxy da conta (p/ a gateway EMIS). Segue redireccionamentos.
        Devolve (ok, status, url_final, texto) e nunca rebenta."""
        try:
            r = self.s.request("GET", url, headers=dict(BASE_HEADERS), proxies=self._proxies(),
                               impersonate=IMPERSONATE, timeout=timeout, allow_redirects=True)
            return (200 <= r.status_code < 400, r.status_code, str(getattr(r, "url", "") or ""), (r.text or "")[:2000])
        except Exception as e:
            return (False, 0, "", str(e)[:200])
