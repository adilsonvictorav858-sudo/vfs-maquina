"""Descobre os códigos da rota (centro, categoria, subcategoria) via /master/*.
O SUBcategory é o 'visaCategoryCode' usado nos payloads de agendamento."""
from . import vfs


def _arr(d):
    if isinstance(d, list):
        return d
    return (d.get("data") or d.get("items") or []) if isinstance(d, dict) else []


def _get(sess_login, path):
    r = vfs.api_call(sess_login, "GET", path)
    return _arr(r["data"]) if r["status"] == 200 else []


def listar_centros(sess_login, mission, country):
    raw = _get(sess_login, f"/master/center/{mission}/{country}/en-US")
    return [{"code": c.get("isoCode") or c.get("code") or c.get("centerCode"),
             "name": c.get("centerName") or c.get("city") or c.get("isoCode")}
            for c in raw if (c.get("isoCode") or c.get("code") or c.get("centerCode"))]


def listar_categorias(sess_login, mission, country, center):
    raw = _get(sess_login, f"/master/visacategory/{mission}/{country}/{center}/en-US")
    return [{"code": c.get("code"), "name": (c.get("name") or "").strip() or c.get("code")}
            for c in raw if c.get("code")]


def listar_subcategorias(sess_login, mission, country, center, cat):
    raw = _get(sess_login, f"/master/subvisacategory/{mission}/{country}/{center}/{cat}/en-US")
    return [{"code": c.get("code"), "name": (c.get("name") or "").strip() or c.get("code"),
             "maxApplicants": c.get("maxNoOfApplicantForCategory") or 0}
            for c in raw if c.get("code")]
