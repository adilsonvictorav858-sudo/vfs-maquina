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


async def _agente(nome, conta_cfg, fila, gov, facial_fn, opts, log):
    """Um agente = uma conta. Corre até a fila esvaziar ou a conta cair."""
    login_res = None
    feitos = 0
    pegou_algum = False
    while True:
        job = await fila.pegar()
        if job is None:
            break  # sem mais trabalho pendente
        pegou_algum = True

        async with gov.sem:                       # governador de ritmo
            await gov.arrancar()
            try:
                # login (uma vez por conta; re-login se a sessão caiu)
                if login_res is None:
                    log(f"[{nome}] 🔑 login…")
                    login_res = await asyncio.to_thread(vfs.login, conta_cfg,
                                                        lambda m: log(f"[{nome}] {m}"))
                    if not login_res.get("ok"):
                        # login falhou: pode ser captcha/otp transitório -> job volta, conta tenta de novo depois
                        err = login_res.get("erro", "?")
                        etapa = login_res.get("etapa", "?")
                        status = login_res.get("status", "?")
                        raw = (login_res.get("raw") or "")[:150]
                        log(f"[{nome}] ❌ login falhou ({etapa}, HTTP {status}): {err}")
                        if raw:
                            log(f"[{nome}]    resposta: {raw}")
                        await fila.devolver(job, f"login: {err}")
                        # se for Cloudflare/sem-OTP, não vale insistir nesta conta
                        if err.startswith(("CLOUDFLARE", "CONTA_SEM_OTP")):
                            log(f"[{nome}] ⛔ conta fora: {err}")
                            return
                        login_res = None
                        await asyncio.sleep(3)
                        continue

                # 1) preparar (application -> upload/OCR -> applicants)
                log(f"[{nome}] ▶ {job.id}")
                prep = await asyncio.to_thread(fluxo.preparar, login_res, conta_cfg, job,
                                               lambda m: log(f"[{nome}] {m}"))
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
                    fac = await facial_fn(login_res, conta_cfg, prep, job, lambda m: log(f"[{nome}] {m}"))
                    if not fac.get("ok"):
                        # facial recusado: pode ser a cara; marca fatal só se esgotou as caras
                        await fila.devolver(job, "facial: " + fac.get("erro", "?"), fatal=fac.get("fatal", False))
                        continue

                # 3) agendar (calendar -> timeslot -> schedule -> EMIS)
                res = await asyncio.to_thread(AG.agendar, login_res, conta_cfg, prep,
                                              lambda m: log(f"[{nome}] {m}"))
                if res["ok"]:
                    await fila.concluir(job, res)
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
