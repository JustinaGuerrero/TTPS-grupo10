# Ministerio de Salud (simulación local)

> **No hay API del Ministerio.** El sistema simula la autorización ministerial (E29) por su
> cuenta, en `sistema/src/integraciones/ministerio.py`. No usa HTTP, ni `MINISTERIO_URL`, ni
> `MINISTERIO_KEY`, ni `USE_MOCKS`: simula igual en desarrollo, en tests y en la demo.

El Ministerio autoriza que las muestras de un sample set salgan del país hacia el laboratorio de
secuenciación de Corea (E29).

## Cómo simula

`ministerio.autorizar(ccb, sample_set_id, cantidad)` devuelve `Autorizacion(numero, pdf)`:

1. Lee los pacientes del CCB, el Excel (.xlsx) del sample set, con openpyxl. La primera fila es el
   encabezado y hay una fila por estudio: estudio, DNI, nombre, apellido y fecha de nacimiento.
2. Genera el número `AUT-<año>-<id del sample set con 6 dígitos>`, por ejemplo `AUT-2026-000012`.
   Un reintento del mismo sample set da el mismo número.
3. Arma el PDF de autorización con reportlab, la misma librería del PDF del cupón. Trae el número,
   la fecha, el sample set y la tabla de pacientes.

## Errores

Si el CCB no se puede leer, no tiene pacientes, tiene una cantidad distinta de `cantidad`, o falla
el armado del PDF, se lanza `ErrorDeIntegracion`. El sample set queda Cerrado, sus estudios en
Pendiente de autorización ministerial, y el administrativo recibe un aviso y puede reintentar desde
la pantalla del sample set (G8).

## Si llega una API real

Cambia solo `ministerio.py`: mismo `autorizar(ccb, sample_set_id, cantidad)` y mismo `Autorizacion`.