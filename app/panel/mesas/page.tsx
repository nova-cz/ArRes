"use client";
import { useEffect, useState } from "react";
import { PencilSimple, Trash, Users, Warning } from "@phosphor-icons/react";
import { supabase, dia, hora, type Mesa, type Reserva } from "@/lib/supabase";
import { Accion, Tarjeta, useMesas, useReglas, useReservas, useRestaurante } from "@/lib/panel";

const MIN = 60000;
const OCUPAN = ["pendiente", "confirmada", "llego"];
const COLOR = {
  Libre: ["bg-[#E3EFDF]/95", "text-green-800"],
  Reservada: ["bg-[#FBE5CB]/95", "text-[#9A4A12]"],
  Ocupada: ["bg-[#F6D6D3]/95", "text-rojo"],
} as const;
const campo = "rounded-2xl border border-ink/10 bg-white px-3 py-2 outline-none focus:border-rojo";
const inicioDe = (r: Reserva) => new Date(r.inicio!).getTime();
const finDe = (r: Reserva) => new Date(r.fin!).getTime();
const duro = (ms: number) => {
  const min = Math.max(0, Math.round(ms / MIN));
  return min < 60 ? `${min} min` : `${Math.floor(min / 60)} h ${min % 60} min`;
};

export default function Mesas() {
  const { mesas, fallo, cargar, guardar } = useMesas();
  const { reservas, cambiar, cargar: cargarReservas } = useReservas(30);
  const [reglas] = useReglas();
  const [editando, setEditando] = useState(false);
  const [moviendo, setMoviendo] = useState("");
  const [error, setError] = useState("");
  const [ahora, setAhora] = useState(() => Date.now());

  useEffect(() => {
    const reloj = setInterval(() => setAhora(Date.now()), 30000);
    return () => clearInterval(reloj);
  }, []);

  if (fallo && !mesas) return <p role="alert" className="font-semibold text-rojo">No se pudieron cargar las mesas. Recarga la página.</p>;
  if (!mesas) return <p className="text-ink/60">Cargando…</p>;

  const duracion = (reglas?.duracion_min ?? 90) * MIN;
  const tolerancia = (reglas?.tolerancia_min ?? 15) * MIN;
  const vigentes = reservas.filter((r) => r.inicio && r.fin && OCUPAN.includes(r.estado) && finDe(r) > ahora);
  const porLlegar = vigentes.filter((r) => r.estado !== "llego");
  const sinMesa = porLlegar.filter((r) => !r.recursos.length);

  /** Hace el cambio y refresca mesas y reservas, porque una cosa mueve a la otra en la base. */
  async function hacer(accion: Promise<boolean>) {
    setError("");
    setAhora(Date.now());
    const guardado = await accion;
    if (!guardado) setError("No se guardó el cambio. Revisa tu conexión e intenta de nuevo.");
    await Promise.all([cargar(), cargarReservas()]);
    return guardado;
  }

  const ver = mesas.map((m) => {
    const suyas = porLlegar.filter((r) => r.recursos.includes(m.id));
    const sigue = suyas[0];
    const sentados = m.ocupado_desde
      ? reservas.find((r) => r.estado === "llego" && r.recursos.includes(m.id) && finDe(r) > ahora && inicioDe(r) < ahora + 3 * 60 * MIN)
      : undefined;
    // "Reservada" = si alguien se sentara ahora, no terminaría antes de que lleguen.
    const estado: keyof typeof COLOR = m.ocupado_desde ? "Ocupada"
      : sigue && inicioDe(sigue) < ahora + duracion ? "Reservada" : "Libre";
    return { m, sigue, sentados, estado, tarde: !!sigue && ahora > inicioDe(sigue) + tolerancia };
  });
  const zonas = [...new Set(mesas.map((m) => m.zona))];
  const cuantas = (e: string) => ver.filter((v) => v.estado === e).length;
  const mover = porLlegar.find((r) => r.id === moviendo);

  if (editando || !mesas.length) {
    return <Editar mesas={mesas} ocupadas={vigentes} hacer={hacer} guardar={guardar} error={error} abrir={() => setEditando(true)} cerrar={() => setEditando(false)} />;
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="mr-auto font-serif text-4xl">Mesas</h1>
        {(Object.keys(COLOR) as (keyof typeof COLOR)[]).map((e) => (
          <span key={e} className={`rounded-full px-4 py-2 text-sm font-bold ${COLOR[e].join(" ")}`}>
            {cuantas(e)} {e.toLowerCase()}{cuantas(e) === 1 ? "" : "s"}
          </span>
        ))}
        <button onClick={() => setEditando(true)} className="flex items-center gap-2 rounded-full border border-white/80 bg-white/80 px-4 py-2 text-sm font-semibold hover:bg-white">
          <PencilSimple size={16} />Editar mesas
        </button>
      </div>

      {error && <p role="alert" className="rounded-xl bg-rojo/10 px-4 py-2 text-sm font-semibold text-rojo">{error}</p>}

      {(sinMesa.length > 0 || mover) && (
        <Tarjeta className="bg-white/90">
          <h2 className="flex items-center gap-2 text-lg font-bold">
            {mover ? "Cambiar de mesa" : <><Warning size={20} className="text-rojo" />Sin mesa: asígnales una</>}
          </h2>
          <div className="mt-2 divide-y divide-ink/5">
            {(mover ? [mover] : sinMesa).map((r) => (
              <Asignar key={r.id} r={r} mesas={mesas}
                libres={mesas.filter((m) => !vigentes.some((o) => o.id !== r.id && o.recursos.includes(m.id)
                  && inicioDe(o) < finDe(r) && finDe(o) > inicioDe(r)))}
                asignar={async (recursos) => { if (await hacer(cambiar(r.id, { recursos }))) setMoviendo(""); }}
                cerrar={mover && (() => setMoviendo(""))} />
            ))}
          </div>
        </Tarjeta>
      )}

      {zonas.map((zona) => (
        <section key={zona}>
          {(zona || zonas.length > 1) && <h2 className="mb-2 ml-2 font-bold text-ink/60">{zona || "Sin zona"}</h2>}
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            {ver.filter((v) => v.m.zona === zona).map(({ m, sigue, sentados, estado, tarde }) => (
              <article key={m.id} aria-label={m.nombre} className={`flex min-h-44 flex-col rounded-[1.5rem] border border-white/80 p-5 shadow-[0_8px_30px_rgba(61,16,21,.06)] ${COLOR[estado][0]}`}>
                <div className="flex items-start justify-between gap-2">
                  <h3 className="text-xl font-bold">{m.nombre}</h3>
                  <span className="flex items-center gap-1 pt-1 text-sm font-semibold text-ink/60"><Users size={16} />{m.capacidad}</span>
                </div>
                <p className={`text-sm font-bold ${COLOR[estado][1]}`}>
                  {estado}{m.ocupado_desde && ` · ${duro(ahora - new Date(m.ocupado_desde).getTime())}`}
                </p>
                <div className="mt-2 text-sm leading-snug text-ink/70">
                  {estado === "Ocupada" && <p>{sentados ? `${sentados.nombre} (${sentados.personas})` : "Sin reserva"}</p>}
                  {sigue && (
                    <p>
                      {estado === "Reservada" ? "" : "Sigue: "}
                      {inicioDe(sigue) > ahora + 18 * 60 * MIN && `${dia(sigue.inicio!)} `}{hora(sigue.inicio!)}, {sigue.nombre} ({sigue.personas})
                    </p>
                  )}
                  {sigue && estado !== "Ocupada" && <button onClick={() => setMoviendo(sigue.id)} className="underline hover:text-rojo">Cambiar mesa</button>}
                  {!m.para_agente && <p className="text-ink/50">Solo la usa el equipo</p>}
                  {tarde && estado === "Reservada" && <p className="mt-1 flex items-center gap-1 font-bold text-rojo"><Warning size={14} />Ya pasó su tolerancia</p>}
                  {estado === "Ocupada" && sigue && inicioDe(sigue) < ahora + 15 * MIN
                    && <p className="mt-1 flex items-center gap-1 font-bold text-rojo"><Warning size={14} />Ya casi llega la siguiente</p>}
                </div>
                <div className="mt-auto flex flex-wrap gap-2 pt-3">
                  {estado === "Ocupada" && <Boton onClick={() => hacer(guardar(m.id, { ocupado_desde: null }, true))}>Liberar</Boton>}
                  {estado === "Reservada" && <>
                    <Boton onClick={() => hacer(cambiar(sigue!.id, { estado: "llego" }))}>Llegó</Boton>
                    {ahora > inicioDe(sigue!)
                      ? <Boton suave onClick={() => hacer(cambiar(sigue!.id, { estado: "no_llego" }))}>No llegó</Boton>
                      : <Boton suave onClick={() => hacer(guardar(m.id, { ocupado_desde: new Date().toISOString() }))}>Ocupar</Boton>}
                  </>}
                  {estado === "Libre" && <Boton onClick={() => hacer(guardar(m.id, { ocupado_desde: new Date().toISOString() }))}>Ocupar</Boton>}
                </div>
              </article>
            ))}
          </div>
        </section>
      ))}
    </div>
  );
}

// Grande a propósito: se toca de pie, con prisa y en una tableta.
function Boton({ children, onClick, suave }: { children: React.ReactNode; onClick: () => void; suave?: boolean }) {
  return (
    <button onClick={onClick}
      className={`flex-1 rounded-2xl px-4 py-3 font-bold ${suave ? "bg-white/70 hover:bg-white" : "bg-ink text-white hover:bg-vino"}`}>
      {children}
    </button>
  );
}

/** Elegir a mano una o varias mesas para una reserva. */
function Asignar({ r, mesas, libres, asignar, cerrar }: {
  r: Reserva; mesas: Mesa[]; libres: Mesa[]; asignar: (ids: string[]) => void; cerrar?: () => void;
}) {
  const [ids, setIds] = useState<string[]>(r.recursos);
  const lugares = mesas.filter((m) => ids.includes(m.id)).reduce((n, m) => n + m.capacidad, 0);
  return (
    <div className="py-3">
      <p className="text-sm"><b>{r.nombre}</b> · {r.personas} personas · {dia(r.inicio!)}, {hora(r.inicio!)}</p>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        {libres.map((m) => {
          const elegida = ids.includes(m.id);
          return (
            <button key={m.id} aria-pressed={elegida} onClick={() => setIds(elegida ? ids.filter((i) => i !== m.id) : [...ids, m.id])}
              className={`rounded-full px-3 py-1.5 text-sm font-semibold ${elegida ? "bg-ink text-white" : "bg-ink/5 hover:bg-ink/10"}`}>
              {m.nombre} ({m.capacidad})
            </button>
          );
        })}
        {!libres.length && <span className="text-sm text-ink/60">No hay mesas libres a esa hora.</span>}
        <span className={`text-sm font-semibold ${lugares >= r.personas ? "text-green-700" : "text-ink/50"}`}>{lugares} de {r.personas} lugares</span>
        {ids.length > 0 && <Accion principal onClick={() => asignar(ids)}>Asignar</Accion>}
        {cerrar && <Accion onClick={cerrar}>Cancelar</Accion>}
      </div>
    </div>
  );
}

function Editar({ mesas, ocupadas, hacer, guardar, error, abrir, cerrar }: {
  mesas: Mesa[]; ocupadas: Reserva[]; error: string; abrir: () => void; cerrar: () => void;
  hacer: (accion: Promise<boolean>) => Promise<boolean>;
  guardar: (id: string, cambios: Partial<Mesa>) => Promise<boolean>;
}) {
  const restaurante = useRestaurante();
  const [f, setF] = useState({ cuantas: 5, capacidad: 4, zona: "Salón" });

  async function agregar(e: React.FormEvent) {
    e.preventDefault();
    abrir(); // la primera tanda no lo saca de aquí: casi siempre falta otra zona
    const numero = Math.max(0, ...mesas.map((m) => Number(m.nombre.match(/\d+$/)?.[0] ?? 0)));
    const orden = Math.max(0, ...mesas.map((m) => m.orden));
    const nuevas = Array.from({ length: f.cuantas }, (_, i) => ({
      restaurante_id: restaurante.id, nombre: `Mesa ${numero + i + 1}`, orden: orden + i + 1,
      capacidad: f.capacidad, zona: f.zona.trim(),
    }));
    await hacer((async () => !(await supabase.from("recursos").insert(nuevas)).error)());
  }

  function borrar(m: Mesa) {
    const reservas = ocupadas.filter((r) => r.recursos.includes(m.id)).length;
    if (reservas && !confirm(`${m.nombre} tiene ${reservas} reserva(s). Si la borras, ArRES les busca otra mesa y te avisa si no hay. ¿Borrarla?`)) return;
    hacer((async () => {
      const { data, error } = await supabase.from("recursos").delete().eq("id", m.id).select("id");
      return !error && !!data?.length;
    })());
  }

  return (
    <div className="space-y-5">
      <div className="flex items-center justify-between">
        <h1 className="font-serif text-4xl">{mesas.length ? "Editar mesas" : "Da de alta tus mesas"}</h1>
        {mesas.length > 0 && <button onClick={cerrar} className="rounded-full bg-rojo px-5 py-2.5 font-bold text-white hover:bg-granate">Listo</button>}
      </div>
      {error && <p role="alert" className="rounded-xl bg-rojo/10 px-4 py-2 text-sm font-semibold text-rojo">{error}</p>}

      <Tarjeta className="bg-white/85">
        {!mesas.length && <p className="mb-4 max-w-xl text-ink/65">Con tus mesas, el agente aparta una de verdad para cada reserva y nunca promete la misma dos veces. Mientras no las registres, cuenta personas con el cupo de Reglas.</p>}
        <form onSubmit={agregar} className="flex flex-wrap items-end gap-3">
          <label className="text-sm font-semibold">Cuántas
            <input type="number" min={1} max={50} required value={f.cuantas} onChange={(e) => setF({ ...f, cuantas: Number(e.target.value) })} className={`${campo} mt-1 block w-24 font-normal`} /></label>
          <label className="text-sm font-semibold">Personas por mesa
            <input type="number" min={1} max={50} required value={f.capacidad} onChange={(e) => setF({ ...f, capacidad: Number(e.target.value) })} className={`${campo} mt-1 block w-36 font-normal`} /></label>
          <label className="text-sm font-semibold">Zona
            <input value={f.zona} placeholder="Terraza" onChange={(e) => setF({ ...f, zona: e.target.value })} className={`${campo} mt-1 block w-40 font-normal`} /></label>
          <button className="rounded-2xl bg-ink px-5 py-2.5 font-bold text-white hover:bg-vino">Agregar mesas</button>
        </form>
      </Tarjeta>

      {mesas.length > 0 && (
        <Tarjeta className="overflow-x-auto bg-white/85">
          <table className="w-full min-w-[640px] text-sm">
            <thead className="text-left text-ink/50">
              <tr><th className="py-2 font-medium">Nombre</th><th className="font-medium">Personas</th><th className="font-medium">Zona</th>
                <th className="font-medium">El agente la aparta</th><th className="font-medium">Se junta con otra</th><th /></tr>
            </thead>
            <tbody>
              {mesas.map((m) => (
                <tr key={m.id} className="border-t border-ink/5">
                  <td className="py-2"><input aria-label="Nombre" defaultValue={m.nombre} className={`${campo} w-36`}
                    onBlur={(e) => { const nombre = e.target.value.trim(); if (nombre && nombre !== m.nombre) hacer(guardar(m.id, { nombre })); else e.target.value = m.nombre; }} /></td>
                  <td><input aria-label="Personas" type="number" min={1} max={50} defaultValue={m.capacidad} className={`${campo} w-20`}
                    onBlur={(e) => { const capacidad = Number(e.target.value); if (capacidad >= 1 && capacidad <= 50 && capacidad !== m.capacidad) hacer(guardar(m.id, { capacidad })); else e.target.value = String(m.capacidad); }} /></td>
                  <td><input aria-label="Zona" defaultValue={m.zona} className={`${campo} w-32`}
                    onBlur={(e) => { const zona = e.target.value.trim(); if (zona !== m.zona) hacer(guardar(m.id, { zona })); }} /></td>
                  <td><input aria-label="El agente la aparta" type="checkbox" className="h-5 w-5 accent-rojo" checked={m.para_agente}
                    onChange={(e) => hacer(guardar(m.id, { para_agente: e.target.checked }))} /></td>
                  <td><input aria-label="Se junta con otra" type="checkbox" className="h-5 w-5 accent-rojo" checked={m.se_une}
                    onChange={(e) => hacer(guardar(m.id, { se_une: e.target.checked }))} /></td>
                  <td className="text-right"><button aria-label={`Borrar ${m.nombre}`} onClick={() => borrar(m)} disabled={!!m.ocupado_desde}
                    title={m.ocupado_desde ? "Hay gente sentada: libérala primero" : undefined} className="p-2 text-ink/40 hover:text-rojo disabled:opacity-30"><Trash size={18} /></button></td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="mt-3 text-xs text-ink/50">Apaga “El agente la aparta” en las mesas que guardas para quien llega sin reserva.</p>
        </Tarjeta>
      )}
    </div>
  );
}
