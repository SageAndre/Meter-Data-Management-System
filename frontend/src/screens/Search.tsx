// Unified search (OW-P3): one box in the shell, typed results grouped by entity type. A query that matches
// several types shows every match under its own type; nothing is silently picked.
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api, call } from "../api/client";
import type { SearchResult } from "../api/types";
import { ErrorNotice, Loading, Page } from "../components/ui";
import { t, type MessageKey } from "../i18n";

const TYPES: SearchResult["type"][] = ["meter", "device_identity", "registration", "client", "site", "gateway"];

/** Where a result opens. Sites have no screen of their own yet, so they are listed without a link. */
export function resultPath(r: SearchResult): string | null {
  if (r.type === "meter") return `/meters/${r.meter_id}`;
  if (r.type === "device_identity") return r.meter_id ? `/meters/${r.meter_id}` : null;
  if (r.type === "registration") return `/integrations/${r.integration_id}`;
  if (r.type === "client") return `/clients/${r.id}`;
  if (r.type === "gateway") return `/gateways/${encodeURIComponent(r.label)}`;
  return null;
}

function useSearch(q: string) {
  const [state, setState] = useState<{ q: string; results: SearchResult[] | null; error: unknown }>({ q: "", results: null, error: null });
  useEffect(() => {
    const text = q.trim();
    if (text.length < 2) { setState({ q: text, results: null, error: null }); return; }
    let current = true;
    const timer = setTimeout(() => {
      call<{ results: SearchResult[] }>(api.GET("/api/search", { params: { query: { q: text } } }))
        .then((r) => current && setState({ q: text, results: r.results, error: null }),
              (e) => current && setState({ q: text, results: null, error: e }));
    }, 250);
    return () => { current = false; clearTimeout(timer); };
  }, [q]);
  return state;
}

function Results({ results, onPick }: { results: SearchResult[]; onPick?: () => void }) {
  if (results.length === 0) return <p className="muted search-group">{t("search.none")}</p>;
  return (
    <>
      {TYPES.map((type) => {
        const hits = results.filter((r) => r.type === type);
        if (!hits.length) return null;
        return (
          <div key={type} className="search-group" role="group" aria-label={t(`search.type.${type}` as MessageKey)}>
            <h3>{t(`search.type.${type}` as MessageKey)}</h3>
            {hits.map((r) => {
              const path = resultPath(r);
              const body = (
                <>
                  <span className={type === "device_identity" || type === "registration" || type === "gateway" ? "mono" : undefined}>{r.label}</span>
                  <span className="muted">
                    {r.detail}
                    {r.matched_on.length > 0 && <> · {t("search.matched", { what: r.matched_on.map((m) => t(`search.on.${m}` as MessageKey)).join(", ") })}</>}
                    {!path && <> · {t(type === "device_identity" ? "search.noMeter" : "search.siteLater")}</>}
                  </span>
                </>
              );
              return path
                ? <Link key={r.type + r.id} to={path} className="search-hit" onClick={onPick}>{body}</Link>
                : <div key={r.type + r.id} className="search-hit">{body}</div>;
            })}
          </div>
        );
      })}
    </>
  );
}

/** The search box in the top bar. Enter opens the full results page. */
export function GlobalSearch() {
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(false);
  const { results, error } = useSearch(q);
  const navigate = useNavigate();
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const close = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, []);

  return (
    <div className="global-search" ref={box}>
      <form role="search" onSubmit={(e) => { e.preventDefault(); if (q.trim().length >= 2) { setOpen(false); navigate(`/search?q=${encodeURIComponent(q.trim())}`); } }}>
        <input type="search" aria-label={t("search.label")} placeholder={t("search.placeholder")} value={q}
          onChange={(e) => { setQ(e.target.value); setOpen(true); }} onFocus={() => setOpen(true)}
          onKeyDown={(e) => { if (e.key === "Escape") setOpen(false); }} />
      </form>
      {open && q.trim().length >= 2 && (results !== null || error !== null) && (
        <div className="search-panel" role="region" aria-label={t("search.results")}>
          <ErrorNotice error={error} />
          {results && <Results results={results} onPick={() => { setOpen(false); setQ(""); }} />}
        </div>
      )}
    </div>
  );
}

/** Full results for ?q=, reached by pressing Enter in the search box. */
export function SearchPage() {
  const [params] = useSearchParams();
  const q = params.get("q") ?? "";
  const { results, error, q: done } = useSearch(q);
  return (
    <Page title={t("search.title", { q })}>
      <ErrorNotice error={error} />
      {results && done === q.trim() ? <div className="card"><Results results={results} /></div> : !error && <Loading />}
    </Page>
  );
}
