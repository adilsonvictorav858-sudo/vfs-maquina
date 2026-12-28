#!/usr/bin/env python3
"""Teste standalone do Chrome+Xvfb+WebGL — sem VFS, sem contas, sem Azure.

Serve uma página local que:
  1. tenta criar um contexto WebGL1 e WebGL2
  2. lê o renderer/vendor
  3. faz POST ao /done com o resultado
Depois lança o Chrome no Xvfb (mesmas flags que a máquina usa no facial).

Uso:
  export DISPLAY=:99
  python3 scripts/teste_xvfb_webgl.py

Resposta OK esperada:
  {"webgl1": true, "webgl2": true, "renderer": "Google SwiftShader", ...}
Resposta MÁ (impede o SDK Azure de funcionar):
  {"webgl1": false, ...}  ou  {"error": "blocklisted"}
"""
import os, sys, json, socket, tempfile, subprocess, time, shutil, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PAGINA = """<!doctype html><html><head><meta charset="utf-8"><title>webgl</title></head>
<body style="background:#111;color:#eee;font-family:sans-serif;padding:12px">
<h2>Teste WebGL</h2>
<canvas id="c" width="300" height="200" style="border:1px solid #666"></canvas>
<pre id="out">a correr…</pre>
<script>
async function run() {
  const r = {};
  const c = document.getElementById("c");
  try {
    const gl1 = c.getContext("webgl") || c.getContext("experimental-webgl");
    r.webgl1 = !!gl1;
    if (gl1) {
      const info = gl1.getExtension("WEBGL_debug_renderer_info");
      r.vendor1 = info ? gl1.getParameter(info.UNMASKED_VENDOR_WEBGL) : gl1.getParameter(gl1.VENDOR);
      r.renderer1 = info ? gl1.getParameter(info.UNMASKED_RENDERER_WEBGL) : gl1.getParameter(gl1.RENDERER);
      r.version1 = gl1.getParameter(gl1.VERSION);
      // desenhar algo
      gl1.clearColor(0.2, 0.6, 0.2, 1.0);
      gl1.clear(gl1.COLOR_BUFFER_BIT);
    }
  } catch (e) { r.webgl1_err = String(e); }
  try {
    const c2 = document.createElement("canvas");
    const gl2 = c2.getContext("webgl2");
    r.webgl2 = !!gl2;
    if (gl2) {
      const info = gl2.getExtension("WEBGL_debug_renderer_info");
      r.vendor2 = info ? gl2.getParameter(info.UNMASKED_VENDOR_WEBGL) : gl2.getParameter(gl2.VENDOR);
      r.renderer2 = info ? gl2.getParameter(info.UNMASKED_RENDERER_WEBGL) : gl2.getParameter(gl2.RENDERER);
      r.version2 = gl2.getParameter(gl2.VERSION);
    }
  } catch (e) { r.webgl2_err = String(e); }
  r.userAgent = navigator.userAgent;
  document.getElementById("out").textContent = JSON.stringify(r, null, 2);
  try {
    await fetch("/done", {method:"POST", headers:{"content-type":"application/json"}, body: JSON.stringify(r)});
  } catch(e) {}
}
run();
</script>
</body></html>"""


def _porta_livre():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close()
    return p

def _achar_chrome():
    for c in ("/usr/bin/google-chrome", "/usr/bin/google-chrome-stable",
              "/usr/bin/chromium", "/usr/bin/chromium-browser"):
        if os.path.exists(c): return c
    return None

def main():
    chrome = _achar_chrome()
    if not chrome:
        print("❌ Chrome não encontrado em /usr/bin/google-chrome. Instala primeiro.")
        sys.exit(1)

    porta = _porta_livre()
    resultado = {"fim": None}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a, **k): pass
        def do_GET(self):
            if self.path.startswith("/favicon"):
                self.send_response(204); self.end_headers(); return
            self.send_response(200)
            self.send_header("content-type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(PAGINA.encode("utf-8"))
        def do_POST(self):
            if self.path != "/done":
                self.send_response(404); self.end_headers(); return
            n = int(self.headers.get("content-length", "0") or 0)
            try:
                dados = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            except Exception as e:
                dados = {"erro_parse": str(e)}
            resultado["fim"] = dados
            self.send_response(200); self.end_headers(); self.wfile.write(b"ok")

    httpd = ThreadingHTTPServer(("127.0.0.1", porta), H)
    t = threading.Thread(target=httpd.serve_forever, daemon=True); t.start()
    url = f"http://127.0.0.1:{porta}/"
    print(f"→ a servir em {url}")

    perfil = tempfile.mkdtemp(prefix="vfs_webgl_")
    args = [chrome, f"--app={url}", f"--user-data-dir={perfil}",
            "--no-first-run", "--no-default-browser-check",
            "--window-size=600,400",
            "--mute-audio", "--no-sandbox", "--disable-dev-shm-usage",
            "--use-gl=angle", "--use-angle=swiftshader",
            "--enable-unsafe-swiftshader",
            "--ignore-gpu-blocklist", "--enable-webgl",
            "--disable-features=VizDisplayCompositor"]
    env = os.environ.copy()
    env.setdefault("DISPLAY", ":99")
    print(f"→ a lançar Chrome em DISPLAY={env.get('DISPLAY')} (xvfb)")
    proc = subprocess.Popen(args, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    t0 = time.time()
    while time.time() - t0 < 25:
        if resultado["fim"] is not None:
            break
        time.sleep(0.5)

    try: proc.terminate()
    except Exception: pass
    try: httpd.shutdown()
    except Exception: pass
    shutil.rmtree(perfil, ignore_errors=True)

    fim = resultado["fim"]
    if fim is None:
        print("❌ Timeout — Chrome não devolveu resultado. Chrome não arrancou?")
        sys.exit(2)

    print("─" * 60)
    print(json.dumps(fim, indent=2, ensure_ascii=False))
    print("─" * 60)
    if fim.get("webgl1") and fim.get("webgl2"):
        print("✅ WebGL1 + WebGL2 FUNCIONAM. O SDK Azure Face deve conseguir correr.")
        print(f"   WebGL renderer: {fim.get('renderer1', '?')}")
        sys.exit(0)
    elif fim.get("webgl1"):
        print("⚠️  WebGL1 funciona, WebGL2 não. SDK Azure pode falhar.")
        sys.exit(3)
    else:
        print("❌ WebGL NÃO funciona. Tens de corrigir a configuração do Chrome/Xvfb.")
        print(f"   Erro WebGL1: {fim.get('webgl1_err','desconhecido')}")
        sys.exit(4)

if __name__ == "__main__":
    main()
