#!/usr/bin/env python3
"""CAMINHO A — Facial num Chrome REAL lançado NORMALMENTE (subprocess).

A diferença-chave para tudo o que falhou: aqui o Python NÃO controla o browser
(nada de Playwright, CDP, webdriver). Só serve uma página local que se corre
sozinha (fakecam + SDK Azure + driver) e lança o Chrome como quem abre uma
janela à mão. Para a Azure é indistinguível do teu userscript num Chrome normal.

Fluxo:
  idnfytoken (JWT) → serve página local → chrome.exe --app=localhost → a página
  corre a liveness sozinha e faz POST /done com o veredicto do SDK → fecha Chrome
  → idnfystatus (VFS).
"""
import os, sys, json, time, socket, tempfile, subprocess, threading, shutil
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

AQUI = os.path.dirname(os.path.abspath(__file__))
_SDK_DIR = os.path.join(AQUI, "facial_sdk")

# ── SEMÁFORO DO FACIAL ───────────────────────────────────────────────────────
# Quantas liveness podem correr AO MESMO TEMPO. O facial individual passa; dois
# ou mais ao mesmo tempo esganam o CPU/GPU e dão DENIED. Por isso serializamos
# (1 de cada vez por omissão). O resto do fluxo (login/OCR/URN/agendamento) fica
# concorrente — só o facial é que espera a sua vez. maquina.py ajusta via --facial N.
_FACIAL_MAX = 1
_facial_sem = None

def _get_facial_sem():
    import asyncio
    global _facial_sem
    if _facial_sem is None:
        _facial_sem = asyncio.Semaphore(_FACIAL_MAX)
    return _facial_sem


def _porta_livre():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close()
    return p


def _monitor_secundario():
    """Devolve (x, y) do canto superior-esquerdo de um monitor que NÃO está em (0,0)
    — ou seja, o monitor virtual. None se só houver o principal. Só Windows."""
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        monitores = []
        MEP = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong,
                                 ctypes.POINTER(wintypes.RECT), ctypes.c_double)
        def _cb(h, hdc, lprc, data):
            r = lprc.contents
            monitores.append((int(r.left), int(r.top), int(r.right), int(r.bottom)))
            return 1
        user32.EnumDisplayMonitors(0, 0, MEP(_cb), 0)
        for (l, t, r, b) in monitores:
            if (l, t) != (0, 0):      # não é o principal → é o virtual/secundário
                return (l, t)
    except Exception:
        pass
    return None


def _achar_chrome():
    cands = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
        "/usr/bin/google-chrome", "/usr/bin/chromium",
    ]
    for c in cands:
        if c and os.path.exists(c):
            return c
    return None


def _build_index(sdk_dir, fakecam_js, driver_js, face_data_url, is_video):
    """Gera o index.html que corre tudo sozinho: fakecam → SDK → driver → beacon."""
    fc = fakecam_js.replace("%FACE%", face_data_url).replace("%ISV%", "true" if is_video else "false")
    beacon = """
(function(){
  // beacon: quando o SDK termina (window.__fim != null), envia o veredicto ao Python.
  // SEM hooks, SEM diagnóstico — igual ao que passou ontem (MPAMBANI APPROVED).
  var enviado=false;
  function tenta(){
    try{
      if(!enviado && window.__fim!==null){
        enviado=true;
        fetch('/done',{method:'POST',headers:{'Content-Type':'application/json'},
          body:JSON.stringify(window.__fim)}).catch(function(){});
      }
    }catch(_){}
    if(!enviado) setTimeout(tenta,300);
  }
  tenta();
})();
"""
    html = f"""<!DOCTYPE html>
<html><head>
<meta charset="UTF-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1.0"/>
<style>#liveness-container{{width:100vw;height:100vh}} body{{margin:0}}</style>
<script>window.cspNonce="local";</script>
<script>{fc}</script>
<script>{driver_js}</script>
<script>{beacon}</script>
<script type="module" crossorigin src="./index-DNB2XC5p.js"></script>
</head><body><div id="liveness-container"></div></body></html>"""
    with open(os.path.join(sdk_dir, "index.html"), "w", encoding="utf-8") as f:
        f.write(html)


def _correr_liveness_local(auth_token, face_path, cfg, log):
    """Serve a página, lança Chrome normal, espera o /done. Devolve o veredicto do SDK."""
    from core.facial import _face_media, _DRIVER_JS, _fakecam_js  # reutiliza helpers

    fcfg = cfg.get("facial") or {}
    chrome = fcfg.get("chromePath") or _achar_chrome()
    if not chrome:
        return {"ok": False, "erro": "chrome.exe não encontrado (mete facial.chromePath no config)", "fatal": True}

    # media
    face_url, is_v = _face_media(face_path)
    if not face_url:
        return {"ok": False, "erro": "não consegui ler a cara", "fatal": True}
    fakecam = open(os.path.join(AQUI, "fakecam.js"), encoding="utf-8").read()
    driver = _DRIVER_JS.replace("%TOKEN%", json.dumps(auth_token))

    # pasta temporária com uma CÓPIA do SDK (para não mexer no original)
    tmp_sdk = tempfile.mkdtemp(prefix="vfs_sdk_")
    shutil.copytree(_SDK_DIR, tmp_sdk, dirs_exist_ok=True)
    _build_index(tmp_sdk, fakecam, driver, face_url, is_v)

    # servidor local: serve o SDK + recebe /done
    porta = _porta_livre()
    resultado = {"fim": None}

    class H(SimpleHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_POST(self):
            if self.path == "/done":
                n = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(n) if n else b""
                try: resultado["fim"] = json.loads(body.decode("utf-8"))
                except Exception: resultado["fim"] = {"ok": False, "erro": "beacon inválido"}
                self.send_response(200); self.end_headers(); self.wfile.write(b"ok")
            else:
                self.send_response(404); self.end_headers()
        def translate_path(self, path):
            # servir sempre a partir de tmp_sdk
            rel = path.split("?", 1)[0].lstrip("/")
            return os.path.join(tmp_sdk, rel) if rel else os.path.join(tmp_sdk, "index.html")

    httpd = ThreadingHTTPServer(("127.0.0.1", porta), H)
    t = threading.Thread(target=httpd.serve_forever, daemon=True); t.start()
    url = f"http://127.0.0.1:{porta}/index.html"
    log(f"   [local] página servida em {url}")

    # Chrome NORMAL (subprocess) — perfil temporário, SEM flags de automação
    perfil = tempfile.mkdtemp(prefix="vfs_chrome_")
    # MODO DA JANELA:
    #   "minimizada" (default) → janela REAL (GPU verdadeira, renderiza como a visível que
    #                             PASSA) mas aberta MINIMIZADA (–start-minimized) e enviada
    #                             para fora com SW_MINIMIZE logo a seguir. Fica na barra de
    #                             tarefas, não te ocupa ecrã, e continua a renderizar porque
    #                             o Chrome tem --disable-renderer-backgrounding.
    #   "visivel"              → janela normal no ecrã (debug / confirmação).
    #   "monitor_virtual"      → requer driver virtual instalado (NÃO usar: quebra o Chrome).
    #   "headless"             → --headless=new (NÃO usar: a Azure deteta, dá sempre DENIED).
    modo = fcfg.get("modo_janela")
    if modo is None:
        # Default depende do SO: Linux usa Xvfb (render REAL, invisível), Windows usa visível
        if os.name == "nt":
            modo = "headless" if fcfg.get("headless") is True else "visivel"
        else:
            modo = "xvfb"
    # UA normal (sem "HeadlessChrome", que seria detectável). Usa o da sessão API se existir.
    _sess = (cfg.get("_login_res") or {}).get("sessao") if isinstance(cfg.get("_login_res"), dict) else None
    ua_normal = (getattr(_sess, "user_agent", None)
                 or "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
    args = [chrome,
            f"--app={url}",
            f"--user-data-dir={perfil}",
            "--no-first-run", "--no-default-browser-check",
            "--window-size=1180,860",
            f"--user-agent={ua_normal}",
            "--autoplay-policy=no-user-gesture-required",
            "--disable-background-timer-throttling",
            "--disable-renderer-backgrounding",
            "--disable-backgrounding-occluded-windows"]
    if modo == "headless":
        args += ["--headless=new", "--disable-gpu-vsync", "--mute-audio", "--hide-scrollbars"]
        modo_tag = "HEADLESS (atenção: a Azure deteta → DENIED)"
    elif modo == "fantasma":
        args += ["--mute-audio"]
        modo_tag = "FANTASMA (⚠ alpha=0 + fundo → Azure deteta FPS baixo, não usar)"
    elif modo == "visivel":
        modo_tag = "VISÍVEL (janela no ecrã)"
    elif modo == "minimizada":
        args += ["--start-minimized", "--mute-audio"]
        modo_tag = "MINIMIZADA (⚠ Chrome reduz framerate quando minimizado → risco DENIED)"
    elif modo == "escondida" or modo == "monitor_virtual":
        args += ["--window-position=-32000,-32000", "--mute-audio"]
        modo_tag = "ESCONDIDA (⚠ só com monitor virtual, que quebra tudo)"
    elif modo == "xvfb":
        # LINUX: Chrome renderiza DENTRO de Xvfb (display virtual), 100% invisível, render REAL.
        # Requer: Xvfb a correr no $DISPLAY (ex: :99) ANTES deste processo.
        # setup_linux.sh instala + cria serviço systemd 'xvfb' que mantém :99 sempre vivo.
        #
        # Em servidores sem GPU física, o Chrome DESACTIVA WebGL por omissão (blocklist).
        # O SDK Azure Face PRECISA de WebGL para a liveness (threejs renderer) → se não
        # tiver WebGL, devolve resultId zeros e a VFS nega. Forçamos SwiftShader (WebGL
        # por software) com as flags abaixo. Também ignoramos a blocklist do Chrome.
        args += ["--mute-audio",
                 "--no-sandbox",                     # necessário em container/root
                 "--disable-dev-shm-usage",          # evita /dev/shm pequeno
                 # --- forçar WebGL via SwiftShader (CPU) ---
                 "--use-gl=angle",
                 "--use-angle=swiftshader",
                 "--enable-unsafe-swiftshader",      # Chrome 120+ precisa disto
                 "--ignore-gpu-blocklist",
                 "--enable-webgl",
                 "--enable-webgl2-compute-context",
                 # --- desligar features que não existem em server headless ---
                 "--disable-features=VizDisplayCompositor,UseChromeOSDirectVideoDecoder",
                 "--disable-breakpad",
                 "--no-crashpad"]
        modo_tag = f"XVFB (display virtual {os.environ.get('DISPLAY', ':99')} + WebGL SwiftShader)"
    else:
        modo_tag = f"MODO '{modo}' desconhecido — tratado como visível"
    log(f"   [local] a lançar Chrome {modo_tag} (subprocess, sem controlo): {os.path.basename(chrome)}")
    # No modo xvfb forçamos DISPLAY do ambiente (ou :99 por omissão).
    env = os.environ.copy()
    if modo == "xvfb":
        env.setdefault("DISPLAY", ":99")
    proc = subprocess.Popen(args, env=env)

    # ── TORNAR FANTASMA via Windows API (depois de a janela ter aparecido) ──
    if modo == "fantasma" and os.name == "nt":
        def _tornar_fantasma():
            try:
                import ctypes, time as _t
                _t.sleep(1.5)                     # esperar a janela aparecer
                user32 = ctypes.windll.user32

                # constantes Win32
                GWL_EXSTYLE       = -20
                WS_EX_LAYERED     = 0x00080000    # permite SetLayeredWindowAttributes
                WS_EX_TOOLWINDOW  = 0x00000080    # desaparece da barra de tarefas
                WS_EX_NOACTIVATE  = 0x08000000    # não rouba focus
                LWA_ALPHA         = 2
                HWND_BOTTOM       = 1
                SWP_NOMOVE        = 0x0002
                SWP_NOSIZE        = 0x0001
                SWP_NOACTIVATE    = 0x0010

                # tipos correctos
                user32.GetWindowLongW.restype = ctypes.c_long
                user32.SetWindowLongW.restype = ctypes.c_long
                user32.SetLayeredWindowAttributes.restype = ctypes.c_int
                user32.SetWindowPos.restype = ctypes.c_int

                tornadas = [0]
                def _cb(hwnd, _):
                    try:
                        pid = ctypes.c_ulong(0)
                        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                        if pid.value == proc.pid and user32.IsWindowVisible(hwnd):
                            # 1) marcar LAYERED + TOOLWINDOW + NOACTIVATE
                            cur = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
                            user32.SetWindowLongW(hwnd, GWL_EXSTYLE,
                                                  cur | WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
                            # 2) alpha = 0 → completamente transparente
                            user32.SetLayeredWindowAttributes(hwnd, 0, 0, LWA_ALPHA)
                            # 3) mandar para o fundo (não rouba focus a nada)
                            user32.SetWindowPos(hwnd, HWND_BOTTOM, 0, 0, 0, 0,
                                                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
                            tornadas[0] += 1
                    except Exception: pass
                    return 1
                WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
                user32.EnumWindows(WNDENUMPROC(_cb), 0)
                log(f"   [local] fantasma: {tornadas[0]} janela(s) transparentes+no fundo")
            except Exception as e:
                log(f"   [local] fantasma erro: {e}")
        threading.Thread(target=_tornar_fantasma, daemon=True).start()

    # esperar o veredicto do SDK (/done) ou timeout
    timeout_s = int(fcfg.get("timeout_ms", 120000)) / 1000.0
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        if resultado["fim"] is not None:
            break
        time.sleep(0.5)

    fim = resultado["fim"]
    # fechar Chrome + servidor + limpar
    try: proc.terminate()
    except Exception: pass
    try: httpd.shutdown()
    except Exception: pass
    for d in (tmp_sdk, perfil):
        try: shutil.rmtree(d, ignore_errors=True)
        except Exception: pass

    if fim is None:
        return {"ok": False, "erro": f"timeout: SDK não devolveu veredicto em {timeout_s:.0f}s"}
    log(f"   [local] veredicto do SDK: {json.dumps(fim, ensure_ascii=False)[:300]}")
    return fim


# ── INTEGRAÇÃO NA MÁQUINA (mesma assinatura do antigo FA.verificar) ──────────
async def verificar(login_res, cfg, prep, job, log=print):
    """Facial de um cliente via Chrome local (subprocess). Tenta as caras da pasta
    até APPROVED. Devolve {ok:True} ou {ok:False, erro, fatal}. Async: corre a parte
    pesada (Chrome + liveness) numa thread para não bloquear os outros agentes."""
    import asyncio, re
    from core.facial import _idnfytoken, _idnfystatus  # reutiliza o fluxo VFS

    c = prep["c"]; aurn = prep["aurn"]
    cfg = dict(cfg); cfg["_login_res"] = login_res   # p/ o UA da sessão no headless
    faces = [f for f in (job.faces or []) if not f.lower().endswith(".y4m")]
    if not faces:
        return {"ok": False, "erro": "cliente sem cara (face.*)", "fatal": True}

    ultimo = "sem tentativa"
    for face in faces:
        ref, tok, err = await asyncio.to_thread(_idnfytoken, login_res, c, aurn)
        if err:
            if err.get("fatal"):
                return {"ok": False, "erro": err["erro"], "fatal": True}
            ultimo = err["erro"]; await asyncio.sleep(2); continue

        # ── SÓ UM FACIAL DE CADA VEZ (semáforo) — a liveness precisa dos recursos
        #    todos para correr limpa, como o individual que passou. ──
        sem = _get_facial_sem()
        esperou = sem.locked()
        if esperou:
            log("   facial: a aguardar a vez (outro facial a correr)…")
        async with sem:
            liv = await asyncio.to_thread(_correr_liveness_local, tok, face, cfg, log)
            if liv.get("fatal"):
                return {"ok": False, "erro": liv["erro"], "fatal": True}
            if not liv.get("ok"):
                ultimo = liv.get("erro", "liveness falhou")
                log(f"   facial: SDK não passou ({ultimo}) — próxima cara se houver")
                continue

            # Azure correu — esperar o veredicto REAL da VFS (idnfystatus)
            t0 = asyncio.get_event_loop().time()
            negou = False
            while asyncio.get_event_loop().time() - t0 < 70:
                await asyncio.sleep(2.5)
                status, _retry, full = await asyncio.to_thread(_idnfystatus, login_res, c, aurn, ref)
                if re.search(r"APPROV|SUCCESS|VERIFIED|ACCEPT", status) and not re.search(r"NOT|FAIL|DENY|REJECT", status):
                    log("   facial: ✅ APROVADO pela VFS")
                    return {"ok": True}
                if re.search(r"DENIED|DENY|REJECT|FAIL", status):
                    ultimo = f"VFS negou ({status})"; negou = True
                    break
        log(f"   facial: {ultimo} — próxima cara se houver")
    # TODAS as caras desta conta falharam → NÃO é fatal: outra conta pode tentar
    # (proxy/IP/estado diferente podem fazer a Azure aceitar). A fila tem max_tentativas=8
    # como protecção contra loops infinitos; se todas as contas falharem o cliente é
    # marcado "falhou" pela fila (não aqui).
    return {"ok": False, "erro": ultimo, "fatal": False}
