"""Cifragem RSA-OAEP/SHA-256 — igual ao site da VFS (forge: encrypt(x,'RSA-OAEP',{md:sha256}))."""
import re
import base64
from datetime import datetime
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.serialization import load_der_public_key


def _base64_limpo(csk_str: str) -> str:
    """Aceita a csk_str tal como vem do sessionStorage e reduz a base64 puro."""
    if not csk_str:
        raise ValueError("csk_str vazia")
    k = str(csk_str)
    try:  # muitas vezes vem JSON-encoded
        import json
        p = json.loads(k)
        if isinstance(p, str):
            k = p
    except Exception:
        pass
    k = re.sub(r"-----[^-]+-----", "", k)           # tira headers PEM
    k = k.replace("\\n", "").replace("\n", "")       # tira \n (literais e reais)
    k = re.sub(r'["\s]', "", k)                       # tira aspas e espaços
    if len(k) < 100:
        raise ValueError("csk_str inválida (base64 curto)")
    return k


def carregar_chave(csk_str: str):
    """Devolve o objeto de chave pública a partir da csk_str."""
    der = base64.b64decode(_base64_limpo(csk_str))
    return load_der_public_key(der)


def rsa_encrypt(pub, texto: str) -> str:
    """RSA-OAEP com SHA-256 (hash e MGF1), label vazio — como o forge do site."""
    ct = pub.encrypt(
        str(texto).encode("utf-8"),
        padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None),
    )
    return base64.b64encode(ct).decode("ascii")


def ts_local() -> str:
    """Hora LOCAL no formato YYYY-MM-DDTHH:MM:SS (o site usa momentInstance().tz(local))."""
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def texto_client_source() -> str:
    """Texto exato do clientSource do login: 'GA;' + hora local + 'Z'."""
    return "GA;" + ts_local() + "Z"


def gerar_client_source(pub) -> str:
    return rsa_encrypt(pub, texto_client_source())
