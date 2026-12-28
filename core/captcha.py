"""Resolvedor de Cloudflare Turnstile via CapSolver — resolvido PELO proxy da conta
(a VFS valida o token contra o IP do login, senão dá 401)."""
import time
from urllib.parse import urlparse
from curl_cffi import requests

SITEKEY = "0x4AAAAAABhlz7Ei4byodYjs"
PAGE_URL = "https://visa.vfsglobal.com/ago/en/prt/login"


def _proxy_capsolver(proxy_url: str):
    """http://user:pass@host:port  →  'http:host:port:user:pass' (formato CapSolver)."""
    if not proxy_url:
        return None
    u = urlparse(proxy_url)
    scheme = u.scheme or "http"
    return f"{scheme}:{u.hostname}:{u.port}:{u.username or ''}:{u.password or ''}"


def _cap_post(url: str, payload: dict, timeout: int = 30) -> dict:
    """POST ao CapSolver tolerante a falhas: devolve dict JSON ou levanta
    RuntimeError (para o chamador repetir). Antes, um corpo vazio/HTML fazia
    .json() rebentar com JSONDecodeError e matava o processo todo."""
    try:
        r = requests.post(url, json=payload, timeout=timeout)
    except Exception as e:
        raise RuntimeError(f"rede CapSolver: {str(e)[:60]}")
    txt = (r.text or "").strip()
    if not txt:
        raise RuntimeError(f"CapSolver resposta vazia (HTTP {r.status_code})")
    try:
        return r.json()
    except Exception:
        raise RuntimeError(f"CapSolver não-JSON (HTTP {r.status_code}): {txt[:80]}")


def resolver_turnstile(cfg: dict, tentativas: int = 3) -> str:
    """Resolve o Turnstile, com RETRY automático — solves lentos/expirados são transitórios."""
    ultimo = None
    for i in range(tentativas):
        try:
            return _solve_once(cfg)
        except Exception as e:
            ultimo = e
            print(f"   ⚠️ captcha tentativa {i+1} falhou ({e}); a repetir…")
            time.sleep(2)
    raise ultimo


def _solve_once(cfg: dict) -> str:
    c = cfg.get("captcha", {})
    key = c.get("key")
    if not key:
        raise RuntimeError("falta config.captcha.key")
    website_url = c.get("websiteURL", PAGE_URL)
    website_key = c.get("websiteKey", SITEKEY)
    proxy = _proxy_capsolver(cfg.get("proxy"))

    task = (
        {"type": "AntiTurnstileTask", "websiteURL": website_url, "websiteKey": website_key, "proxy": proxy}
        if proxy else
        {"type": "AntiTurnstileTaskProxyLess", "websiteURL": website_url, "websiteKey": website_key}
    )
    if c.get("metadata"):
        task["metadata"] = c["metadata"]

    criar = _cap_post("https://api.capsolver.com/createTask", {"clientKey": key, "task": task})
    if criar.get("errorId"):
        raise RuntimeError("CapSolver createTask: " + str(criar.get("errorDescription") or criar.get("errorCode")))
    task_id = criar["taskId"]

    for _ in range(60):
        time.sleep(2)
        try:
            res = _cap_post("https://api.capsolver.com/getTaskResult", {"clientKey": key, "taskId": task_id})
        except RuntimeError:
            # blip transitório (resposta vazia/não-JSON): continua a sondar em vez de abortar
            continue
        if res.get("errorId"):
            raise RuntimeError("CapSolver getTaskResult: " + str(res.get("errorDescription") or res.get("errorCode")))
        if res.get("status") == "ready":
            return res["solution"]["token"]
    raise RuntimeError("CapSolver: timeout")


def resolver_cf_clearance(cfg: dict, tentativas: int = 2):
    """Resolve o DESAFIO do Cloudflare (não o Turnstile) e devolve (cf_clearance, user_agent).
    É o cookie que o browser ganha ao abrir o site — com ele, qualquer IP passa o CF,
    tal como o bot (que usa credentials:'include' com o cf_clearance do browser).
    Resolvido PELO proxy da conta, para o cookie ficar ligado ao MESMO IP dos pedidos."""
    c = cfg.get("captcha", {})
    key = c.get("key")
    if not key:
        return None, None
    url = c.get("cfURL", "https://visa.vfsglobal.com/ago/en/prt/login")
    proxy = _proxy_capsolver(cfg.get("proxy"))
    if not proxy:
        return None, None  # o cf_clearance TEM de ser resolvido pelo mesmo IP

    ultimo = None
    for i in range(tentativas):
        try:
            task = {"type": "AntiCloudflareTask", "websiteURL": url, "proxy": proxy}
            criar = requests.post("https://api.capsolver.com/createTask",
                                  json={"clientKey": key, "task": task}, timeout=30).json()
            if criar.get("errorId"):
                raise RuntimeError("createTask: " + str(criar.get("errorDescription") or criar.get("errorCode")))
            tid = criar["taskId"]
            for _ in range(60):
                time.sleep(2)
                res = requests.post("https://api.capsolver.com/getTaskResult",
                                    json={"clientKey": key, "taskId": tid}, timeout=30).json()
                if res.get("errorId"):
                    raise RuntimeError("getTaskResult: " + str(res.get("errorDescription") or res.get("errorCode")))
                if res.get("status") == "ready":
                    sol = res.get("solution", {})
                    cks = sol.get("cookies") or {}
                    cf = (cks.get("cf_clearance") if isinstance(cks, dict) else None) \
                        or sol.get("cf_clearance") or sol.get("token")
                    ua = sol.get("userAgent") or sol.get("user_agent") or (sol.get("headers") or {}).get("User-Agent")
                    if cf:
                        return cf, ua
                    raise RuntimeError("solution sem cf_clearance")
            raise RuntimeError("timeout")
        except Exception as e:
            ultimo = e
            print(f"   ⚠️ cf_clearance tentativa {i+1} falhou ({e}); a repetir…")
            time.sleep(2)
    print(f"   ⚠️ não consegui cf_clearance ({ultimo}) — sigo sem ele (só passa se o IP for limpo)")
    return None, None


def saldo(key: str):
    try:
        r = requests.post("https://api.capsolver.com/getBalance", json={"clientKey": key}, timeout=20).json()
        return r.get("balance")
    except Exception:
        return None
