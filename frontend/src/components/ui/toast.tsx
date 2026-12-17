"use client";

import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";

type Toast = { id: number; message: string; error: boolean };
const Context = createContext<(message: string, error?: boolean) => void>(() => {});
export const useToast = () => useContext(Context);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<Toast[]>([]);
  const active = useRef(new Map<string, ReturnType<typeof setTimeout>>());
  const show = useCallback((message: string, error = false) => {
    const key = `${error ? "error" : "success"}:${message}`;
    if (active.current.has(key)) return;
    const id = Date.now() + Math.random();
    setItems((all) => [...all, { id, message, error }]);
    const timeout = setTimeout(() => {
      active.current.delete(key);
      setItems((all) => all.filter((t) => t.id !== id));
    }, 6000);
    active.current.set(key, timeout);
  }, []);
  useEffect(() => () => {
    for (const timeout of active.current.values()) clearTimeout(timeout);
    active.current.clear();
  }, []);
  return (
    <Context.Provider value={show}>
      {children}
      <div aria-live="polite" className="fixed bottom-4 right-4 z-50 w-[min(90vw,22rem)] space-y-2">
        {items.map((t) => (
          <div key={t.id} role={t.error ? "alert" : "status"}
            className={`rounded-lg px-4 py-3 text-sm text-white shadow-lg
            ${t.error ? "bg-red-600" : "bg-slate-900"}`}>{t.message}</div>
        ))}
      </div>
    </Context.Provider>
  );
}
