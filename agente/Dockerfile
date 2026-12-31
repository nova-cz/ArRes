# Servidor del agente (llamadas, prueba del panel y WhatsApp). Se publica en Railway con
# Root Directory = agente; ver "Publicarlo" en README.md.
FROM python:3.12-slim
WORKDIR /app
# MALLOC_ARENA_MAX: que la memoria de una llamada sirva para la siguiente en vez de acumularse.
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 MALLOC_ARENA_MAX=2
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY arres arres
COPY voz voz
RUN useradd --system agente
USER agente
# Sin registro de accesos: la dirección de /probar lleva la sesión de quien prueba.
CMD ["sh", "-c", "exec uvicorn voz.servidor:app --host 0.0.0.0 --port ${PORT:-8000} --no-access-log"]
