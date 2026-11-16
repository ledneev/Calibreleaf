// The only place in the web app that talks to the network (ADR-0006, API layer). orval calls it
// from every generated function; the body is already a JSON string at this point.
// CSRF handling, retries and session events come in a later commit.
import { ApiError } from "./errors";

export async function apiFetch<T>(url: string, options: RequestInit): Promise<T> {
  const response = await fetch(url, { ...options, credentials: "same-origin" });
  if (!response.ok) {
    throw new ApiError({ status: response.status, code: "unknown" });
  }
  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}
