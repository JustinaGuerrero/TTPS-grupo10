# Transcripción del resumen de historia clínica (sin API)

La transcripción no es un módulo de ningún grupo (G19): la elige el grupo. Se usa la **Web Speech
API** del navegador, así que no hay URL, clave ni backend.

## Cómo funciona (E09.3)

En el alta del paciente, el médico tratante toca **Dictar resumen** y habla. El navegador
transcribe en español de Argentina (`es-AR`) y el texto va apareciendo en el campo del resumen;
lo dictado se agrega a lo que ya estaba escrito. **Detener** termina el dictado, que también
termina solo si el navegador corta (por ejemplo, tras un silencio largo).

Mientras dicta, el formulario graba el audio original (`MediaRecorder`). Viaja con el alta y se
guarda en Storage como `pacientes/<id>/resumen-audio.webm` (`resumen_audio_path`), igual que antes.

El médico siempre puede corregir el texto o escribirlo a mano: el resumen es un campo obligatorio
del formulario y se valida en el servidor como cualquier otro.

Todo el código está en `sistema/src/web/static/js/alta_paciente.js`.

## Límites

| Qué | Detalle |
|---|---|
| Navegadores | Chrome y Edge. En los que no tienen la API (Firefox), el botón no aparece y el resumen se escribe |
| Contexto seguro | Solo con HTTPS o en `localhost`; el navegador pide permiso para el micrófono |
| Privacidad | En Chrome, el audio lo procesa el servicio de reconocimiento de voz de Google |
| Errores | Sin permiso de micrófono, sin micrófono, sin voz o sin conexión: se muestra el motivo y el texto se escribe o corrige a mano |
