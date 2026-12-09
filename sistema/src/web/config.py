"""Configuración por entorno. Los valores salen de variables de entorno (.env en desarrollo).

Las clases leen el entorno al instanciarse, no al importarse, para que create_app()
vea lo que cargó load_dotenv() y los tests puedan cambiar variables antes de crear la app.
"""

import os
from datetime import timedelta

from cachelib import SimpleCache

# Contraseña de los usuarios de prueba de `flask seeds` cuando SEEDS_CONTRASENA está vacía.
# Solo en desarrollo y tests; en producción hay que definirla.
CONTRASENA_DE_SEEDS_POR_DEFECTO = "prueba1234"

# Remitente de los mails en desarrollo y tests cuando MAIL_DEFAULT_SENDER está vacío.
REMITENTE_DE_PRUEBA = "Exoma clínico <no-responder@exoma.test>"

# Pesos por dólar para las cuotas (E46, G26) en desarrollo y tests cuando
# MERCADOPAGO_COTIZACION_USD está vacía. Es un valor de prueba, no la cotización real.
COTIZACION_DE_PRUEBA = "1000.00"


def _bool(nombre: str, por_defecto: bool = False) -> bool:
    valor = os.getenv(nombre)
    if valor is None or valor == "":
        return por_defecto
    return valor.strip().lower() in ("1", "true", "si", "sí", "yes")


class Config:
    DEBUG = False
    TESTING = False

    # Flask-Session: la sesión se guarda en el servidor (cachelib) y la cookie solo lleva su id.
    # create_app() usa un FileSystemCache en instance/sesiones si SESSION_CACHELIB no está.
    SESSION_TYPE = "cachelib"
    SESSION_CACHELIB = None
    SESSION_PERMANENT = True
    # Se renueva en cada request: la sesión vence tras 8 h sin uso (una jornada de 9 a 18).
    PERMANENT_SESSION_LIFETIME = timedelta(hours=8)
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    # El token CSRF vive en la sesión y vence con ella (no a la hora, como por defecto).
    WTF_CSRF_TIME_LIMIT = None

    def __init__(self) -> None:
        self.SECRET_KEY = os.getenv("SECRET_KEY")
        self.DATABASE_URL = os.getenv("DATABASE_URL")

        self.MAIL_SERVER = os.getenv("MAIL_SERVER", "localhost")
        self.MAIL_PORT = int(os.getenv("MAIL_PORT") or 25)
        self.MAIL_USE_TLS = _bool("MAIL_USE_TLS")
        self.MAIL_USERNAME = os.getenv("MAIL_USERNAME")
        self.MAIL_PASSWORD = os.getenv("MAIL_PASSWORD")
        self.MAIL_DEFAULT_SENDER = os.getenv("MAIL_DEFAULT_SENDER")
        self.MAIL_SUPPRESS_SEND = False
        # Dirección pública del sistema, para los links absolutos de los mails.
        self.URL_BASE = (os.getenv("URL_BASE") or "http://localhost:5000").rstrip("/")

        self.SUPABASE_URL = os.getenv("SUPABASE_URL")
        self.SUPABASE_KEY = os.getenv("SUPABASE_KEY")
        self.SUPABASE_BUCKET = os.getenv("SUPABASE_BUCKET") or "documentos"
        # Carpeta de los archivos de storage con USE_MOCKS=1. Vacía: instance/storage.
        self.STORAGE_CARPETA_MOCK = os.getenv("STORAGE_CARPETA_MOCK")
        self.APIGEN_URL = os.getenv("APIGEN_URL")
        self.APIGEN_KEY = os.getenv("APIGEN_KEY")
        self.APIGEN_GRUPO_ID = os.getenv("APIGEN_GRUPO_ID") or "grupo10"
        self.SNOMED_URL = os.getenv("SNOMED_URL")
        self.SNOMED_KEY = os.getenv("SNOMED_KEY")
        self.CHATBOT_URL = os.getenv("CHATBOT_URL")
        self.CHATBOT_APIKEY = os.getenv("CHATBOT_APIKEY")
        self.CHATBOT_TOKEN = os.getenv("CHATBOT_TOKEN")
        self.TRANSCRIPCION_URL = os.getenv("TRANSCRIPCION_URL")
        self.FAMILIOGRAMA_URL = os.getenv("FAMILIOGRAMA_URL")
        self.FAMILIOGRAMA_KEY = os.getenv("FAMILIOGRAMA_KEY")
        self.CUPONES_URL = os.getenv("CUPONES_URL")
        self.CUPONES_KEY = os.getenv("CUPONES_KEY")
        self.OBRAS_SOCIALES_URL = os.getenv("OBRAS_SOCIALES_URL")
        self.OBRAS_SOCIALES_KEY = os.getenv("OBRAS_SOCIALES_KEY")
        self.OPTIMIZACION_URL = os.getenv("OPTIMIZACION_URL")
        self.OPTIMIZACION_KEY = os.getenv("OPTIMIZACION_KEY")
        # Ministerio de Salud (E29): autorización de salida del sample set. Borrador provisorio.
        self.MINISTERIO_URL = os.getenv("MINISTERIO_URL")
        self.MINISTERIO_KEY = os.getenv("MINISTERIO_KEY")
        # FedEx (módulo 10, E30): retira los sample sets. Borrador provisorio en docs/apis/fedex.md.
        # LABORATORIO_DIRECCION es el lugar del retiro: la dirección del laboratorio central.
        self.FEDEX_URL = os.getenv("FEDEX_URL")
        self.FEDEX_USER = os.getenv("FEDEX_USER")
        self.FEDEX_PASS = os.getenv("FEDEX_PASS")
        self.LABORATORIO_DIRECCION = os.getenv("LABORATORIO_DIRECCION")
        # Módulo de avisos (módulo 7, E39): manda el mail de los avisos. Sin AVISOS_URL, los avisos
        # salen por mail SMTP.
        self.AVISOS_URL = os.getenv("AVISOS_URL")
        self.AVISOS_KEY = os.getenv("AVISOS_KEY")
        # Mercado Pago (E46, G26): access token de un usuario vendedor de prueba (solo en .env) y
        # pesos por dólar con que se arman los planes de cuotas.
        # CDSS (módulo 4, E44): sugiere la patología según los síntomas. Sin CDSS_URL se usa la
        # dirección del módulo (docs/apis/cdss.md); la clave del grupo va solo en .env.
        self.CDSS_URL = os.getenv("CDSS_URL")
        self.CDSS_KEY = os.getenv("CDSS_KEY")
        self.MERCADOPAGO_ACCESS_TOKEN = os.getenv("MERCADOPAGO_ACCESS_TOKEN")
        self.MERCADOPAGO_COTIZACION_USD = os.getenv("MERCADOPAGO_COTIZACION_USD")
        # Secreto que Telegram manda en X-Telegram-Bot-Api-Secret-Token al webhook del bot (E22).
        self.TELEGRAM_WEBHOOK_SECRET = os.getenv("TELEGRAM_WEBHOOK_SECRET")
        self.USE_MOCKS = _bool("USE_MOCKS")
        self.SEEDS_CONTRASENA = os.getenv("SEEDS_CONTRASENA")


class DevelopmentConfig(Config):
    DEBUG = True

    def __init__(self) -> None:
        super().__init__()
        # Con DATABASE_URL_LOCAL, flask run usa la base local que arma `flask migrar-local`: se
        # prueban las migraciones nuevas sin tocar el Supabase compartido.
        self.DATABASE_URL = os.getenv("DATABASE_URL_LOCAL") or self.DATABASE_URL
        # En desarrollo los mails no salen: se muestran por consola (src/integraciones/mail.py).
        self.MAIL_SUPPRESS_SEND = True
        self.MAIL_DEFAULT_SENDER = self.MAIL_DEFAULT_SENDER or REMITENTE_DE_PRUEBA
        if not self.SECRET_KEY:
            self.SECRET_KEY = "dev-no-usar-en-produccion"
        self.SEEDS_CONTRASENA = self.SEEDS_CONTRASENA or CONTRASENA_DE_SEEDS_POR_DEFECTO
        self.MERCADOPAGO_COTIZACION_USD = self.MERCADOPAGO_COTIZACION_USD or COTIZACION_DE_PRUEBA


class TestingConfig(Config):
    TESTING = True
    # Los tests de cada escenario postean sin token; tests/test_csrf.py la activa y la prueba.
    WTF_CSRF_ENABLED = False

    def __init__(self) -> None:
        super().__init__()
        # Los tests nunca usan la base compartida de Supabase.
        self.DATABASE_URL = os.getenv("DATABASE_URL_TEST")
        self.SECRET_KEY = "clave-de-tests"
        self.MAIL_SUPPRESS_SEND = True
        self.MAIL_DEFAULT_SENDER = REMITENTE_DE_PRUEBA
        self.URL_BASE = "http://exoma.test"
        self.USE_MOCKS = True
        self.LABORATORIO_DIRECCION = "Laboratorio central de prueba, calle 50 n.° 123, La Plata"
        # Sin módulo de avisos aunque el .env de quien corre los tests lo tenga: el mail sale por
        # SMTP (mail.record_messages()). Los tests del módulo lo configuran a mano.
        self.AVISOS_URL = None
        # Mercado Pago no se llama nunca: USE_MOCKS=1 y una cotización fija para las cuentas.
        self.MERCADOPAGO_ACCESS_TOKEN = None
        self.MERCADOPAGO_COTIZACION_USD = COTIZACION_DE_PRUEBA
        self.TELEGRAM_WEBHOOK_SECRET = "secreto-del-bot-de-tests"
        # Sesiones en memoria: cada app de test empieza sin sesiones y no deja archivos.
        self.SESSION_CACHELIB = SimpleCache()
        self.SEEDS_CONTRASENA = CONTRASENA_DE_SEEDS_POR_DEFECTO


class ProductionConfig(Config):
    SESSION_COOKIE_SECURE = True

    def __init__(self) -> None:
        super().__init__()
        faltantes = [n for n in ("SECRET_KEY", "DATABASE_URL") if not getattr(self, n)]
        if faltantes:
            raise RuntimeError(
                f"Faltan variables de entorno para producción: {', '.join(faltantes)}"
            )


CONFIGS = {
    "development": DevelopmentConfig,
    "testing": TestingConfig,
    "production": ProductionConfig,
}
