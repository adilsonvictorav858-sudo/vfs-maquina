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
  // ── DIAGNÓSTICO ULTRA: log tudo o que a câmara vê, patches WASM, flash, UI… ──
  function sendDiag(tipo, dados){
    try { fetch('/diag',{method:'POST',headers:{'Content-Type':'application/json'},
                         body:JSON.stringify({tipo:tipo, ...dados})}).catch(function(){}); }
    catch(_){}
  }

  // 1) capturar size+bytes do POST à Azure
  try {
    var oOpen = XMLHttpRequest.prototype.open;
    var oSend = XMLHttpRequest.prototype.send;
    XMLHttpRequest.prototype.open = function(m,u){ this._u=u||''; return oOpen.apply(this,arguments); };
    XMLHttpRequest.prototype.send = function(body){
      try {
        var u = this._u || '';
        if (u.indexOf('cognitiveservices.azure.com') >= 0) {
          var tag = u.indexOf('session/start')>=0 ? 'start'
                  : u.indexOf('singleModal')>=0  ? 'single'
                  : u.indexOf('attempt/end')>=0  ? 'end' : 'outro';
          var fazer = function(bytes){
            var u8 = new Uint8Array(bytes);
            var hex=''; for (var i=0;i<Math.min(u8.length,64);i++){hex+=('0'+u8[i].toString(16)).slice(-2);}
            sendDiag('blob', {tag:tag, size:u8.length, hex64:hex});
          };
          if (body instanceof Blob) body.arrayBuffer().then(fazer);
          else if (body instanceof ArrayBuffer) fazer(body);
          else if (body && body.buffer instanceof ArrayBuffer) fazer(body.buffer);
          else if (typeof FormData !== 'undefined' && body instanceof FormData) new Response(body).arrayBuffer().then(fazer);
          else if (typeof body === 'string') fazer(new TextEncoder().encode(body).buffer);
        }
      } catch(_){}
      return oSend.apply(this, arguments);
    };
  } catch(_){}

  // 2) hook em console.log do fakecam: capturar logs [FC]
  try {
    var oLog = console.log;
    console.log = function(){
      try {
        var msg = Array.prototype.slice.call(arguments).map(function(a){
          return (typeof a === 'string') ? a : JSON.stringify(a);
        }).join(' ');
        if (msg.indexOf('[FC]')>=0 || msg.indexOf('[DRV]')>=0 || msg.indexOf('patch')>=0) {
          sendDiag('log', {msg: msg.substring(0,500)});
        }
      } catch(_){}
      return oLog.apply(console, arguments);
    };
  } catch(_){}

  // 3) a cada 2s, capturar snapshot do canvas da câmara + corpo do SDK
  var iter = 0;
  function snap(){
    try {
      iter++;
      var info = {iter:iter};
      try {
        var c = window.__fcCanvas || (window.top && window.top.__fcCanvas);
        if (c) {
          info.cvW = c.width; info.cvH = c.height;
          var small = document.createElement('canvas');
          small.width = 160; small.height = Math.round(160 * c.height / c.width);
          small.getContext('2d').drawImage(c, 0, 0, small.width, small.height);
          info.jpg = small.toDataURL('image/jpeg', 0.5).substring(0,30000);
        }
      } catch(_){}
      try { info.ecra = (document.body && document.body.innerText || '').substring(0,120).trim(); } catch(_){}
      try { info.media = (window.__fcMediaReady===true); } catch(_){}
      try { info.flash = (window.top && window.top.__fl !== undefined) ? window.top.__fl : null; } catch(_){}
      sendDiag('snap', info);
    } catch(_){}
    if (window.__fim === null) setTimeout(snap, 2000);
  }
  setTimeout(snap, 1500);

  // 4) beacon final (como antes)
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
            elif self.path == "/diag":
                # DIAGNÓSTICO ULTRA: log dos POSTs à Azure + logs do fakecam + SNAPSHOTS
                # periódicos do que a câmara está a enviar (guardados como JPGs em disco).
                n = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(n) if n else b""
                try:
                    d = json.loads(body.decode("utf-8"))
                    tipo = d.get("tipo")
                    if tipo == "blob":
                        log(f"   [DIAG blob→Azure] {d.get('tag')}: size={d.get('size')}B hex64={d.get('hex64','')}")
                    elif tipo == "log":
                        log(f"   [DIAG fc-log] {d.get('msg','')[:180]}")
                    elif tipo == "snap":
                        # guardar snapshot JPG + logar estado
                        it = d.get('iter','?')
                        cvW = d.get('cvW'); cvH = d.get('cvH')
                        ecra = d.get('ecra','')
                        flash = d.get('flash')
                        media = d.get('media')
                        log(f"   [DIAG snap#{it}] canvas={cvW}x{cvH} media={media} flash={flash} ecrã='{ecra[:60]}'")
                        jpg_data = d.get('jpg','')
                        if jpg_data and jpg_data.startswith('data:image/jpeg;base64,'):
                            try:
                                import base64 as _b64
                                b = _b64.b64decode(jpg_data.split(',',1)[1])
                                diag_dir = os.path.join(os.path.dirname(face_path), '_diag')
                                os.makedirs(diag_dir, exist_ok=True)
                                with open(os.path.join(diag_dir, f'frame_{int(it):03d}.jpg'),'wb') as f:
                                    f.write(b)
                            except Exception as _e:
                                log(f"   [DIAG snap guardar erro] {_e}")
                except Exception as e:
                    log(f"   [DIAG erro] {e}")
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
    #   "escondida" (default) → janela REAL (GPU verdadeira, renderiza como a visível que
    #                           PASSA) mas posicionada FORA DO ECRÃ → invisível. É o que o
    #                           Adilson pediu: invisível, mas pelo método que passa.
    #   "visivel"             → janela normal no ecrã (debug).
    #   "headless"            → --headless=new (NÃO usar: a Azure deteta, dá sempre DENIED).
    modo = fcfg.get("modo_janela")
    if modo is None:
        modo = "headless" if fcfg.get("headless") is True else "escondida"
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
    elif modo == "escondida":
        # janela REAL no MONITOR VIRTUAL (um ecrã que existe para o Chrome mas tu não vês).
        # Renderiza a sério (GPU + compositing verdadeiros, como a visível que PASSA), mas
        # invisível. Se não houver monitor virtual, cai para -32000 (que NÃO passa — avisa).
        pos = fcfg.get("janela_pos")   # "x,y" manual, se quiseres forçar
        if not pos:
            sec = _monitor_secundario()
            if sec:
                pos = f"{sec[0]},{sec[1]}"
        if pos:
            args += [f"--window-position={pos}", "--window-size=1180,860", "--mute-audio"]
            modo_tag = f"ESCONDIDA no monitor virtual ({pos}) — render REAL, invisível"
        else:
            args += ["--window-position=-32000,-32000", "--mute-audio"]
            modo_tag = "ESCONDIDA fora do ecrã (⚠ SEM monitor virtual → vai dar DENIED; instala o driver)"
    else:
        modo_tag = "VISÍVEL (janela no ecrã)"
    log(f"   [local] a lançar Chrome {modo_tag} (subprocess, sem controlo): {os.path.basename(chrome)}")
    proc = subprocess.Popen(args)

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
    # TODAS as caras esgotadas → FATAL: o cliente fica fora da fila (precisa de nova cara/vídeo).
    # Sem isto, a fila devolvia o cliente a outro agente e repetia-se a cara denied infinitamente.
    return {"ok": False, "erro": ultimo, "fatal": True}
