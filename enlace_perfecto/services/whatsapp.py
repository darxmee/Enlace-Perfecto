"""Orquestación de mensajes entrantes de WhatsApp.

Las dependencias (persistencia, carrito, cobro y envíos) se inyectan
desde `backend.py` para preservar compatibilidad con parches/tests.
"""

from ..utilidades import parse_id
from .carrito import MAX_FILAS_MENU
from .pedidos import CARRITO_USADO, MAX_TOTAL

PRODUCTO_NO_DISPONIBLE = "Ese producto ya no está disponible. Escribe hola para ver los demás."


def procesar_mensaje_interno(
    mensaje: dict,
    phone_number_id: str | None = None,
    *,
    session_factory,
    obtener_negocio_fn,
    armar_lineas_fn,
    guardar_carrito_fn,
    leer_carrito_fn,
    cancelar_carrito_fn,
    revalidar_lineas_fn,
    crear_orden_fn,
    avisar_cobro_fn,
    enviar_texto_fn,
    enviar_botones_fn,
    enviar_lista_fn,
    productos_menu_fn,
    producto_disponible_fn,
    sumar_al_carrito_fn,
    pagar_simulado_fn,
    texto_resumen_fn,
    max_items: int,
):
    def pedir_confirmacion(lineas, total, *, desde_menu=False):
        if total > MAX_TOTAL:
            enviar_texto_fn(telefono, "Tu pedido es demasiado grande. Reduce la cantidad de productos e intenta de nuevo.")
            return
        token_carrito = guardar_carrito_fn(negocio_id, telefono, lineas, total)
        botones = [(f"confirmar:{token_carrito}", "Confirmar")]
        if desde_menu:
            botones.append(("agregar:", "Agregar otro"))
        botones.append((f"cancelar:{token_carrito}", "Cancelar"))
        texto = "Este es tu pedido:\n\n" + texto_resumen_fn(lineas, total) + "\n\n¿Lo confirmas?"
        enviar_botones_fn(telefono, texto, botones)

    def enviar_menu():
        productos = productos_menu_fn(negocio_id)
        if not productos:
            enviar_texto_fn(telefono, "¡Hola! Por ahora no tenemos productos disponibles.")
            return
        enviar_lista_fn(
            telefono,
            "¡Hola! ¿Qué te gustaría pedir?",
            "Ver productos",
            [(f"producto:{id_}", nombre, f"${precio:.2f}") for id_, nombre, precio in productos],
        )

    telefono = mensaje.get("from")
    tipo = mensaje.get("type")

    with session_factory() as db:
        negocio = obtener_negocio_fn(db, phone_number_id)
        negocio_id = negocio.id if negocio is not None else None

    if negocio_id is None:
        if telefono:
            enviar_texto_fn(telefono, "Por el momento no hay un negocio activo configurado.")
        return

    if tipo == "order":
        orden = mensaje.get("order") if isinstance(mensaje.get("order"), dict) else {}
        productos = orden.get("product_items")
        if not isinstance(productos, list):
            productos = []
        if len(productos) > max_items:
            enviar_texto_fn(telefono, "Tu pedido es demasiado grande. Reduce la cantidad de productos e intenta de nuevo.")
            return
        items = [
            {"sku": p.get("product_retailer_id"), "cantidad": p.get("quantity")}
            for p in productos
            if isinstance(p, dict)
        ]
        with session_factory() as db:
            lineas, total, _ = armar_lineas_fn(db, negocio_id, items)

        if not lineas:
            enviar_texto_fn(telefono, "No pude reconocer los productos de tu pedido. Intenta de nuevo desde el catálogo.")
            return
        if not telefono:
            return
        pedir_confirmacion(lineas, total)
        return

    if tipo == "interactive":
        interactivo = mensaje.get("interactive", {})
        respuesta = interactivo.get("button_reply") or interactivo.get("list_reply") or {}
        id_boton = respuesta.get("id")
        accion, _, token_boton = (
            id_boton.partition(":") if isinstance(id_boton, str) else ("", "", "")
        )
        if accion == "cancelar":
            estado_cancelacion = cancelar_carrito_fn(negocio_id, telefono, token_boton)
            if estado_cancelacion == "ok":
                enviar_texto_fn(telefono, "Pedido cancelado. Cuando quieras, escribe hola para pedir de nuevo.")
            elif estado_cancelacion == "expirado":
                enviar_texto_fn(telefono, "Tu pedido por confirmar ya expiró. Escribe hola para empezar de nuevo.")
            else:
                enviar_texto_fn(telefono, "No encuentro un pedido por cancelar. Escribe hola para empezar.")

        elif accion == "agregar":
            enviar_menu()

        elif accion == "producto":
            producto_id = parse_id(token_boton)
            producto = producto_id and producto_disponible_fn(negocio_id, producto_id)
            if not producto:
                enviar_texto_fn(telefono, PRODUCTO_NO_DISPONIBLE)
                return
            enviar_lista_fn(
                telefono,
                f"{producto.nombre}: ¿cuántos quieres?",
                "Elegir cantidad",
                [
                    (f"cantidad:{producto_id}:{n}", str(n), f"${producto.precio * n:.2f}")
                    for n in range(1, MAX_FILAS_MENU + 1)
                ],
            )

        elif accion == "cantidad":
            producto_id, cantidad = map(parse_id, token_boton.partition(":")[::2])
            carrito = (
                producto_id
                and cantidad
                and cantidad <= MAX_FILAS_MENU
                and sumar_al_carrito_fn(negocio_id, telefono, producto_id, cantidad)
            )
            if not carrito:
                enviar_texto_fn(telefono, PRODUCTO_NO_DISPONIBLE)
                return
            pedir_confirmacion(*carrito, desde_menu=True)

        elif accion == "pagar":
            pedido_id = parse_id(token_boton)
            if not (pedido_id and pagar_simulado_fn(negocio_id, telefono, pedido_id)):
                enviar_texto_fn(telefono, "Este pedido ya no está pendiente de pago.")

        elif accion == "confirmar":
            estado_carrito, lineas_carrito, total_carrito = leer_carrito_fn(
                negocio_id, telefono, token_boton
            )
            if estado_carrito == "expirado":
                enviar_texto_fn(telefono, "Tu pedido por confirmar ya expiró. Escribe hola para empezar de nuevo.")
                return
            if estado_carrito != "ok":
                enviar_texto_fn(telefono, "No encuentro un pedido por confirmar. Escribe hola para empezar.")
                return

            with session_factory() as db:
                validadas = revalidar_lineas_fn(db, negocio_id, lineas_carrito)
            if validadas is None:
                enviar_texto_fn(telefono, "Algunos productos o precios cambiaron. Escribe hola y arma tu pedido de nuevo para ver el total actualizado.")
                return
            lineas_carrito, total_carrito = validadas

            pedido_dict, respuesta_pey, motivo = crear_orden_fn(
                negocio_id=negocio_id,
                telefono=telefono,
                lineas=lineas_carrito,
                total=total_carrito,
                carrito_token=token_boton,
            )
            if motivo == CARRITO_USADO:
                enviar_texto_fn(telefono, "No encuentro un pedido por confirmar. Escribe hola para empezar.")
            elif isinstance(respuesta_pey, dict) and respuesta_pey.get("error_transitorio"):
                enviar_texto_fn(telefono, "Recibimos tu pedido y estamos verificando tu cobro. No realices ningún pago todavía; te avisaremos en cuanto esté confirmado.")
            elif respuesta_pey is None or pedido_dict is None:
                enviar_texto_fn(telefono, "No pudimos generar tu cobro en este momento. Intenta de nuevo en unos minutos.")
            else:
                avisar_cobro_fn(pedido_dict)
        return

    enviar_menu()
