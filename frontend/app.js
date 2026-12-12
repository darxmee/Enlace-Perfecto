const pasos = [
  {
    icon: "01",
    tag: "WhatsApp",
    title: "Tu cliente pide en WhatsApp",
    desc: "Abre tu catálogo, elige productos y cantidades, y envía el pedido desde el chat. Los precios se toman siempre de tu catálogo.",
    tip: "Tu cliente no entra a esta página: todo ocurre en su WhatsApp.",
  },
  {
    icon: "02",
    tag: "WhatsApp",
    title: "Confirma en el chat",
    desc: "Le mostramos el resumen y el total. Con los botones Confirmar o Cancelar de WhatsApp genera su QR de pago o corrige el pedido.",
    tip: "Este paso evita cobros por pedidos equivocados.",
  },
  {
    icon: "03",
    tag: "CoDi · Pey",
    title: "Paga con QR CoDi",
    desc: "Tu cliente paga el QR desde su app bancaria, antes de que expire. Pey nos avisa el pago por webhook.",
    tip: "Solo marcamos PAGADO si el monto coincide exactamente con tu pedido.",
  },
  {
    icon: "04",
    tag: "Tu panel",
    title: "Tú preparas y entregas",
    desc: "Con el pago confirmado, preparas el pedido y lo marcas como entregado desde tu panel. Tu cliente recibe el aviso en WhatsApp.",
    tip: "Cada cambio queda registrado con usuario, fecha y negocio.",
  },
];

let paso = 0;

const elementos = {
  progressText: document.getElementById("progressText"),
  progressFill: document.getElementById("progressFill"),
  stepIcon: document.getElementById("stepIcon"),
  stepTag: document.getElementById("stepTag"),
  stepTitle: document.getElementById("stepTitle"),
  stepDesc: document.getElementById("stepDesc"),
  stepTip: document.getElementById("stepTip"),
  prevBtn: document.getElementById("prevBtn"),
  nextBtn: document.getElementById("nextBtn"),
};

function render() {
  const actual = pasos[paso];
  const esUltimo = paso === pasos.length - 1;

  elementos.stepIcon.textContent = actual.icon;
  elementos.stepTag.textContent = actual.tag;
  elementos.stepTitle.textContent = actual.title;
  elementos.stepDesc.textContent = actual.desc;
  elementos.stepTip.textContent = actual.tip;
  elementos.progressText.textContent = `Paso ${paso + 1} de ${pasos.length}`;
  elementos.progressFill.style.width = `${((paso + 1) / pasos.length) * 100}%`;
  elementos.prevBtn.disabled = paso === 0;
  elementos.nextBtn.textContent = esUltimo ? "Empezar otra vez ↺" : "Siguiente →";
}

elementos.prevBtn.addEventListener("click", () => {
  if (paso > 0) {
    paso -= 1;
    render();
  }
});

elementos.nextBtn.addEventListener("click", () => {
  paso = paso >= pasos.length - 1 ? 0 : paso + 1;
  render();
});

document.addEventListener("keydown", (evento) => {
  if (evento.key === "ArrowRight") elementos.nextBtn.click();
  if (evento.key === "ArrowLeft" && paso > 0) elementos.prevBtn.click();
});

render();
