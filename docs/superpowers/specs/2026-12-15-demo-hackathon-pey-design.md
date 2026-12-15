# Demo completa para el hackathon de Pey

## Intención

Mostrar al jurado de Pey el recorrido completo: crear el negocio, configurarlo,
recibir un pedido, cobrarlo y verlo pagado en el tablero. Hoy se corta en dos
puntos: no hay forma de configurar el negocio sin tocar la BD, y la integración
con Pey no coincide con su documentación, así que un cobro real fallaría.

**La demo principal usa un cobro real** por un monto mínimo. La simulación local
queda de respaldo, por si falla internet, el banco o Pey frente al jurado.

**Logrado cuando** una persona, con una BD vacía y sin escribir SQL, puede
completar ese recorrido con un pago CoDi real y enseñar qué pasa con un pago que
no cuadra.

**Sería un fracaso** que exista una ruta HTTP capaz de marcar pagos sin una
firma válida, o que un pago firmado desaparezca sin dejar rastro.

## Enfoques considerados

| Enfoque | A favor | En contra |
|---|---|---|
| A. Datos de demo por comando | El más rápido | No muestra el alta de un negocio |
| B. Alta desde el panel | Producto más creíble | Sin llaves de Pey no se ve el pago |
| **C. Ambos, en versión mínima (elegido)** | Cubre todo el recorrido | Más trabajo; toca panel y backend |

## 1. Configuración del negocio

Nueva sección "Configuración" en `/panel`, visible solo para `OWNER`:

```text
Configuración
  Productos
    Taco al pastor   SKU: TACO-1   $25.00   Activo     [Editar] [Desactivar]
    Agua de jamaica  SKU: AGUA-1   $20.00   Inactivo   [Editar] [Activar]
    Nombre [______]  SKU [______]  Precio [____]       [Agregar]
  Conexiones
    ID del número de WhatsApp [____________]
    ID de la cuenta Pey       [____________]           [Guardar]
```

| Ruta | Uso |
|---|---|
| `GET /api/negocios/<id>/configuracion` | Productos (activos e inactivos) y conexiones |
| `PUT /api/negocios/<id>/configuracion` | Guardar ambas conexiones |
| `POST /api/negocios/<id>/productos` | Crear producto |
| `PUT /api/negocios/<id>/productos/<producto_id>` | Editar nombre, SKU, precio y `activo` |

Reglas:

- Todas exigen token y rol `OWNER` en ese negocio; si no, 403. Un producto de
  otro negocio responde 404.
- Nombre: 1 a 150 caracteres. SKU: opcional, hasta 64; vacío se guarda como nulo.
- Precio: mayor que 0, máximo 99,999.99 y hasta dos decimales. Se procesa como
  `Decimal`, nunca como `float`.
- Nombre o SKU repetido en el negocio, o conexión ya usada por otro: 409 con un
  mensaje claro.
- Los productos se desactivan, no se borran: hay pedidos que los referencian.
- Guardar el ID de la cuenta Pey la deja `ACTIVE`. Pey no la verifica en este
  paso. Vaciar el ID del número lo desconecta. Vaciar la cuenta Pey no se
  permite si ya hay una guardada, porque los pedidos la referencian.

## 2. Cobro real con Pey

Según la [documentación de Pey](https://docs.pey.mx/), `POST /codi/qr`:

- acepta `numRef` de 1 a 7 dígitos; hoy generamos 12;
- devuelve `id`, `qrString` y, si se pide `generateImage`, `qrImage` (PNG en
  base64); hoy buscamos una URL que no existe;
- permite pagar el mismo QR varias veces hasta que vence.

Cambios:

- `num_ref` pasa a 7 dígitos aleatorios. Sigue siendo único en la BD y los
  choques se reintentan como hoy. Los pedidos existentes no cambian.
- Se pide `generateImage: true`. El pedido guarda el `id` de Pey y la imagen en
  columnas nuevas. La imagen no se repite en `pey_respuesta_json`.
- El aviso de pago se busca primero por `codiQrId` y, si no hay coincidencia,
  por `numRef`. Si el pedido encontrado por `numRef` tiene guardado otro
  identificador de QR, el pago va a revisión.
- WhatsApp: la imagen se sube a Meta y se envía con el identificador que
  devuelve. No se crea una dirección pública para el QR.
- Panel: las tarjetas por cobrar tienen un botón "Ver QR". La imagen se pide
  aparte, con `GET /api/pedidos/<id>/qr` (token y membresía), para no cargarla
  en cada actualización del tablero.
- Si Pey responde sin imagen, el pedido se cancela y se avisa al cliente: nadie
  ha visto ese QR, así que no se puede pagar.

## 3. Comando de demo

`demo.py`, en la raíz, con dos acciones:

- `python demo.py pedido`: crea un pedido con los productos activos del negocio,
  usando el mismo servicio que WhatsApp y la API. Con llaves de Pey genera un
  cobro real; con `MODO_SIMULADO=true`, uno simulado.
- `python demo.py pago [--monto X] [--ref N]`: toma el último pedido pendiente,
  firma un aviso con `PEY_WEBHOOK_SECRET` y lo envía a `POST /webhooks/pey`.
  Con `--monto` o `--ref` se muestra un pago que no cuadra.

Reglas:

- Se niega a correr con `FLASK_ENV=production`. Además, `pago` exige
  `MODO_SIMULADO=true`.
- No se agrega ninguna ruta de simulación. El aviso pasa por la misma firma y
  las mismas validaciones que uno de Pey.
- Si hay más de un negocio se exige `--negocio ID`. Si faltan productos o un
  pedido pendiente, lo dice y termina con error.
- Docker Compose local debe pasar `MODO_SIMULADO`, traer un secreto de webhook
  solo para desarrollo e incluir `demo.py` en la imagen. El archivo de
  producción no debe heredar esos valores.

## 4. Pagos en revisión

Tabla nueva `pagos_en_revision` con su migración: negocio y pedido (nulos si la
referencia es desconocida), referencia, monto (nulo si es ilegible),
identificador de la transacción, identificador del evento (único), motivo y
fecha. No se guarda el cuerpo del aviso.

| Aviso firmado | Resultado |
|---|---|
| Coincide y está a tiempo | `PAGADO`, como hoy |
| Llega después de la vigencia | Pedido `EXPIRADA` y pago en revisión |
| Monto distinto o ilegible | Pedido sin cambios y pago en revisión |
| Pedido expirado o cancelado | Pedido sin cambios y pago en revisión |
| Pedido ya pagado, listo o entregado, con **otra** transacción | Pago en revisión: posible pago doble |
| Evento o transacción ya registrados | Se ignora |
| Referencia desconocida | Pago en revisión sin negocio y alerta en los registros |

- El cliente recibe, una sola vez: "Recibimos tu pago y el negocio lo está
  revisando". No se envía si la referencia es desconocida.
- Se conserva el reintento del mismo evento: si luego se procesa bien, el
  pedido pasa a `PAGADO` y se elimina su registro en revisión.
- `GET /api/negocios/<id>/pagos-en-revision` devuelve los 100 más recientes a
  cualquier miembro activo. El panel los muestra con folio, monto esperado,
  monto recibido, motivo y fecha; la sección se oculta si no hay ninguno.

## 5. Hora correcta en el tablero

El panel muestra la hora de los pedidos tal como la entrega la BD, que en Docker
es UTC. La API enviará la fecha completa con zona horaria y el navegador la
mostrará en hora local.

## Fuera de alcance

- Aceptar o devolver pagos desde el panel.
- Invitar trabajadores, recuperar contraseñas y crear más negocios.
- Reintentar mensajes de WhatsApp y responder desde un número por negocio: el
  envío sigue usando el número configurado en el servidor.
- Generar un QR falso en modo simulado.
- Cobrar con notificación CoDi (`/codi/pn`) y registrar cuentas bancarias desde
  el panel: la cuenta se registra en el portal de Pey.

## Restricciones

- Sin dependencias nuevas. Se respetan las capas actuales: rutas en
  `backend.py`, lógica en `enlace_perfecto/services/` y esquema en Alembic.
- La simulación solo corre en local: producción prohíbe `MODO_SIMULADO`, y el
  despliegue en Render corre como producción.
- En Render los pedidos entran por WhatsApp o por `POST /api/orders`; `demo.py`
  no corre ahí.
- Pey no tiene entorno de pruebas. Se prueba en producción con montos mínimos.
- El contrato con Pey sale de su documentación; falta confirmarlo con un cobro
  real, incluido si `qrImage` trae el prefijo `data:`.

## Requisitos para el cobro real

Los completa el dueño del proyecto:

1. Perfil y cuenta de cobro CoDi en portal.pey.mx. El registro de la CLABE puede
   tardar hasta 5 días hábiles.
2. API key ligada a esa cuenta e ID de la cuenta de cobro.
3. URL pública HTTPS para `/webhooks/pey` y su secreto. Cada API key admite una
   sola URL de webhook.
4. App bancaria con CoDi para pagar.
5. Credenciales de WhatsApp Business, si el pedido pasa por WhatsApp.

Las claves van en `.env` o en Render, nunca en el repositorio ni en el chat.

## Pruebas

- Permisos (`OWNER`, `WORKER`, otro negocio), validaciones y duplicados.
- Cada fila de la tabla de pagos, incluidos los avisos repetidos.
- `demo.py` se niega a correr en producción y su firma es aceptada por el webhook.
- Contrato de Pey con respuestas simuladas: referencia de 7 dígitos, imagen
  presente o ausente y búsqueda por `codiQrId`.
- Un cobro real de monto mínimo, de punta a punta, antes del hackathon.
- Migración completa de ida y vuelta, y la suite existente.
- Recorrido completo en el navegador, desde una BD vacía.
- El README queda actualizado con las rutas, el comando y las limitaciones.

## A criterio de quien implemente

Nombres internos, distribución de funciones y detalles visuales, siguiendo el
estilo actual del panel.
