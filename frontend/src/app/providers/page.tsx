"use client";

import { useQuery } from "@tanstack/react-query";
import { Badge, Button, Card, Loading, Notice } from "@/components/ui";
import { useAction } from "@/hooks/use-action";
import { useToast } from "@/components/ui/toast";
import { api, post } from "@/lib/api-client";
import type { ProviderRow } from "@/types";

export default function Providers() {
  const toast = useToast();
  const { data, error, isLoading } = useQuery({ queryKey: ["providers"], queryFn: () => api<ProviderRow[]>("/providers") });
  const usage = useQuery({ queryKey: ["provider-status"], queryFn: () =>
    api<{ observations: { id: string; provider: string; observation: string; value: number | null; created_at: string }[] }>("/providers/status") });
  const test = useAction(async (kind: string) => toast((await post<{ message: string }>(`/providers/${kind}/test`)).message));
  return (
    <>
      <h1 className="text-2xl font-bold">Providers</h1>
      <Notice>Choose providers, models and API keys in the server's <code>.env</code> file, then restart. Keys are never sent to this page.</Notice>
      {isLoading && <Loading />}
      {error && <Notice kind="error">{error.message}</Notice>}
      <div className="grid gap-4 sm:grid-cols-2">
        {data?.map((p) => (
          <Card key={p.kind} className="space-y-2 text-sm">
            <div className="flex items-center justify-between"><h2 className="font-semibold capitalize">{p.kind}: {p.name}</h2><Badge status={p.status} /></div>
            <p>Model: {p.model || "not set"} · Billing: {p.billing || "unconfirmed (treated as paid)"}</p>
            {p.capabilities && <p>Supports: {p.capabilities.operations.join(", ")} · {p.capabilities.notes}</p>}
            {p.missing.length > 0 && <p className="text-amber-800">Missing: {p.missing.join(", ")}</p>}
            <p className="text-slate-500">Verification: {p.verification}</p>
            <Button variant="secondary" disabled={test.isPending || p.name === "none"} onClick={() => test.mutate(p.kind)}>Test connection</Button>
          </Card>
        ))}
      </div>
      {!!usage.data?.observations.length && (
        <Card className="text-sm">
          <h2 className="font-semibold">Usage observations</h2>
          <ul className="mt-2 space-y-1">
            {usage.data.observations.map((o) => (
              <li key={o.id}>{new Date(o.created_at).toLocaleString()} · {o.provider}: {o.observation}{o.value !== null && ` (${o.value})`}</li>
            ))}
          </ul>
        </Card>
      )}
    </>
  );
}
