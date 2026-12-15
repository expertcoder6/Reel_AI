"use client";

import { forwardRef, useEffect, useRef, type ButtonHTMLAttributes, type InputHTMLAttributes,
  type ReactNode, type SelectHTMLAttributes, type TextareaHTMLAttributes } from "react";
import { label, tone } from "@/lib/status";

const field = "w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-brand " +
  "focus:outline-none focus:ring-2 focus:ring-brand/30 disabled:bg-slate-100";

type Variant = "primary" | "secondary" | "danger";
const variants: Record<Variant, string> = {
  primary: "bg-brand text-white hover:bg-brand-dark",
  secondary: "border border-slate-300 bg-white hover:bg-slate-50",
  danger: "bg-red-600 text-white hover:bg-red-700",
};

export function Button({ variant = "primary", className = "", ...props }:
  ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant }) {
  return <button type="button" {...props} className={`inline-flex items-center justify-center gap-2 rounded-lg
    px-4 py-2 text-sm font-medium focus-visible:outline focus-visible:outline-2 focus-visible:outline-brand
    disabled:cursor-not-allowed disabled:opacity-50 ${variants[variant]} ${className}`} />;
}
export const Input = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement>>(
  function Input(props, ref) { return <input ref={ref} {...props} className={`${field} ${props.className ?? ""}`} />; });
export const Textarea = forwardRef<HTMLTextAreaElement, TextareaHTMLAttributes<HTMLTextAreaElement>>(
  function Textarea(props, ref) { return <textarea ref={ref} rows={3} {...props} className={field} />; });
export const Select = forwardRef<HTMLSelectElement, SelectHTMLAttributes<HTMLSelectElement>>(
  function Select(props, ref) { return <select ref={ref} {...props} className={field} />; });

export function Field({ title, error, children }: { title: string; error?: string; children: ReactNode }) {
  return (
    <label className="block space-y-1 text-sm">
      <span className="font-medium text-slate-700">{title}</span>
      {children}
      {error && <span role="alert" className="block text-red-600">{error}</span>}
    </label>
  );
}
export function Card({ children, className = "" }: { children: ReactNode; className?: string }) {
  return <section className={`rounded-xl border border-slate-200 bg-white p-4 sm:p-5 ${className}`}>{children}</section>;
}
export function Badge({ status }: { status: string }) {
  return <span className={`rounded-full px-2 py-0.5 text-xs font-medium capitalize ${tone(status)}`}>{label(status)}</span>;
}
export function Notice({ children, kind = "info" }: { children: ReactNode; kind?: "info" | "error" }) {
  return <div role={kind === "error" ? "alert" : "status"} className={`rounded-lg border p-3 text-sm
    ${kind === "error" ? "border-red-200 bg-red-50 text-red-800" : "border-slate-200 bg-slate-50 text-slate-700"}`}>{children}</div>;
}
export const Loading = () => <p role="status" className="animate-pulse text-sm text-slate-500">Loading…</p>;

export function ConfirmDialog({ open, title, body, confirm, confirmDisabled = false, onConfirm, onClose }: {
  open: boolean; title: string; body: string; confirm: string; confirmDisabled?: boolean;
  onConfirm: () => void; onClose: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal?.();
    if (!open && dialog.open) dialog.close?.();
  }, [open]);
  return (
    <dialog ref={ref} onClose={onClose} className="w-[min(92vw,26rem)] rounded-xl p-5 backdrop:bg-black/40">
      <h2 className="text-lg font-semibold">{title}</h2>
      <p className="mt-2 text-sm text-slate-600">{body}</p>
      <div className="mt-4 flex justify-end gap-2">
        <Button variant="secondary" onClick={onClose}>Keep</Button>
        <Button variant="danger" disabled={confirmDisabled}
          onClick={() => { onConfirm(); onClose(); }}>{confirm}</Button>
      </div>
    </dialog>
  );
}
