import createClient, { type Middleware } from "openapi-fetch";
import type { paths } from "./schema";

/** A refusal from the API, carrying its error code (e.g. "not_allowed", "verifier_is_author"). */
export class ApiError extends Error {
  constructor(public status: number, public code: string, message?: string) {
    super(message ?? code);
  }
}

const CSRF_COOKIE = "mdms_csrf";
const UNSAFE = new Set(["POST", "PUT", "PATCH", "DELETE"]);

export function readCookie(name: string): string | undefined {
  return document.cookie
    .split(";")
    .map((c) => c.trim())
    .find((c) => c.startsWith(name + "="))
    ?.slice(name.length + 1);
}

// Double-submit CSRF: echo the cookie the API set in a header on every state-changing request.
const csrf: Middleware = {
  async onRequest({ request }) {
    if (UNSAFE.has(request.method)) {
      let token = readCookie(CSRF_COOKIE);
      if (!token) {
        await fetch("/api/auth/config", { credentials: "same-origin" }); // sets the cookie
        token = readCookie(CSRF_COOKIE);
      }
      if (token) request.headers.set("X-CSRF-Token", decodeURIComponent(token));
    }
    return request;
  },
};

// Same origin as the page. fetch is looked up per call (not captured once), so tests can replace it.
export const api = createClient<paths>({
  baseUrl: globalThis.location?.origin ?? "",
  credentials: "same-origin",
  fetch: (request: Request) => globalThis.fetch(request),
});
api.use(csrf);

/** Unwrap an openapi-fetch result: the data, or an ApiError with the API's code. */
export async function call<T>(p: Promise<{ data?: unknown; error?: unknown; response: Response }>): Promise<T> {
  let r;
  try {
    r = await p;
  } catch {
    throw new ApiError(0, "network");
  }
  if (r.response.ok) return r.data as T;
  const body = (r.error ?? {}) as { error?: string; message?: string };
  throw new ApiError(r.response.status, body.error ?? "generic", body.message);
}
