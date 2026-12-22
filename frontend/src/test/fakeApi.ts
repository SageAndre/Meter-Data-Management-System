import { vi } from "vitest";

export type Handler = (req: { method: string; path: string; body: unknown; headers: Headers; query: URLSearchParams }) => { status?: number; body?: unknown } | undefined;

/** Replace fetch with a routing table keyed "METHOD /path". Records every request. */
export function fakeApi(routes: Record<string, Handler | { status?: number; body?: unknown }>) {
  const calls: { method: string; path: string; body: unknown; headers: Headers; query: URLSearchParams }[] = [];
  vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    if (init?.body instanceof FormData) {                                 // an upload: record its fields as they are
      const url = new URL(String(input), "http://localhost");
      const entry = { method: init.method ?? "POST", path: url.pathname, body: Object.fromEntries(init.body.entries()) as unknown,
        headers: new Headers(init.headers), query: url.searchParams };
      calls.push(entry);
      const route = routes[`${entry.method} ${url.pathname}`];
      const r = typeof route === "function" ? route(entry) : route;
      return new Response(JSON.stringify(r?.body ?? { error: "not_found" }), { status: r ? r.status ?? 200 : 404,
        headers: { "content-type": "application/json" } });
    }
    const req = input instanceof Request ? input : new Request(new URL(String(input), "http://localhost"), init);
    const url = new URL(req.url, "http://localhost");
    const text = req.method === "GET" ? "" : await req.clone().text();
    const body = text ? JSON.parse(text) : undefined;
    const entry = { method: req.method, path: url.pathname, body, headers: req.headers, query: url.searchParams };
    calls.push(entry);
    const route = routes[`${req.method} ${url.pathname}`];
    const r = typeof route === "function" ? route(entry) : route;
    if (!r) return new Response(JSON.stringify({ error: "not_found" }), { status: 404, headers: { "content-type": "application/json" } });
    return new Response(r.body === undefined ? null : JSON.stringify(r.body),
      { status: r.status ?? 200, headers: { "content-type": "application/json" } });
  });
  return calls;
}

export const ME = {
  user: { id: "u1", display_name: "Amy Admin", email: "amy@example.test" },
  organization: { id: "o1", name: "Alpha Water", time_zone: "Africa/Gaborone" },
  permissions: ["organization.manage", "user.manage"],
};
