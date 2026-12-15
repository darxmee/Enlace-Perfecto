const estado = {
  token: sessionStorage.getItem("enlace_token") || "",
  negocioId: Number(sessionStorage.getItem("enlace_negocio_id") || 0) || null,
  negocios: [],
  pedidos: [],
  filtro: "todos",
  timer: null,
  qrPedidoId: null,
  productoEnEdicion: null,
};

const els = {
  loginView: document.getElementById("loginView"),
  appView: document.getElementById("appView"),
  loginForm: document.getElementById("loginForm"),
  email: document.getElementById("email"),
  password: document.getElementById("password"),
  loginBtn: document.getElementById("loginBtn"),
  loginError: document.getElementById("loginError"),
  tabLoginBtn: document.getElementById("tabLoginBtn"),
  tabRegisterBtn: document.getElementById("tabRegisterBtn"),
  registerForm: document.getElementById("registerForm"),
  registerBtn: document.getElementById("registerBtn"),
  registerError: document.getElementById("registerError"),
  regNegocioNombre: document.getElementById("regNegocioNombre"),
  regEmail: document.getElementById("regEmail"),
  regPassword: document.getElementById("regPassword"),
  backToLoginBtn: document.getElementById("backToLoginBtn"),
  panelError: document.getElementById("panelError"),
  negocioSelect: document.getElementById("negocioSelect"),
  refreshBtn: document.getElementById("refreshBtn"),
  logoutBtn: document.getElementById("logoutBtn"),
  updatedAt: document.getElementById("updatedAt"),
  countPendiente: document.getElementById("countPendiente"),
  countPagado: document.getElementById("countPagado"),
  countListo: document.getElementById("countListo"),
  countEntregado: document.getElementById("countEntregado"),
  amountPendiente: document.getElementById("amountPendiente"),
  amountPagado: document.getElementById("amountPagado"),
  amountListo: document.getElementById("amountListo"),
  amountEntregado: document.getElementById("amountEntregado"),
  filterButtons: document.querySelectorAll("[data-filtro]"),
  listaPagados: document.getElementById("listaPagados"),
  listaListos: document.getElementById("listaListos"),
  listaPendientes: document.getElementById("listaPendientes"),
  listaEntregados: document.getElementById("listaEntregados"),
  revisionSection: document.getElementById("revisionSection"),
  listaRevision: document.getElementById("listaRevision"),
  configuracion: document.getElementById("configuracion"),
  configMensaje: document.getElementById("configMensaje"),
  configError: document.getElementById("configError"),
  listaProductos: document.getElementById("listaProductos"),
  productoForm: document.getElementById("productoForm"),
  productoTitulo: document.getElementById("productoTitulo"),
  productoNombre: document.getElementById("productoNombre"),
  productoSku: document.getElementById("productoSku"),
  productoPrecio: document.getElementById("productoPrecio"),
  productoBtn: document.getElementById("productoBtn"),
  productoCancelar: document.getElementById("productoCancelar"),
  conexionesForm: document.getElementById("conexionesForm"),
  conexionesBtn: document.getElementById("conexionesBtn"),
  whatsappId: document.getElementById("whatsappId"),
  bankAccountId: document.getElementById("bankAccountId"),
  qrDialog: document.getElementById("qrDialog"),
  qrTitulo: document.getElementById("qrTitulo"),
  qrMonto: document.getElementById("qrMonto"),
  qrImagen: document.getElementById("qrImagen"),
  qrCerrar: document.getElementById("qrCerrar"),
};

const formatoMoneda = new Intl.NumberFormat("es-MX", {
  style: "currency",
  currency: "MXN",
});

const etiquetasEstado = {
  PENDIENTE: "Pendiente de pago",
  PAGADO: "Pagado",
  LISTO: "Listo",
  ENTREGADO: "Entregado",
  EXPIRADA: "Expirada",
  CANCELADA: "Cancelada",
};

function mostrarError(elemento, mensaje) {
  elemento.textContent = mensaje || "";
  elemento.hidden = !mensaje;
}

async function api(ruta, opciones = {}) {
  const cabeceras = { ...(opciones.cabeceras || {}) };
  if (estado.token) cabeceras.Authorization = `Bearer ${estado.token}`;
  if (opciones.cuerpo) cabeceras["Content-Type"] = "application/json";

  const respuesta = await fetch(ruta, {
    method: opciones.metodo || "GET",
    headers: cabeceras,
    body: opciones.cuerpo ? JSON.stringify(opciones.cuerpo) : undefined,
  });

  let datos = null;
  try {
    datos = await respuesta.json();
  } catch (_error) {
    datos = null;
  }

  if (respuesta.status === 401 && estado.token) {
    cerrarSesion("Tu sesión expiró. Vuelve a entrar.");
  }
  if (!respuesta.ok) {
    throw new Error((datos && datos.error) || `Error ${respuesta.status}`);
  }
  return datos;
}

function mostrarAuth(esRegistro) {
  els.loginForm.hidden = esRegistro;
  els.registerForm.hidden = !esRegistro;
  els.tabLoginBtn.classList.toggle("active", !esRegistro);
  els.tabRegisterBtn.classList.toggle("active", esRegistro);
  mostrarError(els.loginError, "");
  mostrarError(els.registerError, "");
  if (esRegistro) els.regNegocioNombre.focus();
  else els.email.focus();
}

function mostrarLogin(mensaje) {
  els.loginView.hidden = false;
  els.appView.hidden = true;
  mostrarAuth(false);
  mostrarError(els.loginError, mensaje || "");
  if (estado.timer) clearInterval(estado.timer);
  estado.timer = null;
}

function mostrarPanel() {
  els.loginView.hidden = true;
  els.appView.hidden = false;
  mostrarError(els.loginError, "");
  mostrarError(els.panelError, "");
}

// Quita de pantalla todo lo del negocio actual antes de cargar otro o salir.
function limpiarNegocio() {
  els.qrDialog.close();
  els.qrImagen.removeAttribute("src");
  renderizar([]);
  els.updatedAt.textContent = "";
  els.revisionSection.hidden = true;
  els.listaRevision.replaceChildren();
  els.configuracion.hidden = true;
  els.listaProductos.replaceChildren();
  els.conexionesForm.reset();
  els.conexionesBtn.disabled = true;
  editarProducto(null);
  mensajeConfig("");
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

function crearVacio(texto) {
  const parrafo = document.createElement("p");
  parrafo.className = "empty";
  parrafo.textContent = texto;
  return parrafo;
}

function accionPedido(pedido, ruta, etiqueta) {
  const boton = document.createElement("button");
  boton.type = "button";
  boton.className = "btn primary action";
  boton.textContent = etiqueta;
  boton.addEventListener("click", async () => {
    boton.disabled = true;
    boton.textContent = "Procesando…";
    try {
      await api(`/api/pedidos/${pedido.id}/${ruta}`, {
        metodo: "POST",
        cuerpo: { negocio_id: estado.negocioId },
      });
      await cargarPedidos();
    } catch (error) {
      mostrarError(els.panelError, error.message);
      boton.disabled = false;
      boton.textContent = etiqueta;
      await cargarPedidos().catch(() => {});
    }
  });
  return boton;
}

function botonQr(pedido) {
  const boton = document.createElement("button");
  boton.type = "button";
  boton.className = "btn primary action";
  boton.textContent = "Ver QR";
  boton.addEventListener("click", async () => {
    const negocioId = estado.negocioId;
    boton.disabled = true;
    try {
      const { imagen } = await api(`/api/pedidos/${pedido.id}/qr`);
      if (negocioId !== estado.negocioId) return;
      estado.qrPedidoId = pedido.id;
      els.qrTitulo.textContent = `Pedido ${pedido.folio}`;
      els.qrMonto.textContent = formatoMoneda.format(pedido.total || 0);
      els.qrImagen.src = `data:image/png;base64,${imagen}`;
      els.qrDialog.showModal();
    } catch (error) {
      mostrarError(els.panelError, error.message);
    } finally {
      boton.disabled = false;
    }
  });
  return boton;
}

function tarjetaPedido(pedido, accion) {
  const articulo = document.createElement("article");
  articulo.className = "pedido";

  const cabecera = document.createElement("div");
  cabecera.className = "pedido-head";

  const folio = document.createElement("span");
  folio.className = "folio";
  folio.textContent = pedido.folio;

  const pill = document.createElement("span");
  pill.className = `pill estado-${String(pedido.estado || "").toLowerCase()}`;
  pill.textContent = etiquetasEstado[pedido.estado] || pedido.estado;

  cabecera.append(folio, pill);
  articulo.appendChild(cabecera);

  const productos = document.createElement("p");
  productos.className = "pedido-productos";
  productos.textContent = (pedido.productos || []).join(" · ") || "Sin productos";
  articulo.appendChild(productos);

  const monto = document.createElement("p");
  monto.className = "pedido-amount";
  monto.textContent = formatoMoneda.format(pedido.total || 0);
  articulo.appendChild(monto);

  const meta = document.createElement("p");
  meta.className = "pedido-meta";
  const resto = document.createElement("span");
  const hora = pedido.creado ? new Date(pedido.creado).toLocaleTimeString("es-MX") : "";
  resto.textContent = `${hora} · Tel. ${pedido.telefono || ""}`;
  if (pedido.estado === "PENDIENTE" && pedido.segundos_restantes != null) {
    const minutos = Math.ceil(pedido.segundos_restantes / 60);
    resto.textContent += ` · vence en ${minutos} min`;
  }
  meta.append(resto);
  articulo.appendChild(meta);

  if (pedido.estado === "PENDIENTE" && pedido.tiene_qr) {
    articulo.appendChild(botonQr(pedido));
  }
  if (accion) articulo.appendChild(accionPedido(pedido, accion.ruta, accion.etiqueta));
  return articulo;
}

function renderGrupo(contenedor, pedidos, textoVacio, accion) {
  contenedor.replaceChildren();
  if (!pedidos.length) {
    contenedor.appendChild(crearVacio(textoVacio));
    return;
  }
  pedidos.forEach((pedido) => contenedor.appendChild(tarjetaPedido(pedido, accion)));
}

function renderizar(pedidos) {
  estado.pedidos = pedidos;
  const porEstado = (estadoPedido) => pedidos.filter((p) => p.estado === estadoPedido);
  const suma = (lista) =>
    formatoMoneda.format(lista.reduce((acc, p) => acc + Number(p.total || 0), 0));
  const pendientes = porEstado("PENDIENTE");
  const pagados = porEstado("PAGADO");
  const listos = porEstado("LISTO");
  const entregados = porEstado("ENTREGADO");

  if (els.qrDialog.open && !pendientes.some((p) => p.id === estado.qrPedidoId)) {
    els.qrDialog.close();
  }

  els.countPendiente.textContent = String(pendientes.length);
  els.amountPendiente.textContent = suma(pendientes);
  els.countPagado.textContent = String(pagados.length);
  els.amountPagado.textContent = suma(pagados);
  els.countListo.textContent = String(listos.length);
  els.amountListo.textContent = suma(listos);
  els.countEntregado.textContent = String(entregados.length);
  els.amountEntregado.textContent = suma(entregados);

  document.querySelectorAll("[data-estado]").forEach((seccion) => {
    seccion.hidden =
      estado.filtro !== "todos" && seccion.dataset.estado !== estado.filtro;
  });

  renderGrupo(els.listaPagados, pagados, "No hay pedidos pagados esperando preparación.", {
    ruta: "listo",
    etiqueta: "Ya está listo ✓",
  });
  renderGrupo(els.listaListos, listos, "Nada listo por entregar todavía.", {
    ruta: "entregar",
    etiqueta: "Marcar entregado ✓",
  });
  renderGrupo(els.listaPendientes, pendientes, "No hay cobros pendientes.", null);
  renderGrupo(els.listaEntregados, entregados, "Aún no hay entregas recientes.", null);

  const hora = new Date().toLocaleTimeString("es-MX");
  els.updatedAt.textContent = `Tablero actualizado a las ${hora}. Se refresca cada 10 segundos.`;
}

function tarjetaRevision(pago) {
  const articulo = document.createElement("article");
  articulo.className = "pedido en-revision";
  const recibido =
    pago.monto_recibido == null ? "monto ilegible" : formatoMoneda.format(pago.monto_recibido);
  [
    ["folio", pago.folio],
    ["pedido-amount", `Recibido: ${recibido}`],
    ["pedido-productos", `Esperado: ${formatoMoneda.format(pago.monto_esperado)}`],
    ["pedido-meta", `${pago.motivo} · ${new Date(pago.recibido).toLocaleString("es-MX")}`],
  ].forEach(([clase, texto]) => {
    const parrafo = document.createElement("p");
    parrafo.className = clase;
    parrafo.textContent = texto;
    articulo.appendChild(parrafo);
  });
  return articulo;
}

async function cargarPedidos() {
  const negocioId = estado.negocioId;
  if (!negocioId) return;
  const [pedidos, pagos] = await Promise.all([
    api(`/api/pedidos?negocio_id=${encodeURIComponent(negocioId)}&limit=100`),
    api(`/api/negocios/${negocioId}/pagos-en-revision`),
  ]);
  if (negocioId !== estado.negocioId) return;
  renderizar(Array.isArray(pedidos) ? pedidos : []);
  els.revisionSection.hidden = !pagos.length;
  els.listaRevision.replaceChildren(...pagos.map(tarjetaRevision));
}

function mensajeConfig(mensaje, error) {
  els.configMensaje.textContent = mensaje || "";
  mostrarError(els.configError, error || "");
}

function editarProducto(producto) {
  estado.productoEnEdicion = producto;
  els.productoTitulo.textContent = producto ? `Editar ${producto.nombre}` : "Agregar producto";
  els.productoBtn.textContent = producto ? "Guardar cambios" : "Agregar";
  els.productoCancelar.hidden = !producto;
  els.productoNombre.value = producto ? producto.nombre : "";
  els.productoSku.value = (producto && producto.sku) || "";
  els.productoPrecio.value = producto ? producto.precio : "";
  if (producto) els.productoNombre.focus();
}

// Con los botones desactivados durante la petición no se envía dos veces.
async function guardarConfig(boton, ruta, metodo, cuerpo, mensaje) {
  const negocioId = estado.negocioId;
  boton.disabled = true;
  try {
    await api(`/api/negocios/${negocioId}/${ruta}`, { metodo, cuerpo });
    if (negocioId !== estado.negocioId) return false;
    mensajeConfig(mensaje);
    return true;
  } catch (error) {
    mensajeConfig("", error.message);
    return false;
  } finally {
    boton.disabled = false;
  }
}

function tarjetaProducto(producto) {
  const articulo = document.createElement("article");
  articulo.className = "pedido";
  const nombre = document.createElement("p");
  nombre.className = "folio";
  nombre.textContent = producto.nombre;
  const detalle = document.createElement("p");
  detalle.className = "pedido-meta";
  detalle.textContent = [
    formatoMoneda.format(Number(producto.precio)),
    producto.sku ? `SKU ${producto.sku}` : "Sin SKU",
    producto.activo ? "Activo" : "Inactivo",
  ].join(" · ");

  const acciones = document.createElement("div");
  acciones.className = "producto-acciones";
  const editar = document.createElement("button");
  editar.type = "button";
  editar.className = "btn secondary";
  editar.textContent = "Editar";
  editar.setAttribute("aria-label", `Editar ${producto.nombre}`);
  editar.addEventListener("click", () => editarProducto(producto));

  const alternar = document.createElement("button");
  alternar.type = "button";
  alternar.className = "btn secondary";
  alternar.textContent = producto.activo ? "Desactivar" : "Activar";
  alternar.setAttribute("aria-label", `${alternar.textContent} ${producto.nombre}`);
  alternar.addEventListener("click", async () => {
    const { id } = producto;
    const guardado = await guardarConfig(
      alternar,
      `productos/${id}`,
      "PUT",
      { activo: !producto.activo },
      `${producto.nombre} quedó ${producto.activo ? "inactivo" : "activo"}.`
    );
    if (!guardado) return;
    if (estado.productoEnEdicion && estado.productoEnEdicion.id === id) editarProducto(null);
    await cargarProductos();
  });
  acciones.append(editar, alternar);
  articulo.append(nombre, detalle, acciones);
  return articulo;
}

async function leerConfiguracion() {
  const negocioId = estado.negocioId;
  const config = await api(`/api/negocios/${negocioId}/configuracion`);
  if (negocioId !== estado.negocioId) return null;
  els.listaProductos.replaceChildren(
    ...(config.productos.length
      ? config.productos.map(tarjetaProducto)
      : [crearVacio("Agrega tu primer producto para empezar a vender.")])
  );
  return config;
}

// Solo refresca la lista: no toca lo que se esté escribiendo en los formularios.
async function cargarProductos() {
  try {
    await leerConfiguracion();
  } catch (error) {
    mensajeConfig("", error.message);
  }
}

async function cargarConfiguracion() {
  const negocio = estado.negocios.find((n) => n.id === estado.negocioId);
  const esOwner = Boolean(negocio && negocio.rol === "OWNER");
  els.configuracion.hidden = !esOwner;
  if (!esOwner) return;
  try {
    const config = await leerConfiguracion();
    if (!config) return;
    els.whatsappId.value = config.whatsapp_phone_number_id || "";
    els.bankAccountId.value = config.bank_account_id || "";
    // Sin los valores actuales, guardar borraría las conexiones.
    els.conexionesBtn.disabled = false;
  } catch (error) {
    mensajeConfig("", error.message);
  }
}

async function cargarMe() {
  const datos = await api("/api/me");
  estado.negocios = datos.negocios || [];

  els.negocioSelect.replaceChildren();
  estado.negocios.forEach((negocio) => {
    const opcion = document.createElement("option");
    opcion.value = String(negocio.id);
    opcion.textContent = negocio.rol ? `${negocio.nombre} (${negocio.rol})` : negocio.nombre;
    els.negocioSelect.appendChild(opcion);
  });

  if (!estado.negocios.length) {
    estado.negocioId = null;
    limpiarNegocio();
    mostrarPanel();
    mostrarError(els.panelError, "Tu usuario no tiene un negocio activo asignado.");
    return;
  }

  const guardado = estado.negocios.some((n) => n.id === estado.negocioId);
  if (!guardado) estado.negocioId = estado.negocios[0].id;
  els.negocioSelect.value = String(estado.negocioId);
  sessionStorage.setItem("enlace_negocio_id", String(estado.negocioId));

  mostrarPanel();
  await Promise.all([cargarPedidos(), cargarConfiguracion()]);

  if (!estado.timer) {
    estado.timer = setInterval(() => {
      if (!document.hidden && estado.token) {
        cargarPedidos().catch((error) => mostrarError(els.panelError, error.message));
      }
    }, 10000);
  }
}

els.tabRegisterBtn.addEventListener("click", () => mostrarAuth(true));
els.tabLoginBtn.addEventListener("click", () => mostrarAuth(false));
els.backToLoginBtn.addEventListener("click", () => mostrarAuth(false));

els.registerForm.addEventListener("submit", async (evento) => {
  evento.preventDefault();
  mostrarError(els.registerError, "");
  els.registerBtn.disabled = true;
  els.registerBtn.textContent = "Creando tu cuenta…";
  try {
    const datos = await api("/auth/register", {
      metodo: "POST",
      cuerpo: {
        negocio_nombre: els.regNegocioNombre.value.trim(),
        email: els.regEmail.value.trim(),
        password: els.regPassword.value,
      },
    });
    estado.token = datos.token;
    sessionStorage.setItem("enlace_token", datos.token);
    els.regPassword.value = "";
    mostrarAuth(false);
    await cargarMe();
  } catch (error) {
    mostrarError(els.registerError, error.message || "No pudimos crear tu cuenta.");
  } finally {
    els.registerBtn.disabled = false;
    els.registerBtn.textContent = "Crear cuenta y entrar →";
  }
});

els.loginForm.addEventListener("submit", async (evento) => {
  evento.preventDefault();
  mostrarError(els.loginError, "");
  els.loginBtn.disabled = true;
  els.loginBtn.textContent = "Entrando…";
  try {
    const datos = await api("/auth/login", {
      metodo: "POST",
      cuerpo: {
        email: els.email.value.trim(),
        password: els.password.value,
      },
    });
    estado.token = datos.token;
    sessionStorage.setItem("enlace_token", datos.token);
    els.password.value = "";
    await cargarMe();
  } catch (error) {
    mostrarError(els.loginError, error.message || "No pudimos iniciar sesión.");
  } finally {
    els.loginBtn.disabled = false;
    els.loginBtn.textContent = "Entrar al panel →";
  }
});

els.negocioSelect.addEventListener("change", async () => {
  estado.negocioId = Number(els.negocioSelect.value) || null;
  if (estado.negocioId) {
    sessionStorage.setItem("enlace_negocio_id", String(estado.negocioId));
  }
  limpiarNegocio();
  try {
    await Promise.all([cargarPedidos(), cargarConfiguracion()]);
  } catch (error) {
    mostrarError(els.panelError, error.message);
  }
});

els.productoForm.addEventListener("submit", async (evento) => {
  evento.preventDefault();
  const producto = estado.productoEnEdicion;
  const guardado = await guardarConfig(
    els.productoBtn,
    producto ? `productos/${producto.id}` : "productos",
    producto ? "PUT" : "POST",
    {
      nombre: els.productoNombre.value,
      sku: els.productoSku.value,
      precio: els.productoPrecio.value.trim(),
      activo: producto ? producto.activo : true,
    },
    "Producto guardado."
  );
  if (!guardado) return;
  editarProducto(null);
  await cargarProductos();
});

els.productoCancelar.addEventListener("click", () => editarProducto(null));

els.conexionesForm.addEventListener("submit", async (evento) => {
  evento.preventDefault();
  await guardarConfig(
    els.conexionesBtn,
    "configuracion",
    "PUT",
    {
      whatsapp_phone_number_id: els.whatsappId.value,
      bank_account_id: els.bankAccountId.value,
    },
    "Conexiones guardadas."
  );
});

els.filterButtons.forEach((boton) => {
  boton.addEventListener("click", () => {
    estado.filtro = boton.dataset.filtro;
    els.filterButtons.forEach((otro) =>
      otro.classList.toggle("active", otro === boton)
    );
    renderizar(estado.pedidos);
  });
});

els.refreshBtn.addEventListener("click", async () => {
  mostrarError(els.panelError, "");
  try {
    await cargarPedidos();
  } catch (error) {
    mostrarError(els.panelError, error.message);
  }
});

els.qrCerrar.addEventListener("click", () => els.qrDialog.close());

els.logoutBtn.addEventListener("click", () => cerrarSesion(""));

if (estado.token) {
  cargarMe().catch((error) => {
    cerrarSesion(error.message || "Tu sesión expiró. Vuelve a entrar.");
  });
} else {
  mostrarLogin("");
}
