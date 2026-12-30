-- ArRES · mesas en vivo: cada reserva aparta una mesa de verdad.
-- Pégalo en Supabase → SQL Editor → Run después de la migracion_06 y ANTES de actualizar el
-- agente (también va en esquema.sql). Se puede correr más de una vez.

-- Un "recurso" es lo que se aparta a cierta hora. En un restaurante son mesas; en otro giro
-- sería un sillón o un barbero. Sin recursos dados de alta se sigue contando por personas
-- (reglas.cupo_personas).
create table if not exists recursos (
  id uuid primary key default gen_random_uuid(),
  restaurante_id uuid not null references restaurantes(id) on delete cascade,
  nombre text not null,
  capacidad int not null default 4 check (capacidad between 1 and 50),
  zona text not null default '',
  se_une boolean not null default true,        -- se puede juntar con otra de su misma zona
  para_agente boolean not null default true,   -- false = ArRES no la aparta (para quien llega sin reserva)
  orden int not null default 0,
  ocupado_desde timestamptz                    -- vacío = nadie sentado
);
create index if not exists recursos_por_restaurante on recursos (restaurante_id);

alter table reservas add column if not exists recursos uuid[] not null default '{}';

alter table recursos enable row level security;
drop policy if exists "mi restaurante" on recursos;
create policy "mi restaurante" on recursos for all
  using (es_miembro(restaurante_id)) with check (es_miembro(restaurante_id));

do $$ begin
  alter publication supabase_realtime add table recursos;
exception when duplicate_object then null; end $$;

-- Qué mesas darle a un grupo: la más chica donde quepa o, si ninguna alcanza, dos juntas de
-- la misma zona (igual que elegir_mesas en arres/disponibilidad.py). null = no hay lugar.
create or replace function elegir_recursos(
  p_restaurante uuid, p_inicio timestamptz, p_fin timestamptz, p_personas int,
  p_excluir uuid default null, p_solo_agente boolean default true
) returns uuid[] language sql stable set search_path = public as $$
  with libres as materialized (
    select r.* from recursos r join reglas g on g.restaurante_id = r.restaurante_id
    where r.restaurante_id = p_restaurante and (r.para_agente or not p_solo_agente)
      -- Con gente sentada: libre cuando cumpla su tiempo; si ya se pasó, no se promete para ya.
      and (r.ocupado_desde is null or p_inicio >= greatest(
        r.ocupado_desde + make_interval(mins => g.duracion_min), now() + interval '15 minutes'))
      and not exists (
        select 1 from reservas v
        where v.restaurante_id = p_restaurante and r.id = any (v.recursos)
          and v.estado in ('pendiente', 'confirmada', 'llego')
          and v.inicio < p_fin and v.fin > p_inicio and v.id is distinct from p_excluir)
  ), opciones as (
    select array[id] as ids, 1 as cuantas, capacidad as lugares, not para_agente as de_paso, orden, nombre
    from libres where capacidad >= p_personas
    union all
    select array[a.id, b.id], 2, a.capacidad + b.capacidad, not (a.para_agente and b.para_agente),
           a.orden + b.orden, a.nombre
    from libres a join libres b on a.zona = b.zona and (a.orden, a.id) < (b.orden, b.id)
    where a.se_une and b.se_une and a.capacidad + b.capacidad >= p_personas
  )
  select ids from opciones order by de_paso, cuantas, lugares, orden, nombre limit 1
$$;

-- Toda reserva que ocupa lugar recibe mesa, venga del agente o del panel, y la base nunca
-- deja que dos reservas compartan una. Si no cabe en ninguna, queda sin mesa y el panel lo avisa.
create or replace function asignar_recursos() returns trigger
language plpgsql security definer set search_path = public as $$
begin
  if new.estado not in ('pendiente', 'confirmada', 'llego') or new.inicio is null or new.fin is null
     or not exists (select 1 from recursos where restaurante_id = new.restaurante_id) then
    return new;
  end if;
  perform pg_advisory_xact_lock(hashtextextended(new.restaurante_id::text, 0));
  if cardinality(new.recursos) > 0 then
    if exists (select 1 from unnest(new.recursos) x where not exists (
        select 1 from recursos where id = x and restaurante_id = new.restaurante_id)) then
      raise exception 'Esa mesa no es de este restaurante' using errcode = 'P0001';
    end if;
    if not exists (
        select 1 from reservas v
        where v.restaurante_id = new.restaurante_id and v.id <> new.id and v.recursos && new.recursos
          and v.estado in ('pendiente', 'confirmada', 'llego')
          and v.inicio < new.fin and v.fin > new.inicio) then
      return new;
    end if;
    if tg_op = 'INSERT' or new.recursos is distinct from old.recursos then
      raise exception 'Esa mesa ya está reservada a esa hora' using errcode = 'P0001';
    end if;
  end if;
  new.recursos := '{}';
  if new.personas > 0 then
    new.recursos := coalesce(elegir_recursos(
      new.restaurante_id, new.inicio, new.fin, new.personas, new.id, false), '{}');
  end if;
  return new;
end $$;
drop trigger if exists reservas_recursos on reservas;
create trigger reservas_recursos before insert or update of estado, inicio, fin, personas, recursos
  on reservas for each row execute function asignar_recursos();

-- Al marcar "Llegó", su mesa se pone ocupada sola.
create or replace function ocupar_recursos() returns trigger
language plpgsql security definer set search_path = public as $$
begin
  if new.estado = 'llego' and old.estado <> 'llego' and new.inicio < now() + interval '3 hours' then
    update recursos set ocupado_desde = now() where id = any (new.recursos);
  end if;
  return null;
end $$;
drop trigger if exists reservas_ocupan on reservas;
create trigger reservas_ocupan after update of estado on reservas
  for each row execute function ocupar_recursos();

-- Al dar de alta o borrar mesas, las reservas que vienen y se quedaron sin mesa reciben una
-- (primero los grupos grandes, que son los difíciles de acomodar).
create or replace function repartir_recursos() returns trigger
language plpgsql security definer set search_path = public as $$
declare r record;
begin
  update reservas v set recursos = '{}'
  where v.restaurante_id in (select restaurante_id from cambiados) and v.fin > now()
    and exists (select 1 from unnest(v.recursos) x where not exists (select 1 from recursos where id = x));
  for r in select v.id from reservas v
           where v.restaurante_id in (select restaurante_id from cambiados) and v.fin > now()
             and v.recursos = '{}' and v.estado in ('pendiente', 'confirmada', 'llego')
           order by v.personas desc, v.inicio loop
    update reservas set recursos = '{}' where id = r.id;
  end loop;
  return null;
end $$;
drop trigger if exists recursos_nuevos on recursos;
create trigger recursos_nuevos after insert on recursos
  referencing new table as cambiados for each statement execute function repartir_recursos();
drop trigger if exists recursos_borrados on recursos;
create trigger recursos_borrados after delete on recursos
  referencing old table as cambiados for each statement execute function repartir_recursos();

-- Botón "Liberar": vacía la mesa (y la que tenga junta) y termina la reserva que la usaba,
-- para que esa hora se pueda volver a vender.
create or replace function liberar_recurso(p_recurso uuid) returns void
language plpgsql set search_path = public as $$
declare desde timestamptz := (select ocupado_desde from recursos where id = p_recurso);
begin
  update recursos r set ocupado_desde = null
  where r.id = p_recurso or (r.ocupado_desde = desde and exists (
    select 1 from reservas v where v.estado = 'llego' and v.recursos @> array[p_recurso, r.id]));
  update reservas set fin = greatest(now(), inicio + interval '1 minute')
  where p_recurso = any (recursos) and estado = 'llego' and fin > now()
    and inicio < now() + interval '3 hours';
end $$;

-- Con mesas, el agente aparta una mesa; sin mesas, cuenta personas como antes.
create or replace function crear_reserva_con_cupo(
  p_restaurante uuid, p_nombre text, p_telefono text, p_personas int,
  p_inicio timestamptz, p_fin timestamptz, p_estado text, p_canal text,
  p_notas text, p_motivo text
) returns setof reservas language plpgsql set search_path = public as $$
declare elegidos uuid[] := '{}';
begin
  perform pg_advisory_xact_lock(hashtextextended(p_restaurante::text, 0));
  if exists (select 1 from recursos where restaurante_id = p_restaurante) then
    elegidos := elegir_recursos(p_restaurante, p_inicio, p_fin, p_personas);
    if elegidos is null then return; end if;
  elsif ocupacion_maxima(p_restaurante, p_inicio, p_fin) + p_personas
     > (select cupo_personas from reglas where restaurante_id = p_restaurante) then
    return;
  end if;
  return query insert into reservas
    (restaurante_id, nombre, telefono, personas, inicio, fin, estado, canal, notas,
     motivo_escalada, recursos)
  values (p_restaurante, p_nombre, p_telefono, p_personas, p_inicio, p_fin, p_estado, p_canal,
          p_notas, p_motivo, elegidos)
  returning *;
end $$;

create or replace function mover_reserva_con_cupo(
  p_reserva uuid, p_personas int, p_inicio timestamptz, p_fin timestamptz,
  p_estado text, p_motivo text default null
) returns setof reservas language plpgsql set search_path = public as $$
declare
  rid uuid := (select restaurante_id from reservas where id = p_reserva);
  elegidos uuid[] := '{}';
begin
  perform pg_advisory_xact_lock(hashtextextended(rid::text, 0));
  if exists (select 1 from recursos where restaurante_id = rid) then
    elegidos := elegir_recursos(rid, p_inicio, p_fin, p_personas, p_reserva);
    if elegidos is null then return; end if;
  elsif ocupacion_maxima(rid, p_inicio, p_fin, p_reserva) + p_personas
     > (select cupo_personas from reglas where restaurante_id = rid) then
    return;
  end if;
  return query update reservas set personas = p_personas, inicio = p_inicio, fin = p_fin,
    estado = p_estado, motivo_escalada = coalesce(p_motivo, motivo_escalada), recursos = elegidos
  where id = p_reserva returning *;
end $$;

-- Elegir mesa solo lo usan el agente y la base. "Liberar" sí lo usa el panel, y respeta RLS.
revoke execute on function
  elegir_recursos(uuid, timestamptz, timestamptz, int, uuid, boolean),
  asignar_recursos(), ocupar_recursos(), repartir_recursos(), liberar_recurso(uuid)
  from public, anon, authenticated;
grant execute on function elegir_recursos(uuid, timestamptz, timestamptz, int, uuid, boolean)
  to service_role;
grant execute on function liberar_recurso(uuid) to authenticated, service_role;
