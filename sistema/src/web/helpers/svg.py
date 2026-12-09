"""Respuesta HTTP para un SVG que viene de otra API (el familiograma).

Un SVG abierto directo en el navegador puede ejecutar scripts, así que además de filtrarlo al
recibirlo se lo sirve con una política que lo deja solo como imagen. En la página se muestra con
<img>, donde el navegador nunca ejecuta scripts.
"""

from io import BytesIO

from flask import Response, send_file

POLITICA_DE_SEGURIDAD = "default-src 'none'; style-src 'unsafe-inline'; sandbox"


def respuesta_svg(contenido: bytes, nombre: str, *, descargar: bool = False) -> Response:
    respuesta = send_file(
        BytesIO(contenido),
        mimetype="image/svg+xml",
        as_attachment=descargar,
        download_name=nombre,
    )
    respuesta.headers["Content-Security-Policy"] = POLITICA_DE_SEGURIDAD
    respuesta.headers["X-Content-Type-Options"] = "nosniff"
    return respuesta
