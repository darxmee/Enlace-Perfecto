# Despliegue gratuito para hackathon

Stack elegido:

```text
Supabase (PostgreSQL gratuito)
        ^
        | DATABASE_URL con sslmode=require
Render Free (Docker + Gunicorn, plan gratuito)
        ^
        | ping cada 5 min
UptimeRobot (monitor HTTP gratuito)
```

Render sirve API, panel y tutorial desde el mismo dominio. No necesitas
Netlify para esta ruta.

> Los planes gratuitos cambian y pueden dormir/pausar servicios. Esto está
> pensado para una demo de hackathon, no como arquitectura permanente.

## 1. Crea la base en Supabase

1. Entra a https://supabase.com/dashboard y crea un proyecto gratuito.
2. Elige la región disponible más cercana a Oregon/US West, la misma región
   del servicio de Render, para reducir latencia app↔BD.
3. Cuando termine de provisionar, ve a **Connect → Session pooler**
   (puerto `5432`, host `...pooler.supabase.com`). No uses **Direct
   connection**: solo funciona por IPv6 y Render se conecta por IPv4.
4. Copia la URI completa y asegúrate de que termine con:

   ```text
   ?sslmode=require
   ```

   Si no lo trae, agrégalo. La contraseña va dentro de la URI: si contiene
   caracteres especiales, debe ir URL-encoded.
5. Guarda esa URI como secreto. Nunca la pongas en el frontend ni en git.
   No uses la `service_role` key en la app: la app solo necesita la URL de
   PostgreSQL.
6. Desactiva la **Data API** en la configuración del proyecto. Esta app no la
   usa, y así las tablas no quedan expuestas por esa vía.

## 2. Despliega en Render desde el Blueprint

1. Entra a https://dashboard.render.com
2. **New + → Blueprint**.
3. Conecta el repo `darxmee/Enlace-Perfecto`, rama **`CesarBranch`**.
4. Render detecta `render.yaml` en la raíz y crea el servicio
   `enlace-perfecto` con:
   - Runtime: Docker (`Dockerfile`).
   - Plan: **free**.
   - Región: Oregon.
   - Health check: `/`.
5. Render te pedirá los valores `sync: false`. Completa:
   - `DATABASE_URL`: la URI de Supabase del paso 1.
   - `PEY_API_KEY`, `PEY_WEBHOOK_SECRET`: tus valores reales de Pey, o
     déjalos vacíos solo para demo de panel/tutorial.
   - `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`,
     `WHATSAPP_VERIFY_TOKEN`, `WHATSAPP_APP_SECRET`: tus valores de Meta,
     o vacíos solo para demo sin mensajería.
   - `AUTH_TOKEN_SECRET`: Render lo genera automáticamente.
6. Confirma el despliegue y espera el primer build.

Al arrancar, el contenedor ejecuta `alembic upgrade head` y después
Gunicorn. En los logs debes ver las migraciones aplicadas y luego
`Listening at http://0.0.0.0:10000`. Gunicorn escucha en `$PORT`: Render
inyecta ese valor (típicamente `10000`) y en local usamos `5000` por
defecto. Si el deploy no responde, revisa en los logs que Gunicorn haya
arrancado y que el health check `/` devuelva 200.

Tu URL pública tendrá una forma como:

```text
https://enlace-perfecto-xxxx.onrender.com
```

## 3. Primer inicio en el panel

1. Abre `https://TU-SERVICIO/panel`.
2. Presiona la pestaña **Primer inicio**.
3. Completa nombre del negocio, correo y contraseña.
4. Presiona **Crear cuenta y entrar**.

Esto solo funciona si la BD no tiene usuarios. El registro de bootstrap se
cierra automáticamente después de la primera cuenta; ya no podrás crear
cuentas desde ahí.

## 4. Mantén despierto Render con UptimeRobot

1. Crea una cuenta gratuita en https://uptimerobot.com
2. **Add New Monitor → HTTP(s)**.
3. URL:

   ```text
   https://TU-SERVICIO/tutorial
   ```

4. Intervalo de monitoreo: **5 minutos**.
5. Guarda el monitor.

Render duerme los servicios gratuitos tras inactividad; el ping cada
5 minutos mantiene actividad HTTP durante la demo. La primera visita tras
un reinicio puede tardar 30–60 segundos en responder.

> Este truco es para el hackathon. Para producción real usa un plan pagado
> siempre encendido o una VM.

## 5. Configura webhooks con tu dominio público

Cuando tengas la URL pública de Render:

- **Pey:** configura el webhook de pagos hacia

  ```text
  https://TU-SERVICIO/webhooks/pey
  ```

  Se configura en la API key, en **Desarrollador** de
  https://portal.pey.mx. Pey muestra el secreto una sola vez: guárdalo en
  `PEY_WEBHOOK_SECRET`. Cada API key admite una sola URL de webhook.

- **Meta/WhatsApp:** configura la suscripción de webhooks hacia

  ```text
  https://TU-SERVICIO/webhooks/whatsapp
  ```

  usando el mismo `WHATSAPP_VERIFY_TOKEN` que pusiste en Render.

Los webhooks pueden despertar un servicio dormido, pero el primer intento
puede tardar; Pey/Meta reintentan según sus políticas.

## 6. Smoke test rápido

Reemplaza `TU-SERVICIO` por tu dominio real:

```bash
curl -i https://TU-SERVICIO/
curl -i https://TU-SERVICIO/tutorial
curl -i https://TU-SERVICIO/panel
```

Y desde el navegador:

- `/tutorial` carga el tutorial del negocio.
- `/panel` muestra **Iniciar sesión | Primer inicio**.
- Crear la primera cuenta entra directo al tablero.

## Problemas frecuentes

| Síntoma | Causa probable | Qué revisar |
|---|---|---|
| El deploy falla con `sslmode` | `DATABASE_URL` sin SSL | Agrega `?sslmode=require` al final de la URI de Supabase |
| `AUTH_TOKEN_SECRET` requerido | No se generó la variable | Déjala en `generateValue: true` del Blueprint o pon un secreto largo |
| La app arranca pero `/panel` da 404 | Estás en otra rama o servicio viejo | Despliega la rama `CesarBranch` con el `Dockerfile` actual |
| Registro devuelve 409 | Ya existe un usuario | Usa **Iniciar sesión**; el primer registro ya se cerró |
| Primera visita muy lenta | Servicio gratuito dormido | Espera el wake-up y verifica el ping de UptimeRobot |
| Supabase no responde tras días | Proyecto gratuito en pausa por inactividad | Entra al dashboard de Supabase y restaura/activa el proyecto |
| Cobro Pey no se crea | Faltan `PEY_*` reales, o la cuenta de cobro aún no está activa en Pey | Revisa los logs, el estado de la cuenta en el portal de Pey y su ID en **Configuración** |
| WhatsApp no responde | Faltan `WHATSAPP_*`, catálogo/SKU o webhook de Meta | Revisa logs, suscripción de webhooks y que el SKU exista en tu catálogo |

## Antes de una demo con jueces

- Haz el smoke test de la sección 6.
- Deja el panel abierto unos minutos para confirmar el polling de pedidos.
- Si probarás un cobro real: ID de la cuenta de Pey guardado en
  **Configuración → Conexiones** del panel, productos con SKU coincidente con el catálogo de WhatsApp, y webhook de
  Pey apuntando a tu dominio público.
- Ten a mano los logs de Render: ahí se ven migraciones, webhooks de Pey y
  errores de WhatsApp/Pey sin exponer payloads completos.
