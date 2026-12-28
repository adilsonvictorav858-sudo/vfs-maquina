"""Bloco de agendamento (SEM browser). Corre DEPOIS do facial aprovado.

Sequência (portada do bot, rota ago/prt):
  calendar(hoje) -> se vazio (Angola 1035) -> CheckIsSlotAvailable -> datas
  mapvas + fees  -> amount, currency (isVac = amount 0)
  por cada dia:  timeslot -> slots -> schedule(allocationId) até IsAppointmentBooked
  Angola: iniciarGatewayEMIS (best-effort, pelo proxy da conta) -> confirmappointment
          -> a VFS gera a referência EMIS e envia o email (NÃO paga nada)

A entidade + referência EMIS chegam por EMAIL — a máquina lê-as como lê o OTP.
"""

import re
import time
import random
import datetime

from . import vfs, payloads as P


def _hoje_dmy():
    h = datetime.date.today()
    return f"{h.day:02d}/{h.month:02d}/{h.year}"


def _mdy_para_dmy(s):
    """calendar devolve MM/DD/YYYY; normaliza para DD/MM/YYYY."""
    if not s:
        return s
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})", str(s))
    if m:
        return f"{int(m.group(2)):02d}/{int(m.group(1)):02d}/{m.group(3)}"
    return str(s)


def _flat(d, out=None):
    if out is None:
        out = {}
    if isinstance(d, dict):
        for k, v in d.items():
            if isinstance(v, (dict, list)):
                _flat(v, out)
            elif k not in out:
                out[k] = v
    elif isinstance(d, list):
        for v in d:
            _flat(v, out)
    return out


def _pick(m, chaves):
    low = {str(k).lower(): v for k, v in m.items()}
    for k in chaves:
        v = low.get(k.lower())
        if v not in (None, "", "null"):
            return v
    return None


def _vagas_de(s):
    for k in ("availableSlots", "available", "count", "availableCount", "remaining",
              "capacity", "slotCount", "noOfSlots"):
        if s.get(k) is not None:
            try:
                return int(s[k])
            except Exception:
                return None
    return None


def _ordenar_livres(slots, tentados):
    arr = [s for s in (slots or []) if s.get("allocationId") and s["allocationId"] not in tentados]
    tem_vagas = any(_vagas_de(s) is not None for s in arr)
    if tem_vagas:
        arr = [s for s in arr if (_vagas_de(s) is None or _vagas_de(s) > 0)]
        random.shuffle(arr)
        arr.sort(key=lambda s: _vagas_de(s) or 0, reverse=True)  # mais vagas primeiro
    else:
        random.shuffle(arr)
    return arr


def _descobrir_datas(login_res, c, urn, log):
    lu = login_res["loginUser"]
    datas = []
    rCal = vfs.api_call(login_res, "POST", "/appointment/calendar", P.p_cal(lu, c, urn, _hoje_dmy()))
    cal = (rCal.get("data") or {}).get("calendars")
    if isinstance(cal, list) and cal:
        datas = [_mdy_para_dmy(x.get("date")) for x in cal if x.get("date")]
    if not datas:
        log("   calendário vazio — a perguntar datas livres (CheckIsSlotAvailable)…")
        rChk = vfs.api_call(login_res, "POST", "/appointment/CheckIsSlotAvailable", P.p_check_slot(lu, c))
        d = rChk.get("data") or {}
        m = _flat(d)
        # o CheckIsSlotAvailable devolve datas em vários formatos; apanha tudo o que pareça data
        brutas = []
        for v in m.values():
            if isinstance(v, str) and re.search(r"\d{1,2}[/-]\d{1,2}[/-]\d{2,4}", v):
                brutas.append(v)
        # também procura listas de datas aninhadas
        def cacar(o):
            if isinstance(o, dict):
                for k, val in o.items():
                    if re.search(r"date", str(k), re.I) and isinstance(val, str):
                        brutas.append(val)
                    cacar(val)
            elif isinstance(o, list):
                for val in o:
                    cacar(val)
        cacar(d)
        for b in brutas:
            mm = re.search(r"(\d{1,2})[/-](\d{1,2})[/-](\d{4})", b)
            if mm:
                datas.append(f"{int(mm.group(1)):02d}/{int(mm.group(2)):02d}/{mm.group(3)}")
        # pede calendar a partir da 1ª data (traz mais dias)
        if datas:
            rCal2 = vfs.api_call(login_res, "POST", "/appointment/calendar", P.p_cal(lu, c, urn, datas[0]))
            cal2 = (rCal2.get("data") or {}).get("calendars")
            if isinstance(cal2, list):
                for x in cal2:
                    if x.get("date"):
                        datas.append(_mdy_para_dmy(x["date"]))
    # únicas, preservando ordem
    vistos, unicas = set(), []
    for x in datas:
        if x and x not in vistos:
            vistos.add(x); unicas.append(x)
    return unicas


def _ler_fees(login_res, c, urn):
    lu = login_res["loginUser"]
    vfs.api_call(login_res, "POST", "/vas/mapvas", P.p_mapvas(lu, c, urn))  # mapvas antes das fees
    amount, currency = 0, "AOA"
    for tentativa in range(2):
        rf = vfs.api_call(login_res, "POST", "/appointment/fees", P.p_fees(lu, c, urn))
        d = rf.get("data") or {}
        t = d.get("totalamount") or d.get("totalAmount") or d.get("total")
        if not t and isinstance(d.get("feeDetails"), list):
            t = sum((f.get("amount") or f.get("fee") or 0) for f in d["feeDetails"])
        if isinstance(d.get("feeDetails"), list) and d["feeDetails"]:
            currency = d["feeDetails"][0].get("currency") or currency
        if t:
            amount = t
            break
        time.sleep(2)
    return amount, currency


def agendar(login_res, cfg, prep, log=print, max_dias=4, max_slots=10, pausa_schedule=3.2):
    """prep = resultado de fluxo.preparar (urn, aurn, cli, c). Devolve dict com o resultado."""
    c = prep["c"]
    lu = login_res["loginUser"]
    urn = prep["urn"]

    datas = _descobrir_datas(login_res, c, urn, log)
    if not datas:
        return {"ok": False, "classe": "sem_vagas", "erro": "sem datas no calendário agora"}
    log(f"   datas candidatas: {', '.join(datas[:6])}")

    amount, currency = _ler_fees(login_res, c, urn)
    is_vac = (amount == 0)
    log(f"   taxa: {amount} {currency}" + (" (pagamento no centro/VAC)" if is_vac else " (online/EMIS)"))

    tentados = set()
    rSch = None
    for dia in datas[:max_dias]:
        for _refetch in range(3):
            if rSch:
                break
            time.sleep(1.0 + random.random())
            rTs = vfs.api_call(login_res, "POST", "/appointment/timeslot", P.p_slot(lu, c, urn, dia))
            slots = (rTs.get("data") or {}).get("slots")
            if not isinstance(slots, list) or not slots:
                log(f"   {dia}: sem horários"); break
            livres = _ordenar_livres(slots, tentados)
            if not livres:
                break
            houve_ocupado = False
            for s in livres[:max_slots]:
                tentados.add(s["allocationId"])
                log(f"   {dia} · {s.get('slot','?')} — a marcar…")
                r = vfs.api_call(login_res, "POST", "/appointment/schedule",
                                 P.p_schedule(lu, c, urn, s["allocationId"], amount, currency, is_vac))
                d = r.get("data") or {}
                if d.get("IsAppointmentBooked"):
                    rSch = r
                    break
                err = ""
                if isinstance(d.get("error"), dict):
                    err = d["error"].get("description") or str(d["error"].get("code"))
                if re.search(r"not available|already|occupied|booked|taken|unavailable|expired|invalid allocation", err, re.I):
                    houve_ocupado = True
                    time.sleep(pausa_schedule + random.random())
                else:
                    time.sleep(1.5)
            if not (houve_ocupado):
                break

    if not rSch:
        return {"ok": False, "classe": "sem_vagas", "erro": "nenhuma vaga livre aceite"}

    d = rSch["data"]
    fS = _flat(d)
    req_ref = _pick(fS, ["RequestRefNo", "requestRefNo", "RequestReferenceNo", "requestReferenceNo"])
    resultado = {
        "ok": True, "urn": urn, "conta": lu,
        "cliente": f"{prep['cli'].get('firstName','')} {prep['cli'].get('lastName','')}".strip(),
        "passaporte": prep["cli"].get("passportNumber"),
        "categoria": c["visaCategoryCode"], "centro": c["centerCode"],
        "data": d.get("appointmentDate"), "hora": d.get("appointmentTime"),
        "amount": amount, "currency": currency, "is_vac": is_vac,
        "requestRefNo": req_ref, "resposta": d,
    }
    log(f"   🎉 MARCADO {resultado['data']} {resultado['hora']}")

    # Angola (EMIS): gerar a referência por API (sem janela). NÃO paga nada.
    if not is_vac and (cfg["countrycode"] == "ago" or re.search(r"AOA", currency or "", re.I)):
        url_gw = d.get("URL") or d.get("url")
        payload_gw = d.get("payLoad") or d.get("payload")
        req_gw = req_ref
        if url_gw and payload_gw:
            sep = "&" if "?" in url_gw else "?"
            ok_gw, st_gw, final_url, _raw = login_res["sessao"].get_bruto(
                url_gw + sep + "payLoad=" + payload_gw)
            log(f"   gateway EMIS: HTTP {st_gw}" + (" ✓" if ok_gw else ""))
            mm = re.search(r"[?&]RequestRefNo=([^&]+)", final_url or "", re.I)
            if mm:
                req_gw = mm.group(1)
        if req_gw:
            time.sleep(1.2)
            rConf = vfs.api_call(login_res, "POST", "/payments/confirmappointment",
                                 P.p_confirm_appt(lu, c, urn, req_gw, amount, currency))
            dc = rConf.get("data") or {}
            if dc.get("IsAppointmentBooked") or dc.get("paymentStatus") or dc.get("CurrentPaymentStatus"):
                resultado["emisEstado"] = dc.get("CurrentPaymentStatus") or "PENDENTE"
                resultado["txId"] = dc.get("TransactionId")
                log(f"   ✅ EMIS registado ({resultado['emisEstado']}) — a VFS envia o email com entidade+referência")
            else:
                resultado["emisEstado"] = "POR_CONFIRMAR"
                log("   ⚠️ confirmappointment não confirmou — vaga retida; referência pode vir à mesma por email")
        else:
            resultado["emisEstado"] = "SEM_REQREF"
    return resultado
