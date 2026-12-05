-- E30 Programar retiro (cambio del 17/11).
--
-- El módulo FedEx no invoca ninguna URL del sistema: recibe el día, la hora y el lugar del retiro,
-- da de alta el pedido y devuelve una URL donde se consulta el estado del retiro. El sistema la
-- guarda al programar el retiro; la consulta es de E31. Por eso ya no hace falta token_retiro, que
-- nadie usó.

alter table public.sample_sets drop column token_retiro;

-- URL de estado del retiro que devuelve FedEx. Nula hasta programar el retiro.
alter table public.sample_sets add column url_estado_retiro text unique;
