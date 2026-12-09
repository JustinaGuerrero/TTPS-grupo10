// Interacciones del alta clínica: familiares repetibles y dictado del resumen.
(() => {
  "use strict";

  const form = document.querySelector('form[action$="/pacientes/nuevo"], form[data-pacientes-alta]');
  if (!form) return;

  const familiares = form.querySelector("[data-familiares]");
  const plantilla = form.querySelector("[data-familiar-template]");
  const botonAgregar = form.querySelector("[data-agregar-familiar]");

  function renumerar() {
    familiares.querySelectorAll("[data-familiar]").forEach((fila, indice) => {
      fila.querySelectorAll("*").forEach((elemento) => {
        for (const atributo of ["id", "for"]) {
          if (elemento.hasAttribute(atributo)) {
            elemento.setAttribute(
              atributo,
              elemento.getAttribute(atributo).replace(/-\d+$/, `-${indice}`),
            );
          }
        }
        for (const atributo of ["name", "data-nombre"]) {
          if (elemento.hasAttribute(atributo)) {
            elemento.setAttribute(
              atributo,
              elemento
                .getAttribute(atributo)
                .replace(/familiares_sintomas_\d+$/, `familiares_sintomas_${indice}`)
                .replace(/familiares_patologias_\d+$/, `familiares_patologias_${indice}`),
            );
          }
        }
      });
    });
  }

  botonAgregar.addEventListener("click", () => {
    const fragmento = plantilla.content.cloneNode(true);
    const indice = familiares.querySelectorAll("[data-familiar]").length;
    fragmento.querySelectorAll("*").forEach((elemento) => {
      for (const atributo of ["id", "for", "name", "data-nombre"]) {
        if (elemento.hasAttribute(atributo)) {
          elemento.setAttribute(
            atributo,
            elemento.getAttribute(atributo).replaceAll("__INDICE__", String(indice)),
          );
        }
      }
    });
    familiares.append(fragmento);
    renumerar();
    const ultima = familiares.querySelector("[data-familiar]:last-child");
    if (ultima) {
      ultima.querySelector("select[name=familiares_parentesco]").focus();
    }
  });

  familiares.addEventListener("click", (evento) => {
    const boton = evento.target.closest("[data-quitar-familiar]");
    if (!boton) return;
    boton.closest("[data-familiar]").remove();
    if (familiares.querySelectorAll("[data-familiar]").length === 0) {
      botonAgregar.click();
      const ultima = familiares.querySelector("[data-familiar]:last-child");
      if (ultima) ultima.querySelector("select[name=familiares_parentesco]").value = "";
    }
    renumerar();
  });

  // Dictado del resumen (E09.3, G19): lo transcribe el navegador con la Web Speech API, sin
  // backend ni clave. Mientras tanto se graba el audio original, que se guarda con el alta.
  const dictar = form.querySelector("[data-dictar]");
  const detener = form.querySelector("[data-detener]");
  const estado = form.querySelector("[data-transcripcion-estado]");
  const entradaAudio = form.querySelector("[data-audio]");
  const resumen = form.querySelector("#resumen_historia_clinica");
  const Reconocimiento = window.SpeechRecognition || window.webkitSpeechRecognition;

  if (!Reconocimiento) {
    dictar.hidden = true;
    detener.hidden = true;
    estado.textContent =
      "Este navegador no permite dictar (probá con Chrome o Edge). Podés escribir el resumen.";
    return;
  }

  const ERRORES = {
    "not-allowed": "El navegador no tiene permiso para usar el micrófono.",
    "service-not-allowed": "El navegador no permite el dictado en esta página.",
    "audio-capture": "No se encontró un micrófono.",
    "no-speech": "No se escuchó nada. Probá de nuevo más cerca del micrófono.",
    network: "Sin conexión con el servicio de dictado del navegador.",
  };

  let reconocimiento = null;
  let grabador = null;
  let flujo = null;
  let fragmentos = [];
  let textoAnterior = "";
  let dictado = "";
  let huboError = false;

  function unir(...partes) {
    return partes.join(" ").replace(/\s+/g, " ").trim();
  }

  dictar.addEventListener("click", async () => {
    huboError = false;
    try {
      flujo = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch {
      estado.textContent = `${ERRORES["not-allowed"]} Podés escribir el resumen.`;
      return;
    }
    empezarGrabacion();

    // Lo dictado se agrega a lo que ya estaba escrito.
    textoAnterior = resumen.value;
    dictado = "";
    reconocimiento = new Reconocimiento();
    reconocimiento.lang = "es-AR";
    reconocimiento.continuous = true;
    reconocimiento.interimResults = true;
    reconocimiento.addEventListener("result", (evento) => {
      let provisorio = "";
      for (let i = evento.resultIndex; i < evento.results.length; i += 1) {
        const resultado = evento.results[i];
        if (resultado.isFinal) dictado = unir(dictado, resultado[0].transcript);
        else provisorio += resultado[0].transcript;
      }
      resumen.value = unir(textoAnterior, dictado, provisorio);
    });
    reconocimiento.addEventListener("error", (evento) => {
      huboError = true;
      const mensaje = ERRORES[evento.error] || "No se pudo dictar.";
      estado.textContent = `${mensaje} Podés escribir o corregir el resumen.`;
    });
    reconocimiento.addEventListener("end", terminar);
    try {
      reconocimiento.start();
    } catch {
      huboError = true;
      terminar();
      estado.textContent = "No se pudo empezar el dictado. Podés escribir el resumen.";
      return;
    }
    dictar.disabled = true;
    detener.disabled = false;
    estado.textContent = "Escuchando… hablá y el texto aparece en el resumen.";
  });

  detener.addEventListener("click", () => {
    detener.disabled = true;
    if (reconocimiento) reconocimiento.stop();
  });

  function terminar() {
    // Llega después de "Detener" o cuando el navegador corta solo (por ejemplo, un silencio largo).
    resumen.value = unir(textoAnterior, dictado);
    detenerGrabacion();
    reconocimiento = null;
    dictar.disabled = false;
    detener.disabled = true;
    if (!huboError) {
      estado.textContent = "Listo: revisá y corregí el texto antes de guardar.";
    }
  }

  function empezarGrabacion() {
    if (!window.MediaRecorder) return;
    try {
      fragmentos = [];
      grabador = new MediaRecorder(flujo);
      grabador.addEventListener("dataavailable", (evento) => {
        if (evento.data.size) fragmentos.push(evento.data);
      });
      grabador.addEventListener("stop", adjuntarAudio, { once: true });
      grabador.start();
    } catch {
      grabador = null;
    }
  }

  function detenerGrabacion() {
    if (grabador && grabador.state !== "inactive") grabador.stop();
    if (flujo) flujo.getTracks().forEach((pista) => pista.stop());
    flujo = null;
  }

  function adjuntarAudio() {
    // El audio original viaja con el formulario y se guarda en Storage al dar de alta.
    if (!fragmentos.length) return;
    const blob = new Blob(fragmentos, { type: grabador.mimeType || "audio/webm" });
    const archivo = new File([blob], "resumen.webm", { type: "audio/webm" });
    const transferencia = new DataTransfer();
    transferencia.items.add(archivo);
    entradaAudio.files = transferencia.files;
  }
})();
