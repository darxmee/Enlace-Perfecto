**CURSOR HACKATÓN MÉXICO 2026**

**#Enlace-Perfecto** - De la conversación al cobro en un paso con un tablero en tiempo real.


Los pequeños negocios empiezan por WhatsApp, con poco volumen de venta y con miedo. Reciben un pedido, esperan que el pago se refleje en su banca o confían en el comprobamte de pago y comienzan a elaborarlo; esto toma demasiado timepo y llega a perder el control si las ventas suben, queda menos timepo para contestar los mensajes y esperar el pago. Debido a esto, muchos de los pedidos no proceden al pago por el flujo lento de atención. Los emprendedores se ven orillados a exponerse al fraude, cofiando en comprobantes que son facilmente aletarados.

**##Propuesta**
Una plataforma que enlace WhatsApp Bussines con el sistema de pagos CoDi para automatizar los cobros. Este sistema busca enlazar 2 grandes plataformas con un tablero que lleva un registro en tiempo real de los pedidos y los pagos correspondientes. Utilizando la función de catalogo de WhatsApp Bussines como base para proceder al pago, el cual se relizará con CoDi garantizando rapidez y seguridad, el sistema acompañará al cliente a traves de las plataformas ya mencionadas recolectando datos y reflejandolos de forma clara en el tablero del emprendedor que autoriza el inicio de elaboración solo tras validar el pago. Logrando asi, una comunicación clara con los clientes y garantizando seguridad, esto con varios controles que forman una barrera que protege tanto a los clientes como a los emprendedores. Reduciendo así el fraude y la descofianza de los clientes.

## Arquitectura y flujo de información

```mermaid
flowchart LR
PRUEBA CAMBIARRRRRRRRRRRRRRRRR
    A[Cliente: Catálogo WhatsApp Business] -->|1. Envía pedido y confirma| B[Backend / Webhook]
    B -->|2. Solicita cobro CoDi| C[API de pey / CoDi]
    C -->|3. Envía notificación de cobro| A
    A -->|4. Autoriza pago en su banca| C
    C -->|5. Webhook pago confirmado + monto| B
    B -->|6. Guarda orden y estado| D[(Base de datos ligera)]
    D -->|7. Actualiza en tiempo real| E[Tablero Web Emprendedor]
```
Flujo completo:

El cliente arma su carrito en el catálogo y lo envía. A tu webhook llega un mensaje con type: "order" y una lista product_items con product_retailer_id, quantity, item_price y currency.
Calcula el total con tus propios precios (no confíes en el precio del mensaje) y manda un resumen con botones interactivos "Confirmar / Cancelar".
Al confirmar, creas la orden PENDIENTE y llamas a pey para generar el cobro CoDi.
Envías el QR por WhatsApp como mensaje de imagen. Esto es posible porque el cliente te escribió primero y estás dentro de la ventana de 24 h, donde puedes mandar mensajes libres sin plantilla.
Llega el webhook de pey, validas firma, monto y estado, y marcas la orden como PAGADO.
Mandas por WhatsApp "Pago recibido, tu pedido está en preparación".

**##SEGURIDADe**

**#FUNCIONES ***

**#LLENADO DE DATOS**
como probarlo/instalarlo

## Despliegue gratuito para hackathon

Supabase (PostgreSQL) + Render (plan gratuito) + UptimeRobot cada 5 minutos:
ver [`docs/deploy-gratuito.md`](docs/deploy-gratuito.md).
