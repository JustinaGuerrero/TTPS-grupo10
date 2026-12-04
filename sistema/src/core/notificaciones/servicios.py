"""Reglas de las notificaciones (decisión S11, E39).

notificar() guarda el aviso en la lista de pendientes del usuario y le manda el mail. Algunos
avisos salen además por WhatsApp. El mail y el WhatsApp salen por el módulo de avisos (módulo 7)
si AVISOS_URL está configurada; el mail tiene respaldo por SMTP. Ninguna función hace commit: lo
decide quien llama, como en src/core/usuarios.
"""

import logging
import re
from datetime import UTC, datetime

import sqlalchemy as sa

from src.core.database import db
from src.core.estudios.modelos import Estudio
from src.core.notificaciones.modelos import Aviso
from src.core.paginacion import Pagina, paginar
from src.core.usuarios.modelos import Usuario
from src.integraciones import avisos as modulo_de_avisos
from src.integraciones import mail
from src.integraciones.base import ErrorDeIntegracion

AVISOS_POR_PAGINA = 20

log = logging.getLogger(__name__)


def notificar(
    usuario: Usuario,
    asunto: str,
    mensaje: str,
    link: str,
    estudio: Estudio | None = None,
    whatsapp: bool = False,
) -> Aviso:
    """Publica un aviso en la lista de pendientes de `usuario` y le manda el mismo aviso por mail.

    Con `whatsapp=True` también lo manda por WhatsApp, si el usuario tiene teléfono y el módulo
    de avisos tiene WhatsApp habilitado (AVISOS_WHATSAPP). Solo lo usan el recordatorio de turno y la orden del
    día del transportista; el WhatsApp no tiene respaldo: si no sale, no sale, y el aviso queda
    con whatsapp_enviado_en nulo.

    `link` es la ruta de la tarea pendiente dentro del sistema (por ejemplo, la de url_for()); el
    mail lleva el link absoluto. Si el mail no sale, el aviso se guarda igual con
    mail_enviado_en nulo: una falla del correo no rompe el escenario que notifica.

    El mail sale en el momento, antes del commit de quien llama: si después se hace rollback,
    el mail ya salió aunque el aviso no quede guardado.

    Lanza ValueError si falta el asunto o el mensaje, o si `link` no es una ruta del sistema.
    """
    asunto = (asunto or "").strip()
    mensaje = (mensaje or "").strip()
    link = (link or "").strip()
    if not asunto or not mensaje:
        raise ValueError("La notificación necesita asunto y mensaje.")
    if not link.startswith("/") or link.startswith("//"):
        raise ValueError(f"El link de la notificación tiene que ser una ruta del sistema: {link!r}")

    aviso = Aviso(
        usuario=usuario,
        asunto=asunto,
        mensaje=mensaje,
        link=link,
        estudio_id=estudio.id if estudio is not None else None,
    )
    db.session.add(aviso)
    db.session.flush()

    if _mandar_mail(aviso, usuario, asunto, mensaje, link):
        aviso.mail_enviado_en = datetime.now(UTC)
    if whatsapp and _mandar_whatsapp(aviso, usuario, asunto, mensaje, link):
        aviso.whatsapp_enviado_en = datetime.now(UTC)
    return aviso


def avisos_de(usuario: Usuario, pagina: int = 1) -> Pagina[Aviso]:
    """Avisos del usuario, los más nuevos primero, de a AVISOS_POR_PAGINA."""
    consulta = (
        sa.select(Aviso)
        .where(Aviso.usuario_id == usuario.id)
        .order_by(Aviso.creada_en.desc(), Aviso.id.desc())
    )
    return paginar(consulta, pagina, AVISOS_POR_PAGINA)


def contar_sin_leer(usuario: Usuario) -> int:
    consulta = (
        sa.select(sa.func.count())
        .select_from(Aviso)
        .where(Aviso.usuario_id == usuario.id, Aviso.leida_en.is_(None))
    )
    return db.session.scalar(consulta) or 0


def marcar_leido(aviso_id: int, usuario: Usuario) -> Aviso | None:
    """Marca leído el aviso y lo devuelve. Devuelve None si no existe o es de otro usuario."""
    aviso = db.session.get(Aviso, aviso_id)
    if aviso is None or aviso.usuario_id != usuario.id:
        return None
    if aviso.leida_en is None:
        aviso.leida_en = datetime.now(UTC)
    return aviso


def _mandar_mail(aviso: Aviso, usuario: Usuario, asunto: str, mensaje: str, link: str) -> bool:
    """Manda el mail por el módulo de avisos; si no está configurado o falla, por SMTP."""
    cuerpo = _cuerpo_del_mail(usuario, mensaje, link)
    if modulo_de_avisos.configurado():
        try:
            modulo_de_avisos.enviar_mail(
                usuario.email,
                asunto,
                cuerpo,
                idempotency_key=f"aviso-{aviso.id}",
                referencia=f"AVISO-{aviso.id}",
            )
        except ErrorDeIntegracion as error:
            log.warning("El módulo de avisos no mandó el mail «%s»: %s", asunto, error.mensaje)
        else:
            return True
    return mail.enviar(usuario.email, asunto, cuerpo)


def _mandar_whatsapp(aviso: Aviso, usuario: Usuario, asunto: str, mensaje: str, link: str) -> bool:
    """Manda el WhatsApp por el módulo de avisos. Sin respaldo: devuelve False si no sale."""
    telefono = re.sub(r"[^\d+]", "", usuario.telefono or "")
    if not telefono or not modulo_de_avisos.whatsapp_disponible():
        return False
    texto = f"{asunto}: {mensaje}\nVer en el sistema: {mail.url_absoluta(link)}"
    try:
        modulo_de_avisos.enviar_whatsapp(
            telefono, texto, idempotency_key=f"aviso-{aviso.id}-whatsapp"
        )
    except ErrorDeIntegracion as error:
        log.warning("El módulo de avisos no mandó el WhatsApp «%s»: %s", asunto, error.mensaje)
        return False
    return True


def _cuerpo_del_mail(usuario: Usuario, mensaje: str, link: str) -> str:
    return (
        f"Hola, {usuario.nombre}:\n\n"
        f"{mensaje}\n\n"
        f"Ver en el sistema: {mail.url_absoluta(link)}\n\n"
        "--\n"
        "Laboratorio central · Sistema de exoma clínico\n"
        "Este mail se envió automáticamente: no lo respondas.\n"
    )
