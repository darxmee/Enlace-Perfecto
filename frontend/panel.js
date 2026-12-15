const estado = {
  token: sessionStorage.getItem("enlace_token") || "",
  negocioId: Number(sessionStorage.getItem("enlace_negocio_id") || 0) || null,
  negocios: [],
  pedidos: [],
  filtro: "todos",
  timer: null,
  qrPedidoId: null,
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
  els.qrDialog.close();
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

function cerrarSesion(mensaje) {
  estado.token = "";
  estado.negocioId = null;
  estado.negocios = [];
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
    boton.disabled = true;
    try {
      const { imagen } = await api(`/api/pedidos/${pedido.id}/qr`);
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
    renderizar([]);
    mostrarError(els.panelError, "Tu usuario no tiene un negocio activo asignado.");
    return;
  }

  const guardado = estado.negocios.some((n) => n.id === estado.negocioId);
  if (!guardado) estado.negocioId = estado.negocios[0].id;
  els.negocioSelect.value = String(estado.negocioId);
  sessionStorage.setItem("enlace_negocio_id", String(estado.negocioId));

  mostrarPanel();
  await cargarPedidos();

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
  try {
    await cargarPedidos();
  } catch (error) {
    mostrarError(els.panelError, error.message);
  }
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
