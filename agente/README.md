# Agente de ArRES (llamadas + WhatsApp)

El "cerebro" de ArRES: contesta **llamadas** y **mensajes de WhatsApp**, revisa la
disponibilidad con las reglas del restaurante y deja cada reserva **pendiente** para que el
equipo la apruebe. Cuando la aprueban, le llega al cliente un WhatsApp de confirmación.

```
Llamada (Twilio) ──► voz/bot.py (Pipecat) ──┐
                                            ├──► arres/herramientas.py ──► Supabase ◄── Panel web
WhatsApp (Meta) ──► arres/servidor.py ──────┘     (mismas acciones           (tabla reservas)  │
                                                   y reglas para los dos)                     │
Cliente ◄── WhatsApp "✅ confirmada" ◄── /eventos/reserva ◄── aviso de Supabase ◄─────────────┘
```

**La IA conversa; el código decide la disponibilidad; el equipo confirma.**

## Qué hay en cada archivo

| Archivo | Qué hace |
|---|---|
| `arres/disponibilidad.py` | Calcula si hay lugar (horario, mesas o cupo, grupos grandes, anticipación) y propone 3 alternativas. Sin IA. |
| `arres/herramientas.py` | Las acciones del agente: `ver_disponibilidad`, `crear_reserva`, `escalar_a_humano`. |
| `arres/prompt.py` | Instrucciones del agente (tono, reglas, calendario de la semana). |
| `arres/cerebro.py` | Agente de texto para WhatsApp (Gemini u OpenAI). |
| `arres/servidor.py` | Webhook de WhatsApp, aviso del panel y página de prueba. |
| `arres/notificaciones.py` | Manda la confirmación o el rechazo por WhatsApp. |
| `arres/almacen.py` | Lee y escribe en Supabase (o en memoria para probar). |
| `voz/servidor.py` | Lo que se publica: decide quién puede hablar con el agente (Twilio o el panel). |
| `voz/prueba.html` | Página de "Hablar con el agente". |
| `voz/bot.py` | Agente de voz: Deepgram (oído y voz) + Gemini/OpenAI (cerebro). Cartesia opcional. |
| `voz/limites.py` | Cuelga si nadie contesta (`SILENCIO_MAX`) o al llegar al tope de minutos (`LLAMADA_MAX_MIN`). |
| `supabase/esquema.sql` | Tablas, seguridad y restaurante demo. **Es el contrato con el panel web.** |

## 1. Probar en tu compu (sin pagar nada)

Necesitas Python 3.11 o más nuevo.

```bash
cd agente
python -m venv .venv
source .venv/bin/activate        # en Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env
```

Abre `.env` y pega tu llave de Gemini (gratis en https://aistudio.google.com/apikey) en
`GEMINI_API_KEY`. Lo demás puede quedar vacío por ahora.

### Chat tipo WhatsApp + panel de aprobación

```bash
uvicorn arres.servidor:app --reload --port 8000
```

Abre http://localhost:8000/prueba. A la izquierda escribes como cliente; a la derecha
aparece la reserva como **pendiente**. Dale **Aprobar** y en el chat aparece el ✅.
Así se ve en la presentación sin conectar nada de Meta.

### Llamada desde el navegador

Agrega a `.env` tu llave de Deepgram (https://console.deepgram.com, trae crédito gratis
sin tarjeta). Con esa misma llave el agente escucha y habla, así que la demo cuesta $0.
Si quieren una voz más natural, cambien `VOZ_PROVEEDOR=cartesia` y agreguen la llave de
Cartesia.

```bash
python voz/bot.py
```

Abre http://localhost:7860, toca **Llamar** y habla. Las reservas que hagas por voz
también aparecen en la página de prueba si usas la misma base (Supabase).

### Pruebas automáticas

```bash
pytest
```

## 2. Conectar Supabase (base compartida con el panel)

1. Crea un proyecto en https://supabase.com (gratis).
2. **SQL Editor** → pega todo `supabase/esquema.sql` → **Run**. Si tu base ya existía, corre
   solo las migraciones que te falten; sin la `migracion_06` y la `migracion_07` el agente no puede reservar.
3. **Project Settings → API**: copia `URL` y `service_role key` a `SUPABASE_URL` y
   `SUPABASE_SERVICE_ROLE_KEY` en `.env`.

La llave `service_role` salta toda la seguridad: **solo va en el servidor del agente**,
nunca en el panel web ni en GitHub.

### Para quien hace el panel web

- El panel usa la llave `anon` + login de Supabase Auth. Para que un usuario vea un
  restaurante, agrega una fila en `miembros (user_id, restaurante_id)`.
- **Reservas de hoy:** `reservas` filtrando `restaurante_id` y `inicio`. Están en Realtime:
  suscríbete y las nuevas aparecen solas.
- **Aprobar / rechazar:** `update reservas set estado = 'confirmada'` (o `'rechazada'`).
  Nada más. El aviso al cliente lo manda el agente.
- **Estados:** `confirmada` (el agente la confirmó en la llamada), `pendiente` (la decide
  el equipo; el porqué, si lo hay, está en `motivo_escalada`), `escalada` (grupo grande,
  queja o caso especial), `rechazada`, `cancelada`, `llego` y `no_llego`.
- **Llegó / No llegó:** pasada la `reglas.tolerancia_min`, el panel debe preguntar si el
  cliente llegó. Marcar `no_llego` libera la mesa y cuenta como falta para ese teléfono;
  con `reglas.max_faltas` faltas, sus reservas ya no se confirman solas.
- **Alerta:** si una `pendiente` o `escalada` lleva más de `reglas.minutos_alerta` desde
  `creado_en`, márcala en rojo.
- **Reglas editables:** tabla `reglas` (horario, cupo, máximo por grupo, anticipación,
  `auto_aprobar_hasta`). El agente las lee en cada conversación.
- **Mesas:** tabla `recursos` (nombre, lugares, zona). Con mesas dadas de alta, cada reserva
  aparta la más chica donde quepa el grupo, o dos juntas de la misma zona, y `cupo_personas`
  ya no cuenta. Las que tienen `para_agente` apagado son para quien llega sin reserva.
  `reservas.recursos` vacío = nadie la pudo acomodar: el panel la marca "Sin mesa".
- **Mesa ocupada:** `recursos.ocupado_desde`. Marcar `llego` la ocupa sola; el botón Liberar
  (`liberar_recurso`) la vacía y termina esa reserva. Si a alguien se le olvida liberarla, solo
  estorba para "ahora mismo", no para reservas de más tarde.
- **Aviso fallido:** si `aviso_fallido` es verdadero, WhatsApp no pudo avisarle al cliente
  después de aprobar o rechazar: el equipo tiene que llamarle.
- **Historial:** tabla `mensajes` (WhatsApp y transcripción de llamadas).

### Aviso cuando el panel aprueba

Supabase → **Database → Webhooks → Create**: tabla `reservas`, evento **Update**, método
POST a `https://TU-SERVIDOR/eventos/reserva`, con el header
`x-arres-secreto: <el mismo EVENTOS_SECRETO del .env>`.

## 3. WhatsApp de verdad (Meta)

1. https://developers.facebook.com → crear app tipo **Business** → agregar **WhatsApp**.
2. En **API Setup** copia el token y el **Phone number ID**. El Phone number ID va en la
   columna `restaurantes.whatsapp_phone_number_id`.
3. **Configuration → Webhook**: URL `https://TU-SERVIDOR/whatsapp`, verify token = el
   `WHATSAPP_VERIFY_TOKEN` que inventaste. Suscríbete a `messages`.
4. Para avisar a quien reservó **por llamada** hace falta una plantilla aprobada (categoría
   *Utility*) con 3 variables: nombre, fecha y personas. Pon su nombre en
   `WHATSAPP_PLANTILLA_CONFIRMADA` / `..._RECHAZADA`.

En local, expón el puerto con `ngrok http 8000` para que Meta te alcance.

## 4. Publicarlo (Railway)

Vercel no sirve para la voz: necesita un servidor encendido todo el tiempo. Todo corre junto
en uno solo (`voz/servidor.py`): llamadas, prueba del panel, WhatsApp y avisos.

1. https://railway.com → **New Project → Deploy from GitHub repo** → este repositorio.
2. En el servicio, **Settings**: *Root Directory* = `agente` (así encuentra el `Dockerfile`),
   región **US East** (cerca de Twilio y Supabase) y **Networking → Generate Domain**.
3. **Variables → Raw Editor**, pega y llena:

   ```
   SUPABASE_URL=
   SUPABASE_SECRET_KEY=
   DEEPGRAM_API_KEY=
   GEMINI_API_KEY=
   TWILIO_ACCOUNT_SID=
   TWILIO_AUTH_TOKEN=
   ```
4. Abre `https://TU-DOMINIO/salud`: dice qué llave falta o está mal. **No actives
   `MODO_PRUEBA`** en el servidor público: deja hablar con el agente sin sesión.
5. En Vercel, `NEXT_PUBLIC_AGENTE_URL` = `https://TU-DOMINIO` y vuelve a publicar el panel.

Medido con llamadas simuladas: unos 400 MB de memoria en uso normal, 630 MB con 8 llamadas a la
vez y menos de un procesador. Publicar una versión nueva corta las llamadas en curso: hazlo fuera de servicio.

## 5. Llamadas de verdad (Twilio)

1. La cuenta de prueba de Twilio bloquea el audio en vivo (`<Stream>`): actívala con saldo.
2. Compra un número con voz. Uno de Estados Unidos sale al momento y sirve para la demo; para
   uno de México piden documentos (constancia de situación fiscal y comprobante de domicilio).
3. En el número, *A call comes in* → **Webhook** → `https://TU-DOMINIO/llamada` (**HTTP POST**).
4. En el panel, **Ajustes → Número del agente**: pega el mismo número. Sin eso, contesta que el
   número no está configurado.
5. El restaurante activa en su línea el **desvío si no contesta u ocupado** hacia ese número.

Solo Twilio puede entrar por `/llamada` (se comprueba su firma) y solo quien tiene sesión en el
panel por `/probar`, para que nadie más gaste minutos.

## Pendiente

- Recordatorio por WhatsApp el día de la reserva.
- Liberar sola la mesa cuando pasa la tolerancia: hoy el panel avisa y el equipo toca "No llegó".
- Límite por cliente (`reglas.max_activas`): en llamadas, quien marca varias veces y dicta
  teléfonos distintos lo puede saltar. Falta guardar el número desde el que llaman.
- Medir latencia y costo real por minuto en los pilotos.
