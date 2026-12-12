const pasos = {
  cliente: [
    {
      icon: "01",
      title: "Abre el catálogo",
      desc: "En WhatsApp, entra al perfil del negocio y toca Catálogo. Ahí verás sus productos con precios actualizados.",
      tip: "Consejo: no necesitas descargar otra aplicación.",
    },
    {
      icon: "02",
      title: "Arma tu carrito",
      desc: "Elige productos y cantidades, y envía el pedido desde el catálogo. Nosotros tomamos los precios directamente del negocio.",
      tip: "Si algo no coincide, te avisamos antes de confirmar.",
    },
    {
      icon: "03",
      title: "Confirma con un toque",
      desc: "Te mostraremos el resumen y el total. Toca Confirmar para generar tu QR de pago, o Cancelar si necesitas corregir algo.",
      tip: "Este paso evita cobros por pedidos equivocados.",
    },
    {
      icon: "04",
      title: "Paga con QR CoDi",
      desc: "Abre tu app bancaria, escanea o paga el QR y espera la confirmación. En cuanto el pago se valida, el negocio puede preparar tu pedido.",
      tip: "Paga antes de que expire el QR y guarda tu confirmación.",
    },
  ],
  negocio: [
    {
      icon: "01",
      title: "Recibe el pedido",
      desc: "El cliente arma su carrito en tu catálogo de WhatsApp y lo confirma. Tú ves el resumen con productos y total ya calculados.",
      tip: "Los precios siempre salen de tu catálogo, no del mensaje del cliente.",
    },
    {
      icon: "02",
      title: "Espera el pago confirmado",
      desc: "Se genera un QR CoDi por cliente. Tu pedido pasa a PAGADO solo cuando Pey confirma el pago por webhook con el monto exacto.",
      tip: "No prepares pedidos pendientes: evita pérdidas por pagos no realizados.",
    },
    {
      icon: "03",
      title: "Prepara y entrega",
      desc: "Con el pago confirmado, prepara el pedido y márcalo como entregado desde tu panel. El cliente recibe el aviso en WhatsApp.",
      tip: "Cada cambio de estado queda registrado con usuario, fecha y negocio.",
    },
  ],
};

let modo = "cliente";
let paso = 0;

const elementos = {
  cliente: document.getElementById("btnCliente"),
  negocio: document.getElementById("btnNegocio"),
  modeLabel: document.getElementById("modeLabel"),
  progressText: document.getElementById("progressText"),
  progressFill: document.getElementById("progressFill"),
  stepIcon: document.getElementById("stepIcon"),
  stepTitle: document.getElementById("stepTitle"),
  stepDesc: document.getElementById("stepDesc"),
  stepTip: document.getElementById("stepTip"),
  prevBtn: document.getElementById("prevBtn"),
  nextBtn: document.getElementById("nextBtn"),
};

function render() {
  const lista = pasos[modo];
  const actual = lista[paso];
  const esUltimo = paso === lista.length - 1;

  elementos.stepIcon.textContent = actual.icon;
  elementos.stepTitle.textContent = actual.title;
  elementos.stepDesc.textContent = actual.desc;
  elementos.stepTip.textContent = actual.tip;
  elementos.progressText.textContent = `Paso ${paso + 1} de ${lista.length}`;
  elementos.modeLabel.textContent = modo === "cliente" ? "Para clientes" : "Para negocios";
  elementos.progressFill.style.width = `${((paso + 1) / lista.length) * 100}%`;
  elementos.prevBtn.disabled = paso === 0;
  elementos.nextBtn.textContent = esUltimo ? "Empezar otra vez ↺" : "Siguiente →";

  elementos.cliente.classList.toggle("active", modo === "cliente");
  elementos.negocio.classList.toggle("active", modo === "negocio");
  elementos.cliente.setAttribute("aria-pressed", String(modo === "cliente"));
  elementos.negocio.setAttribute("aria-pressed", String(modo === "negocio"));
}

function cambiarModo(nuevoModo) {
  modo = nuevoModo;
  paso = 0;
  render();
}

elementos.cliente.addEventListener("click", () => cambiarModo("cliente"));
elementos.negocio.addEventListener("click", () => cambiarModo("negocio"));

elementos.prevBtn.addEventListener("click", () => {
  if (paso > 0) {
    paso -= 1;
    render();
  }
});

elementos.nextBtn.addEventListener("click", () => {
  if (paso >= pasos[modo].length - 1) {
    paso = 0;
  } else {
    paso += 1;
  }
  render();
});

document.addEventListener("keydown", (evento) => {
  if (evento.key === "ArrowRight") elementos.nextBtn.click();
  if (evento.key === "ArrowLeft" && paso > 0) elementos.prevBtn.click();
});

render();
