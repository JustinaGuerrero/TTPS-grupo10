-- E39 Notificar: algunos avisos (el recordatorio de turno y la orden del día) salen además por
-- WhatsApp a través del módulo de avisos. Nulo si no salió o si el aviso no iba por WhatsApp.
alter table public.notificaciones add column whatsapp_enviado_en timestamptz;
