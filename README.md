# ✨ Enlace-Perfecto

### *De la conversación al cobro en un paso con un tablero en tiempo real.*

Proyecto del **Cursor Hackathon México 2026**.

Enlace-Perfecto conecta el catálogo de **WhatsApp Business** con cobros **QR CoDi** procesados por **Pey**. El cliente pide y paga sin salir de WhatsApp; el negocio gestiona pedidos pagados desde un panel web y solo prepara productos después de que el pago se confirma.

> **Idea clave:** el cliente vive en WhatsApp. La web es para el negocio:
> aprender cómo funciona, iniciar sesión y operar sus pedidos.

---

## 😟 El problema

Los pequeños negocios empiezan por WhatsApp, con poco volumen de venta y con miedo. Reciben un pedido, esperan que el pago se refleje en su banca o confían en el comprobante de pago y comienzan a elaborarlo; esto toma demasiado tiempo y llega a perder el control si las ventas suben: queda menos tiempo para contestar los mensajes y esperar el pago. Debido a esto, muchos pedidos no proceden al pago por el flujo lento de atención. Los emprendedores se ven orillados a exponerse al fraude, confiando en comprobantes que son fácilmente alterados.

## 💡 La propuesta

Una plataforma que enlace WhatsApp Business con el sistema de pagos CoDi para automatizar los cobros. Este sistema busca enlazar dos grandes plataformas con un tablero que lleva un registro en tiempo real de los pedidos y los pagos correspondientes. Utilizando la función de catálogo de WhatsApp Business como base para proceder al pago, el cual se realizará con CoDi garantizando rapidez y seguridad, el sistema acompañará al cliente a través de las plataformas ya mencionadas, recolectando datos y reflejándolos de forma clara en el tablero del emprendedor, que autoriza el inicio de elaboración solo tras validar el pago. Logrando así una comunicación clara con los clientes y garantizando seguridad, esto con varios controles que forman una barrera que protege tanto a los clientes como a los emprendedores, reduciendo así el fraude y la desconfianza de los clientes.

En la práctica, el flujo es:

1. El cliente arma su carrito en el **catálogo de WhatsApp Business** y lo envía. Si escribe cualquier mensaje, también puede elegir de una lista con los productos del panel (hasta 10), sin catálogo.
2. El sistema ignora el precio que venga en el mensaje y calcula el total con los **precios de la base de datos del negocio**.
3. Le muestra un resumen con botones **Confirmar / Cancelar** dentro de WhatsApp.
4. Al confirmar, crea la orden `PENDIENTE` y pide a **Pey** un QR CoDi.
5. Envía el QR al cliente por WhatsApp. El negocio también puede mostrarlo desde el panel.
6. Cuando Pey confirma el webhook, el sistema valida **firma, monto exacto, estado y vigencia**, y marca la orden `PAGADO`. Si algo no cuadra, el pago queda **en revisión**.
7. El negocio la prepara, la marca `LISTO` y después `ENTREGADO` desde el panel.

Todo cambio de estado queda registrado con usuario, negocio, fecha y detalle.

```mermaid
flowchart LR
    A[Cliente<br/>Catálogo WhatsApp Business] -->|1. Envía pedido| B[Backend / Webhooks]
    B -->|2. Precios de BD + resumen Confirmar/Cancelar| A
    A -->|3. Confirma| B
    B -->|4. Solicita QR CoDi| C[Pey / CoDi]
    C -->|5. QR y pago desde la banca| A
    C -->|6. Webhook pago confirmado| B
    B -->|7. Valida firma, monto, estado y vigencia| D[(PostgreSQL)]
    D -->|8. Tablero del negocio| E[Panel web]
    E -->|9. Marcar listo / entregar| B
    B -->|10. Avisos por WhatsApp| A
```

---

## Funciones implementadas

### Para el cliente — dentro de WhatsApp

- Pedido entrante desde el catálogo (`type: "order"`).
- Resumen con productos y total calculado desde la BD.
- Botones interactivos **Confirmar** y **Cancelar** ligados a un carrito persistente.
- Token por carrito guardado como hash, con TTL.
- Al confirmar se revalidan productos activos, negocio y precios: si algo cambió, no se cobra el precio viejo.
- QR de pago enviado por WhatsApp.
- Avisos de pago confirmado y de pedido listo.

### Cobro con Pey / CoDi

- Generación de QR por pedido.
- Persistencia de la imagen y el identificador del QR, y de la respuesta de Pey, para conciliación.
- Pagos que no cuadran (tardíos, con otro monto, repetidos o sin pedido) conservados en revisión, con aviso al cliente.
- Webhook verificado con `standardwebhooks`.
- Validación de monto exacto, estado `PENDIENTE` y vigencia.
- Idempotencia por evento de webhook y por transacción.
- Bloqueo de fila al pagar/expirar para evitar condiciones de carrera.
- Si Pey no responde (timeout/conexión), el resultado se trata como **ambiguo**:
  el pedido queda `PENDIENTE` en revisión en vez de cancelarse, porque el QR
  pudo haberse creado del otro lado.
- Transiciones de pedido: `PENDIENTE → PAGADO → LISTO → ENTREGADO`,
  además de `EXPIRADA` y `CANCELADA`.

### Panel del negocio

Página de inicio y panel web con estilo de app bancaria. Los colores y la letra se definen en `frontend/base.css`:

- `/tutorial`: página de inicio, con un cobro de ejemplo explicado en 4 pasos.
- `/panel`: acceso y panel, con las secciones Inicio, Cobros, Productos y Ajustes.

El panel incluye:

- Login con correo y contraseña.
- **Primer inicio:** solo si aún no existe ningún usuario, el primer registro crea
  usuario + negocio + membresía `OWNER` y entra directo. Después el registro público se cierra.
- Selector de negocio según membresías activas.
- **Inicio:** lo cobrado hoy, lo que falta por cobrar y los pedidos por preparar, por entregar y esperando pago.
- **Cobros:** los últimos 100 pedidos y todos los que faltan por cobrar o entregar, por día, con filtros por estado.
- Cada pedido muestra folio, productos, monto, hora, teléfono y tiempo restante de pago.
- **Ver QR** en los pedidos por cobrar, con cuenta regresiva y aviso de **Pago recibido**.
- Pagos en revisión, con monto esperado, monto recibido y motivo.
- **Productos** y **Ajustes**, solo para el dueño: catálogo, número de WhatsApp y cuenta de Pey.
- Acciones **Ya está listo** y **Marcar entregado**.
- Refresco automático cada 10 segundos, o cada 3 con el QR abierto.

### Seguridad y control multi-negocio

- Aislamiento por tenant: cada usuario solo opera negocios donde tiene membresía activa.
- La identidad para entregar/listar viene del token, nunca del cuerpo de la petición.
- Firmas de webhook: HMAC-SHA256 para WhatsApp y `standardwebhooks` para Pey, con fallo cerrado si falta el secreto.
- Precios calculados en servidor, nunca desde el mensaje del cliente.
- Carrito con token hasheado, TTL y revalidación de precio/producto al confirmar.
- Folio único por negocio y `num_ref` aleatorio de 7 dígitos, el máximo que acepta Pey.
- FK compuesta que impide ligar un pedido a la cuenta de cobro de otro negocio.
- No se guarda el payload completo de webhooks: solo su hash SHA-256.
- Límite de 1 MB por petición, validación de teléfono/items/cantidades, paginación y rate limiting en BD para login y creación de órdenes.
- Logs JSON sin payloads completos ni cuerpos de respuesta de terceros; las referencias de pago se enmascaran.
- En producción se exige SSL de BD y se prohíbe el modo simulado y `DB_ECHO`.

---

## Arquitectura del repo

```text
backend.py                     # Composition root: app Flask, rutas y wrappers
demo.py                        # Pedidos y pagos simulados, solo en local
enlace_perfecto/
├── configuracion.py           # Variables de entorno y guardas de producción
├── database.py                # Engine y sesiones SQLAlchemy
├── models.py                  # Esquema (usuarios, negocios, pedidos, pagos…)
├── auth.py                    # Login, tokens Bearer y bootstrap del primer usuario
├── rate_limit.py              # Rate limiting compartido en BD
├── logging_config.py          # Logs JSON
├── utilidades.py              # Helpers puros
├── clients/
│   ├── whatsapp.py            # Cliente HTTP de Meta/WhatsApp
│   └── pey.py                 # Cliente HTTP de Pey + lectura del webhook
└── services/
    ├── carrito.py             # Carrito persistente y revalidación
    ├── negocio.py             # Productos y conexiones del negocio
    ├── pedidos.py             # Pedidos, pagos, listos, entregas y expiraciones
    ├── webhooks.py            # Reclamo idempotente de eventos
    └── whatsapp.py            # Orquestación de mensajes entrantes
frontend/                      # Tutorial y panel (HTML/CSS/JS sin dependencias)
alembic/                       # Migraciones de la BD
tests/                         # Suite unittest (BD efímera de pruebas)
Dockerfile                     # Imagen Gunicorn no-root
docker-compose.yml             # Stack local app + Postgres
docker-compose.prod.yml        # Override producción (BD externa)
Caddyfile                      # Proxy TLS opcional
render.yaml                    # Blueprint gratuito de Render
docs/deploy-gratuito.md        # Runbook Supabase + Render + UptimeRobot
```

El backend es un monolito modular: un solo proceso desplegable, con clientes externos y servicios de dominio separados.

---

## Cómo probarlo localmente

### Opción A — Docker Compose (recomendada)

Requisitos: Docker y Docker Compose.

```bash
docker compose up -d --build
docker compose exec app alembic upgrade head   # por si quieres verificar explícitamente
```

Por defecto el contenedor ya aplica migraciones al arrancar en modo hackathon/local. Luego abre:

- Tutorial: http://localhost:5050/tutorial
- Panel: http://localhost:5050/panel

En el panel presiona **Primer inicio** para crear la primera cuenta y el negocio.

Para detener y borrar la BD local de prueba:

```bash
docker compose down -v
```

### Opción B — Python local

Requisitos: Python 3.12 y PostgreSQL accesible.

```bash
cp .env.example .env
# Ajusta las variables DB_* o DATABASE_URL en .env

python3 -m venv .venv
source .venv/bin/activate        # En Windows: .venv\Scripts\activate
pip install -r requirements.txt

alembic upgrade head
python backend.py
```

Luego abre:

- Tutorial: http://127.0.0.1:5000/tutorial
- Panel: http://127.0.0.1:5000/panel

### Demo sin llaves de Pey

Arranca la app con `MODO_SIMULADO=true`, crea tu cuenta en el panel y agrega al menos un producto en **Productos**. Después:

```bash
MODO_SIMULADO=true docker compose up -d --build

docker compose exec app python demo.py pedido          # crea un pedido
docker compose exec app python demo.py pago            # lo paga
docker compose exec app python demo.py pago --monto 1  # pago que no cuadra: queda en revisión
docker compose exec app python demo.py reiniciar       # borra los pedidos y deja ventas de ejemplo
```

`reiniciar` pide repetir el comando con `--confirmar`, y no borra nada si el negocio pudo tener cobros reales.

Con Python local usa los mismos comandos sin `docker compose exec app`, con `MODO_SIMULADO=true` y un `PEY_WEBHOOK_SECRET` válido (`whsec_` seguido de base64) en `.env`. El aviso simulado se firma y pasa por el mismo webhook que los de Pey. `demo.py` no corre en producción.

El pedido simulado trae un QR de ejemplo marcado **no cobra**. Para mostrar el cobro, abre **Ver QR** en el panel y corre `demo.py pago`: en unos segundos aparece **Pago recibido**.

Con `WHATSAPP_*` configurado, todo se puede hacer en el chat: el cliente escribe, elige producto y cantidad, confirma, recibe el QR de ejemplo y toca **Simular pago**. Ese botón solo existe en modo simulado, y el panel muestra esos pagos como simulados.

### Cobros reales con Pey

Pey no tiene entorno de pruebas: se prueba en producción con montos mínimos.

1. Crea tu perfil y una cuenta de cobro CoDi en [portal.pey.mx](https://portal.pey.mx). El registro de la CLABE puede tardar hasta 5 días hábiles.
2. Crea una API key ligada a esa cuenta y ponla en `PEY_API_KEY`.
3. Configura en esa API key el webhook `https://TU-DOMINIO/webhooks/pey` y guarda su secreto en `PEY_WEBHOOK_SECRET`. Cada API key admite una sola URL.
4. Guarda el ID de la cuenta de cobro en **Ajustes → Conexiones**.

---

## Variables de entorno

Ver [`/.env.example`](.env.example) para la plantilla completa. Grupos principales:

| Grupo | Variables |
|---|---|
| App | `FLASK_ENV`, `AUTH_TOKEN_SECRET`, `LOG_LEVEL`, límites de rate limiting |
| Pey | `PEY_API_KEY`, `PEY_WEBHOOK_SECRET`, `PEY_URL_COBRO`, `MODO_SIMULADO`, `DEMO_EMAIL`, `DEMO_PASSWORD`, `VIGENCIA_SEGUNDOS` (mínimo 360 con Pey) |
| WhatsApp/Meta | `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_VERIFY_TOKEN`, `WHATSAPP_APP_SECRET`, `WHATSAPP_VERSION_API` |
| Base de datos | `DATABASE_URL` o `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_SSLMODE`, `DB_ECHO` |

Notas:

- Nunca subas un `.env` real al repo.
- En producción (`FLASK_ENV=production`) la BD debe usar `sslmode=require`, `verify-ca` o `verify-full`.
- `MODO_SIMULADO=true` está prohibido en producción.
- Con `DEMO_EMAIL` y `DEMO_PASSWORD`, el panel llena el acceso solo. Funciona únicamente en modo simulado y entrando por `localhost` o `127.0.0.1`.
- `WHATSAPP_VERSION_API` debe revisarse antes de su expiración; hoy está marcada para enero de 2027.

---

## API principal

| Método y ruta | Uso | Auth |
|---|---|---|
| `GET /` | Estado/health básico de la app | Público |
| `GET /tutorial` · `GET /app` | Tutorial para el negocio | Público |
| `GET /panel` | Panel administrativo del negocio | Público cargar; operar requiere token |
| `POST /auth/register` | Bootstrap del primer usuario (solo si no hay usuarios) | Rate limited |
| `POST /auth/login` | Login email/contraseña, devuelve token Bearer | Rate limited |
| `GET /auth/demo` | Acceso de ejemplo, solo en demo local; si no, 204 | Público |
| `GET /api/me` | Usuario actual y sus negocios/membresías activas | Bearer |
| `POST /api/orders` | Crear orden y cobro para un negocio propio | Bearer + membresía |
| `GET /api/pedidos?negocio_id=&limit=&offset=&abiertos=1` | Listar pedidos del negocio; `abiertos=1` deja solo los que faltan por cobrar o entregar | Bearer + membresía |
| `GET /api/pedidos/<id>` | Productos del pedido y hora de cada cambio de estado | Bearer + membresía |
| `GET /api/pedidos/<id>/qr` | Imagen del QR de un pedido por cobrar | Bearer + membresía |
| `GET /api/negocios/<id>/resumen?desde=&dia=` | Cobrado desde esa fecha y monto por cobrar; `dia` se repite, hasta 7 fechas, para ver lo cobrado por día | Bearer + membresía |
| `GET /api/negocios/<id>/pagos-en-revision` | Últimos 100 pagos que no cuadran | Bearer + membresía |
| `GET/PUT /api/negocios/<id>/configuracion` | Productos y conexiones del negocio | Bearer + `OWNER` |
| `POST /api/negocios/<id>/productos` | Crear producto | Bearer + `OWNER` |
| `PUT /api/negocios/<id>/productos/<id>` | Editar o desactivar producto | Bearer + `OWNER` |
| `POST /api/pedidos/<id>/listo` | `PAGADO → LISTO` y aviso por WhatsApp | Bearer + membresía |
| `POST /api/pedidos/<id>/entregar` | `PAGADO/LISTO → ENTREGADO` | Bearer + membresía |
| `GET/POST /webhooks/whatsapp` | Verificación y recepción de mensajes de Meta | Firma/HMAC |
| `POST /webhooks/pey` | Confirmación de pago de Pey | Firma `standardwebhooks` |

El token se envía como:

```http
Authorization: Bearer <token>
```

---

## Pruebas

La suite usa `unittest` y, para las pruebas de BD, una PostgreSQL desechable cuyo nombre debe contener `test` como protección:

```bash
TEST_DATABASE_URL='postgresql+psycopg://usuario:password@localhost:5432/enlace_test_security' \
  python -m unittest discover -s tests -v
```

Sin `TEST_DATABASE_URL`, las pruebas que requieren BD se omiten y corren las puras/de frontend.

El CI de GitHub (`.github/workflows/ci.yml`) ejecuta:

- Suite completa con PostgreSQL efímero.
- `pip-audit` sobre `requirements.txt`.
- `bandit` sobre los módulos de la aplicación.
- Migraciones desde cero: `upgrade head → downgrade base → upgrade head`.

---

## Despliegue gratuito para hackathon

Stack listo para demo sin costo de infraestructura:

- **Supabase** para PostgreSQL administrado.
- **Render** plan gratuito para el contenedor Flask/Gunicorn.
- **UptimeRobot** cada 5 minutos para reducir el efecto de suspensión del servicio gratuito.

Runbook paso a paso: [`docs/deploy-gratuito.md`](docs/deploy-gratuito.md).

Con Docker Compose de producción:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

Eso usa una BD externa por `DATABASE_URL`; el servicio `db` local queda bajo el profile `local-db`. Con `--profile proxy` puedes sumar Caddy como proxy TLS si tienes dominio.

> Las migraciones automáticas al arrancar (`RUN_MIGRATIONS=true`) son una conveniencia para hackathon de una sola réplica. En producción real deben ejecutarse como paso de release controlado.

---

## Estado actual y limitaciones conocidas

- La integración sigue la [documentación de Pey](https://docs.pey.mx/), pero falta confirmarla con un cobro real.
- Guardar la cuenta de Pey en el panel no comprueba con Pey que exista o esté activa.
- El alta de negocios posteriores y las invitaciones de trabajadores todavía requieren provisión por BD/scripts; el bootstrap público solo crea la primera cuenta.
- No hay reset de contraseña, revocación individual de sesiones ni permisos diferenciados entre `OWNER` y `WORKER`.
- Los avisos por WhatsApp son síncronos y sin outbox de reintentos; si Meta falla, el estado en BD manda y el aviso puede perderse.
- Los pagos en revisión se consultan en el panel, pero todavía no se pueden aceptar ni devolver desde ahí.
- Los mensajes de WhatsApp salen siempre del número configurado en el servidor, aunque haya varios negocios.
- El panel se actualiza por polling cada 10 segundos (3 con el QR abierto), no por WebSockets.
- Los planes gratuitos de hosting/BD pueden dormirse o pausarse; la ruta gratuita está pensada para demo de hackathon.

---

## Seguridad

Los detalles de operación segura están repartidos en la implementación, pero en resumen:

- Nunca confíes en precios, montos ni estados que vengan del cliente.
- Valida siempre firma, monto exacto, referencia y estado en webhooks.
- No guardes payloads completos de pagos.
- No expongas `service_role` de Supabase ni secretos en el frontend.
- Rota `AUTH_TOKEN_SECRET` invalida los tokens Bearer emitidos con el secreto anterior.
- Revisa los logs JSON con referencias enmascaradas ante incidentes.
