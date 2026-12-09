// E44: la sugerencia del CDSS en el alta del paciente. Cada vez que cambian los síntomas del
// paciente (con una espera entre cambios), manda sus códigos SNOMED a POST /cdss/sugerencia y
// muestra la patología sugerida, con un botón para agregarla al diagnóstico presuntivo. El CDSS
// sugiere, no valida: el diagnóstico lo decide el médico y se valida al guardar (E08).
(() => {
  "use strict";

  const panel = document.querySelector("[data-sugerencia-cdss]");
  if (!panel) return;

  const form = panel.closest("form");
  const contenido = panel.querySelector("[data-cdss-contenido]");
  const campo = document.getElementById(panel.dataset.buscadorSintomas);
  const buscador = campo && campo.closest("[data-buscador]");
  const elegidos = buscador && buscador.querySelector("[data-elegidos]");
  const select = document.getElementById("patologias");
  if (!form || !elegidos) return;

  const ESPERA_MS = 700;
  let temporizador = null;
  let ultimoPedido = 0;

  function codigos() {
    return Array.from(elegidos.querySelectorAll('input[type="hidden"]'))
      .map((input) => input.value.split("|")[0].trim())
      .filter(Boolean);
  }

  function texto(etiqueta, clase, valor) {
    const elemento = document.createElement(etiqueta);
    if (clase) elemento.className = clase;
    elemento.textContent = valor;
    return elemento;
  }

  function agregarAlDiagnostico(id, boton) {
    const opcion = select && select.querySelector(`option[value="${id}"]`);
    if (!opcion) return;
    opcion.selected = true;
    select.dispatchEvent(new Event("change", { bubbles: true }));
    boton.disabled = true;
    boton.textContent = "Agregada al diagnóstico";
  }

  function mostrar(datos) {
    contenido.replaceChildren();
    if (datos.compatible === false) {
      contenido.append(
        texto("div", "alert alert-warning mb-0 py-2", datos.mensaje || "No compatible con patologías lisosomales"),
      );
      return;
    }
    if (!datos.patologias || datos.patologias.length === 0) {
      panel.hidden = true;
      return;
    }
    const lista = document.createElement("ul");
    lista.className = "list-unstyled mb-0";
    datos.patologias.forEach((patologia) => {
      const fila = document.createElement("li");
      fila.className = "d-flex flex-wrap align-items-center gap-2 mb-1";
      fila.append(texto("span", "fw-semibold", patologia.nombre));
      if (patologia.id !== null && select) {
        const boton = texto("button", "btn btn-outline-primary btn-sm", "Agregar al diagnóstico");
        boton.type = "button";
        boton.addEventListener("click", () => agregarAlDiagnostico(patologia.id, boton));
        const opcion = select.querySelector(`option[value="${patologia.id}"]`);
        if (opcion && opcion.selected) {
          boton.disabled = true;
          boton.textContent = "Ya está en el diagnóstico";
        }
        fila.append(boton);
      }
      lista.append(fila);
    });
    contenido.append(lista);
    const otras = (datos.ranking || []).filter(
      (fila) => !datos.patologias.some((p) => p.nombre === fila.nombre),
    );
    if (otras.length) {
      contenido.append(
        texto("div", "small text-body-secondary mt-1", `También coinciden: ${otras.map((p) => p.nombre).join(", ")}.`),
      );
    }
  }

  async function consultar() {
    const lista = codigos();
    if (lista.length === 0) {
      panel.hidden = true;
      contenido.replaceChildren();
      return;
    }
    const pedido = ++ultimoPedido;
    panel.hidden = false;
    contenido.replaceChildren(texto("span", "small text-body-secondary", "Consultando al CDSS…"));
    try {
      const csrf = form.querySelector('[name="csrf_token"]').value;
      const respuesta = await fetch(panel.dataset.url, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRFToken": csrf, Accept: "application/json" },
        body: JSON.stringify({ sintomas: lista }),
      });
      const datos = await respuesta.json();
      if (pedido !== ultimoPedido) return; // llegó la respuesta de un pedido viejo
      if (!respuesta.ok) {
        contenido.replaceChildren(
          texto("span", "small text-body-secondary", `Sin sugerencia del CDSS: ${datos.error || "no respondió"}.`),
        );
        return;
      }
      mostrar(datos);
    } catch {
      if (pedido !== ultimoPedido) return;
      contenido.replaceChildren(
        texto("span", "small text-body-secondary", "Sin sugerencia del CDSS: no respondió."),
      );
    }
  }

  function programar() {
    clearTimeout(temporizador);
    temporizador = setTimeout(consultar, ESPERA_MS);
  }

  new MutationObserver(programar).observe(elegidos, { childList: true });
  if (codigos().length) programar();
})();
