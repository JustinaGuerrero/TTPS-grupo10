"""E del ETL: las consultas a la base del sistema (esquema public). Solo lee; nunca escribe ahí.

Cada función devuelve filas como diccionarios, tal cual vienen de la base: limpiarlas y calcular
es trabajo de transformar.py.
"""

from datetime import date

import sqlalchemy as sa

# Las fechas del tablero son las de Argentina, no las de UTC en que guarda la base.
ZONA_HORARIA = "America/Argentina/Buenos_Aires"

# Una fila por estudio con todo lo que necesita la tabla de hechos. Las tablas con una fila por
# estudio (presupuestos, planes_de_pago, coberturas) van con left join; las que tienen varias
# (pagos, cuotas, turnos, análisis) se resumen en subconsultas. La patología y el centro vienen
# con su clave del negocio (código de Apigen; nombre, localidad y provincia), no con su id.
CONSULTA_ESTUDIOS = sa.text(
    """
    select
      e.id as estudio_id,
      e.codigo,
      e.estado,
      (e.creado_en at time zone :zona)::date as fecha,
      p.fecha_nacimiento,
      p.tipo_sospecha,
      (select pa.codigo_apigen
         from patologias pa
        where pa.id = coalesce(
          (select min(dp.patologia_id)
             from diagnosticos_presuntivos dp
            where dp.paciente_id = p.id),
          (select min(ap.patologia_id)
             from analisis a
             join analisis_patologias ap on ap.analisis_id = a.id
            where a.estudio_id = e.id and a.numero = 1))
      ) as patologia_codigo,
      m.matricula as medico_matricula,
      um.nombre || ' ' || um.apellido as medico,
      tu.centro,
      tu.localidad,
      tu.provincia,
      pr.cantidad_genes,
      pr.total_usd as presupuesto_usd,
      pl.cantidad_cuotas,
      pl.descuento_usd as descuento_plan_usd,
      coalesce(pg.cobrado_usd, 0) as cobrado_usd,
      coalesce(pg.descuento_usd, 0) as descuento_pagos_usd,
      coalesce(pg.pagos_particulares, 0) as pagos_particulares,
      cob.estado as cobertura_estado,
      cob.importe_cubierto_usd,
      os.nombre as obra_social,
      coalesce(cu.adeudado_usd, 0) as adeudado_usd,
      coalesce(cu.vencido_usd, 0) as vencido_usd,
      (ini.finalizado_en at time zone :zona)::date as fecha_primer_resultado,
      ult.resultado
    from estudios e
    join pacientes p on p.id = e.paciente_id
    left join medicos m on m.usuario_id = e.medico_tratante_id
    left join usuarios um on um.id = m.usuario_id
    left join presupuestos pr on pr.estudio_id = e.id
    left join planes_de_pago pl on pl.estudio_id = e.id
    left join coberturas cob on cob.estudio_id = e.id
    left join obras_sociales os on os.codigo = cob.obra_social_codigo
    left join lateral (
      select c.nombre as centro, c.localidad, pv.nombre as provincia
        from turnos_extraccion t
        join centros_extraccion c on c.id = t.centro_id
        left join provincias pv on pv.id = c.provincia_id
       where t.estudio_id = e.id and t.estado <> 'cancelado'
       order by t.inicio desc, t.id desc
       limit 1
    ) tu on true
    left join lateral (
      select sum(importe_usd) filter (where tipo = 'particular') as cobrado_usd,
             sum(descuento_usd) as descuento_usd,
             count(*) filter (where tipo = 'particular') as pagos_particulares
        from pagos
       where estudio_id = e.id
    ) pg on true
    left join lateral (
      select sum(importe_usd) filter (where pago_id is null) as adeudado_usd,
             sum(importe_usd) filter (where pago_id is null and vencimiento < :hoy) as vencido_usd
        from cuotas
       where plan_id = pl.id
    ) cu on true
    left join analisis ini on ini.estudio_id = e.id and ini.numero = 1
    left join lateral (
      select resultado
        from analisis
       where estudio_id = e.id and finalizado_en is not null
       order by numero desc
       limit 1
    ) ult on true
    order by e.id
    """
)

CONSULTA_PATOLOGIAS = sa.text("select id, codigo_apigen, nombre from patologias order by id")

CONSULTA_CENTROS = sa.text(
    """
    select c.id, c.nombre, c.localidad, p.nombre as provincia
      from centros_extraccion c
      left join provincias p on p.id = c.provincia_id
     order by c.id
    """
)

CONSULTA_MEDICOS = sa.text(
    """
    select m.matricula, u.nombre || ' ' || u.apellido as medico
      from medicos m
      join usuarios u on u.id = m.usuario_id
     order by m.usuario_id
    """
)

CONSULTA_FERIADOS = sa.text("select fecha, descripcion from feriados order by fecha")


def _filas(conexion: sa.Connection, consulta: sa.TextClause, **parametros) -> list[dict]:
    return [dict(fila) for fila in conexion.execute(consulta, parametros).mappings()]


def estudios(conexion: sa.Connection, hoy: date) -> list[dict]:
    return _filas(conexion, CONSULTA_ESTUDIOS, zona=ZONA_HORARIA, hoy=hoy)


def patologias(conexion: sa.Connection) -> list[dict]:
    return _filas(conexion, CONSULTA_PATOLOGIAS)


def centros(conexion: sa.Connection) -> list[dict]:
    return _filas(conexion, CONSULTA_CENTROS)


def medicos(conexion: sa.Connection) -> list[dict]:
    return _filas(conexion, CONSULTA_MEDICOS)


def feriados(conexion: sa.Connection) -> list[dict]:
    return _filas(conexion, CONSULTA_FERIADOS)
