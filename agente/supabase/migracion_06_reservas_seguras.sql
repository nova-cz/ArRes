-- ArRES · reservas seguras: sin sobrecupo, límite por cliente y avisos que fallaron.
-- Pégalo en Supabase → SQL Editor → Run ANTES de actualizar el agente (también va en
-- esquema.sql). Se puede correr más de una vez.

-- Reservas próximas por teléfono; si el cliente quiere más, lo ve el equipo.
alter table reglas add column if not exists max_activas int not null default 2
  check (max_activas > 0);
-- El panel muestra "No se le avisó" cuando WhatsApp falló después de aprobar o rechazar.
alter table reservas add column if not exists aviso_fallido boolean not null default false;

-- Máximo de personas con reserva al mismo tiempo entre dos horas (igual que
-- ocupacion_maxima en arres/disponibilidad.py). Las escaladas no ocupan lugar.
create or replace function ocupacion_maxima(
  p_restaurante uuid, p_inicio timestamptz, p_fin timestamptz, p_excluir uuid default null
) returns int language sql stable set search_path = public as $$
  with activas as (
    select personas, inicio, fin from reservas
    where restaurante_id = p_restaurante and estado in ('pendiente', 'confirmada', 'llego')
      and inicio < p_fin and fin > p_inicio and id is distinct from p_excluir
  ), momentos as (
    select p_inicio as m union select inicio from activas where inicio > p_inicio
  )
  select coalesce(max(
    (select coalesce(sum(a.personas), 0) from activas a where a.inicio <= m and m < a.fin)
  ), 0)::int from momentos
$$;

-- Revisa el cupo y guarda en un solo paso. El candado hace fila por restaurante: si dos
-- clientes piden el último lugar a la vez, el segundo ya ve la reserva del primero.
-- Sin filas = ya no hay lugar.
create or replace function crear_reserva_con_cupo(
  p_restaurante uuid, p_nombre text, p_telefono text, p_personas int,
  p_inicio timestamptz, p_fin timestamptz, p_estado text, p_canal text,
  p_notas text, p_motivo text
) returns setof reservas language plpgsql set search_path = public as $$
begin
  perform pg_advisory_xact_lock(hashtextextended(p_restaurante::text, 0));
  if ocupacion_maxima(p_restaurante, p_inicio, p_fin) + p_personas
     > (select cupo_personas from reglas where restaurante_id = p_restaurante) then
    return;
  end if;
  return query insert into reservas
    (restaurante_id, nombre, telefono, personas, inicio, fin, estado, canal, notas, motivo_escalada)
  values (p_restaurante, p_nombre, p_telefono, p_personas, p_inicio, p_fin, p_estado, p_canal,
          p_notas, p_motivo)
  returning *;
end $$;

create or replace function mover_reserva_con_cupo(
  p_reserva uuid, p_personas int, p_inicio timestamptz, p_fin timestamptz,
  p_estado text, p_motivo text default null
) returns setof reservas language plpgsql set search_path = public as $$
declare rid uuid := (select restaurante_id from reservas where id = p_reserva);
begin
  perform pg_advisory_xact_lock(hashtextextended(rid::text, 0));
  if ocupacion_maxima(rid, p_inicio, p_fin, p_reserva) + p_personas
     > (select cupo_personas from reglas where restaurante_id = rid) then
    return;
  end if;
  return query update reservas set personas = p_personas, inicio = p_inicio, fin = p_fin,
    estado = p_estado, motivo_escalada = coalesce(p_motivo, motivo_escalada)
  where id = p_reserva returning *;
end $$;

-- Solo las usa el agente (llave de servicio), nunca el navegador.
revoke execute on function ocupacion_maxima(uuid, timestamptz, timestamptz, uuid),
  crear_reserva_con_cupo(uuid, text, text, int, timestamptz, timestamptz, text, text, text, text),
  mover_reserva_con_cupo(uuid, int, timestamptz, timestamptz, text, text)
  from public, anon, authenticated;
grant execute on function ocupacion_maxima(uuid, timestamptz, timestamptz, uuid),
  crear_reserva_con_cupo(uuid, text, text, int, timestamptz, timestamptz, text, text, text, text),
  mover_reserva_con_cupo(uuid, int, timestamptz, timestamptz, text, text)
  to service_role;
