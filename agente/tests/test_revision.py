import httpx
import pytest

from arres import revision


@pytest.mark.parametrize("codigo, esperado", [
    (200, "ok"),
    (403, "ok"),  # llave normal: sirve para voz, pero no puede leer el proyecto
    (401, "llave incorrecta"),
    (500, "respondió 500"),
])
async def test_llave_de_deepgram(monkeypatch, codigo, esperado):
    async def get(self, url, **kwargs):
        return httpx.Response(codigo)

    monkeypatch.setenv("DEEPGRAM_API_KEY", "x")
    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    assert await revision._deepgram() == esperado
