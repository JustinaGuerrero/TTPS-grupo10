"""E12 Solicitar reanálisis: otros genes del mismo exoma, sin nueva extracción ni nueva lectura.

El médico tratante elige, sobre un estudio Finalizado, una patología lisosomal nueva, genes a mano
o las dos cosas. El sistema pide a Apigen los genes de la patología (genes_para de E10), crea el
análisis siguiente de tipo reanálisis, ya disponible para los bioinformáticos, y devuelve el
estudio a En área de bioinformática con los mismos datos crudos.

Sin costo (O8): no hay presupuesto ni asiento. Una sospecha nueva va por acá y no por un segundo
estudio (O17, O20). Si Apigen falla, se lanza ErrorDeIntegracion antes de insertar nada.
No hace commit: lo decide el controlador.
"""

from collections.abc import Iterable
from datetime import datetime

from src.core.analisis.servicios import LINK_DE_PENDIENTES, ErrorDeAnalisis
from src.core.auditoria import Accion, Entidad, registrar
from src.core.calendario import ahora as ahora_en_argentina
from src.core.database import db
from src.core.estudios import EstadoEstudio, Estudio, cambiar_estado
from src.core.estudios.alta import genes_para, validar_genes_a_mano
from src.core.estudios.analisis_patologias import AnalisisPatologia
from src.core.estudios.modelos import Analisis, AnalisisGen, TipoAnalisis
from src.core.notificaciones import notificar
from src.core.patologias.modelos import Patologia
from src.core.usuarios import listar_activos_por_rol, roles
from src.core.usuarios.alta import ErrorDeValidacion
from src.core.usuarios.modelos import Usuario


def solicitar_reanalisis(
    estudio: Estudio,
    medico: Usuario,
    patologia: Patologia | None = None,
    genes: Iterable[str] = (),
    evalua_hallazgos: bool = False,
    ahora: datetime | None = None,
) -> Analisis:
    """E12.3 a E12.6: crea el reanálisis y devuelve el estudio a En área de bioinformática.

    Lanza ErrorDeAnalisis si `medico` no es el médico tratante del estudio, si el estudio no está
    Finalizado o si todavía tiene un análisis abierto; ErrorDeValidacion si no hay patología ni
    genes, si la patología está inactiva o si un gen no existe; y ErrorDeIntegracion si Apigen
    no responde. En esos casos no se crea nada.
    """
    momento = ahora or ahora_en_argentina()
    if not medico.tiene_rol(roles.MEDICO_TRATANTE) or estudio.medico_tratante_id != medico.id:
        raise ErrorDeAnalisis("Solo el médico tratante del paciente solicita un reanálisis.")
    if estudio.estado != EstadoEstudio.FINALIZADO:
        raise ErrorDeAnalisis(
            f"El estudio {estudio.codigo} está {estudio.estado.nombre}: el reanálisis se "
            "solicita con el estudio Finalizado."
        )
    anterior = estudio.analisis_actual
    if anterior.finalizado_en is None:
        raise ErrorDeAnalisis(
            f"El estudio {estudio.codigo} todavía tiene el análisis n.° {anterior.numero} abierto."
        )

    pedidos = [g for g in genes if g and g.strip()]
    if patologia is None and not pedidos:
        raise ErrorDeValidacion({"patologia": "Elegí una patología o al menos un gen."})
    if patologia is not None and not patologia.activa:
        raise ErrorDeValidacion({"patologia": "La patología elegida no está activa."})

    # Apigen antes de insertar: si falla, no queda nada a medias.
    de_apigen = genes_para([patologia]) if patologia is not None else []
    a_mano = [g for g in validar_genes_a_mano(pedidos) if g not in de_apigen]

    analisis = Analisis(
        numero=anterior.numero + 1,
        tipo=TipoAnalisis.REANALISIS,
        evalua_hallazgos_secundarios=evalua_hallazgos,
        solicitado_por=medico.id,
        disponible_en=momento,
        genes=[AnalisisGen(gen_simbolo=gen, agregado_a_mano=False) for gen in de_apigen]
        + [AnalisisGen(gen_simbolo=gen, agregado_a_mano=True) for gen in a_mano],
    )
    estudio.analisis.append(analisis)
    db.session.flush()
    if patologia is not None:
        db.session.add(AnalisisPatologia(analisis_id=analisis.id, patologia_id=patologia.id))

    registrar(
        Entidad.ESTUDIO,
        estudio.id,
        medico,
        Accion.MODIFICACION,
        {
            "genes": (None, ", ".join(sorted([*de_apigen, *a_mano]))),
            "patologias": (None, patologia.nombre if patologia is not None else None),
            "genes_a_mano": (None, ", ".join(a_mano)),
            "evalua_hallazgos_secundarios": (None, evalua_hallazgos),
        },
        detalle=f"Reanálisis: análisis n.° {analisis.numero}",
    )
    cambiar_estado(estudio, EstadoEstudio.EN_AREA_BIOINFORMATICA, medico, "Reanálisis solicitado")
    _avisar_a_bioinformaticos(estudio)
    return analisis


def _avisar_a_bioinformaticos(estudio: Estudio) -> None:
    urgente = "Pompe urgente: " if estudio.pompe_urgente else ""
    for bioinformatico in listar_activos_por_rol(roles.BIOINFORMATICO):
        notificar(
            bioinformatico,
            f"{urgente}Reanálisis para analizar",
            f"El médico tratante pidió un reanálisis del estudio {estudio.codigo}, con los mismos "
            "datos crudos. Ya está en la lista de pendientes del área de bioinformática.",
            LINK_DE_PENDIENTES,
            estudio=estudio,
        )
