"""Historia clínica del paciente (requerimiento del 23/11, G29): E48 Dar acceso a la historia
clínica y E49 Consultar historia clínica.
"""

from src.core.historia_clinica.modelos import AccesoHistoriaClinica
from src.core.historia_clinica.servicios import (
    CAMPO_DEL_REGISTRO,
    MEDICOS_POR_BUSQUEDA,
    AnalisisDeLaHistoria,
    ErrorDeAcceso,
    HistoriaClinica,
    MedicoHabilitado,
    PacienteVisible,
    analisis_del_paciente,
    buscar_paciente,
    dar_acceso,
    descripcion_del_medico,
    historia_de,
    link_de_la_historia,
    medicos_disponibles,
    medicos_habilitados,
    paciente_del_usuario,
    pacientes_visibles,
    puede_ver,
)

__all__ = [
    "CAMPO_DEL_REGISTRO",
    "MEDICOS_POR_BUSQUEDA",
    "AccesoHistoriaClinica",
    "AnalisisDeLaHistoria",
    "ErrorDeAcceso",
    "HistoriaClinica",
    "MedicoHabilitado",
    "PacienteVisible",
    "analisis_del_paciente",
    "buscar_paciente",
    "dar_acceso",
    "descripcion_del_medico",
    "historia_de",
    "link_de_la_historia",
    "medicos_disponibles",
    "medicos_habilitados",
    "paciente_del_usuario",
    "pacientes_visibles",
    "puede_ver",
]
