"""Pases firmados y con caducidad: solo entra al agente quien este servidor dejó pasar."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time

from . import config

# Sin EVENTOS_SECRETO se inventa uno al arrancar: los pases viejos dejan de servir al reiniciar.
_SECRETO = (config.env("EVENTOS_SECRETO") or secrets.token_hex(32)).encode()


def _firma(cuerpo: str) -> str:
    return hmac.new(_SECRETO, cuerpo.encode(), hashlib.sha256).hexdigest()


def crear(tipo: str, segundos: int, **datos) -> str:
    contenido = json.dumps({**datos, "tipo": tipo, "vence": int(time.time()) + segundos})
    cuerpo = base64.urlsafe_b64encode(contenido.encode()).decode()
    return f"{cuerpo}.{_firma(cuerpo)}"


def leer(tipo: str, pase: str | None) -> dict | None:
    """Los datos del pase, o None si es falso, venció o es de otro tipo."""
    cuerpo, _, firma = (pase or "").partition(".")
    if not hmac.compare_digest(firma.encode(), _firma(cuerpo).encode()):
        return None
    datos = json.loads(base64.urlsafe_b64decode(cuerpo))
    return datos if datos["tipo"] == tipo and datos["vence"] > time.time() else None
