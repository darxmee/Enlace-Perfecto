"""Orquestación de mensajes entrantes de WhatsApp.

Las dependencias (persistencia, carrito, cobro y envíos) se inyectan
desde `backend.py` para preservar compatibilidad con parches/tests.
"""

from .pedidos import CARRITO_USADO, MAX_TOTAL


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
    texto_resumen_fn,
    max_items: int,
):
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
        if total > MAX_TOTAL:
            enviar_texto_fn(telefono, "Tu pedido es demasiado grande. Reduce la cantidad de productos e intenta de nuevo.")
            return

        token_carrito = guardar_carrito_fn(negocio_id, telefono, lineas, total)
        texto = "Este es tu pedido:\n\n" + texto_resumen_fn(lineas, total) + "\n\n¿Lo confirmas?"
        enviar_botones_fn(telefono, texto, [
            (f"confirmar:{token_carrito}", "Confirmar"),
            (f"cancelar:{token_carrito}", "Cancelar"),
        ])
        return

    if tipo == "interactive":
        id_boton = mensaje.get("interactive", {}).get("button_reply", {}).get("id")
        accion, _, token_boton = (
            id_boton.partition(":") if isinstance(id_boton, str) else ("", "", "")
        )
        if accion == "cancelar":
            estado_cancelacion = cancelar_carrito_fn(negocio_id, telefono, token_boton)
            if estado_cancelacion == "ok":
                enviar_texto_fn(telefono, "Pedido cancelado. Cuando quieras, envía uno nuevo desde el catálogo.")
            elif estado_cancelacion == "expirado":
                enviar_texto_fn(telefono, "Tu pedido por confirmar ya expiró. Envía uno nuevo desde el catálogo.")
            else:
                enviar_texto_fn(telefono, "No encuentro un pedido por cancelar. Envíalo desde el catálogo.")

        elif accion == "confirmar":
            estado_carrito, lineas_carrito, total_carrito = leer_carrito_fn(
                negocio_id, telefono, token_boton
            )
            if estado_carrito == "expirado":
                enviar_texto_fn(telefono, "Tu pedido por confirmar ya expiró. Envía uno nuevo desde el catálogo.")
                return
            if estado_carrito != "ok":
                enviar_texto_fn(telefono, "No encuentro un pedido por confirmar. Envíalo desde el catálogo.")
                return

            with session_factory() as db:
                validadas = revalidar_lineas_fn(db, negocio_id, lineas_carrito)
            if validadas is None:
                enviar_texto_fn(telefono, "Algunos productos o precios cambiaron. Envía tu pedido de nuevo desde el catálogo para revisar el total actualizado.")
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
                enviar_texto_fn(telefono, "No encuentro un pedido por confirmar. Envíalo desde el catálogo.")
            elif isinstance(respuesta_pey, dict) and respuesta_pey.get("error_transitorio"):
                enviar_texto_fn(telefono, "Recibimos tu pedido y estamos verificando tu cobro. No realices ningún pago todavía; te avisaremos en cuanto esté confirmado.")
            elif respuesta_pey is None or pedido_dict is None:
                enviar_texto_fn(telefono, "No pudimos generar tu cobro en este momento. Intenta de nuevo en unos minutos.")
            else:
                avisar_cobro_fn(pedido_dict)
        return

    enviar_texto_fn(telefono, "¡Hola! Para pedir, abre nuestro catálogo, arma tu carrito y envíalo por aquí.")
