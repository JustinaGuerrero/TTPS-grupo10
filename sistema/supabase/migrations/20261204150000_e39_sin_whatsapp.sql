-- E39 Notificar: los avisos no salen por WhatsApp (restricción del escenario: no se usan WhatsApp
-- ni SMS, por su costo; el cliente descartó la mensajería por WhatsApp). Se borra la columna que
-- agregó 20261204130000_e39_avisos_whatsapp.sql, que nunca se llenó: el envío estaba apagado.
alter table public.notificaciones drop column if exists whatsapp_enviado_en;
