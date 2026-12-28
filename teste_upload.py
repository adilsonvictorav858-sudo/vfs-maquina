"""Testa o upload/OCR de um passaporte (PNG) — código puro, sem browser.
Uso:  python teste_upload.py caminho\\para\\passaporte.png
Precisa de centerCode e visaCategoryCode no config.json (corre antes o listar_codigos.py)."""
import base64
import json
import sys
from core import vfs, payloads

if len(sys.argv) < 2:
    print("Uso: python teste_upload.py <caminho_da_foto.png>")
    sys.exit(1)

cfg = json.load(open("config.json", encoding="utf-8"))
debug = "--debug" in sys.argv
args = [a for a in sys.argv[1:] if a != "--debug"]
foto = args[0]
# categoria: argumento (SCH ou LONG) OU o do config. Assim não precisas de editar nada.
categoria = args[1] if len(args) > 1 else cfg.get("visaCategoryCode", "")
c = {
    "missionCode": cfg["missioncode"], "countryCode": cfg["countrycode"],
    "centerCode": cfg.get("centerCode", "POLU"), "visaCategoryCode": categoria,
}
if not c["visaCategoryCode"]:
    print("⚠️  Diz a categoria:  python teste_upload.py foto.png LONG   (ou SCH)")
    sys.exit(1)
print(f"Categoria: {categoria} | Centro: {c['centerCode']}")
with open(foto, "rb") as f:
    file_b64 = base64.b64encode(f.read()).decode("ascii")
print(f"Foto: {foto} ({len(file_b64)} chars base64)")

print("A entrar…")
r = vfs.login(cfg, debug=debug)
if not r["ok"]:
    print("❌ login falhou:", r.get("erro"))
    sys.exit(1)
print("✅ login OK")

print("📤 A enviar o passaporte para OCR…")
resp = vfs.api_call(r, "POST", "/appointment/UploadApplicantDocument",
                    payloads.p_upload(r["loginUser"], c, file_b64))
print("   HTTP", resp["status"])
d = resp["data"] or {}
alvo = d.get("data") if isinstance(d.get("data"), dict) else d
if resp["status"] == 200 and (alvo.get("firstName") or alvo.get("passportNumber")):
    print("\n🎉 OCR LEU o passaporte:")
    for k in ["firstName", "lastName", "passportNumber", "dateOfBirth", "nationality", "gender", "dateOfExpiry", "documentGUID", "guid"]:
        if alvo.get(k):
            print(f"   {k}: {alvo[k]}")
else:
    print("\nresposta:", (resp.get("raw") or "")[:400])
    err = d.get("error")
    if err:
        print("erro:", err)
