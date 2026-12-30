"use client";
import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { supabase, rangoDia, type Mesa, type Reglas, type Reserva } from "@/lib/supabase";

export type Restaurante = { id: string; nombre: string };
export const RestauranteCtx = createContext<Restaurante | null>(null);
export const useRestaurante = () => useContext(RestauranteCtx)!;

export const ESTADOS: Record<string, [string, string]> = {
  confirmada: ["Confirmada", "text-green-700"],
  pendiente: ["Por confirmar", "text-naranja"],
  escalada: ["Escalada", "text-rojo"],
  llego: ["Llegó", "text-sky-700"],
  no_llego: ["No llegó", "text-ink/50"],
  rechazada: ["Rechazada", "text-ink/50"],
  cancelada: ["Cancelada", "text-ink/50"],
};

// Memoria entre secciones: se muestra lo último que se cargó mientras llega lo nuevo.
const cache = new Map<string, unknown>();

/** Reservas de `dias` días desde hoy, en vivo (lo que agenda el agente aparece solo). */
export function useReservas(dias = 1) {
  const { id } = useRestaurante();
  const clave = `reservas-${id}-${dias}`;
  const [reservas, setReservasEstado] = useState<Reserva[]>(() => (cache.get(clave) as Reserva[]) ?? []);
  const setReservas = useCallback((valor: Reserva[] | ((r: Reserva[]) => Reserva[])) => {
    setReservasEstado((previo) => {
      const nuevo = typeof valor === "function" ? valor(previo) : valor;
      cache.set(clave, nuevo);
      return nuevo;
    });
  }, [clave]);

  const cargar = useCallback(async () => {
    const [desde, hasta] = rangoDia(0, dias);
    const { data } = await supabase.from("reservas").select("*").eq("restaurante_id", id)
      .or(`and(inicio.gte.${desde},inicio.lt.${hasta}),and(inicio.is.null,estado.eq.escalada)`)
      .order("inicio", { ascending: true, nullsFirst: true });
    setReservas(data ?? []);
  }, [id, dias, setReservas]);

  useEffect(() => {
    cargar();
    const canal = supabase.channel(`reservas-${dias}`)
      .on("postgres_changes", { event: "*", schema: "public", table: "reservas",
        filter: `restaurante_id=eq.${id}` }, cargar)
      .subscribe();
    return () => { supabase.removeChannel(canal); };
  }, [cargar, id, dias]);

  /** Guarda el cambio. Devuelve false si no se guardó (y regresa la lista a como está en la base). */
  async function cambiar(reservaId: string, cambios: Partial<Pick<Reserva, "estado" | "aviso_fallido" | "recursos">>) {
    setReservas((rs) => rs.map((r) => (r.id === reservaId ? { ...r, ...cambios } : r)));
    // Con select: si los permisos bloquean el cambio no hay error, solo cero filas.
    const { data, error } = await supabase.from("reservas").update(cambios).eq("id", reservaId).select("*");
    const guardada = error ? null : data?.[0];
    if (!guardada) await cargar();
    // La base puede haberle dado mesa al aprobarla: se muestra lo que quedó guardado.
    else setReservas((rs) => rs.map((r) => (r.id === reservaId ? { ...r, ...guardada } : r)));
    return !!guardada;
  }

  return { reservas, cambiar, cargar };
}

/** Mesas del restaurante, en vivo: lo que toca una persona lo ven las demás. null = cargando. */
export function useMesas() {
  const { id } = useRestaurante();
  const clave = `mesas-${id}`;
  const [mesas, setMesas] = useState<Mesa[] | null>(() => (cache.get(clave) as Mesa[]) ?? null);
  const [fallo, setFallo] = useState(false);

  const cargar = useCallback(async () => {
    const { data, error } = await supabase.from("recursos").select("*").eq("restaurante_id", id)
      .order("orden").order("nombre");
    setFallo(!!error);
    if (error) return;
    cache.set(clave, data);
    setMesas(data);
  }, [id, clave]);

  useEffect(() => {
    cargar();
    const canal = supabase.channel("mesas")
      .on("postgres_changes", { event: "*", schema: "public", table: "recursos",
        filter: `restaurante_id=eq.${id}` }, cargar)
      .subscribe();
    return () => { supabase.removeChannel(canal); };
  }, [cargar, id]);

  /** Muestra el cambio al instante, lo guarda y vuelve a leer. Devuelve false si no se guardó. */
  async function guardar(mesaId: string, cambios: Partial<Mesa>, liberar = false) {
    setMesas((ms) => ms && ms.map((m) => (m.id === mesaId ? { ...m, ...cambios } : m)));
    const { data, error } = liberar
      ? await supabase.rpc("liberar_recurso", { p_recurso: mesaId })
      : await supabase.from("recursos").update(cambios).eq("id", mesaId).select("id");
    await cargar();
    return !error && (liberar || !!data?.length);
  }

  return { mesas, fallo, cargar, guardar };
}

export function useReglas() {
  const { id } = useRestaurante();
  const [reglas, setReglas] = useState<Reglas | null>(() => (cache.get(`reglas-${id}`) as Reglas) ?? null);
  useEffect(() => {
    supabase.from("reglas").select("*").eq("restaurante_id", id).single().then(({ data }) => {
      cache.set(`reglas-${id}`, data);
      setReglas(data);
    });
  }, [id]);
  return [reglas, setReglas] as const;
}

export function Tarjeta({ children, className = "" }: { children: React.ReactNode; className?: string }) {
  return <section className={`tarjeta rounded-[1.75rem] border border-white/80 p-6 shadow-[0_8px_30px_rgba(61,16,21,.06)] ${className}`}>{children}</section>;
}

export function Accion({ children, onClick, principal }: { children: React.ReactNode; onClick: () => void; principal?: boolean }) {
  return (
    <button onClick={onClick}
      className={`rounded-full px-3 py-1.5 text-xs font-bold ${principal ? "bg-rojo text-white hover:bg-granate" : "bg-ink/5 hover:bg-ink/10"}`}>
      {children}
    </button>
  );
}
