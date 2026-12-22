const VISTAS = ["inicio", "cobros", "productos", "ajustes"];
const VISTAS_OWNER = ["productos", "ajustes"];
const COBRADOS = ["PAGADO", "LISTO", "ENTREGADO"];
const NO_COBRADOS = ["EXPIRADA", "CANCELADA"];
const RECIENTES = 100;
const REFRESCO_MS = 5000;
const REFRESCO_QR_MS = 3000;

const estado = {
  token: sessionStorage.getItem("enlace_token") || "",
  negocioId: Number(sessionStorage.getItem("enlace_negocio_id") || 0) || null,
  negocios: [],
  pedidos: [],
  filtro: "todos",
  qrPedidoId: null,
  productoEnEdicion: null,
  turno: 0,
  cargando: false,
  ultimaCarga: 0,
  ultimosDatos: "",
  recienPagados: new Set(),
  cobradoVisible: 0,
  detalleId: null,
  simulado: false,
};

// Elementos del panel por su id: els.loginForm, els.qrDialog, etc.
const els = Object.fromEntries(
  [...document.querySelectorAll("[id]")].map((elemento) => [elemento.id, elemento])
);
const botonesFiltro = document.querySelectorAll("[data-filtro]");

const formatoMoneda = new Intl.NumberFormat("es-MX", { style: "currency", currency: "MXN" });
const dinero = (monto) => formatoMoneda.format(monto || 0);

const etiquetasEstado = {
  PENDIENTE: "Esperando pago",
  PAGADO: "Pagado",
  LISTO: "Listo para entregar",
  ENTREGADO: "Entregado",
  EXPIRADA: "Venció sin pago",
  CANCELADA: "Cancelado",
};

const pasosPedido = {
  PENDIENTE: "Pedido creado",
  PAGADO: "Pago recibido",
  LISTO: "Listo para entregar",
  ENTREGADO: "Entregado",
  EXPIRADA: "Venció sin pago",
  CANCELADA: "Cancelado",
};

function crear(etiqueta, clase, ...contenido) {
  const elemento = document.createElement(etiqueta);
  if (clase) elemento.className = clase;
  elemento.append(...contenido.filter((parte) => parte != null && parte !== ""));
  return elemento;
}

function crearBoton(clase, texto, alHacerClic) {
  const boton = crear("button", `btn ${clase}`, texto);
  boton.type = "button";
  boton.addEventListener("click", () => alHacerClic(boton));
  return boton;
}

function mostrarError(elemento, mensaje) {
  elemento.textContent = mensaje || "";
  elemento.hidden = !mensaje;
}

let temporizadorMensaje = null;
function avisar(texto, esPago = false) {
  clearTimeout(temporizadorMensaje);
  els.mensaje.classList.toggle("pago", esPago);
  els.mensaje.textContent = texto;
  temporizadorMensaje = setTimeout(() => {
    els.mensaje.textContent = "";
  }, 6000);
}

async function api(ruta, opciones = {}) {
  const token = estado.token;
  const cabeceras = {};
  if (token) cabeceras.Authorization = `Bearer ${token}`;
  if (opciones.cuerpo) cabeceras["Content-Type"] = "application/json";

  let respuesta;
  try {
    respuesta = await fetch(ruta, {
      method: opciones.metodo || "GET",
      headers: cabeceras,
      body: opciones.cuerpo ? JSON.stringify(opciones.cuerpo) : undefined,
    });
  } catch (_error) {
    throw new Error("No hay conexión con el servidor. Revisa tu internet.");
  }
  const datos = await respuesta.json().catch(() => null);

  if (respuesta.status === 401 && token && token === estado.token) {
    cerrarSesion("Tu sesión expiró. Vuelve a entrar.");
  }
  if (!respuesta.ok) {
    throw new Error((datos && datos.error) || `El servidor respondió con error ${respuesta.status}.`);
  }
  return datos;
}

/* Acceso */

function mostrarAuth(esRegistro) {
  els.loginForm.hidden = esRegistro;
  els.registerForm.hidden = !esRegistro;
  els.tabLoginBtn.setAttribute("aria-pressed", String(!esRegistro));
  els.tabRegisterBtn.setAttribute("aria-pressed", String(esRegistro));
  mostrarError(els.loginError, "");
  mostrarError(els.registerError, "");
  (esRegistro ? els.regNegocioNombre : els.email).focus();
}

function mostrarLogin(mensaje) {
  els.loginView.hidden = false;
  els.appView.hidden = true;
  document.title = "Entrar: Enlace-Perfecto";
  mostrarAuth(false);
  mostrarError(els.loginError, mensaje);
  llenarAccesoDemo();
}

// Solo una demo local responde con datos; sin ellos, el formulario queda vacío.
async function llenarAccesoDemo() {
  const acceso = await api("/auth/demo").catch(() => null);
  if (!acceso || els.email.value || els.password.value) return;
  els.email.value = acceso.email;
  els.password.value = acceso.password;
}

function mostrarPanel() {
  els.loginView.hidden = true;
  els.appView.hidden = false;
  mostrarVista();
}

function cerrarSesion(mensaje) {
  estado.token = "";
  estado.negocioId = null;
  estado.negocios = [];
  limpiarNegocio();
  sessionStorage.removeItem("enlace_token");
  sessionStorage.removeItem("enlace_negocio_id");
  mostrarLogin(mensaje);
}

// Quita de pantalla todo lo del negocio actual antes de cargar otro o salir.
function limpiarNegocio() {
  estado.turno += 1;
  estado.cargando = false;
  estado.ultimosDatos = "";
  estado.recienPagados.clear();
  els.qrDialog.close();
  els.pedidoDialog.close();
  els.mensaje.textContent = "";
  mostrarError(els.panelError, "");
  filtrar("todos");
  renderizar([], [], null);
  els.avisoProductos.hidden = true;
  els.listaProductos.replaceChildren();
  els.conexionesForm.reset();
  mostrarError(els.conexionesError, "");
  els.conexionesBtn.disabled = true;
  editarProducto(null);
}

/* Navegación */

function esOwner() {
  const negocio = estado.negocios.find((n) => n.id === estado.negocioId);
  return Boolean(negocio && negocio.rol === "OWNER");
}

function mostrarVista() {
  const pedida = location.hash.slice(1);
  const permitida =
    VISTAS.includes(pedida) && (esOwner() || !VISTAS_OWNER.includes(pedida));
  const vista = permitida ? pedida : "inicio";

  document.querySelectorAll("[data-vista]").forEach((seccion) => {
    seccion.hidden = seccion.dataset.vista !== vista;
  });
  document.querySelectorAll("[data-owner]").forEach((enlace) => {
    enlace.hidden = !esOwner();
  });
  document.querySelectorAll("[data-nav]").forEach((enlace) => {
    if (enlace.dataset.nav === vista) enlace.setAttribute("aria-current", "page");
    else enlace.removeAttribute("aria-current");
  });
  document.title = `${vista[0].toUpperCase()}${vista.slice(1)}: Enlace-Perfecto`;
}

/* Pedidos y cobros */

function hora(fecha) {
  return new Date(fecha).toLocaleTimeString("es-MX", { hour: "2-digit", minute: "2-digit" });
}

function nombreDia(fecha) {
  const dia = new Date(fecha);
  const hoy = new Date();
  const ayer = new Date();
  ayer.setDate(hoy.getDate() - 1);
  if (dia.toDateString() === hoy.toDateString()) return "Hoy";
  if (dia.toDateString() === ayer.toDateString()) return "Ayer";
  const texto = dia.toLocaleDateString("es-MX", { weekday: "long", day: "numeric", month: "long" });
  return texto[0].toUpperCase() + texto.slice(1);
}

function botonAvanzar(pedido) {
  const [ruta, etiqueta, aviso] =
    pedido.estado === "PAGADO"
      ? ["listo", "Ya está listo", "está listo para entregar"]
      : ["entregar", "Marcar entregado", "quedó entregado"];
  return crearBoton("primary", etiqueta, async (boton) => {
    const negocioId = estado.negocioId;
    boton.disabled = true;
    try {
      await api(`/api/pedidos/${pedido.id}/${ruta}`, {
        metodo: "POST",
        cuerpo: { negocio_id: negocioId },
      });
      if (negocioId !== estado.negocioId) return;
      avisar(`El pedido ${pedido.folio} ${aviso}.`);
    } catch (error) {
      if (negocioId !== estado.negocioId) return;
      avisar(error.message);
      boton.disabled = false;
    }
    await refrescar();
  });
}

function botonQr(pedido) {
  return crearBoton("secondary", "Ver QR", async (boton) => {
    const negocioId = estado.negocioId;
    boton.disabled = true;
    try {
      const { imagen } = await api(`/api/pedidos/${pedido.id}/qr`);
      if (negocioId === estado.negocioId) abrirQr(pedido, imagen);
    } catch (error) {
      if (negocioId === estado.negocioId) avisar(error.message);
    } finally {
      boton.disabled = false;
    }
  });
}

function tiempoRestante(pedido) {
  return Math.max(0, Math.round((pedido.venceEn - Date.now()) / 1000));
}

function textoTiempo(pedido) {
  const segundos = tiempoRestante(pedido);
  if (!segundos) return "Vencido";
  return `Vence en ${Math.floor(segundos / 60)}:${String(segundos % 60).padStart(2, "0")}`;
}

function filaPedido(pedido) {
  const datos = [pedido.folio, pedido.creado && hora(pedido.creado), `Tel. ${pedido.telefono}`];
  const detalle = crear("p", "movimiento-dato");
  datos.filter(Boolean).forEach((dato) => detalle.append(crear("span", "", dato), " "));

  const situacion = crear(
    "span",
    `estado estado-${pedido.estado.toLowerCase()}`,
    etiquetasEstado[pedido.estado] || pedido.estado
  );
  if (pedido.estado === "PENDIENTE") {
    situacion.dataset.vence = pedido.id;
    situacion.textContent = textoTiempo(pedido);
  }

  let accion = null;
  if (pedido.estado === "PAGADO" || pedido.estado === "LISTO") {
    accion = botonAvanzar(pedido);
  } else if (pedido.estado === "PENDIENTE" && pedido.tiene_qr) {
    accion = botonQr(pedido);
  }
  if (accion) accion.setAttribute("aria-label", `${accion.textContent}, pedido ${pedido.folio}`);

  const titulo = crear(
    "button",
    "movimiento-titulo",
    (pedido.productos || []).join(", ") || "Sin productos"
  );
  titulo.type = "button";
  titulo.setAttribute("aria-haspopup", "dialog");
  titulo.addEventListener("click", () => abrirDetalle(pedido));

  const fila = crear(
    "article",
    "movimiento abrible",
    crear("div", "", titulo, detalle),
    crear("div", "movimiento-monto", crear("strong", "", dinero(pedido.total)), situacion),
    accion && crear("div", "movimiento-acciones", accion)
  );
  fila.classList.toggle("con-accion", Boolean(accion));
  fila.classList.toggle("no-cobrado", NO_COBRADOS.includes(pedido.estado));
  fila.classList.toggle("recien-pagado", estado.recienPagados.has(pedido.id));
  return fila;
}

function filaRevision(pago) {
  const recibido = pago.monto_recibido == null ? "Monto ilegible" : dinero(pago.monto_recibido);
  const detalle = crear(
    "p",
    "movimiento-dato",
    crear("span", "", pago.folio),
    " ",
    crear("span", "", `${nombreDia(pago.recibido)}, ${hora(pago.recibido)}`)
  );
  const motivo = pago.motivo[0].toUpperCase() + pago.motivo.slice(1);
  return crear(
    "article",
    "movimiento",
    crear("div", "", crear("p", "movimiento-titulo", motivo), detalle),
    crear(
      "div",
      "movimiento-monto",
      crear("strong", "", recibido),
      crear("span", "estado estado-revision", `Esperado ${dinero(pago.monto_esperado)}`)
    )
  );
}

function llenarLista(contenedor, filas, textoVacio) {
  contenedor.replaceChildren(...(filas.length ? filas : [crear("p", "vacio", textoVacio)]));
}

function renderMovimientos() {
  if (!estado.ultimosDatos) {
    els.movimientos.replaceChildren(crear("p", "vacio", "Cargando…"));
    return;
  }
  const visibles = estado.pedidos.filter(
    (p) =>
      estado.filtro === "todos" ||
      p.estado === estado.filtro ||
      (estado.filtro === "NO_COBRADO" && NO_COBRADOS.includes(p.estado))
  );
  els.movimientos.replaceChildren();
  let diaActual = null;
  let lista = null;
  visibles.forEach((pedido) => {
    const dia = nombreDia(pedido.creado);
    if (dia !== diaActual) {
      diaActual = dia;
      lista = crear("div", "lista");
      els.movimientos.append(crear("h2", "dia", dia), lista);
    }
    lista.append(filaPedido(pedido));
  });
  if (!visibles.length) {
    const texto =
      estado.filtro === "todos"
        ? "Aquí aparecerán los pedidos de tus clientes."
        : "No hay pedidos con este estado.";
    els.movimientos.append(crear("p", "vacio", texto));
  }
}

// El total sube contando solo cuando entra dinero con el panel ya abierto.
let cuentaTotal = 0;
function mostrarCobrado(total) {
  cancelAnimationFrame(cuentaTotal);
  const desde = estado.cobradoVisible;
  estado.cobradoVisible = total;
  const quieto = matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (!estado.recienPagados.size || total <= desde || quieto) {
    els.cobradoHoy.textContent = dinero(total);
    return;
  }
  const inicio = performance.now();
  const paso = (ahora) => {
    const avance = Math.min(1, Math.max(0, (ahora - inicio) / 900));
    els.cobradoHoy.textContent = dinero(desde + (total - desde) * (1 - (1 - avance) ** 3));
    if (avance < 1) cuentaTotal = requestAnimationFrame(paso);
  };
  cuentaTotal = requestAnimationFrame(paso);
}

function ultimosDias() {
  const hoy = new Date();
  return Array.from(
    { length: 7 },
    (_, i) => new Date(hoy.getFullYear(), hoy.getMonth(), hoy.getDate() - 6 + i)
  );
}

function renderVentas(porDia) {
  els.ventas.hidden = !porDia.length;
  const mayor = Math.max(...porDia.map((dia) => dia.cobrado), 0);
  const indiceMayor = porDia.findIndex((dia) => mayor && dia.cobrado === mayor);
  const fechas = ultimosDias();
  els.ventasDias.replaceChildren(
    ...porDia.map(({ cobrado }, i) => {
      const barra = crear("span", "ventas-barra");
      barra.style.height = `${mayor ? (cobrado / mayor) * 100 : 0}%`;
      const dia = crear(
        "li",
        "",
        crear("span", "ventas-dia", fechas[i].toLocaleDateString("es-MX", { weekday: "short" })),
        crear(
          "span",
          "ventas-columna",
          crear("span", "ventas-valor", dinero(cobrado).replace(/\.00$/, "")),
          barra
        )
      );
      dia.tabIndex = 0;
      dia.classList.toggle("mayor", i === indiceMayor);
      dia.classList.toggle("hoy", i === porDia.length - 1);
      return dia;
    })
  );
}

// Sin `resumen` aún no hay datos: no se muestran ceros que parezcan reales.
function renderizar(pedidos, pagos, resumen) {
  estado.pedidos = pedidos;
  estado.simulado = Boolean(resumen && resumen.simulado);
  const porEstado = (nombre) => pedidos.filter((p) => p.estado === nombre);
  const cantidad = (lista) => (lista.length ? String(lista.length) : "");

  if (resumen) mostrarCobrado(resumen.cobrado);
  else {
    cancelAnimationFrame(cuentaTotal);
    els.cobradoHoy.textContent = "$…";
  }
  renderVentas(resumen ? resumen.por_dia : []);
  els.porCobrar.textContent = resumen ? dinero(resumen.por_cobrar) : "$…";
  els.pagosHoy.textContent = !resumen
    ? "Cargando…"
    : !resumen.pagos
      ? "Todavía no hay pagos hoy"
      : resumen.pagos === 1
        ? `1 pago ${resumen.simulado ? "simulado" : "confirmado por Pey"}`
        : `${resumen.pagos} pagos ${resumen.simulado ? "simulados" : "confirmados por Pey"}`;
  els.pendientesHoy.textContent = !resumen
    ? ""
    : resumen.pendientes === 1
      ? "1 pedido"
      : `${resumen.pendientes} pedidos`;

  const grupos = [
    ["PAGADO", els.countPagado, els.listaPagados, "Nada por preparar. Los pedidos llegan aquí al pagarse."],
    ["LISTO", els.countListo, els.listaListos, "Nada por entregar."],
    ["PENDIENTE", els.countPendiente, els.listaPendientes, "Ningún cliente tiene un pago pendiente."],
  ];
  grupos.forEach(([nombre, contador, lista, vacio]) => {
    const grupo = porEstado(nombre);
    contador.textContent = cantidad(grupo);
    llenarLista(lista, grupo.map((p) => filaPedido(p)), resumen ? vacio : "Cargando…");
  });

  els.avisoRevision.hidden = !pagos.length;
  els.avisoRevision.replaceChildren(
    crear(
      "strong",
      "",
      pagos.length === 1 ? "1 pago necesita revisión" : `${pagos.length} pagos necesitan revisión`
    ),
    crear("span", "", pagos.length === 1 ? "No cuadra con su pedido." : "No cuadran con su pedido.")
  );
  els.revisionSection.hidden = !pagos.length;
  els.listaRevision.replaceChildren(...pagos.map(filaRevision));
  els.limiteCobros.hidden = pedidos.length < RECIENTES;
  renderMovimientos();
}

function filtrar(filtro) {
  estado.filtro = filtro;
  botonesFiltro.forEach((boton) =>
    boton.setAttribute("aria-pressed", String(boton.dataset.filtro === filtro))
  );
}

// Compara con la carga anterior: lo que no estaba cobrado y ahora sí.
function anunciarPagos(pedidos) {
  if (!estado.ultimosDatos) return;
  const yaCobrados = new Set(
    estado.pedidos.filter((p) => COBRADOS.includes(p.estado)).map((p) => p.id)
  );
  const nuevos = pedidos.filter((p) => COBRADOS.includes(p.estado) && !yaCobrados.has(p.id));
  if (!nuevos.length) return;
  nuevos.forEach((p) => estado.recienPagados.add(p.id));
  setTimeout(() => nuevos.forEach((p) => estado.recienPagados.delete(p.id)), 6000);
  avisar(
    nuevos.length === 1
      ? `Pago recibido: ${dinero(nuevos[0].total)} del pedido ${nuevos[0].folio}`
      : `${nuevos.length} pagos recibidos: ${dinero(nuevos.reduce((suma, p) => suma + p.total, 0))}`,
    true
  );
}

async function cargarPedidos() {
  const negocioId = estado.negocioId;
  if (!negocioId) return;
  const turno = ++estado.turno;
  estado.cargando = true;
  estado.ultimaCarga = Date.now();
  try {
    const dias = ultimosDias().map((dia) => dia.toISOString());
    const [recientes, abiertos, pagos, resumen] = await Promise.all([
      api(`/api/pedidos?negocio_id=${negocioId}&limit=${RECIENTES}`),
      api(`/api/pedidos?negocio_id=${negocioId}&abiertos=1&limit=500`),
      api(`/api/negocios/${negocioId}/pagos-en-revision`),
      api(`/api/negocios/${negocioId}/resumen?desde=${dias[6]}&dia=${dias.join("&dia=")}`),
    ]);
    // Una carga más nueva, otro negocio o el cierre de sesión invalidan esta.
    if (turno !== estado.turno) return;

    // Un pedido sin entregar no desaparece aunque haya 100 más nuevos.
    const vistos = new Set(recientes.map((p) => p.id));
    const pedidos = [...recientes, ...abiertos.filter((p) => !vistos.has(p.id))];

    // Redibujar solo si algo cambió: si no, se perdería el foco del teclado.
    const datos = JSON.stringify([
      new Date().toDateString(),
      pedidos.map(({ segundos_restantes: _, ...resto }) => resto),
      pagos,
      resumen,
    ]);
    if (datos !== estado.ultimosDatos) {
      anunciarPagos(pedidos);
      estado.ultimosDatos = datos;
      pedidos.forEach((pedido) => {
        pedido.venceEn = Date.now() + pedido.segundos_restantes * 1000;
      });
      renderizar(pedidos, pagos, resumen);
      if (els.pedidoDialog.open) cargarDetalle();
    }
    mostrarError(els.panelError, "");
    revisarQr();
  } finally {
    if (turno === estado.turno) estado.cargando = false;
  }
}

async function refrescar() {
  const negocioId = estado.negocioId;
  try {
    await cargarPedidos();
  } catch (error) {
    if (negocioId && negocioId === estado.negocioId) {
      mostrarError(els.panelError, `No pudimos actualizar los cobros. ${error.message}`);
    }
  }
}

/* Detalle del pedido */

function abrirDetalle(pedido) {
  estado.detalleId = pedido.id;
  els.pedidoTitulo.textContent = `Pedido ${pedido.folio}`;
  els.pedidoMonto.textContent = dinero(pedido.total);
  els.pedidoTelefono.textContent = `Tel. ${pedido.telefono}`;
  els.pedidoLineas.replaceChildren();
  els.pedidoPasos.replaceChildren(crear("li", "falta", "Cargando…"));
  mostrarError(els.pedidoError, "");
  els.pedidoDialog.showModal();
  cargarDetalle();
}

async function cargarDetalle() {
  const id = estado.detalleId;
  const vigente = () => els.pedidoDialog.open && id === estado.detalleId;
  try {
    const { lineas, pasos } = await api(`/api/pedidos/${id}`);
    if (!vigente()) return;
    els.pedidoLineas.replaceChildren(
      ...lineas.map((linea) =>
        crear(
          "li",
          "",
          crear("span", "", `${linea.cantidad} x ${linea.nombre}`),
          crear("span", "", dinero(linea.subtotal))
        )
      )
    );
    const hechos = pasos.map((paso) => paso.estado);
    const terminado = hechos.some((nombre) => NO_COBRADOS.includes(nombre));
    const faltan = terminado ? [] : COBRADOS.filter((nombre) => !hechos.includes(nombre));
    els.pedidoPasos.replaceChildren(
      ...pasos.map((paso) =>
        crear(
          "li",
          NO_COBRADOS.includes(paso.estado) ? "sin-cobro" : "",
          crear("strong", "", pasosPedido[paso.estado] || paso.estado),
          crear("span", "", `${nombreDia(paso.fecha)}, ${hora(paso.fecha)}`)
        )
      ),
      ...faltan.map((nombre) =>
        crear("li", "falta", crear("strong", "", pasosPedido[nombre]), crear("span", "", "Pendiente"))
      )
    );
    mostrarError(els.pedidoError, "");
  } catch (error) {
    if (!vigente()) return;
    els.pedidoPasos.replaceChildren();
    mostrarError(els.pedidoError, error.message);
  }
}

/* QR */

function abrirQr(pedido, imagen) {
  estado.qrPedidoId = pedido.id;
  els.qrTitulo.textContent = `Pedido ${pedido.folio}`;
  els.qrMonto.textContent = dinero(pedido.total);
  els.qrImagen.src = `data:image/png;base64,${imagen}`;
  els.qrAyuda.textContent = estado.simulado
    ? "Para pagarlo, toca Simular pago en el chat"
    : "Escanéalo desde la app de tu banco";
  els.qrTiempo.textContent = textoTiempo(pedido);
  els.qrCobro.hidden = false;
  els.qrFinal.replaceChildren();
  els.qrCerrar.textContent = "Cerrar";
  els.qrDialog.showModal();
  revisarQr();
}

function terminarQr(pagado) {
  els.qrCobro.hidden = true;
  els.qrImagen.removeAttribute("src");
  els.qrFinal.classList.toggle("vencido", !pagado);
  if (pagado) {
    const palomita = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    palomita.setAttribute("viewBox", "0 0 24 24");
    palomita.setAttribute("aria-hidden", "true");
    const trazo = document.createElementNS("http://www.w3.org/2000/svg", "path");
    trazo.setAttribute("d", "M7 12.5l3.4 3.4L17 9");
    palomita.append(trazo);
    els.qrFinal.replaceChildren(palomita, "Pago recibido");
    els.qrCerrar.textContent = "Listo";
  } else {
    els.qrFinal.replaceChildren("Este cobro ya venció");
  }
}

// El QR abierto sigue a su pedido: celebra el pago o avisa que ya no sirve.
function revisarQr() {
  if (!els.qrDialog.open) return;
  const pedido = estado.pedidos.find((p) => p.id === estado.qrPedidoId);
  if (els.qrCobro.hidden) {
    // Un pago hecho justo antes de vencer puede confirmarse después.
    const vencido = els.qrFinal.classList.contains("vencido");
    if (vencido && pedido && COBRADOS.includes(pedido.estado)) terminarQr(true);
    return;
  }
  // Los pendientes siempre se consultan: si ya no está, dejó de poder cobrarse.
  if (!pedido) return terminarQr(false);
  // Al llegar a cero se quita aunque no haya conexión para confirmarlo.
  if (pedido.estado === "PENDIENTE" && tiempoRestante(pedido)) {
    els.qrTiempo.textContent = textoTiempo(pedido);
  } else terminarQr(COBRADOS.includes(pedido.estado));
}

/* Configuración */

function editarProducto(producto) {
  estado.productoEnEdicion = producto;
  els.productoTitulo.textContent = producto ? `Editar ${producto.nombre}` : "Agregar producto";
  els.productoBtn.textContent = producto ? "Guardar producto" : "Agregar producto";
  els.productoCancelar.hidden = !producto;
  els.productoNombre.value = producto ? producto.nombre : "";
  els.productoSku.value = (producto && producto.sku) || "";
  els.productoPrecio.value = producto ? producto.precio : "";
  mostrarError(els.productoError, "");
  if (producto) els.productoNombre.focus();
}

// Con el botón desactivado durante la petición no se envía dos veces.
async function guardarConfig(boton, ruta, metodo, cuerpo, mensaje, alFallar) {
  const negocioId = estado.negocioId;
  boton.disabled = true;
  try {
    await api(`/api/negocios/${negocioId}/${ruta}`, { metodo, cuerpo });
    if (negocioId !== estado.negocioId) return false;
    alFallar("");
    avisar(mensaje);
    return true;
  } catch (error) {
    if (negocioId === estado.negocioId) alFallar(error.message);
    return false;
  } finally {
    boton.disabled = false;
  }
}

function filaProducto(producto) {
  const editar = crearBoton("secondary", "Editar", () => editarProducto(producto));
  editar.setAttribute("aria-label", `Editar ${producto.nombre}`);

  const etiqueta = producto.activo ? "Desactivar" : "Activar";
  const alternar = crearBoton("secondary", etiqueta, async (boton) => {
    const { id } = producto;
    const guardado = await guardarConfig(
      boton,
      `productos/${id}`,
      "PUT",
      { activo: !producto.activo },
      `${producto.nombre} quedó ${producto.activo ? "inactivo" : "activo"}.`,
      (mensaje) => mensaje && avisar(mensaje)
    );
    if (!guardado) return;
    if (estado.productoEnEdicion && estado.productoEnEdicion.id === id) editarProducto(null);
    await cargarProductos();
  });
  alternar.setAttribute("aria-label", `${etiqueta} ${producto.nombre}`);

  const fila = crear(
    "article",
    "movimiento con-accion",
    crear(
      "div",
      "",
      crear("p", "movimiento-titulo", producto.nombre),
      crear("p", "movimiento-dato", producto.sku ? `SKU ${producto.sku}` : "Sin SKU")
    ),
    crear(
      "div",
      "movimiento-monto",
      crear("strong", "", dinero(Number(producto.precio))),
      crear("span", "estado", producto.activo ? "Activo" : "Inactivo")
    ),
    crear("div", "movimiento-acciones", editar, alternar)
  );
  fila.classList.toggle("no-cobrado", !producto.activo);
  return fila;
}

async function leerConfiguracion() {
  const negocioId = estado.negocioId;
  const config = await api(`/api/negocios/${negocioId}/configuracion`);
  if (negocioId !== estado.negocioId) return null;
  llenarLista(
    els.listaProductos,
    config.productos.map(filaProducto),
    "Agrega tu primer producto para empezar a vender."
  );
  els.avisoProductos.hidden = config.productos.some((p) => p.activo);
  return config;
}

// Solo refresca la lista: no toca lo que se esté escribiendo en los formularios.
async function cargarProductos() {
  try {
    await leerConfiguracion();
  } catch (error) {
    avisar(error.message);
  }
}

async function cargarConfiguracion() {
  if (!esOwner()) return;
  const negocioId = estado.negocioId;
  try {
    const config = await leerConfiguracion();
    if (!config) return;
    els.whatsappId.value = config.whatsapp_phone_number_id || "";
    els.bankAccountId.value = config.bank_account_id || "";
    // Sin los valores actuales, guardar borraría las conexiones.
    els.conexionesBtn.disabled = false;
  } catch (error) {
    if (negocioId !== estado.negocioId) return;
    const mensaje = `No pudimos cargar tu configuración. ${error.message}`;
    mostrarError(els.conexionesError, mensaje);
    llenarLista(els.listaProductos, [], mensaje);
  }
}

/* Sesión */

async function abrirNegocio(negocioId) {
  estado.negocioId = negocioId;
  sessionStorage.setItem("enlace_negocio_id", String(negocioId));
  els.negocioSelect.value = String(negocioId);
  limpiarNegocio();
  mostrarPanel();
  await Promise.all([refrescar(), cargarConfiguracion()]);
}

async function cargarMe() {
  const datos = await api("/api/me");
  estado.negocios = datos.negocios || [];
  els.negocioSelect.replaceChildren(
    ...estado.negocios.map((negocio) => new Option(negocio.nombre, negocio.id))
  );
  els.negocioSelect.hidden = estado.negocios.length < 2;
  els.negocioNombre.hidden = estado.negocios.length !== 1;
  els.negocioNombre.textContent = estado.negocios.length === 1 ? estado.negocios[0].nombre : "";

  if (!estado.negocios.length) {
    estado.negocioId = null;
    limpiarNegocio();
    mostrarPanel();
    mostrarError(
      els.panelError,
      "Tu usuario no tiene un negocio activo asignado. Pide acceso al dueño."
    );
    return;
  }
  const guardado = estado.negocios.find((n) => n.id === estado.negocioId);
  await abrirNegocio((guardado || estado.negocios[0]).id);
}

async function entrar(ruta, cuerpo, campoPassword, boton, elementoError) {
  mostrarError(elementoError, "");
  boton.disabled = true;
  try {
    const datos = await api(ruta, { metodo: "POST", cuerpo });
    estado.token = datos.token;
    sessionStorage.setItem("enlace_token", datos.token);
    campoPassword.value = "";
    await cargarMe();
  } catch (error) {
    mostrarError(elementoError, error.message);
  } finally {
    boton.disabled = false;
  }
}

els.tabLoginBtn.addEventListener("click", () => mostrarAuth(false));
els.tabRegisterBtn.addEventListener("click", () => mostrarAuth(true));

els.loginForm.addEventListener("submit", (evento) => {
  evento.preventDefault();
  entrar(
    "/auth/login",
    { email: els.email.value.trim(), password: els.password.value },
    els.password,
    els.loginBtn,
    els.loginError
  );
});

els.registerForm.addEventListener("submit", (evento) => {
  evento.preventDefault();
  entrar(
    "/auth/register",
    {
      negocio_nombre: els.regNegocioNombre.value.trim(),
      email: els.regEmail.value.trim(),
      password: els.regPassword.value,
    },
    els.regPassword,
    els.registerBtn,
    els.registerError
  );
});

els.logoutBtn.addEventListener("click", () => cerrarSesion(""));
els.negocioSelect.addEventListener("change", () =>
  abrirNegocio(Number(els.negocioSelect.value))
);

window.addEventListener("hashchange", () => {
  if (els.appView.hidden) return;
  mostrarVista();
  window.scrollTo(0, 0);
});

botonesFiltro.forEach((boton) => {
  boton.addEventListener("click", () => {
    filtrar(boton.dataset.filtro);
    renderMovimientos();
  });
});

document.querySelectorAll("[data-ir-filtro]").forEach((enlace) => {
  enlace.addEventListener("click", () => {
    filtrar(enlace.dataset.irFiltro);
    renderMovimientos();
  });
});

els.avisoRevision.addEventListener("click", () => {
  filtrar("todos");
  renderMovimientos();
});

els.pedidoCerrar.addEventListener("click", () => els.pedidoDialog.close());
els.qrCerrar.addEventListener("click", () => els.qrDialog.close());
els.qrDialog.addEventListener("close", () => {
  estado.qrPedidoId = null;
  els.qrImagen.removeAttribute("src");
});

els.productoForm.addEventListener("submit", async (evento) => {
  evento.preventDefault();
  const producto = estado.productoEnEdicion;
  const nombre = els.productoNombre.value.trim();
  const guardado = await guardarConfig(
    els.productoBtn,
    producto ? `productos/${producto.id}` : "productos",
    producto ? "PUT" : "POST",
    {
      nombre,
      sku: els.productoSku.value,
      precio: els.productoPrecio.value.trim(),
      activo: producto ? producto.activo : true,
    },
    producto ? `${nombre} se guardó.` : `${nombre} se agregó.`,
    (mensaje) => mostrarError(els.productoError, mensaje)
  );
  if (!guardado) return;
  editarProducto(null);
  await cargarProductos();
});

els.productoCancelar.addEventListener("click", () => editarProducto(null));

els.conexionesForm.addEventListener("submit", (evento) => {
  evento.preventDefault();
  guardarConfig(
    els.conexionesBtn,
    "configuracion",
    "PUT",
    {
      whatsapp_phone_number_id: els.whatsappId.value,
      bank_account_id: els.bankAccountId.value,
    },
    "Las conexiones se guardaron.",
    (mensaje) => mostrarError(els.conexionesError, mensaje)
  );
});

// Un solo reloj: cuenta regresiva cada segundo y recarga cuando toca.
setInterval(() => {
  if (document.hidden || !estado.token || !estado.negocioId) return;
  document.querySelectorAll("[data-vence]").forEach((etiqueta) => {
    const pedido = estado.pedidos.find((p) => p.id === Number(etiqueta.dataset.vence));
    if (pedido) etiqueta.textContent = textoTiempo(pedido);
  });
  revisarQr();
  const espera = els.qrDialog.open ? REFRESCO_QR_MS : REFRESCO_MS;
  if (!estado.cargando && Date.now() - estado.ultimaCarga >= espera) refrescar();
}, 1000);

if (estado.token) {
  cargarMe().catch((error) => {
    if (estado.token) cerrarSesion(error.message);
  });
} else {
  mostrarLogin("");
}
