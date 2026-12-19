// Small reusable components on the design tokens (D-55). Screens compose these instead of styling inline.
import { useId, type ButtonHTMLAttributes, type InputHTMLAttributes, type ReactNode } from "react";
import { ApiError } from "../api/client";
import { errorText, t } from "../i18n";

type Variant = "default" | "primary" | "danger";

export function Button({ variant = "default", className = "", ...rest }: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant }) {
  const v = variant === "default" ? "" : ` btn-${variant}`;
  return <button type="button" className={`btn${v} ${className}`.trim()} {...rest} />;
}

export function Field({ label, hint, ...input }: InputHTMLAttributes<HTMLInputElement> & { label: string; hint?: string }) {
  const id = useId();
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <input id={id} {...input} />
      {hint && <span className="hint">{hint}</span>}
    </div>
  );
}

export function Select({ label, options, ...rest }: { label: string; options: { value: string; label: string }[] } &
  React.SelectHTMLAttributes<HTMLSelectElement>) {
  const id = useId();
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <select id={id} {...rest}>
        {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
      </select>
    </div>
  );
}

export function Notice({ kind = "info", children }: { kind?: "info" | "error" | "warning" | "success"; children: ReactNode }) {
  return <div className={`notice notice-${kind}`} role={kind === "error" ? "alert" : "status"}>{children}</div>;
}

/** Shows an API refusal in plain words. */
export function ErrorNotice({ error }: { error: unknown }) {
  if (!error) return null;
  const code = error instanceof ApiError ? error.code : "generic";
  return <Notice kind="error">{errorText(code)}</Notice>;
}

export function Loading() {
  return <p className="muted">{t("common.loading")}</p>;
}

export function Page({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section>
      <h1>{title}</h1>
      {children}
    </section>
  );
}
