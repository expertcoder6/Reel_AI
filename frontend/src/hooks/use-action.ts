"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useToast } from "@/components/ui/toast";

/** A mutation that refreshes data and reports failures consistently. */
export function useAction<V = void, R = unknown>(fn: (variables: V) => Promise<R>, success?: string) {
  const client = useQueryClient();
  const toast = useToast();
  return useMutation({
    mutationFn: fn,
    onSuccess: () => { if (success) toast(success); },
    onError: (error: Error) => toast(error.message, true),
    onSettled: () => client.invalidateQueries(),
  });
}
