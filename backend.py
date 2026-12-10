#  CÓMO LEER ESTE ARCHIVO (va de arriba hacia abajo):
#    1. CONFIGURACIÓN      -> lee tus claves del archivo .env
#    2. CATÁLOGO Y MEMORIA -> tus productos con precios y dónde guardamos los pedidos
#    3. WHATSAPP (enviar)  -> funciones para mandar mensajes al cliente
#    4. PEY / CoDi         -> función para pedir el cobro
#    5. LÓGICA DE PEDIDOS  -> crear pedido, marcarlo como pagado, expirarlo
#    6. RUTAS              -> las "puertas" que otros sistemas tocan (Meta, pey, tablero)
#    7. SIMULACIÓN         -> rutas para probar la demo sin depender de internet/Meta/pey
# =====================================================================

import hashlib #hashes criptográficos
import hmac #comprueba firmas cripto
import json #Lee y genera json
import os #Accede a variables del sistema
import threading
import time #Gestionar taresas y sincronizar 
from datetime import datetime #Para trabajar con fechas y horas

import requests #Hacer peticiones a servidores externos |PEY, WhatsApp|
from dotenv import load_dotenv #Leer variables de .env

#Flask crea el entorno we
#Standarwehooks verifica firmas de webhooks 
from flask import Flask, jsonify, request 
from standardwebhooks import Webhook

#Cargar el env con las llaves
load_dotenv()

app = Flask(__name__)




# env de PEY
PEY_API_KEY = os.getenv("PEY_API_KEY", "")
PEY_WEBHOOK_SECRET = os.getenv("PEY_WEBHOOK_SECRET", "")
PEY_URL_COBRO = os.getenv("PEY_URL_COBRO", "https://api.pey.mx/codi/qr")

# env de META
WHATSAPP_TOKEN = os.getenv("WHATSAPP_TOKEN", "")                      # para ENVIAR mensajes
WHATSAPP_PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "")  # el "id" de tu número
WHATSAPP_VERIFY_TOKEN = os.getenv("WHATSAPP_VERIFY_TOKEN", "")        # contraseña que tú inventas
WHATSAPP_APP_SECRET = os.getenv("WHATSAPP_APP_SECRET", "")            # para verificar firma de Meta
WHATSAPP_VERSION_API = os.getenv("WHATSAPP_VERSION_API", "v21.0")     # revisa la versión vigente

# --- Comportamiento de la demo ---
# Si es "true": no llama a pey de verdad y se habilitan las rutas /simulate/...
# Ponlo en "false" cuando quieras usar pey real.
MODO_SIMULADO = os.getenv("MODO_SIMULADO", "true").lower() == "true"

# Cuántos segundos dura un cobro antes de expirar (600 = 10 minutos)
VIGENCIA_SEGUNDOS = int(os.getenv("VIGENCIA_SEGUNDOS", "600"))


# =====================================================================
# 2. CATÁLOGO Y MEMORIA
# =====================================================================

# Estos son los estados posibles de un pedido
ESTADO_PENDIENTE = "PENDIENTE"   # creado, esperando el pago
ESTADO_PAGADO = "PAGADO"         # pey confirmó el pago -> listo para elaborarse
ESTADO_EXPIRADA = "EXPIRADA"     # se acabó el tiempo sin pagar
ESTADO_CANCELADA = "CANCELADA"   # no se pudo generar el cobro

# TUS productos y TUS precios. La llave (ej. "CAFE-001") debe ser IGUAL al
# "ID de contenido" (retailer_id) que pongas en el catálogo de WhatsApp.
# Los precios se toman de AQUÍ, nunca del mensaje del cliente (así nadie puede
# alterar un precio).
CATALOGO = {
    "CAFE-001": {"nombre": "Café americano", "precio": 35.00},
    "CAFE-002": {"nombre": "Latte", "precio": 55.00},
    "PAN-001": {"nombre": "Concha", "precio": 20.00},
}

# "Memoria" del programa. OJO: si reinicias el programa, se borra todo.
# (Para la demo basta. Después se puede cambiar por una base de datos.)
pedidos = {}                  # folio -> datos del pedido
carritos_por_confirmar = {}   # teléfono -> carrito que espera "Confirmar"
mensajes_ya_vistos = set()    # ids de mensajes ya atendidos (Meta a veces repite)
contador = {"pedidos": 0}     # para numerar los pedidos: EP-0001, EP-0002...

# Un "candado": evita que dos peticiones simultáneas cambien el mismo pedido
# al mismo tiempo y se hagan bolas.
candado = threading.Lock()


# =====================================================================
# 3. WHATSAPP: ENVIAR MENSAJES
# =====================================================================

def enviar_a_whatsapp(cuerpo):
    """Manda cualquier mensaje a WhatsApp usando la API de Meta.
    Si no hay token configurado, solo lo imprime en la terminal (modo prueba)."""
    cuerpo["messaging_product"] = "whatsapp"

    if not WHATSAPP_TOKEN or not WHATSAPP_PHONE_NUMBER_ID:
        print("[WHATSAPP SIMULADO] ->", json.dumps(cuerpo, ensure_ascii=False))
        return

    url = f"https://graph.facebook.com/{WHATSAPP_VERSION_API}/{WHATSAPP_PHONE_NUMBER_ID}/messages"
    cabeceras = {"Authorization": f"Bearer {WHATSAPP_TOKEN}"}
    try:
        respuesta = requests.post(url, headers=cabeceras, json=cuerpo, timeout=10)
        if respuesta.status_code >= 400:
            print("[ERROR WHATSAPP]", respuesta.status_code, respuesta.text)
    except requests.RequestException as error:
        print("[ERROR WHATSAPP] No se pudo conectar:", error)


def enviar_texto(telefono, texto):
    """Mensaje de texto simple."""
    enviar_a_whatsapp({
        "to": telefono,
        "type": "text",
        "text": {"body": texto},
    })


def enviar_botones(telefono, texto, botones):
    """Mensaje con botones. 'botones' es una lista de (id, titulo).
    El título puede tener máximo 20 caracteres."""
    enviar_a_whatsapp({
        "to": telefono,
        "type": "interactive",
        "interactive": {
            "type": "button",
            "body": {"text": texto},
            "action": {
                "buttons": [
                    {"type": "reply", "reply": {"id": id_boton, "title": titulo}}
                    for id_boton, titulo in botones
                ]
            },
        },
    })


def enviar_imagen(telefono, url_imagen, pie_de_foto):
    """Manda una imagen (por ejemplo, el QR de CoDi) desde una URL pública."""
    enviar_a_whatsapp({
        "to": telefono,
        "type": "image",
        "image": {"link": url_imagen, "caption": pie_de_foto},
    })


def firma_whatsapp_valida(cuerpo_crudo, firma_recibida):
    """Comprueba que el mensaje realmente viene de Meta.
    Meta firma cada mensaje con tu APP SECRET. Nosotros hacemos la misma cuenta
    y comparamos: si no coinciden, alguien está fingiendo ser Meta."""
    if not WHATSAPP_APP_SECRET or not firma_recibida:
        return False
    esperada = "sha256=" + hmac.new(
        WHATSAPP_APP_SECRET.encode(), cuerpo_crudo, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(esperada, firma_recibida)


# =====================================================================
# 4. PEY / CoDi: PEDIR EL COBRO
# =====================================================================

def pedir_cobro_codi(pedido):
    """Le pide a pey que genere un cobro CoDi para este pedido.
    Devuelve un diccionario con la respuesta, o None si algo falló."""

    # En modo simulado no se llama a pey; se finge que todo salió bien.
    if MODO_SIMULADO or not PEY_API_KEY:
        return {"simulado": True}

    datos = {
        "amount": pedido["total"],               # monto exacto
        "concept": f"Pedido {pedido['folio']}",  # lo que ve el cliente
        "numRef": pedido["num_ref"],             # referencia única (la clave anti-fraude)
        "expiration": VIGENCIA_SEGUNDOS,         # vigencia corta
    }
    # REVISAR en docs.pey.mx: cómo se manda la API key (aquí se asume "Bearer").
    cabeceras = {"Authorization": f"Bearer {PEY_API_KEY}"}
    try:
        respuesta = requests.post(PEY_URL_COBRO, headers=cabeceras, json=datos, timeout=15)
        respuesta.raise_for_status()
        return respuesta.json()
    except (requests.RequestException, ValueError) as error:
        print("[ERROR PEY] No se pudo crear el cobro:", error)
        return None


def sacar_url_del_qr(respuesta_pey):
    """Busca en la respuesta de pey la dirección de la imagen del QR.
    REVISAR en docs.pey.mx: cómo se llama ese campo. Aquí probamos nombres comunes;
    cuando sepas el nombre exacto, deja solo ese."""
    for nombre in ("qr_url", "qrUrl", "qr", "imageUrl", "url"):
        valor = respuesta_pey.get(nombre)
        if isinstance(valor, str) and valor.startswith("http"):
            return valor
    return None


# =====================================================================
# 5. LÓGICA DE PEDIDOS
# =====================================================================

def armar_lineas(items):
    """Recibe una lista como [{"sku": "CAFE-001", "cantidad": 2}] y calcula
    el total usando NUESTROS precios.
    Devuelve: (lineas, total, productos_desconocidos)"""
    lineas = []
    desconocidos = []
    total = 0.0

    for item in items:
        sku = item.get("sku")
        try:
            cantidad = int(item.get("cantidad", 0))
        except (TypeError, ValueError):
            cantidad = 0

        producto = CATALOGO.get(sku)
        if producto is None or cantidad <= 0:
            desconocidos.append(sku)
            continue

        subtotal = round(producto["precio"] * cantidad, 2)
        lineas.append({
            "sku": sku,
            "nombre": producto["nombre"],
            "cantidad": cantidad,
            "precio_unitario": producto["precio"],
            "subtotal": subtotal,
        })
        total += subtotal

    return lineas, round(total, 2), desconocidos


def texto_resumen(lineas, total):
    """Convierte las líneas del pedido en un texto bonito para WhatsApp."""
    renglones = [f"• {l['cantidad']} x {l['nombre']} — ${l['subtotal']:.2f}" for l in lineas]
    return "\n".join(renglones) + f"\n\n*Total: ${total:.2f} MXN*"


def crear_orden_y_cobrar(telefono, lineas, total):
    """Registra el pedido como PENDIENTE y le pide el cobro a pey.
    Devuelve: (pedido, respuesta_pey). Si falló el cobro, respuesta_pey es None."""

    ahora = time.time()
    with candado:
        contador["pedidos"] += 1
        numero = contador["pedidos"]
        folio = f"EP-{numero:04d}"           # folio visible: EP-0001
        num_ref = str(1000000 + numero)      # referencia única para pey
        # REVISAR en docs.pey.mx: formato permitido de numRef (CoDi suele usar números).

        pedido = {
            "folio": folio,
            "num_ref": num_ref,
            "telefono": telefono,
            "lineas": lineas,
            "total": total,
            "estado": ESTADO_PENDIENTE,
            "creado_en": ahora,
            "expira_en": ahora + VIGENCIA_SEGUNDOS,
            "pagado_en": None,
            "qr_url": None,
        }
        pedidos[folio] = pedido

    respuesta_pey = pedir_cobro_codi(pedido)

    if respuesta_pey is None:
        pedido["estado"] = ESTADO_CANCELADA
        return pedido, None

    pedido["qr_url"] = sacar_url_del_qr(respuesta_pey)
    return pedido, respuesta_pey


def avisar_cobro_al_cliente(pedido):
    """Le manda al cliente por WhatsApp su cobro (con el QR si lo tenemos)."""
    minutos = VIGENCIA_SEGUNDOS // 60
    mensaje = (
        f"Pedido *{pedido['folio']}* creado.\n"
        f"Total: ${pedido['total']:.2f} MXN.\n"
        f"Tienes {minutos} minutos para pagar con CoDi desde tu app bancaria."
    )
    if pedido["qr_url"]:
        enviar_imagen(pedido["telefono"], pedido["qr_url"], mensaje)
    else:
        enviar_texto(pedido["telefono"], mensaje + "\nRevisa la notificación CoDi en tu banca móvil.")


def marcar_como_pagado(num_ref, monto):
    """ÚNICA función que puede cambiar un pedido a PAGADO.
    Solo la llama el webhook verificado de pey (o la simulación en modo demo).
    Devuelve: (True/False, motivo)"""

    with candado:
        pedido = next((p for p in pedidos.values() if p["num_ref"] == num_ref), None)

        if pedido is None:
            return False, "no existe un pedido con esa referencia"

        if pedido["estado"] != ESTADO_PENDIENTE:
            return False, f"el pedido ya estaba {pedido['estado']} (se ignora pago repetido)"

        if time.time() > pedido["expira_en"]:
            pedido["estado"] = ESTADO_EXPIRADA
            # Ojo: si el dinero sí llegó, en producción habría que devolverlo.
            return False, "el pago llegó después de la vigencia"

        try:
            monto_pagado = round(float(monto), 2)
        except (TypeError, ValueError):
            return False, "el monto del aviso no es válido"

        if monto_pagado != pedido["total"]:
            return False, f"monto distinto (pagó {monto_pagado}, el pedido es {pedido['total']})"

        pedido["estado"] = ESTADO_PAGADO
        pedido["pagado_en"] = time.time()
        telefono = pedido["telefono"]
        folio = pedido["folio"]

    # Fuera del candado, avisamos al cliente
    enviar_texto(telefono, f"✅ Pago recibido. Tu pedido {folio} ya está en preparación.")
    return True, "ok"


def revisar_expiraciones():
    """Marca como EXPIRADA todo pedido PENDIENTE al que se le acabó el tiempo."""
    expirados = []
    ahora = time.time()
    with candado:
        for pedido in pedidos.values():
            if pedido["estado"] == ESTADO_PENDIENTE and ahora > pedido["expira_en"]:
                pedido["estado"] = ESTADO_EXPIRADA
                expirados.append((pedido["telefono"], pedido["folio"]))

    for telefono, folio in expirados:
        enviar_texto(telefono, f"⌛ El cobro del pedido {folio} expiró. Si aún lo quieres, envía tu pedido de nuevo.")


def pedido_para_tablero(pedido):
    """Prepara los datos de un pedido en el formato que usará el tablero."""
    def hora(marca):
        return datetime.fromtimestamp(marca).strftime("%H:%M:%S") if marca else None

    return {
        "folio": pedido["folio"],
        "telefono": pedido["telefono"],
        "estado": pedido["estado"],
        "total": pedido["total"],
        "productos": [f"{l['cantidad']} x {l['nombre']}" for l in pedido["lineas"]],
        "creado": hora(pedido["creado_en"]),
        "pagado": hora(pedido["pagado_en"]),
        "segundos_restantes": max(0, int(pedido["expira_en"] - time.time()))
        if pedido["estado"] == ESTADO_PENDIENTE else 0,
    }


# =====================================================================
# 6. RUTAS (las "puertas" de entrada del servidor)
# =====================================================================

@app.route("/")
def inicio():
    """Solo para comprobar que el servidor está vivo."""
    return jsonify(app="Enlace Perfecto", modo_simulado=MODO_SIMULADO, estado="funcionando")


# ---------- 6.1 WhatsApp: verificación (Meta la llama UNA vez al configurar) ----------

@app.route("/webhooks/whatsapp", methods=["GET"])
def verificar_whatsapp():
    modo = request.args.get("hub.mode")
    token = request.args.get("hub.verify_token")
    reto = request.args.get("hub.challenge")

    if modo == "subscribe" and WHATSAPP_VERIFY_TOKEN and token == WHATSAPP_VERIFY_TOKEN:
        return reto, 200       # Meta espera que le devolvamos su "reto"
    return "Token de verificación incorrecto", 403


# ---------- 6.2 WhatsApp: aquí llegan los mensajes de los clientes ----------

@app.route("/webhooks/whatsapp", methods=["POST"])
def recibir_whatsapp():
    cuerpo_crudo = request.get_data()   # el cuerpo EXACTO, necesario para verificar la firma

    if not firma_whatsapp_valida(cuerpo_crudo, request.headers.get("X-Hub-Signature-256")):
        return "Firma inválida", 401

    try:
        datos = json.loads(cuerpo_crudo)
    except ValueError:
        return "JSON inválido", 400

    # Meta anida los mensajes: entry -> changes -> value -> messages
    for entrada in datos.get("entry", []):
        for cambio in entrada.get("changes", []):
            valor = cambio.get("value", {})
            for mensaje in valor.get("messages", []):
                procesar_mensaje_whatsapp(mensaje)

    return "OK", 200    # siempre contestamos rápido 200 para que Meta no reintente


def procesar_mensaje_whatsapp(mensaje):
    """Decide qué hacer según el tipo de mensaje que mandó el cliente."""
    id_mensaje = mensaje.get("id")
    if id_mensaje in mensajes_ya_vistos:
        return                          # ya lo atendimos antes
    mensajes_ya_vistos.add(id_mensaje)

    telefono = mensaje.get("from")
    tipo = mensaje.get("type")

    # --- Caso A: el cliente envió su carrito del catálogo ---
    if tipo == "order":
        productos = mensaje.get("order", {}).get("product_items", [])
        items = [
            {"sku": p.get("product_retailer_id"), "cantidad": p.get("quantity")}
            for p in productos
        ]
        lineas, total, desconocidos = armar_lineas(items)

        if not lineas:
            enviar_texto(telefono, "No pude reconocer los productos de tu pedido. Intenta de nuevo desde el catálogo.")
            return

        carritos_por_confirmar[telefono] = {"lineas": lineas, "total": total}
        texto = "Este es tu pedido:\n\n" + texto_resumen(lineas, total) + "\n\n¿Lo confirmas?"
        enviar_botones(telefono, texto, [("confirmar", "Confirmar"), ("cancelar", "Cancelar")])
        return

    # --- Caso B: el cliente tocó un botón (Confirmar / Cancelar) ---
    if tipo == "interactive":
        id_boton = mensaje.get("interactive", {}).get("button_reply", {}).get("id")

        if id_boton == "cancelar":
            carritos_por_confirmar.pop(telefono, None)
            enviar_texto(telefono, "Pedido cancelado. Cuando quieras, envía uno nuevo desde el catálogo.")

        elif id_boton == "confirmar":
            carrito = carritos_por_confirmar.pop(telefono, None)
            if carrito is None:
                enviar_texto(telefono, "No encuentro un pedido por confirmar. Envíalo desde el catálogo.")
                return
            pedido, respuesta_pey = crear_orden_y_cobrar(telefono, carrito["lineas"], carrito["total"])
            if respuesta_pey is None:
                enviar_texto(telefono, "No pudimos generar tu cobro en este momento. Intenta de nuevo en unos minutos.")
            else:
                avisar_cobro_al_cliente(pedido)
        return

    # --- Caso C: cualquier otro mensaje (texto, fotos, etc.) ---
    enviar_texto(telefono, "¡Hola! Para pedir, abre nuestro catálogo, arma tu carrito y envíalo por aquí.")


# ---------- 6.3 pey: aquí llega el aviso oficial de que SÍ se pagó ----------

@app.route("/webhooks/pey", methods=["POST"])
def recibir_webhook_pey():
    cuerpo_crudo = request.get_data()

    if not PEY_WEBHOOK_SECRET:
        return "Falta PEY_WEBHOOK_SECRET en el .env", 500

    # Verificación criptográfica con Standard Webhooks.
    # Si la firma no es válida, rechazamos: puede ser un aviso falso.
    cabeceras = {llave.lower(): valor for llave, valor in request.headers.items()}
    try:
        Webhook(PEY_WEBHOOK_SECRET).verify(cuerpo_crudo, cabeceras)
    except Exception:
        return "Firma inválida", 401

    evento = json.loads(cuerpo_crudo)
    tipo_evento = evento.get("type") or evento.get("event")

    if tipo_evento != "codi.qr.payment_received":
        return "Evento ignorado", 200

    num_ref, monto = leer_datos_del_pago(evento)
    pagado, motivo = marcar_como_pagado(num_ref, monto)
    print(f"[PEY] numRef={num_ref} monto={monto} -> {'PAGADO' if pagado else 'RECHAZADO'}: {motivo}")

    # Contestamos 200 aunque lo hayamos rechazado por reglas de negocio,
    # para que pey no siga reintentando el mismo aviso.
    return "OK", 200


def leer_datos_del_pago(evento):
    """Saca la referencia y el monto del aviso de pey.
    REVISAR en docs.pey.mx: nombres exactos de los campos del evento
    'codi.qr.payment_received'. Si son distintos, solo se cambia esta función."""
    datos = evento.get("data", evento)
    num_ref = str(datos.get("numRef") or datos.get("num_ref") or "")
    monto = datos.get("amount") or datos.get("monto")
    return num_ref, monto


# ---------- 6.4 Crear una orden directamente (sin pasar por WhatsApp) ----------

@app.route("/api/orders", methods=["POST"])
def api_crear_orden():
    """Ejemplo de cuerpo: {"telefono": "5219991234567",
                           "items": [{"sku": "CAFE-001", "cantidad": 2}]}"""
    datos = request.get_json(silent=True) or {}
    telefono = datos.get("telefono")
    lineas, total, desconocidos = armar_lineas(datos.get("items", []))

    if not telefono or not lineas:
        return jsonify(error="Falta telefono o productos válidos", desconocidos=desconocidos), 400

    pedido, respuesta_pey = crear_orden_y_cobrar(telefono, lineas, total)
    if respuesta_pey is None:
        return jsonify(error="No se pudo crear el cobro en pey"), 502

    avisar_cobro_al_cliente(pedido)
    return jsonify(pedido_para_tablero(pedido)), 201


# ---------- 6.5 Datos para el tablero en tiempo real ----------

@app.route("/api/pedidos", methods=["GET"])
def api_listar_pedidos():
    """El tablero (Bootstrap) llamará a esta ruta cada pocos segundos."""
    revisar_expiraciones()
    lista = [pedido_para_tablero(p) for p in pedidos.values()]
    lista.sort(key=lambda p: p["folio"], reverse=True)    # los más nuevos arriba
    return jsonify(lista)


# =====================================================================
# 7. SIMULACIÓN (solo funciona con MODO_SIMULADO=true)
#    Sirven para ensayar la demo sin Meta, sin pey y sin internet.
#    IMPORTANTE: en la presentación, avisa que esta ruta es solo de ensayo.
#    En producción, el ÚNICO camino a PAGADO es el webhook firmado de pey.
# =====================================================================

@app.route("/simulate/whatsapp-order", methods=["POST"])
def simular_pedido_whatsapp():
    """Finge que un cliente envió su carrito (y opcionalmente confirma).
    Ejemplo de cuerpo:
      {"telefono": "5219990000000",
       "items": [{"product_retailer_id": "CAFE-001", "quantity": 2}],
       "confirmar": true}"""
    if not MODO_SIMULADO:
        return jsonify(error="Simulación desactivada"), 403

    datos = request.get_json(silent=True) or {}
    telefono = datos.get("telefono", "5219990000000")

    mensaje_pedido = {
        "id": f"sim-{time.time()}",
        "from": telefono,
        "type": "order",
        "order": {"product_items": datos.get("items", [])},
    }
    procesar_mensaje_whatsapp(mensaje_pedido)

    if datos.get("confirmar"):
        mensaje_boton = {
            "id": f"sim-{time.time()}-b",
            "from": telefono,
            "type": "interactive",
            "interactive": {"type": "button_reply", "button_reply": {"id": "confirmar"}},
        }
        procesar_mensaje_whatsapp(mensaje_boton)

    mios = [pedido_para_tablero(p) for p in pedidos.values() if p["telefono"] == telefono]
    return jsonify(pedidos=mios)


@app.route("/simulate/pago/<folio>", methods=["POST"])
def simular_pago(folio):
    """Finge que pey avisó que el pedido se pagó (con el monto exacto)."""
    if not MODO_SIMULADO:
        return jsonify(error="Simulación desactivada"), 403

    pedido = pedidos.get(folio)
    if pedido is None:
        return jsonify(error="Folio no encontrado"), 404

    pagado, motivo = marcar_como_pagado(pedido["num_ref"], pedido["total"])
    return jsonify(pagado=pagado, motivo=motivo, pedido=pedido_para_tablero(pedido))


# =====================================================================
# ARRANQUE DEL SERVIDOR
# =====================================================================

if __name__ == "__main__":
    print("=" * 60)
    print(" Enlace Perfecto - servidor iniciando")
    print(f" Modo simulado : {MODO_SIMULADO}")
    print(f" PEY_API_KEY   : {'configurada' if PEY_API_KEY else 'FALTA'}")
    print(f" PEY_WEBHOOK_SECRET : {'configurado' if PEY_WEBHOOK_SECRET else 'FALTA'}")
    print(f" WhatsApp token: {'configurado' if WHATSAPP_TOKEN else 'FALTA (se imprimirán los mensajes)'}")
    print("=" * 60)
    # debug=True recarga el servidor al guardar cambios. Apágalo al final.
    app.run(host="0.0.0.0", port=5000, debug=False)
