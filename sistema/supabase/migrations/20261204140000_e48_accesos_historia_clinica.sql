-- E48 Dar acceso a la historia clínica (requerimiento del 23/11, G29): los médicos tratantes a los
-- que el paciente les dio acceso para ver su historia clínica (E49). El médico tratante del
-- paciente la ve siempre y no lleva fila. El acceso no se quita: no hay fecha de baja.
create table public.accesos_historia_clinica (
  id           bigint generated always as identity primary key,
  paciente_id  bigint not null references public.pacientes (id) on delete restrict,
  medico_id    bigint not null references public.medicos (usuario_id) on delete restrict,
  -- Quién dio el acceso: el usuario del paciente.
  dado_por     bigint not null references public.usuarios (id) on delete restrict,
  dado_en      timestamptz not null default now(),
  constraint accesos_historia_clinica_una_vez unique (paciente_id, medico_id)
);

-- E49: los pacientes cuya historia clínica puede ver un médico.
create index accesos_historia_clinica_medico on public.accesos_historia_clinica (medico_id);

-- Seguridad: igual que en la migración inicial, RLS activado y sin políticas.
alter table public.accesos_historia_clinica enable row level security;
