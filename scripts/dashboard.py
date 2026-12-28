#!/usr/bin/env python3
"""Dashboard web — painel ao vivo da máquina VFS.

Lê /tmp/vfs_dash.json (gravado pelo core/dash.py) e serve uma página HTML
que mostra em tempo real: contas, clientes, log, métricas.

Também arranca/para a máquina via botões /api/iniciar e /api/parar.

Uso:
  python3 scripts/dashboard.py            # servidor em :8888
  python3 scripts/dashboard.py --porta 9000

Abrir no browser:
  http://<IP_DO_SERVIDOR>:8888/
"""
import os, sys, json, time, argparse, subprocess, signal, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ESTADO_PATH = "/tmp/vfs_dash.json"
PID_PATH = "/tmp/vfs_maquina.pid"
LOG_PATH = "/tmp/vfs_maquina.log"
AQUI = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# processo da máquina a correr (ou None)
_PROC = {"handle": None, "iniciado": 0}


def _maquina_a_correr():
    """Verifica se a máquina está a correr (pelo PID guardado)."""
    try:
        with open(PID_PATH, "r") as f:
            pid = int(f.read().strip())
        os.kill(pid, 0)   # verifica se existe
        return pid
    except Exception:
        return None


def _iniciar_maquina(max_sim, facial, sem_facial):
    """Arranca o processo maquina.py em background. Grava PID."""
    pid = _maquina_a_correr()
    if pid:
        return {"ok": False, "erro": f"já está a correr (PID {pid})"}
    args = [sys.executable, "-u", os.path.join(AQUI, "maquina.py"),
            "--max", str(max_sim), "--facial", str(facial)]
    if sem_facial:
        args.append("--sem-facial")
    env = os.environ.copy()
    env["DISPLAY"] = ":99"
    env["PYTHONPATH"] = AQUI
    # limpar estado para arranque limpo
    try: os.remove(os.path.join(AQUI, "estado.json"))
    except Exception: pass
    fout = open(LOG_PATH, "w")
    proc = subprocess.Popen(args, cwd=AQUI, env=env,
                            stdout=fout, stderr=subprocess.STDOUT,
                            start_new_session=True)
    with open(PID_PATH, "w") as f:
        f.write(str(proc.pid))
    _PROC["handle"] = proc
    _PROC["iniciado"] = time.time()
    return {"ok": True, "pid": proc.pid}


def _parar_maquina():
    """Mata o processo da máquina (grupo inteiro para apanhar filhos)."""
    pid = _maquina_a_correr()
    if not pid:
        return {"ok": False, "erro": "não estava a correr"}
    try:
        os.killpg(os.getpgid(pid), signal.SIGTERM)
        time.sleep(2)
        try: os.killpg(os.getpgid(pid), signal.SIGKILL)
        except Exception: pass
    except Exception as e:
        # fallback simples
        try: os.kill(pid, signal.SIGTERM)
        except Exception: pass
    try: os.remove(PID_PATH)
    except Exception: pass
    return {"ok": True}

PAGINA = """<!doctype html>
<html lang="pt">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Máquina VFS — Painel</title>
<style>
  * { box-sizing: border-box; }
  body { background:#0e0e12; color:#e5e5e5; font-family: -apple-system,Segoe UI,Roboto,system-ui,sans-serif; margin:0; padding:16px; font-size:14px; }
  h1 { color:#8cf; margin:0 0 4px; font-size:20px; }
  .sub { color:#888; font-size:12px; margin-bottom:16px; }
  .grid { display:grid; grid-template-columns: 1fr 1fr; gap:16px; }
  .card { background:#1a1a22; border:1px solid #2a2a35; border-radius:8px; padding:12px 16px; }
  .card h2 { color:#aaa; font-size:12px; text-transform:uppercase; letter-spacing:1px; margin:0 0 8px; }
  .m-row { display:grid; grid-template-columns:repeat(4,1fr); gap:10px; margin-bottom:16px; }
  .m { background:#1a1a22; border:1px solid #2a2a35; border-radius:8px; padding:12px; text-align:center; }
  .m .v { font-size:28px; font-weight:bold; color:#fff; }
  .m .l { font-size:11px; color:#888; text-transform:uppercase; }
  .m.ok .v { color:#5c5; }
  .m.err .v { color:#f66; }
  .m.run .v { color:#fc6; }
  table { width:100%; border-collapse:collapse; font-size:13px; }
  th { text-align:left; color:#888; font-weight:normal; font-size:11px; text-transform:uppercase; padding:6px 8px; border-bottom:1px solid #2a2a35; }
  td { padding:8px; border-bottom:1px solid #1a1a22; vertical-align:top; }
  tr:hover td { background:#1f1f28; }
  .tag { display:inline-block; padding:2px 8px; border-radius:4px; font-size:11px; font-weight:bold; }
  .tag.idle { background:#2a2a35; color:#888; }
  .tag.login { background:#2a4a6a; color:#8cf; }
  .tag.otp { background:#4a4a2a; color:#fc6; }
  .tag.ocr { background:#4a2a6a; color:#c8f; }
  .tag.urn { background:#2a6a4a; color:#8fc; }
  .tag.facial { background:#6a4a2a; color:#fc8; }
  .tag.agendar { background:#6a2a4a; color:#f8c; }
  .tag.aprovado, .tag.feito { background:#2a6a2a; color:#8f8; }
  .tag.denied, .tag.falhou { background:#6a2a2a; color:#f88; }
  .tag.banco { background:#555; color:#fff; }
  .tag.pendente { background:#2a2a35; color:#aaa; }
  .tag.em_curso { background:#4a4a6a; color:#aac; }
  .log { background:#000; border:1px solid #2a2a35; border-radius:6px; padding:10px; font-family:Menlo,Monaco,Consolas,monospace; font-size:12px; height:380px; overflow-y:auto; white-space:pre-wrap; }
  .log .ts { color:#555; }
  small { color:#888; font-size:11px; }
  .msg { color:#aaa; font-size:12px; margin-top:2px; }
  @media (max-width:980px) { .grid { grid-template-columns:1fr; } .m-row { grid-template-columns:repeat(2,1fr); } }
  .controles { background:#1a1a22; border:1px solid #2a2a35; border-radius:8px; padding:12px 16px; margin-bottom:16px; display:flex; gap:16px; align-items:center; flex-wrap:wrap; }
  .controles label { color:#aaa; font-size:13px; display:flex; align-items:center; gap:6px; }
  .controles input[type=number] { background:#0e0e12; color:#fff; border:1px solid #2a2a35; border-radius:4px; padding:5px 8px; font-size:14px; }
  .controles .bt { padding:8px 16px; border:0; border-radius:6px; font-size:14px; font-weight:bold; cursor:pointer; }
  .controles .bt.go { background:#2a6a2a; color:#fff; }
  .controles .bt.go:hover { background:#3a7a3a; }
  .controles .bt.stop { background:#6a2a2a; color:#fff; }
  .controles .bt.stop:hover { background:#7a3a3a; }
  .controles .bt:disabled { background:#2a2a35; color:#555; cursor:not-allowed; }
  #estado_maq.rodando { color:#5c5; }
  #estado_maq.parada { color:#888; }
</style>
</head>
<body>
<h1>🏭 Máquina VFS — Painel ao vivo</h1>
<div class="sub">Actualiza a cada 2s · <span id="ping"></span> · <span id="estado_maq"></span></div>

<div class="controles">
  <label>Agentes máx: <input type="number" id="in_max" value="1" min="1" max="200" style="width:70px"></label>
  <label>Faciais paralelos: <input type="number" id="in_facial" value="1" min="1" max="30" style="width:70px"></label>
  <label><input type="checkbox" id="in_semfacial"> sem facial (teste)</label>
  <button id="btn_iniciar" class="bt go">▶ Iniciar máquina</button>
  <button id="btn_parar" class="bt stop" disabled>⏸ Parar</button>
</div>

<div class="m-row">
  <div class="m ok"><div class="v" id="m_feitos">0</div><div class="l">Marcações feitas</div></div>
  <div class="m run"><div class="v" id="m_curso">0</div><div class="l">Em processamento</div></div>
  <div class="m err"><div class="v" id="m_falhou">0</div><div class="l">Falhou</div></div>
  <div class="m"><div class="v" id="m_uptime">—</div><div class="l">Tempo ligado</div></div>
</div>

<div class="grid">
  <div class="card">
    <h2>Contas (9)</h2>
    <table>
      <thead><tr><th>Conta</th><th>Fase</th><th>Cliente</th><th>Há</th></tr></thead>
      <tbody id="contas"></tbody>
    </table>
  </div>
  <div class="card">
    <h2>Clientes</h2>
    <table>
      <thead><tr><th>Cliente</th><th>Estado</th><th>Conta</th><th>Tent.</th></tr></thead>
      <tbody id="clientes"></tbody>
    </table>
  </div>
</div>

<div class="card" style="margin-top:16px">
  <h2>Log ao vivo</h2>
  <div class="log" id="log"></div>
</div>

<script>
function ha(ts) {
  if (!ts) return "—";
  const s = Math.floor(Date.now()/1000 - ts);
  if (s < 60) return s + "s";
  if (s < 3600) return Math.floor(s/60) + "m";
  return Math.floor(s/3600) + "h";
}
function faseTag(fase) {
  const f = (fase||"").toLowerCase();
  if (f.includes("login")) return "login";
  if (f.includes("otp")) return "otp";
  if (f.includes("ocr")) return "ocr";
  if (f.includes("urn") || f.includes("proxy") || f.includes("applicants")) return "urn";
  if (f.includes("aprov")) return "aprovado";
  if (f.includes("denied") || f.includes("negou")) return "denied";
  if (f.includes("facial")) return "facial";
  if (f.includes("agend") || f.includes("slot") || f.includes("calendar")) return "agendar";
  if (f.includes("banco")) return "banco";
  if (f.includes("idle") || !f) return "idle";
  return "login";
}

let logShown = [];

async function tick() {
  try {
    const r = await fetch("/api/estado");
    const d = await r.json();
    document.getElementById("ping").textContent = new Date().toLocaleTimeString();
    // estado da máquina (botões)
    const em = document.getElementById("estado_maq");
    const btg = document.getElementById("btn_iniciar");
    const bts = document.getElementById("btn_parar");
    if (d.maquina_pid) {
      em.textContent = "● a correr (PID " + d.maquina_pid + ")";
      em.className = "rodando";
      btg.disabled = true;
      bts.disabled = false;
    } else {
      em.textContent = "○ parada";
      em.className = "parada";
      btg.disabled = false;
      bts.disabled = true;
    }
    document.getElementById("m_feitos").textContent = d.metricas?.feitos || 0;
    document.getElementById("m_curso").textContent = d.metricas?.em_curso || 0;
    document.getElementById("m_falhou").textContent = d.metricas?.falhou || 0;
    const up = Math.max(0, Math.floor((d.agora - d.iniciado)));
    document.getElementById("m_uptime").textContent =
      up < 60 ? up + "s" : up < 3600 ? Math.floor(up/60) + "m" : Math.floor(up/3600) + "h " + Math.floor((up%3600)/60) + "m";

    // contas
    const contasTbody = document.getElementById("contas");
    const contasHtml = Object.keys(d.contas||{}).sort().map(nome => {
      const c = d.contas[nome];
      const t = faseTag(c.fase);
      const banco = c.no_banco_ate ? Math.max(0, Math.floor(c.no_banco_ate - d.agora)) : 0;
      let fase = c.fase || "—";
      if (banco > 0) fase = "🏦 banco " + Math.floor(banco/60) + "m";
      return `<tr>
        <td><strong>${nome}</strong>${c.msg ? '<div class="msg">'+escapeHtml(c.msg)+'</div>' : ''}</td>
        <td><span class="tag ${t}">${escapeHtml(fase)}</span></td>
        <td><small>${escapeHtml(c.cliente||"—")}</small></td>
        <td><small>${ha(c.ts)}</small></td>
      </tr>`;
    }).join("");
    contasTbody.innerHTML = contasHtml || '<tr><td colspan="4" style="color:#888;text-align:center;padding:20px">a aguardar máquina…</td></tr>';

    // clientes
    const cliTbody = document.getElementById("clientes");
    const cliHtml = Object.keys(d.clientes||{}).sort().map(id => {
      const c = d.clientes[id];
      const t = c.estado;
      let extra = "";
      if (c.estado === "feito" && c.resultado) {
        extra = `<div class="msg">✓ ${escapeHtml(c.resultado.data||"")} ${escapeHtml(c.resultado.hora||"")}</div>`;
      } else if (c.ultimo_erro) {
        extra = `<div class="msg" style="color:#f88">${escapeHtml(c.ultimo_erro.substring(0,80))}</div>`;
      }
      return `<tr>
        <td><strong>${escapeHtml(id)}</strong>${extra}</td>
        <td><span class="tag ${t}">${escapeHtml(t)}</span></td>
        <td><small>${escapeHtml(c.conta||"—")}</small></td>
        <td><small>${c.tentativas||0}</small></td>
      </tr>`;
    }).join("");
    cliTbody.innerHTML = cliHtml || '<tr><td colspan="4" style="color:#888;text-align:center;padding:20px">sem clientes carregados ainda</td></tr>';

    // log
    const logEl = document.getElementById("log");
    const atEnd = logEl.scrollHeight - logEl.scrollTop - logEl.clientHeight < 40;
    const logs = (d.log || []).slice(-100);
    logEl.innerHTML = logs.map(l => {
      const t = new Date(l.ts * 1000).toLocaleTimeString();
      return `<div><span class="ts">${t}</span> ${escapeHtml(l.msg)}</div>`;
    }).join("");
    if (atEnd) logEl.scrollTop = logEl.scrollHeight;
  } catch (e) {
    document.getElementById("ping").textContent = "sem máquina a correr ou /tmp/vfs_dash.json não existe";
  }
}
function escapeHtml(s) {
  return String(s||"").replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}
tick();
setInterval(tick, 2000);

document.getElementById("btn_iniciar").onclick = async () => {
  const body = {
    max: parseInt(document.getElementById("in_max").value) || 1,
    facial: parseInt(document.getElementById("in_facial").value) || 1,
    sem_facial: document.getElementById("in_semfacial").checked,
  };
  const r = await fetch("/api/iniciar", {method:"POST", headers:{"content-type":"application/json"}, body: JSON.stringify(body)});
  const d = await r.json();
  if (!d.ok) alert("Erro: " + (d.erro || "não arrancou"));
};
document.getElementById("btn_parar").onclick = async () => {
  if (!confirm("Parar a máquina?")) return;
  const r = await fetch("/api/parar", {method:"POST", headers:{"content-type":"application/json"}, body:"{}"});
  const d = await r.json();
  if (!d.ok) alert("Erro: " + (d.erro || "não parou"));
};
</script>
</body>
</html>"""


class H(BaseHTTPRequestHandler):
    def log_message(self, *a, **k): pass

    def _json(self, code, dados):
        body = json.dumps(dados).encode("utf-8")
        self.send_response(code)
        self.send_header("content-type", "application/json; charset=utf-8")
        self.send_header("cache-control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/api/estado"):
            try:
                with open(ESTADO_PATH, "r", encoding="utf-8") as f:
                    dados = json.load(f)
            except Exception:
                dados = {"iniciado": time.time(), "agora": time.time(),
                         "metricas": {}, "contas": {}, "clientes": {}, "log": []}
            dados["maquina_pid"] = _maquina_a_correr()
            self._json(200, dados)
            return
        # página
        self.send_response(200)
        self.send_header("content-type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(PAGINA.encode("utf-8"))

    def do_POST(self):
        n = int(self.headers.get("content-length", "0") or 0)
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
        except Exception:
            body = {}
        if self.path == "/api/iniciar":
            res = _iniciar_maquina(
                max_sim=int(body.get("max", 1)),
                facial=int(body.get("facial", 1)),
                sem_facial=bool(body.get("sem_facial", False)),
            )
            return self._json(200 if res["ok"] else 400, res)
        if self.path == "/api/parar":
            return self._json(200, _parar_maquina())
        self._json(404, {"erro": "não encontrado"})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--porta", type=int, default=8888)
    ap.add_argument("--host", default="0.0.0.0")
    args = ap.parse_args()
    srv = ThreadingHTTPServer((args.host, args.porta), H)
    print(f"🌐 Dashboard em http://{args.host}:{args.porta}/")
    print(f"   Lê estado de: {ESTADO_PATH}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
