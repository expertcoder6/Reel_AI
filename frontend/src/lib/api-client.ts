export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export class ApiError extends Error {
  constructor(public code: string, message: string, public status: number) {
    super(message);
  }
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (typeof init.body === "string") headers.set("Content-Type", "application/json");
  let response: Response;
  try {
    response = await fetch(`${API_URL}/api/v1${path}`, { ...init, headers });
  } catch {
    throw new ApiError("NETWORK", "Cannot reach the Reel AI backend.", 0);
  }
  if (response.status === 204) return undefined as T;
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    const error = body?.error;
    const fields = error?.details?.fields?.map?.((f: { message?: string }) => f.message ?? f).join(", ");
    throw new ApiError(error?.code ?? "HTTP_ERROR",
      [error?.message ?? `Request failed (${response.status}).`, fields].filter(Boolean).join(" "),
      response.status);
  }
  return body as T;
}

export const post = <T>(path: string, data?: unknown, headers?: HeadersInit) =>
  api<T>(path, { method: "POST", body: data === undefined ? undefined : JSON.stringify(data), headers });
export const patch = <T>(path: string, data: unknown) =>
  api<T>(path, { method: "PATCH", body: JSON.stringify(data) });

export const assetUrl = (id: string, inline = false) =>
  `${API_URL}/api/v1/assets/${id}/download${inline ? "?inline=true" : ""}`;
