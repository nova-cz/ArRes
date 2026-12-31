"""Llamada de prueba desde el panel: que conteste como el restaurante de quien prueba.

El panel abre /probar?token=<sesión de Supabase>. Aquí se comprueba con Supabase quién es y a
qué restaurante pertenece.
"""

from __future__ import annotations

import httpx

from . import config


async def restaurante_de(token: str) -> str:
    """Restaurante del usuario dueño de ese token de Supabase (vacío si no es válido)."""
    url = config.env("SUPABASE_URL").rstrip("/").removesuffix("/rest/v1")
    llave = config.env("SUPABASE_SECRET_KEY") or config.env("SUPABASE_SERVICE_ROLE_KEY")
    if not (url and llave and token):
        return ""
    async with httpx.AsyncClient(timeout=10) as http:
        usuario = await http.get(f"{url}/auth/v1/user",
                                 headers={"apikey": llave, "Authorization": f"Bearer {token}"})
        if usuario.status_code != 200:
            return ""
        cabeceras = {"apikey": llave}
        if not llave.startswith("sb_"):
            cabeceras["Authorization"] = f"Bearer {llave}"
        filas = await http.get(f"{url}/rest/v1/miembros", headers=cabeceras, params={
            "user_id": f"eq.{usuario.json()['id']}", "select": "restaurante_id", "limit": 1})
    datos = filas.json() if filas.status_code == 200 else []
    return datos[0]["restaurante_id"] if datos else ""
