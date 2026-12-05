"""Fábrica de la aplicación Flask."""

import os

from cachelib import FileSystemCache
from dotenv import load_dotenv
from flask import Flask
from flask_session import Session

from src.core import database
from src.integraciones import mail
from src.web import comandos, errores, tareas
from src.web.config import CONFIGS
from src.web.controllers import (
    auditoria,
    autenticacion,
    avisos,
    bioinformatica,
    bot,
    cdss,
    chatbot,
    coberturas,
    cuotas,
    cupones,
    datos_crudos,
    estudios,
    historia_clinica,
    historial,
    inicio,
    logistica,
    pacientes,
    pagos,
    patologias,
    registro,
    sample_sets,
    snomed,
    turnos,
    usuarios,
)
from src.web.helpers import auth, formato, menu
from src.web.helpers.csrf import csrf


def create_app(env: str | None = None) -> Flask:
    """Crea la app. `env` es development, testing o production (por defecto, APP_ENV)."""
    load_dotenv()
    env = env or os.getenv("APP_ENV", "development")
    if env not in CONFIGS:
        raise ValueError(f"APP_ENV desconocido: {env!r}. Opciones: {', '.join(CONFIGS)}")

    app = Flask(__name__)
    app.config.from_object(CONFIGS[env]())

    database.init_app(app)
    _init_sesion(app)
    auth.init_app(app)
    # Después de auth: si el token falla, la página de error ya conoce al usuario logueado.
    csrf.init_app(app)
    auth.init_guardia_cambio_contrasena(app)
    menu.init_app(app)
    formato.init_app(app)
    comandos.registrar(app)
    mail.init_app(app)
    tareas.init_app(app)

    app.register_blueprint(autenticacion.bp)
    app.register_blueprint(registro.bp)
    app.register_blueprint(inicio.bp)
    app.register_blueprint(avisos.bp)
    app.register_blueprint(usuarios.bp)
    app.register_blueprint(historial.bp)
    app.register_blueprint(chatbot.bp)
    app.register_blueprint(pacientes.bp)

    app.register_blueprint(patologias.bp)
    app.register_blueprint(snomed.bp)
    app.register_blueprint(pagos.bp)
    app.register_blueprint(auditoria.bp)
    app.register_blueprint(cupones.bp)
    app.register_blueprint(turnos.bp)
    app.register_blueprint(estudios.bp)
    app.register_blueprint(coberturas.bp)
    app.register_blueprint(bot.bp)
    app.register_blueprint(logistica.bp)
    app.register_blueprint(datos_crudos.bp)
    app.register_blueprint(bioinformatica.bp)
    app.register_blueprint(sample_sets.bp)
    app.register_blueprint(historia_clinica.bp)
    app.register_blueprint(cuotas.bp)
    app.register_blueprint(cdss.bp)
    errores.registrar(app)

    return app


def _init_sesion(app: Flask) -> None:
    """Flask-Session con cachelib. Por defecto, un archivo por sesión en instance/sesiones."""
    if app.config["SESSION_CACHELIB"] is None:
        carpeta = os.path.join(app.instance_path, "sesiones")
        app.config["SESSION_CACHELIB"] = FileSystemCache(carpeta, threshold=2000)
    Session(app)
