"""E23 Generar orden del día y E24 Retirar muestras, con el módulo de optimización de recorridos.

Con USE_MOCKS=1 el módulo ordena por cercanía (src/integraciones/optimizacion.py). Para probar
el orden que da el módulo y sus fallas, los tests le pasan un ClienteApi con httpx.MockTransport
que responde como el módulo real: las mismas coordenadas, con las del medio reordenadas.
"""

import json
from datetime import date
from decimal import Decimal

import httpx
import pytest
import sqlalchemy as sa

from src.core.calendario import ahora, es_dia_habil, hoy, proximo_dia_habil
from src.core.database import db
from src.core.estudios import EstadoEstudio, Estudio
from src.core.logistica import OrdenDelDia
from src.core.logistica.servicios import (
    LABORATORIO_CENTRAL,
    ErrorDeRetiro,
    buscar_parada,
    generar_ordenes,
    informar_ubicacion,
    orden_de,
    registrar_retiro,
)
from src.core.muestras import Muestra
from src.core.notificaciones import Aviso
from src.core.turnos import EstadoTurno
from src.core.turnos.franjas import franjas_del_dia
from src.core.usuarios import Transportista, roles
from src.integraciones import optimizacion
from src.integraciones.base import ClienteApi, ErrorDeIntegracion
from src.integraciones.mail import mail
from src.web.tareas import buscar_tarea

MIERCOLES = date(2026, 11, 18)
SABADO = date(2026, 11, 21)
FERIADO = date(2026, 12, 8)  # Inmaculada Concepción, martes


@pytest.fixture
def muestra_lista(crear_estudio, crear_turno, crear_muestra):
    """`muestra_lista(centro)`: un estudio Listo para retirar con su muestra tomada en el centro."""
    usadas = []

    def _crear(centro) -> Estudio:
        # Cada muestra en otra franja: dos turnos asistidos no comparten centro y hora.
        inicio = franjas_del_dia(proximo_dia_habil(hoy()))[len(usadas)]
        usadas.append(inicio)
        estudio = crear_estudio(EstadoEstudio.LISTO_PARA_RETIRAR)
        turno = crear_turno(estudio, centro=centro, inicio=inicio, estado=EstadoTurno.ASISTIDO)
        crear_muestra(estudio, turno=turno)
        return estudio

    return _crear


def _modulo(responder) -> ClienteApi:
    """Un módulo de recorridos de prueba: `responder(coordenadas)` recibe las coordenadas que se
    mandaron (partida, centros y llegada) y devuelve la respuesta."""

    def handler(pedido: httpx.Request) -> httpx.Response:
        assert pedido.url.path == "/api/optimizacion"
        return responder(json.loads(pedido.content)["coordenadas"])

    return ClienteApi(
        optimizacion.NOMBRE,
        "https://recorridos.test/api",
        transport=httpx.MockTransport(handler),
    )


def _reordenado(orden):
    """Respuesta del módulo con las coordenadas del medio en `orden` (posiciones desde 0)."""

    def responder(coordenadas):
        medio = coordenadas[1:-1]
        return httpx.Response(
            200,
            json={"coordenadas": [coordenadas[0], *(medio[i] for i in orden), coordenadas[-1]]},
        )

    return responder


def _avisos_de(usuario):
    return db.session.scalars(sa.select(Aviso).where(Aviso.usuario_id == usuario.id)).all()


def _estado(estudio_id):
    db.session.expire_all()
    return db.session.get(Estudio, estudio_id).estado


def _entrar_como(client, usuario):
    with client.session_transaction() as sesion:
        sesion["usuario_id"] = usuario.id


def _punto(id_, latitud, longitud):
    return optimizacion.Punto(id_, f"Dirección {id_}", Decimal(latitud), Decimal(longitud))


def test_las_fechas_de_los_tests_son_las_que_dicen(app):
    with app.app_context():
        assert es_dia_habil(MIERCOLES)
        assert not es_dia_habil(SABADO)
        assert not es_dia_habil(FERIADO)


# --- módulo de optimización de recorridos ---


def test_el_mock_ordena_por_cercania_desde_el_primero():
    puntos = [_punto(1, 0, 0), _punto(2, 0, 10), _punto(3, 0, 1), _punto(4, 0, 4)]

    assert optimizacion.por_cercania(puntos) == [1, 3, 4, 2]


def test_el_mock_arranca_por_el_mas_cercano_a_la_partida():
    puntos = [_punto(1, 0, 0), _punto(2, 0, 10), _punto(3, 0, 1), _punto(4, 0, 4)]
    partida = optimizacion.Coordenada(Decimal(0), Decimal(9))

    assert optimizacion.por_cercania(puntos, desde=partida) == [2, 4, 3, 1]


def test_ordenar_manda_las_coordenadas_y_devuelve_el_orden_del_modulo(app):
    enviadas = []

    def responder(coordenadas):
        enviadas.append(coordenadas)
        return _reordenado([2, 0, 1])(coordenadas)

    puntos = [_punto(1, -34.9, -57.9), _punto(2, -34.7, -58.2), _punto(3, -38.0, -57.5)]
    partida = optimizacion.Coordenada(Decimal("-34.921400"), Decimal("-57.954500"))

    with app.app_context():
        orden = optimizacion.ordenar(puntos, partida=partida, cliente=_modulo(responder))

    assert orden == [3, 1, 2]
    (coordenadas,) = enviadas
    assert coordenadas == [
        {"lat": -34.9214, "lon": -57.9545},
        {"lat": -34.9, "lon": -57.9},
        {"lat": -34.7, "lon": -58.2},
        {"lat": -38.0, "lon": -57.5},
        {"lat": -34.9214, "lon": -57.9545},
    ]


def test_la_llegada_puede_ser_otra_que_la_partida(app):
    enviadas = []

    def responder(coordenadas):
        enviadas.append(coordenadas)
        return _reordenado([0])(coordenadas)

    partida = optimizacion.Coordenada(Decimal(1), Decimal(1))
    llegada = optimizacion.Coordenada(Decimal(2), Decimal(2))

    with app.app_context():
        orden = optimizacion.ordenar(
            [_punto(7, 0, 0)], partida=partida, llegada=llegada, cliente=_modulo(responder)
        )

    assert orden == [7]
    assert enviadas[0][0] == {"lat": 1.0, "lon": 1.0}
    assert enviadas[0][-1] == {"lat": 2.0, "lon": 2.0}


def test_dos_centros_en_el_mismo_lugar_salen_los_dos(app):
    puntos = [_punto(1, 0, 0), _punto(2, -1, -1), _punto(3, 0, 0)]

    with app.app_context():
        orden = optimizacion.ordenar(
            puntos,
            partida=optimizacion.Coordenada(Decimal(5), Decimal(5)),
            cliente=_modulo(_reordenado([1, 0, 2])),
        )

    assert orden == [2, 1, 3]


def test_sin_puntos_no_llama_al_modulo(app):
    def responder(_):
        raise AssertionError("no tenía que llamar al módulo")

    partida = optimizacion.Coordenada(Decimal(0), Decimal(0))

    assert optimizacion.ordenar([], partida=partida, cliente=_modulo(responder)) == []


def _respuesta(cuerpo, status=200):
    return lambda _: httpx.Response(status, json=cuerpo)


PARTIDA = {"lat": 5.0, "lon": 5.0}
A = {"lat": 0.0, "lon": 0.0}
B = {"lat": 0.0, "lon": 1.0}


@pytest.mark.parametrize(
    "responder",
    [
        pytest.param(_respuesta({"coordenadas": [PARTIDA, A, PARTIDA]}), id="falta un centro"),
        pytest.param(_respuesta({"coordenadas": [PARTIDA, A, A, PARTIDA]}), id="centro repetido"),
        pytest.param(
            _respuesta({"coordenadas": [PARTIDA, A, {"lat": 9.0, "lon": 9.0}, PARTIDA]}),
            id="coordenada que no se mandó",
        ),
        pytest.param(_respuesta({"coordenadas": [A, PARTIDA, B, PARTIDA]}), id="cambió la partida"),
        pytest.param(_respuesta({"coordenadas": [PARTIDA, A, B, B]}), id="cambió la llegada"),
        pytest.param(
            _respuesta({"coordenadas": [PARTIDA, A, {"lat": "0", "lon": 1.0}, PARTIDA]}),
            id="latitud que no es un número",
        ),
        pytest.param(_respuesta([PARTIDA, A, B, PARTIDA]), id="sin coordenadas"),
        pytest.param(
            _respuesta({"errores_validacion": {"coordenadas": ["Missing data"]}}, 422),
            id="datos inválidos",
        ),
        pytest.param(_respuesta({"error": "OSRM"}, 500), id="error interno"),
    ],
)
def test_una_respuesta_invalida_del_modulo_es_un_error(app, responder):
    partida = optimizacion.Coordenada(Decimal(5), Decimal(5))

    with app.app_context(), pytest.raises(ErrorDeIntegracion):
        optimizacion.ordenar(
            [_punto(1, 0, 0), _punto(2, 0, 1)], partida=partida, cliente=_modulo(responder)
        )


# --- E23 Generar orden del día ---


def test_genera_una_orden_por_provincia_con_muestras(
    app, crear_centro, crear_transportista, muestra_lista
):
    with app.app_context():
        bsas = crear_transportista("Buenos Aires")
        cordoba = crear_transportista("Córdoba")
        mendoza = crear_transportista("Mendoza")  # sin muestras
        la_plata, quilmes = crear_centro("Buenos Aires"), crear_centro("Buenos Aires")
        sin_muestras = crear_centro("Buenos Aires")
        centro_cordoba = crear_centro("Córdoba")
        for centro in (la_plata, quilmes, centro_cordoba):
            muestra_lista(centro)
        db.session.commit()

        with mail.record_messages() as enviados:
            generacion = generar_ordenes(MIERCOLES)
        db.session.commit()

        assert len(generacion.nuevas) == 2
        orden = orden_de(bsas.usuario, MIERCOLES)
        assert sorted(p.centro_id for p in orden.paradas) == [la_plata.id, quilmes.id]
        assert sin_muestras.id not in [p.centro_id for p in orden.paradas]
        assert [p.centro_id for p in orden_de(cordoba.usuario, MIERCOLES).paradas] == [
            centro_cordoba.id
        ]
        assert orden_de(mendoza.usuario, MIERCOLES) is None
        (aviso,) = _avisos_de(bsas.usuario)
        assert aviso.link == "/orden-del-dia"
        assert "2 centros" in aviso.mensaje
        assert bsas.usuario.email in [m.recipients[0] for m in enviados]


def test_sin_muestras_no_hay_ordenes(app, crear_transportista, crear_centro):
    with app.app_context():
        crear_transportista("Buenos Aires")
        crear_centro("Buenos Aires")
        db.session.commit()

        generacion = generar_ordenes(MIERCOLES)

        assert generacion.nuevas == []
        assert db.session.scalar(sa.select(sa.func.count()).select_from(OrdenDelDia)) == 0


@pytest.mark.parametrize("fecha", [SABADO, FERIADO], ids=["sábado", "feriado"])
def test_en_sabado_o_feriado_no_se_genera(
    app, crear_centro, crear_transportista, muestra_lista, fecha
):
    with app.app_context():
        crear_transportista("Buenos Aires")
        muestra_lista(crear_centro("Buenos Aires"))
        db.session.commit()

        generacion = generar_ordenes(fecha)

        assert not generacion.es_habil
        assert "no es día hábil" in str(generacion)
        assert db.session.scalar(sa.select(sa.func.count()).select_from(OrdenDelDia)) == 0


def test_una_segunda_corrida_no_duplica(app, crear_centro, crear_transportista, muestra_lista):
    with app.app_context():
        transportista = crear_transportista("Buenos Aires")
        muestra_lista(crear_centro("Buenos Aires"))
        db.session.commit()
        generar_ordenes(MIERCOLES)
        db.session.commit()

        segunda = generar_ordenes(MIERCOLES)
        db.session.commit()

        assert segunda.nuevas == []
        assert len(segunda.ya_generadas) == 1
        assert db.session.scalar(sa.select(sa.func.count()).select_from(OrdenDelDia)) == 1
        assert len(_avisos_de(transportista.usuario)) == 1


def test_las_paradas_respetan_el_orden_del_modulo(
    app, crear_centro, crear_transportista, muestra_lista
):
    with app.app_context():
        transportista = crear_transportista("Buenos Aires")
        centros = [crear_centro("Buenos Aires") for _ in range(3)]
        for centro in centros:
            muestra_lista(centro)
        # En lugares distintos: el módulo solo devuelve coordenadas.
        for numero, centro in enumerate(centros):
            centro.latitud = Decimal("-34.900000") - numero
        db.session.commit()
        enviadas = []

        def invierte(coordenadas):
            enviadas.append(coordenadas)
            return _reordenado([2, 1, 0])(coordenadas)

        generar_ordenes(MIERCOLES, cliente=_modulo(invierte))

        orden = orden_de(transportista.usuario, MIERCOLES)
        assert [p.centro_id for p in orden.paradas] == [c.id for c in reversed(centros)]
        assert [p.posicion for p in orden.paradas] == [1, 2, 3]
        # Sale del laboratorio central y vuelve ahí (E26).
        laboratorio = {
            "lat": float(LABORATORIO_CENTRAL.latitud),
            "lon": float(LABORATORIO_CENTRAL.longitud),
        }
        assert enviadas[0][0] == enviadas[0][-1] == laboratorio


def test_con_el_modulo_caido_no_hay_orden_y_se_avisa(
    app, crear_centro, crear_transportista, muestra_lista, usuario_rapido
):
    with app.app_context():
        administrativo = usuario_rapido(roles.ADMINISTRATIVO)
        transportista = crear_transportista("Buenos Aires")
        muestra_lista(crear_centro("Buenos Aires"))
        db.session.commit()
        caido = _modulo(lambda _: httpx.Response(503, json={"message": "mantenimiento"}))

        generacion = generar_ordenes(MIERCOLES, cliente=caido)

        assert orden_de(transportista.usuario, MIERCOLES) is None
        assert [provincia.nombre for provincia, _ in generacion.con_error] == ["Buenos Aires"]
        (aviso,) = _avisos_de(administrativo)
        assert aviso.asunto == "No se generó la orden del día"
        assert aviso.link == "/ordenes-del-dia"
        assert _avisos_de(transportista.usuario) == []


def test_una_provincia_sin_transportista_avisa_a_los_administrativos(
    app, crear_centro, crear_transportista, muestra_lista, usuario_rapido
):
    with app.app_context():
        administrativo = usuario_rapido(roles.ADMINISTRATIVO)
        crear_transportista("Córdoba", activo=False)  # desactivado: no cuenta
        muestra_lista(crear_centro("Córdoba"))
        db.session.commit()

        generacion = generar_ordenes(MIERCOLES)

        assert [provincia.nombre for provincia in generacion.sin_transportista] == ["Córdoba"]
        (aviso,) = _avisos_de(administrativo)
        assert aviso.asunto == "Provincia sin transportista"
        assert "Córdoba" in aviso.mensaje


def test_la_tarea_corre_los_dias_habiles_a_las_7():
    tarea = buscar_tarea("ordenes_del_dia")

    assert tarea.funcion is generar_ordenes
    assert tarea.cuando == {"day_of_week": "mon-fri", "hour": 7}


# --- E24 Retirar muestras ---


@pytest.fixture
def recorrido(app, crear_centro, crear_transportista, crear_orden_del_dia, muestra_lista):
    """Una orden de hoy con dos centros: el primero con dos muestras y el segundo con una."""
    with app.app_context():
        transportista = crear_transportista("Buenos Aires")
        primero, segundo = crear_centro("Buenos Aires"), crear_centro("Buenos Aires")
        estudios_del_primero = [muestra_lista(primero), muestra_lista(primero)]
        estudio_del_segundo = muestra_lista(segundo)
        orden = crear_orden_del_dia(transportista, [primero, segundo])
        db.session.commit()
        return {
            "transportista": transportista.usuario,
            "orden_id": orden.id,
            "primero": [estudio.id for estudio in estudios_del_primero],
            "segundo": estudio_del_segundo.id,
        }


def test_el_retiro_en_orden_pasa_las_muestras_a_en_camino(app, recorrido, crear_centro):
    with app.app_context():
        orden = db.session.get(OrdenDelDia, recorrido["orden_id"])
        transportista = db.session.merge(recorrido["transportista"])

        retirados = registrar_retiro(buscar_parada(orden, 1), transportista)
        db.session.commit()

        assert sorted(e.id for e in retirados) == sorted(recorrido["primero"])
        for estudio_id in recorrido["primero"]:
            assert _estado(estudio_id) == EstadoEstudio.EN_CAMINO_LABORATORIO
        assert _estado(recorrido["segundo"]) == EstadoEstudio.LISTO_PARA_RETIRAR
        parada = buscar_parada(db.session.get(OrdenDelDia, recorrido["orden_id"]), 1)
        assert parada.retirado_en is not None
        muestras = db.session.scalars(
            sa.select(Muestra).where(Muestra.estudio_id.in_(recorrido["primero"]))
        ).all()
        assert {m.orden_del_dia_id for m in muestras} == {recorrido["orden_id"]}


def test_el_retiro_se_lleva_las_muestras_que_llegaron_despues(app, recorrido, muestra_lista):
    with app.app_context():
        orden = db.session.get(OrdenDelDia, recorrido["orden_id"])
        tardia = muestra_lista(orden.paradas[0].centro)  # después de generar la orden (G10)
        db.session.commit()

        retirados = registrar_retiro(
            buscar_parada(orden, 1), db.session.merge(recorrido["transportista"])
        )

        assert tardia.id in [estudio.id for estudio in retirados]


def test_no_se_puede_saltear_una_parada_ni_retirar_dos_veces(app, recorrido):
    with app.app_context():
        orden = db.session.get(OrdenDelDia, recorrido["orden_id"])
        transportista = db.session.merge(recorrido["transportista"])

        with pytest.raises(ErrorDeRetiro, match="primero retirá"):
            registrar_retiro(buscar_parada(orden, 2), transportista)
        registrar_retiro(buscar_parada(orden, 1), transportista)
        with pytest.raises(ErrorDeRetiro, match="Ya registraste"):
            registrar_retiro(buscar_parada(orden, 1), transportista)


def test_solo_el_transportista_de_la_orden_registra_el_retiro(app, recorrido, crear_transportista):
    with app.app_context():
        orden = db.session.get(OrdenDelDia, recorrido["orden_id"])
        otro = crear_transportista("Córdoba")

        with pytest.raises(ErrorDeRetiro, match="Solo el transportista"):
            registrar_retiro(buscar_parada(orden, 1), otro.usuario)


# --- Pantallas ---


def test_el_transportista_ve_su_orden_y_registra_el_retiro(app, client, recorrido):
    with app.app_context():
        _entrar_como(client, db.session.merge(recorrido["transportista"]))

    pagina = client.get("/orden-del-dia")
    assert pagina.status_code == 200
    assert pagina.text.count("Registrar el retiro") == 1  # solo en la siguiente parada
    assert "2 muestras para retirar" in pagina.text

    fuera_de_orden = client.post("/orden-del-dia/paradas/2/retiro")
    assert fuera_de_orden.status_code == 302
    with app.app_context():
        assert _estado(recorrido["segundo"]) == EstadoEstudio.LISTO_PARA_RETIRAR

    assert client.post("/orden-del-dia/paradas/1/retiro").status_code == 302
    assert client.post("/orden-del-dia/paradas/2/retiro").status_code == 302
    with app.app_context():
        assert _estado(recorrido["segundo"]) == EstadoEstudio.EN_CAMINO_LABORATORIO
    assert "Retiraste las muestras de todos los centros" in client.get("/orden-del-dia").text


def test_sin_orden_el_transportista_lo_ve(app, client, crear_transportista):
    with app.app_context():
        transportista = crear_transportista("Buenos Aires")
        db.session.commit()
        _entrar_como(client, transportista.usuario)

    assert 'id="sin-orden"' in client.get("/orden-del-dia").text


def test_otro_transportista_no_retira_en_una_orden_ajena(
    app, client, recorrido, crear_transportista
):
    with app.app_context():
        otro = crear_transportista("Córdoba")
        db.session.commit()
        _entrar_como(client, otro.usuario)

    assert client.post("/orden-del-dia/paradas/1/retiro").status_code == 404
    with app.app_context():
        for estudio_id in recorrido["primero"]:
            assert _estado(estudio_id) == EstadoEstudio.LISTO_PARA_RETIRAR


def test_el_paciente_no_entra_a_la_orden_del_dia(login_como):
    assert login_como(roles.PACIENTE).get("/orden-del-dia").status_code == 403


def test_el_transportista_no_entra_a_las_ordenes_del_administrativo(login_como):
    assert login_como(roles.TRANSPORTISTA).get("/ordenes-del-dia").status_code == 403


def test_el_administrativo_ve_las_ordenes_y_las_regenera(
    app, client, crear_centro, crear_transportista, muestra_lista, usuario_rapido, monkeypatch
):
    from src.core.logistica import servicios
    from src.web.controllers import logistica

    monkeypatch.setattr(servicios, "hoy", lambda: MIERCOLES)
    monkeypatch.setattr(logistica, "hoy", lambda: MIERCOLES)
    with app.app_context():
        administrativo = usuario_rapido(roles.ADMINISTRATIVO)
        crear_transportista("Buenos Aires")
        centro = crear_centro("Buenos Aires")
        muestra_lista(centro)
        db.session.commit()
        nombre_del_centro = centro.nombre
        _entrar_como(client, administrativo)

    assert 'id="sin-ordenes"' in client.get("/ordenes-del-dia").text
    assert client.post("/ordenes-del-dia/generar").status_code == 302

    pagina = client.get("/ordenes-del-dia")
    assert "Órdenes del día: 1 orden nueva." in pagina.text
    assert nombre_del_centro in pagina.text
    assert "0 de 1" in pagina.text
    assert 'id="sin-ordenes"' in client.get("/ordenes-del-dia?fecha=2026-11-19").text


def test_los_menus_tienen_la_orden_del_dia(login_como):
    assert "Orden del día" in login_como(roles.TRANSPORTISTA).get("/").text


def test_el_menu_del_administrativo_tiene_las_ordenes(login_como):
    assert "Órdenes del día" in login_como(roles.ADMINISTRATIVO).get("/").text


# --- flask demo ---


def test_demo_listo_para_retirar_entra_en_la_orden_del_transportista_de_prueba(app):
    runner = app.test_cli_runner()
    assert runner.invoke(args=["seeds"]).exit_code == 0

    resultado = runner.invoke(args=["demo", "listo_para_retirar"])

    assert resultado.exit_code == 0, resultado.output
    with app.app_context():
        generacion = generar_ordenes(MIERCOLES)
        (orden,) = generacion.nuevas
        assert orden.transportista.usuario.email == "transportista@exoma.test"
        assert [p.centro.nombre for p in orden.paradas] == ["Centro La Plata"]


def test_demo_en_camino_deja_la_muestra_en_una_orden_retirada(app):
    runner = app.test_cli_runner()
    assert runner.invoke(args=["seeds"]).exit_code == 0

    resultado = runner.invoke(args=["demo", "en_camino_laboratorio"])

    assert resultado.exit_code == 0, resultado.output
    with app.app_context():
        muestra = db.session.scalars(sa.select(Muestra)).one()
        assert muestra.estudio.estado == EstadoEstudio.EN_CAMINO_LABORATORIO
        orden = muestra.orden_del_dia
        assert orden.fecha < hoy()
        assert [p.retirado_en is not None for p in orden.paradas] == [True]


# --- E25 Seguir la ubicación de la muestra ---


@pytest.fixture
def transportista_en_ruta(app, crear_transportista, crear_centro, crear_orden_del_dia):
    """Un transportista con la orden de hoy en curso (sin llegada al laboratorio)."""
    with app.app_context():
        transportista = crear_transportista("Buenos Aires")
        orden = crear_orden_del_dia(transportista, [crear_centro()])
        db.session.commit()
        return {"usuario": transportista.usuario, "orden_id": orden.id}


@pytest.fixture
def muestra_en_camino(app, transportista_en_ruta, crear_estudio, crear_muestra):
    """Un estudio En camino al laboratorio, con su muestra en la orden del transportista."""
    with app.app_context():
        estudio = crear_estudio(EstadoEstudio.EN_CAMINO_LABORATORIO)
        muestra = crear_muestra(estudio)
        muestra.orden_del_dia_id = transportista_en_ruta["orden_id"]
        db.session.commit()
        return {
            "codigo": estudio.codigo,
            "dni": estudio.paciente.dni,
            "transportista": transportista_en_ruta["usuario"],
        }


def _informar(client, latitud="-34.9", longitud="-57.9"):
    return client.post("/orden-del-dia/ubicacion", json={"latitud": latitud, "longitud": longitud})


def test_el_transportista_con_orden_en_curso_guarda_su_ubicacion(
    app, client, transportista_en_ruta
):
    with app.app_context():
        _entrar_como(client, db.session.merge(transportista_en_ruta["usuario"]))

    assert _informar(client, -34.905, -57.95).status_code == 200
    assert _informar(client, -34.91, -57.96).status_code == 200  # solo queda la última

    with app.app_context():
        perfil = db.session.get(Transportista, transportista_en_ruta["usuario"].id)
        assert perfil.latitud == Decimal("-34.910000")
        assert perfil.longitud == Decimal("-57.960000")
        assert perfil.ubicacion_en is not None


def test_sin_orden_en_curso_no_se_guarda_la_ubicacion(app, client, crear_transportista):
    with app.app_context():
        transportista = crear_transportista("Córdoba")
        db.session.commit()
        usuario_id = transportista.usuario_id
        _entrar_como(client, transportista.usuario)

    assert _informar(client).status_code == 409
    with app.app_context():
        assert db.session.get(Transportista, usuario_id).ubicacion_en is None


def test_con_la_orden_ya_llegada_no_se_guarda_la_ubicacion(app, client, transportista_en_ruta):
    with app.app_context():
        orden = db.session.get(OrdenDelDia, transportista_en_ruta["orden_id"])
        orden.llegada_en = ahora()
        db.session.commit()
        _entrar_como(client, db.session.merge(transportista_en_ruta["usuario"]))

    assert _informar(client).status_code == 409


@pytest.mark.parametrize(
    "latitud, longitud",
    [(91, 0), (0, 181), ("abc", 0), (None, None), ("nan", 0)],
)
def test_una_ubicacion_invalida_se_rechaza(app, client, transportista_en_ruta, latitud, longitud):
    with app.app_context():
        _entrar_como(client, db.session.merge(transportista_en_ruta["usuario"]))

    assert _informar(client, latitud, longitud).status_code == 400
    with app.app_context():
        perfil = db.session.get(Transportista, transportista_en_ruta["usuario"].id)
        assert perfil.ubicacion_en is None


def test_otros_roles_no_informan_ubicacion(login_como):
    assert _informar(login_como(roles.ADMINISTRATIVO)).status_code == 403


def test_la_pagina_de_la_orden_informa_la_ubicacion_solo_si_esta_en_curso(
    app, client, transportista_en_ruta
):
    with app.app_context():
        _entrar_como(client, db.session.merge(transportista_en_ruta["usuario"]))
    assert "/orden-del-dia/ubicacion" in client.get("/orden-del-dia").text

    with app.app_context():
        db.session.get(OrdenDelDia, transportista_en_ruta["orden_id"]).llegada_en = ahora()
        db.session.commit()
    assert "/orden-del-dia/ubicacion" not in client.get("/orden-del-dia").text


def test_el_administrativo_ve_donde_esta_la_muestra_en_camino(
    app, client, login_como, muestra_en_camino
):
    with app.app_context():
        transportista = muestra_en_camino["transportista"]
        informar_ubicacion(db.session.merge(transportista), "-34.900000", "-57.900000")
        db.session.commit()
        nombre = db.session.merge(transportista).nombre_completo
    administrativo = login_como(roles.ADMINISTRATIVO)

    por_codigo = administrativo.get(f"/seguimiento?q={muestra_en_camino['codigo']}")
    assert por_codigo.status_code == 200
    assert nombre in por_codigo.text
    assert 'id="mapa-seguimiento"' in por_codigo.text
    assert 'id="ultima-ubicacion"' in por_codigo.text

    por_dni = administrativo.get(f"/seguimiento?q={muestra_en_camino['dni']}")
    assert nombre in por_dni.text


def test_si_el_transportista_no_informo_ubicacion_se_avisa(login_como, muestra_en_camino):
    pagina = login_como(roles.ADMINISTRATIVO).get(f"/seguimiento?q={muestra_en_camino['codigo']}")

    assert 'id="sin-ubicacion"' in pagina.text
    assert 'id="mapa-seguimiento"' not in pagina.text


def test_si_el_estudio_no_esta_en_camino_se_muestra_su_estado(app, login_como, crear_estudio):
    with app.app_context():
        estudio = crear_estudio(EstadoEstudio.LISTO_PARA_RETIRAR)
        codigo = estudio.codigo

    pagina = login_como(roles.ADMINISTRATIVO).get(f"/seguimiento?q={codigo}")

    assert 'id="no-en-camino"' in pagina.text
    assert EstadoEstudio.LISTO_PARA_RETIRAR.nombre in pagina.text
    assert 'id="mapa-seguimiento"' not in pagina.text


def test_buscar_un_estudio_que_no_existe(login_como):
    administrativo = login_como(roles.ADMINISTRATIVO)

    assert 'id="sin-resultado"' in administrativo.get("/seguimiento?q=EX-1900-00001").text
    assert administrativo.get("/seguimiento").status_code == 200


def test_solo_el_administrativo_entra_al_seguimiento(login_como):
    assert login_como(roles.TRANSPORTISTA).get("/seguimiento").status_code == 403
    assert login_como(roles.PACIENTE).get("/seguimiento").status_code == 403
