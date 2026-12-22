// List beside detail (OW-P2). The list stays mounted while records are opened beside it, and its filters,
// sort order and the selected record all live in the address, so back, refresh and shared links return to
// the same place.
import { Fragment, type ReactNode } from "react";
import { Link, useLocation, useOutlet, useSearchParams } from "react-router-dom";
import { t } from "../i18n";

/** The list on the left; the child route (the selected record) beside it, or the list alone. */
export function SplitView({ list }: { list: ReactNode }) {
  const detail = useOutlet();
  return (
    <div className={`split${detail ? " has-detail" : ""}`}>
      <div className="pane">{list}</div>
      {detail && <div className="pane" role="region" aria-label={t("workspace.detail")}>{detail}</div>}
    </div>
  );
}

/** A path that keeps the current list state (filters, sort) in its query string. */
export function useKeepQuery() {
  const { search } = useLocation();
  return (path: string) => path + search;
}

/** Close the detail pane, keeping the list where it was. */
export function CloseDetail({ to }: { to: string }) {
  const keep = useKeepQuery();
  return <Link to={keep(to)} className="close-link" aria-label={t("common.close")} title={t("common.close")}>×</Link>;
}

/** Where a record sits, from its list down to itself. Every step but the last opens its page, keeping the
 *  list's filters. A step whose name isn't known yet is left out. */
export function Crumbs({ path }: { path: { label: string | null | undefined; to?: string }[] }) {
  const keep = useKeepQuery();
  const steps = path.filter((p) => p.label);
  return (
    <nav className="crumbs" aria-label={t("workspace.path")}>
      {steps.map((p, i) => (
        <Fragment key={i}>
          {i > 0 && <span aria-hidden="true">›</span>}
          {p.to && i < steps.length - 1 ? <Link to={keep(p.to)}>{p.label}</Link> : <span aria-current={i === steps.length - 1 ? "page" : undefined}>{p.label}</span>}
        </Fragment>
      ))}
    </nav>
  );
}

export type SortState = { key: string; desc: boolean };

/** Sort order in the address as ?sort=key or ?sort=-key. */
export function useSort(defaultKey: string): [SortState, (key: string) => void] {
  const [params, setParams] = useSearchParams();
  const raw = params.get("sort") || defaultKey;
  const state = { key: raw.replace(/^-/, ""), desc: raw.startsWith("-") };
  const toggle = (key: string) => {
    const next = new URLSearchParams(params);
    next.set("sort", state.key === key && !state.desc ? `-${key}` : key);
    setParams(next, { replace: true });
  };
  return [state, toggle];
}

export function SortHeader({ label, k, sort, onSort, className }: { label: string; k: string; sort: SortState; onSort: (k: string) => void; className?: string }) {
  const active = sort.key === k;
  return (
    <th className={className} aria-sort={active ? (sort.desc ? "descending" : "ascending") : undefined}>
      <button type="button" className="sort" onClick={() => onSort(k)}>
        {label}{active ? (sort.desc ? " ↓" : " ↑") : ""}
      </button>
    </th>
  );
}

/** Stable sort of rows by one field; missing values go last either way. */
export function sortRows<T>(rows: T[], sort: SortState, value: (row: T, key: string) => string | number | null | undefined): T[] {
  return [...rows].sort((a, b) => {
    const x = value(a, sort.key), y = value(b, sort.key);
    if (x == null && y == null) return 0;
    if (x == null) return 1;
    if (y == null) return -1;
    const c = typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y), "en", { numeric: true });
    return sort.desc ? -c : c;
  });
}
