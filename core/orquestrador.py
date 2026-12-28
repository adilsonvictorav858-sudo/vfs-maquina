"""O orquestrador: muitos agentes (1 conta = 1 proxy) a esvaziar a fila de
passaportes até estarem TODOS marcados.

Modelo:
  - Cada CONTA é um agente. Faz login uma vez e reutiliza a sessão.
  - Um agente pega um job da fila, corre: preparar -> facial -> agendar.
  - Sucesso -> job 'feito'. Falha -> job volta à fila (outro agente tenta).
  - Conta esgotada/bloqueada (limite_conta / conta_bloqueada) -> agente sai
    (vai para o 'banco'); o job que tinha volta à fila para outra conta.
  - Um SEMÁFORO global limita quantas contas trabalham ao mesmo tempo
    (governador de ritmo) — é o que evita afogar a VFS (os tais erros 500).

O facial é INJETADO (facial_fn). Enquanto o Bloco 3 não está pronto, passa-se
`facial_fn=None` com opts.sem_facial=True para testar todo o resto do encanamento.
"""

import asyncio
import time

from . import vfs, fluxo, agendar as AG
from .dash import DASH


class Governador:
    """Limita contas ativas em simultâneo + espaça o arranque (ritmo)."""
    def __init__(self, max_simultaneos, intervalo_arranque=0.0):
        self.sem = asyncio.Semaphore(max_simultaneos)
        self.intervalo = intervalo_arranque
        self._ultimo = 0.0
        self._lock = asyncio.Lock()

    async def arrancar(self):
        if self.intervalo > 0:
            async with self._lock:
                agora = time.monotonic()
                espera = max(0.0, self._ultimo + self.intervalo - agora)
                self._ultimo = agora + espera
            if espera:
                await asyncio.sleep(espera)


# ── BANCO DE CONTAS ──────────────────────────────────────────────────────────
# Quando uma conta devolve 429 ou "Repeated Delay", vai para o banco por N min.
# Durante esse tempo, o agente da conta dorme e não tenta mais logins; o cliente
# que ela ia processar volta à fila para outra conta pegar. Depois do tempo, a
# conta volta à roda automaticamente.
_BANCO = {}  # nome -> timestamp (quando pode voltar)

def _tempo_banco(erro: str) -> int:
    """Devolve segundos de banco conforme o erro. 0 = não vai para o banco."""
    e = (erro or "").lower()
    if "429002" in e or "cloudflare" in e:
        return 1800    # 30 min — IP/conta rate-limited duro
    if "429001" in e:
        return 3600    # 1h — conta esgotou
    if "repeated delay" in e or "code\":11" in e or "code\":12" in e:
        return 900     # 15 min — OTP pedido muito recente
    if "429" in e:
        return 600     # 10 min — outro 429
    return 0

def _no_banco(nome):
    fim = _BANCO.get(nome, 0)
    agora = time.time()
    if fim > agora:
        return int(fim - agora)
    return 0

def _por_no_banco(nome, segundos, log):
    _BANCO[nome] = time.time() + segundos
    mins = segundos // 60
    log(f"[{nome}] 🏦 BANCO por {mins} min (conta descansa)")
    DASH.banco(nome, segundos)


def _fase_de(msg: str) -> str:
    """Deriva a fase actual a partir do texto da mensagem (para o dashboard)."""
    m = (msg or "").lower()
    if "1º post" in m or "1° post" in m: return "login: 1º POST"
    if "2º post" in m or "2° post" in m: return "login: 2º POST"
    if "otp" in m and "recebido" in m: return "OTP recebido"
    if "otp" in m and ("espera" in m or "email" in m): return "esperar OTP"
    if "ocr" in m: return "OCR"
    if "urn" in m: return "URN"
    if "ipaddress" in m: return "proxy ok"
    if "applicants" in m: return "applicants"
    if "a lançar chrome" in m or "lançar chrome" in m: return "facial: Chrome"
    if "veredicto" in m: return "facial: SDK"
    if "aprovado" in m or "aprovou" in m: return "facial: APROVADO"
    if "negou" in m or "denied" in m: return "facial: DENIED"
    if "página servida" in m: return "facial: preparar"
    if "calendar" in m or "slot" in m or "timeslot" in m: return "agendar"
    return ""


async def _agente(nome, conta_cfg, fila, gov, facial_fn, opts, log):
    """Um agente = uma conta. Corre até a fila esvaziar ou a conta cair."""
    login_res = None
    feitos = 0
    pegou_algum = False
    DASH.conta_fase(nome, "idle")
    while True:
        job = await fila.pegar()
        if job is None:
            break  # sem mais trabalho pendente
        pegou_algum = True
        DASH.cliente_estado(job.id, "em_curso", conta=nome, tentativas=job.tentativas)

        async with gov.sem:                       # governador de ritmo
            await gov.arrancar()
            try:
                # login (uma vez por conta; re-login se a sessão caiu)
                if login_res is None:
                    # conta no banco? devolve o job e espera
                    espera = _no_banco(nome)
                    if espera > 0:
                        log(f"[{nome}] 🏦 no banco ({espera//60} min restantes) — devolvo {job.id}")
                        await fila.devolver(job, f"banco: {espera}s")
                        DASH.cliente_estado(job.id, "pendente")
                        await asyncio.sleep(min(espera, 60))   # dorme no máx 1 min, depois reavalia
                        continue
                    log(f"[{nome}] 🔑 login…")
                    DASH.conta_fase(nome, "login", cliente=job.id)
                    def _hook_login(m, _n=nome, _j=job.id):
                        log(f"[{_n}] {m}")
                        f = _fase_de(m)
                        if f:
                            DASH.conta_fase(_n, f, cliente=_j, msg=str(m)[:160])
                    login_res = await asyncio.to_thread(vfs.login, conta_cfg, _hook_login)
                    if not login_res.get("ok"):
                        err = login_res.get("erro", "?")
                        etapa = login_res.get("etapa", "?")
                        status = login_res.get("status", "?")
                        raw = (login_res.get("raw") or "")[:150]
                        log(f"[{nome}] ❌ login falhou ({etapa}, HTTP {status}): {err}")
                        if raw:
                            log(f"[{nome}]    resposta: {raw}")
                        await fila.devolver(job, f"login: {err}")
                        # se for Cloudflare/sem-OTP, não vale insistir nesta conta de todo
                        if err.startswith(("CLOUDFLARE", "CONTA_SEM_OTP")):
                            log(f"[{nome}] ⛔ conta fora: {err}")
                            return
                        # rate-limit? vai para o banco (pausa temporária, volta depois)
                        combinado = f"{err} {raw} {status}"
                        secs = _tempo_banco(combinado)
                        if secs > 0:
                            _por_no_banco(nome, secs, log)
                            # não bloqueamos aqui — o próximo ciclo do while vai verificar _no_banco
                        login_res = None
                        await asyncio.sleep(3)
                        continue

                # 1) preparar (application -> upload/OCR -> applicants)
                log(f"[{nome}] ▶ {job.id}")
                DASH.conta_fase(nome, "preparar", cliente=job.id)
                def _hook_prep(m, _n=nome, _j=job.id):
                    log(f"[{_n}] {m}")
                    f = _fase_de(m)
                    if f:
                        DASH.conta_fase(_n, f, cliente=_j, msg=str(m)[:160])
                prep = await asyncio.to_thread(fluxo.preparar, login_res, conta_cfg, job, _hook_prep)
                if not prep["ok"]:
                    cl = prep["classe"]
                    if cl == "ja_agendado":
                        await fila.concluir(job, {"estado": "já tinha marcação futura", "passaporte": (prep.get("cli") or {}).get("passportNumber")})
                        log(f"[{nome}] ✓ {job.id}: já tinha marcação (1037)")
                        continue
                    if cl == "sessao":
                        login_res = None  # re-login na próxima volta
                        await fila.devolver(job, prep["erro"]); continue
                    if cl in ("limite_conta", "conta_bloqueada", "bloqueado"):
                        # bloqueado = Cloudflare/rate-limit no proxy desta conta.
                        # Como 1 conta = 1 proxy fixo, o agente sai (vai p/ o banco) e o
                        # job volta à fila para outra conta/proxy apanhar.
                        await fila.devolver(job, prep["erro"])
                        log(f"[{nome}] 🏦 conta/proxy para o banco: {prep['erro']}")
                        return
                    if cl == "dados":
                        await fila.devolver(job, prep["erro"], fatal=True)  # imagem má: não adianta repetir
                        continue
                    # sem_vagas / outro -> volta à fila
                    await fila.devolver(job, prep["erro"]); continue

                # 2) facial (Bloco 3) — injetado
                if not opts.get("sem_facial"):
                    if facial_fn is None:
                        await fila.devolver(job, "facial não configurado", fatal=True); continue
                    DASH.conta_fase(nome, "facial", cliente=job.id)
                    def _hook_facial(m, _n=nome, _j=job.id):
                        log(f"[{_n}] {m}")
                        f = _fase_de(m)
                        if f:
                            DASH.conta_fase(_n, f, cliente=_j, msg=str(m)[:160])
                    fac = await facial_fn(login_res, conta_cfg, prep, job, _hook_facial)
                    if not fac.get("ok"):
                        DASH.cliente_estado(job.id, "pendente", erro="facial: " + fac.get("erro", "?"))
                        await fila.devolver(job, "facial: " + fac.get("erro", "?"), fatal=fac.get("fatal", False))
                        continue

                # 3) agendar (calendar -> timeslot -> schedule -> EMIS)
                DASH.conta_fase(nome, "agendar", cliente=job.id)
                def _hook_ag(m, _n=nome, _j=job.id):
                    log(f"[{_n}] {m}")
                    f = _fase_de(m)
                    if f:
                        DASH.conta_fase(_n, f, cliente=_j, msg=str(m)[:160])
                res = await asyncio.to_thread(AG.agendar, login_res, conta_cfg, prep, _hook_ag)
                if res["ok"]:
                    await fila.concluir(job, res)
                    DASH.cliente_estado(job.id, "feito", resultado=res)
                    feitos += 1
                    log(f"[{nome}] 🎉 FEITO {job.id} · {res.get('data')} {res.get('hora')} · ref {res.get('requestRefNo') or '(email)'}")
                else:
                    await fila.devolver(job, res.get("erro", "agendar falhou"))

            except Exception as e:
                await fila.devolver(job, f"excepção: {e}")
                log(f"[{nome}] ⚠️ {job.id}: {e}")
                login_res = None  # por segurança, re-login
                await asyncio.sleep(2)

    if pegou_algum:
        log(f"[{nome}] fim ({feitos} marcado/s)")
    return feitos


async def correr(contas, fila, facial_fn=None, opts=None, log=print):
    """contas = lista de cfg (um por conta, já com email+proxy próprios).
    opts = {max_simultaneos, intervalo_arranque, sem_facial}."""
    opts = opts or {}
    gov = Governador(opts.get("max_simultaneos", 20), opts.get("intervalo_arranque", 0.4))
    log(f"🏭 máquina a arrancar: {len(contas)} conta(s), até {opts.get('max_simultaneos',20)} em simultâneo")
    log(f"   fila: {fila.resumo()}")
    tarefas = [
        asyncio.create_task(_agente(c.get("label") or c["email"].split("@")[0], c, fila, gov, facial_fn, opts, log))
        for c in contas
    ]
    await asyncio.gather(*tarefas, return_exceptions=True)
    log(f"✅ máquina parou. fila final: {fila.resumo()}")
    return fila.resumo()
