# Demo para el hackathon de Pey: plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Que un negocio nuevo se configure desde el panel, cobre con un QR CoDi real de Pey y vea el pago en el tablero, sin perder pagos que no cuadran.

**Architecture:** Se mantiene el monolito actual: rutas y wrappers en `backend.py`, lógica en `enlace_perfecto/services/`, HTTP externo en `enlace_perfecto/clients/`. Una migración agrega los datos del QR y la tabla `pagos_en_revision`. La simulación es un comando local que firma avisos reales, no una ruta.

**Tech Stack:** Python 3.12, Flask, SQLAlchemy, Alembic, PostgreSQL, `standardwebhooks`, `requests`, JS sin dependencias, `unittest`.

**Spec:** `docs/superpowers/specs/2026-12-15-demo-hackathon-pey-design.md`

## Global Constraints

- Sin dependencias nuevas.
- Código, mensajes y pruebas en español, con el estilo existente.
- Dinero siempre con `Decimal`. Solo se convierte a número al enviarlo a Pey o al navegador.
- Ninguna ruta HTTP puede marcar un pago sin firma válida.
- No se guarda ni se registra el cuerpo de los avisos, ni claves, ni imágenes de QR en los logs.
- `num_ref`: 7 dígitos. Vigencia mínima de Pey: 360 segundos. Concepto: máximo 40 caracteres.
- Precio: mayor que 0, máximo 99,999.99, hasta dos decimales.
- Commits en `CesarBranch`, agregando archivos por ruta. Sin push.
- El texto del servidor se inserta en el panel con `textContent`, nunca con `innerHTML`.

## Review Focus

1. **Imagen de QR con prefijo `data:` o dañada:** el prefijo se acepta; lo que no sea un PNG en base64 cuenta como "sin imagen" (tarea 2).
2. **Meta rechaza la imagen:** el cliente recibe un texto que se lo explica, no silencio (tarea 3).
3. **Se abre el QR de un pedido ya pagado o vencido:** no se muestra, para no provocar un pago doble (tarea 3).
4. **Precios como `NaN`, `1e2`, `25,50` o `25.555`:** 400 con mensaje claro, nunca un error 500 (tarea 5).
5. **Vigencia configurada por debajo de 360 segundos con llaves de Pey:** el arranque falla con un mensaje claro, en vez de fallar cada cobro (tarea 2).

## Preparación del entorno de pruebas

Crear una PostgreSQL temporal en el scratchpad de la sesión, con `initdb` y `pg_ctl`, en el puerto 55432, y la base `enlace_test_security`. Para todas las tareas:

```bash
export TEST_DATABASE_URL='postgresql+psycopg://enlace_test@localhost:55432/enlace_test_security'
.venv/bin/python -m unittest discover -s tests
```

Antes de la tarea 1 deben pasar las 67 pruebas sin omitir ninguna. Si alguna falla, se investiga antes de seguir. Al terminar se detiene esa instancia.

Las pruebas nuevas que usan BD siguen la preparación de `TestBloque3Auth` (`tests/test_bloque3_auth.py`): la misma protección por nombre de BD, sesiones reemplazadas y envíos capturados.

---

### Task 1: Esquema

**Files:**
- Modify: `enlace_perfecto/models.py`
- Create: `alembic/versions/<rev>_qr_de_pey_y_pagos_en_revision.py` (`down_revision` = el resultado de `alembic heads`)
- Test: `tests/test_bloque6_esquema.py`

**Interfaces:**
- Produces: `Pedido.codi_qr_id: str | None` (`String(64)`, índice no único `ix_pedidos_codi_qr_id`); `Pedido.qr_imagen: str | None` (`Text`, base64 sin prefijo).
- Produces: `PagoEnRevision`, tabla `pagos_en_revision`: `id`; `negocio_id` y `pedido_id` (FK nulas, `RESTRICT`); `num_ref String(100)`; `monto Numeric(12,2)` nulo; `transaction_id String(120)` nulo; `evento_id String(160)` nulo y único; `motivo String(255)`; `recibido_en` con zona horaria y `server_default=now()`. Índice `ix_pagos_revision_negocio_recibido` en `(negocio_id, recibido_en)`.

`Pedido.qr_url` se conserva en la BD por los datos existentes, pero deja de usarse.

- [ ] **Step 1: Escribir la prueba**

```python
def test_pago_en_revision_evento_unico_y_datos_opcionales(self):
    with self.Session() as db:
        db.add(PagoEnRevision(num_ref="", motivo="referencia desconocida", evento_id="evt-1"))
        db.commit()
        db.add(PagoEnRevision(num_ref="1", motivo="otro", evento_id="evt-1"))
        with self.assertRaises(IntegrityError):
            db.commit()
```

- [ ] **Step 2: Ejecutar `python -m unittest tests.test_bloque6_esquema`.** Esperado: falla al importar `PagoEnRevision`.
- [ ] **Step 3: Agregar los modelos y la migración**, con `downgrade` completo.
- [ ] **Step 4: Verificar.** Pasa la prueba. En una segunda base vacía, `enlace_test_migraciones`, terminan sin error `alembic upgrade head`, `alembic downgrade base`, `alembic upgrade head` y `alembic check`. Si `alembic check` ya reportaba diferencias antes de esta tarea, no deben aparecer nuevas.
- [ ] **Step 5: Commit** `feat(bd): datos del QR de Pey y pagos en revisión`

---

### Task 2: Contrato real de Pey

**Files:**
- Modify: `enlace_perfecto/clients/pey.py`, `enlace_perfecto/utilidades.py`, `enlace_perfecto/services/pedidos.py`, `enlace_perfecto/configuracion.py`, `backend.py`
- Test: `tests/test_bloque9_pey.py` (nuevo), `tests/test_bloque2_caracterizacion.py`, `tests/test_bloque6_esquema.py`, `tests/test_bloque8_config.py`

**Interfaces:**
- Consumes: `Pedido.codi_qr_id`, `Pedido.qr_imagen`.
- Produces: `utilidades.imagen_del_qr(respuesta_pey: dict) -> str | None`: base64 sin prefijo, solo si decodifica a un PNG. Reemplaza a `sacar_url_del_qr`, que se elimina junto con sus pruebas.
- Produces: `leer_datos_del_pago(evento, cabeceras) -> tuple` con `(num_ref, monto, tx_id, evento_id, codi_qr_id)`.
- Produces: `marcar_como_pagado(..., codi_qr_id: str | None = None)` en el servicio y en el wrapper.
- Produces: `serializar_pedido(db, pedido) -> dict`: `qr_url` se reemplaza por `tiene_qr: bool`. El resultado exitoso de `crear_orden_y_cobrar` agrega `qr_imagen: str | None`; el listado nunca la incluye.

- [ ] **Step 1: Escribir las pruebas**

```python
PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"x").decode()

def test_imagen_del_qr(self):
    self.assertEqual(imagen_del_qr({"qrImage": PNG}), PNG)
    self.assertEqual(imagen_del_qr({"qrImage": "data:image/png;base64," + PNG}), PNG)
    for malo in (None, "", "no-base64", 5, base64.b64encode(b"GIF89a").decode()):
        self.assertIsNone(imagen_del_qr({"qrImage": malo}))

def test_solicitud_cumple_el_contrato(self):
    # captura el json enviado por pedir_cobro_codi; folio de 60 caracteres
    self.assertIs(enviado["generateImage"], True)
    self.assertLessEqual(len(enviado["concept"]), 40)
    self.assertEqual(enviado["expiration"], 600)

def test_lee_el_aviso_documentado(self):
    evento = {"type": "codi.qr.payment_received", "amount": 150, "numRef": "0034567",
              "codiQrId": "35a13c183a", "transactionId": "01M3QR8H"}
    self.assertEqual(leer_datos_del_pago(evento, {"webhook-id": "evt-1"}),
                     ("0034567", 150, "01M3QR8H", "evt-1", "35a13c183a"))
```

Con BD:
- `test_crear_orden_guarda_qr`: respuesta `{"id": "qr-1", "qrString": "...", "qrImage": PNG}`. El pedido guarda `codi_qr_id == "qr-1"` y `qr_imagen == PNG`; `PNG` no aparece en `pey_respuesta_json`; el resultado trae `tiene_qr is True` y `qr_imagen == PNG`.
- `test_respuesta_sin_imagen_cancela`: `qrImage: None` deja el pedido en `CANCELADA` y devuelve `respuesta_pey is None`, para que WhatsApp y la API usen el aviso de error que ya tienen.
- `test_simulado_no_exige_imagen`: queda en `PENDIENTE` con `tiene_qr is False`.
- `test_busca_primero_por_codi_qr_id`: con `numRef` de otro pedido, se paga el pedido dueño del QR.
- `test_qr_distinto_no_paga`: `numRef` coincide, pero el pedido guarda otro `codi_qr_id`; devuelve `False` y el pedido sigue `PENDIENTE`.
- `test_folio_y_ref_impredecible` (existente): cambia 12 por 7 dígitos.
- Configuración: con `PEY_API_KEY` y `VIGENCIA_SEGUNDOS=300`, importar `configuracion` lanza `RuntimeError` que menciona `360`. Sin llave, arranca.

- [ ] **Step 2: Ejecutar las pruebas nuevas.** Esperado: fallan por nombres o campos inexistentes.
- [ ] **Step 3: Implementar.** `num_ref = str(1_000_000 + secrets.randbelow(9_000_000))`. `monto` se toma de `amount` aunque valga 0, y de `monto` solo si `amount` no viene. Se conserva la lectura de avisos anidados en `data`. `grep` de `qr_url`, `sacar_url_del_qr` y `leer_datos_del_pago` para actualizar cada uso.
- [ ] **Step 4: Ejecutar la suite completa.** Esperado: OK, sin omitidas.
- [ ] **Step 5: Commit** `fix(pey): cumplir el contrato documentado de cobro y aviso`

---

### Task 3: Mostrar el QR y la hora local

**Files:**
- Modify: `enlace_perfecto/clients/whatsapp.py`, `enlace_perfecto/services/pedidos.py`, `backend.py`, `frontend/panel.html`, `frontend/panel.js`, `frontend/panel.css`
- Test: `tests/test_bloque9_pey.py`, `tests/test_bloque3_auth.py`, `tests/test_frontend.py`

**Interfaces:**
- Consumes: `qr_imagen` del resultado de `crear_orden_y_cobrar`; `tiene_qr`.
- Produces: `clients.whatsapp.enviar_imagen(telefono: str, png: bytes, pie_de_foto: str, **config) -> bool`. Sube a `POST /{phone_number_id}/media` (multipart, `messaging_product=whatsapp`, `type=image/png`) y envía `{"image": {"id": ..., "caption": ...}}`. `enviar_a_whatsapp(...) -> bool` indica si Meta lo aceptó.
- Produces: `GET /api/pedidos/<id>/qr` → `{"imagen": "<base64>"}`.
- Produces: `creado` y `pagado` como ISO 8601 con zona horaria, o `None`.

- [ ] **Step 1: Escribir las pruebas**
  - `test_enviar_imagen_sube_y_usa_id`: dos llamadas a `requests.post`; la segunda lleva `image.id == "media-1"` y ningún `link`; devuelve `True`.
  - `test_fallo_al_subir_avisa_por_texto`: si la subida responde 400 o hay `ConnectionError`, `avisar_cobro_al_cliente` envía un solo texto que contiene `No pudimos enviarte la imagen del QR. Pide al negocio que te la muestre.` El mismo texto se usa si no hay imagen.
  - `test_qr_permisos_y_estado`: 200 para un miembro; 401 sin token; 404 para un pedido de otro negocio, inexistente o sin imagen; 409 si el pedido no está `PENDIENTE` o ya venció.
  - `test_fechas_con_zona`: `datetime.fromisoformat(pedido["creado"]).tzinfo` no es `None`.
  - Frontend: `panel.js` contiene `/qr` y `panel.html` contiene `id="qrDialog"`.
- [ ] **Step 2: Ejecutarlas.** Esperado: fallan.
- [ ] **Step 3: Implementar.** En el panel, "Ver QR" aparece si `tiene_qr` y el pedido está pendiente; abre un `<dialog id="qrDialog">` nativo con imagen, texto alternativo, folio, monto y botón "Cerrar". El diálogo se cierra solo cuando una actualización muestra que el pedido ya no está pendiente. La hora usa `toLocaleTimeString("es-MX")`. Subir `?v=3` a `?v=4` en los recursos.
- [ ] **Step 4: Ejecutar la suite completa.** Esperado: OK.
- [ ] **Step 5: Commit** `feat(panel): mostrar el QR de cobro y la hora local`

---

### Task 4: Pagos en revisión

**Files:**
- Modify: `enlace_perfecto/services/pedidos.py`, `backend.py`, `frontend/panel.html`, `frontend/panel.js`, `frontend/panel.css`
- Test: `tests/test_bloque10_revision.py` (nuevo)

**Interfaces:**
- Consumes: `PagoEnRevision`, `marcar_como_pagado(..., codi_qr_id=None)`.
- Produces: `pedidos_service.listar_pagos_en_revision(db, negocio_id: int) -> list[dict]` con `id`, `folio`, `monto_esperado`, `monto_recibido` (nulo si es ilegible), `motivo`, `recibido` (ISO); máximo 100, el más reciente primero.
- Produces: `GET /api/negocios/<int:negocio_id>/pagos-en-revision`, para cualquier miembro activo; si no lo es, 403.

Orden de decisión en `marcar_como_pagado`:
1. Evento ya registrado en `webhook_eventos`, o transacción ya registrada en `transacciones`: se ignora.
2. Se busca el pedido y se bloquea la fila.
3. Cualquier rechazo deja el pago en revisión. Si ya existe uno con el mismo evento o transacción, no se duplica ni se vuelve a avisar.
4. Un pago correcto elimina, en la misma transacción de BD, el registro en revisión del mismo evento o transacción.

Se conservan los textos de motivo actuales que las pruebas existentes comprueban. El pedido vencido y su pago en revisión se guardan en un solo commit. El cliente se avisa después del commit.

- [ ] **Step 1: Escribir las pruebas.** Un caso por fila de la tabla de la sección 4 del diseño, comprobando estado del pedido, cantidad de registros en revisión y mensajes enviados:
  - `test_tardio`, `test_monto_distinto`, `test_monto_ilegible` (`"abc"`, `None`, `"NaN"`, `"Infinity"`: `monto is None`), `test_pedido_expirado_o_cancelado`
  - `test_segundo_pago_con_otra_transaccion` para `PAGADO`, `LISTO` y `ENTREGADO`
  - `test_misma_transaccion_otro_evento_se_ignora`: 0 registros en revisión
  - `test_referencia_desconocida`: `negocio_id is None`, 0 mensajes y `assertLogs` con `pago_sin_pedido` y sin la referencia completa
  - `test_mismo_aviso_dos_veces`: 1 registro y 1 mensaje
  - `test_reintento_correcto_limpia_revision`: monto 99 y luego 100 con el mismo evento; `PAGADO` y 0 registros
  - `test_listado_permisos`: `OWNER` y `WORKER` 200; otro negocio 403; nunca incluye los pagos sin negocio
  - Mensaje exacto: `Recibimos tu pago y el negocio lo está revisando.`
- [ ] **Step 2: Ejecutarlas.** Esperado: fallan.
- [ ] **Step 3: Implementar** el servicio, la ruta y la sección "Pagos en revisión" del panel, encima de "Pagados". Se carga junto con los pedidos y se oculta si está vacía.
- [ ] **Step 4: Ejecutar la suite completa.** Esperado: OK, incluidas las pruebas de reintento existentes.
- [ ] **Step 5: Commit** `feat(pagos): conservar en revisión los pagos que no cuadran`

---

### Task 5: Configuración del negocio

**Files:**
- Create: `enlace_perfecto/services/negocio.py`
- Modify: `backend.py`, `frontend/panel.html`, `frontend/panel.js`, `frontend/panel.css`, `.github/workflows/ci.yml` (agregar el módulo a `bandit`)
- Test: `tests/test_bloque11_configuracion.py` (nuevo), `tests/test_frontend.py`

**Interfaces:**
- Produces, en `services/negocio.py`: `class DatoInvalido(Exception)` y `class Conflicto(Exception)`, ambas con mensaje para el usuario; `leer_configuracion(db, negocio_id) -> dict`; `guardar_conexiones(session_factory, negocio_id, datos: dict) -> dict`; `guardar_producto(session_factory, negocio_id, datos: dict, producto_id: int | None = None) -> dict | None` (`None` = no existe en ese negocio).
- JSON de configuración: `{"productos": [{"id", "nombre", "sku", "precio": "25.00", "activo"}], "whatsapp_phone_number_id": str | null, "bank_account_id": str | null}`.
- Rutas: las cuatro de la sección 1 del diseño. Crear responde 201. `DatoInvalido` es 400 y `Conflicto` es 409.

`PUT` de producto recibe el objeto completo: `nombre`, `sku`, `precio` y `activo`. Los identificadores de conexión admiten de 1 a 64 letras, números, `_` o `-`.

- [ ] **Step 1: Escribir las pruebas**
  - `test_permisos`: las cuatro rutas responden 401 sin token y 403 a un `WORKER` y al dueño de otro negocio.
  - `test_crear_editar_desactivar`: 201, luego 200; el producto inactivo sigue en la configuración, pero `armar_lineas_desde_bd` ya no lo acepta.
  - `test_precios`: `"25"`, `"25.5"`, `"0.01"` y `"99999.99"` son válidos; `"0"`, `"-1"`, `"25.555"`, `"25,50"`, `"1e2"`, `"NaN"`, `"100000"`, `""`, `None`, `True` y `[]` responden 400.
  - `test_nombre_y_sku`: `" "` y 151 caracteres responden 400; SKU vacío se guarda como `None`; nombre o SKU repetido responde 409.
  - `test_producto_ajeno`: 404 y sin cambios.
  - `test_conexiones`: la cuenta queda `ACTIVE`; un identificador de otro negocio responde 409; vaciar el número lo deja en `None`; vaciar una cuenta existente responde 400.
  - Frontend: `panel.html` contiene `id="configuracion"` y `id="productoForm"`.
- [ ] **Step 2: Ejecutarlas.** Esperado: fallan.
- [ ] **Step 3: Implementar.** El precio se recibe como texto y se valida con `^\d{1,5}(\.\d{1,2})?$` antes de convertirlo a `Decimal`. En el panel, la sección solo se muestra a `OWNER`, se recarga al cambiar de negocio o guardar, y **no** con la actualización de cada 10 segundos, para no borrar lo que se está escribiendo.
- [ ] **Step 4: Ejecutar la suite completa.** Esperado: OK.
- [ ] **Step 5: Commit** `feat(panel): configurar productos y conexiones del negocio`

---

### Task 6: Comando de demo, entorno y documentación

**Files:**
- Create: `demo.py`
- Modify: `Dockerfile`, `docker-compose.yml`, `docker-compose.prod.yml`, `.env.example`, `.github/workflows/ci.yml`, `README.md`, `docs/deploy-gratuito.md`
- Test: `tests/test_bloque12_demo.py` (nuevo)

**Interfaces:**
- Consumes: `backend.crear_orden_y_cobrar`, `backend.avisar_cobro_al_cliente`, `backend.SessionLocal`, `Webhook.sign`.
- Produces: `demo.main(argv: list[str] | None = None) -> int`; `demo.aviso_firmado(pedido, *, monto=None, ref=None) -> tuple[bytes, dict]`.

Comandos: `pedido [--negocio ID] [--telefono N]` y `pago [--negocio ID] [--monto X] [--ref N]`.

- [ ] **Step 1: Escribir las pruebas**
  - `test_se_niega_en_produccion`: ambos comandos devuelven un código distinto de 0 y no tocan la BD.
  - `test_pago_exige_simulado`.
  - `test_aviso_firmado_es_aceptado`: enviado con el cliente de pruebas de Flask, el pedido pasa a `PAGADO`.
  - `test_monto_distinto_va_a_revision`.
  - `test_ref_desconocida`: con `--ref` se omite `codiQrId`, para que el aviso no encuentre el pedido.
  - `test_errores_claros`: sin negocio, sin productos activos, sin pedido pendiente y con dos negocios sin `--negocio`; código distinto de 0 y mensaje en stderr.
- [ ] **Step 2: Ejecutarlas.** Esperado: fallan.
- [ ] **Step 3: Implementar `demo.py`.** Cada pedido lleva una unidad de cada producto activo, con un máximo de tres productos. El aviso usa los campos planos documentados por Pey y se envía a `http://127.0.0.1:{PORT o 5000}/webhooks/pey`. El teléfono por defecto es `5210000000000`, un número no válido; solo se avisa por WhatsApp si se pasa `--telefono`. Con llaves reales, `pedido` avisa en pantalla que creará un cobro real.
- [ ] **Step 4: Ajustar Docker.** La imagen copia `demo.py`. El archivo local pasa `MODO_SIMULADO: ${MODO_SIMULADO:-false}` y trae por defecto un `PEY_WEBHOOK_SECRET` `whsec_...` válido, marcado como solo para desarrollo. El de producción fija `MODO_SIMULADO: "false"` y exige `PEY_WEBHOOK_SECRET` y `AUTH_TOKEN_SECRET` con `:?`, para que nunca herede los valores de desarrollo.
  Verificar: `docker compose config` funciona. Con los dos archivos y un `--env-file` vacío, la configuración falla por las variables requeridas.
- [ ] **Step 5: Actualizar la documentación.** README: rutas, configuración, comando, pagos en revisión, requisitos del cobro real y limitaciones corregidas. Runbook de Render: cuenta, API key y URL del webhook en el portal de Pey.
- [ ] **Step 6: Ejecutar la suite completa y `bandit`**, con los módulos del CI más `demo.py`. Esperado: OK y sin hallazgos nuevos.
- [ ] **Step 7: Commit** `feat(demo): comando local para simular pedidos y pagos`

---

### Task 7: Verificación de punta a punta

**Files:** solo correcciones de lo que falle, cada una con su prueba.

- [ ] **Step 1: Recorrido local.** Con BD vacía, migraciones y `MODO_SIMULADO=true`: registrar el negocio en el navegador, agregar dos productos, guardar conexiones, `demo.py pedido`, `demo.py pago`, y pasar el pedido a listo y entregado.
- [ ] **Step 2: Pago que no cuadra.** `demo.py pedido` y `demo.py pago --monto 1`: aparece en revisión y el pedido sigue pendiente.
- [ ] **Step 3: Revisar el panel** en ancho de escritorio y de celular, sin errores en consola. Escribir en el formulario de producto durante más de 10 segundos: el texto no se borra.
- [ ] **Step 4: QR.** Con una imagen PNG de prueba guardada en un pedido pendiente, "Ver QR" la muestra y el diálogo se cierra al pagarse.
- [ ] **Step 5: Cobro real, con el dueño del proyecto.** Requiere sus llaves. Producto de $0.01, pago con app bancaria, pedido en `PAGADO`. Si Pey responde algo distinto a su documentación, se corrige con una prueba. **Hasta completar este paso, la integración real se reporta como no verificada.**
