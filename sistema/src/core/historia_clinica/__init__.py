"""Historia clínica del paciente (requerimiento del 23/11, G29): E48 Dar acceso a la historia
clínica. E49 Consultar historia clínica agrega acá sus funciones.
"""

from src.core.historia_clinica.modelos import AccesoHistoriaClinica
from src.core.historia_clinica.servicios import (
    CAMPO_DEL_REGISTRO,
    MEDICOS_POR_BUSQUEDA,
    ErrorDeAcceso,
    MedicoHabilitado,
    dar_acceso,
    descripcion_del_medico,
    link_de_la_historia,
    medicos_disponibles,
    medicos_habilitados,
    paciente_del_usuario,
    puede_ver,
)

__all__ = [
    "CAMPO_DEL_REGISTRO",
    "MEDICOS_POR_BUSQUEDA",
    "AccesoHistoriaClinica",
    "ErrorDeAcceso",
    "MedicoHabilitado",
    "dar_acceso",
    "descripcion_del_medico",
    "link_de_la_historia",
    "medicos_disponibles",
    "medicos_habilitados",
    "paciente_del_usuario",
    "puede_ver",
]
