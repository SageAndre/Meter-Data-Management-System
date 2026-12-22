// Coordinates of an installation (N2, D-83): shown with how and by whom they were captured, and entered either
// by reading this device's position or by typing them in.
import { useState } from "react";
import type { InstallationLocation } from "../api/types";
import { useSession } from "../auth/session";
import { localInput, toIso } from "../format";
import { t } from "../i18n";
import { Button, Field, Notice } from "./ui";

export function locationSource(l: Pick<InstallationLocation, "capture_method" | "accuracy_m">): string {
  const method = t(l.capture_method === "device" ? "location.method.device" : "location.method.manual");
  return l.accuracy_m === null ? method : `${method}, ±${Number(l.accuracy_m)} m`;
}

export type LocationDraft = { latitude: string; longitude: string; captured_at: string; captured_by: string;
  capture_method: "device" | "manual"; accuracy_m: string };

/** Who captured it and when are left empty: typed coordinates usually come from a job card, not from now. */
export const EMPTY_LOCATION: LocationDraft = { latitude: "", longitude: "", captured_at: "", captured_by: "", capture_method: "manual", accuracy_m: "" };

/** The request body for a filled-in draft. */
export function locationBody(d: LocationDraft) {
  return { latitude: d.latitude.trim(), longitude: d.longitude.trim(), captured_at: toIso(d.captured_at), captured_by: d.captured_by.trim(),
    capture_method: d.capture_method, accuracy_m: d.accuracy_m.trim() || undefined };
}

export function LocationFields({ value, onChange, required, hint = t("location.hint") }: {
  value: LocationDraft; onChange: (d: LocationDraft) => void; required: boolean; hint?: string }) {
  const { me } = useSession();
  const [state, setState] = useState<"idle" | "reading" | "refused">("idle");
  // Coordinates someone types over are typed coordinates, whatever the device said before.
  const typed = (change: Partial<LocationDraft>) => onChange({ ...value, ...change, capture_method: "manual",
    accuracy_m: value.capture_method === "device" ? "" : value.accuracy_m });

  function readDevice() {
    if (!navigator.geolocation) { setState("refused"); return; }
    setState("reading");
    navigator.geolocation.getCurrentPosition((p) => {
      setState("idle");
      onChange({ ...value, latitude: p.coords.latitude.toFixed(6), longitude: p.coords.longitude.toFixed(6), capture_method: "device",
        accuracy_m: p.coords.accuracy.toFixed(1), captured_at: localInput(new Date(p.timestamp).toISOString()),
        captured_by: value.captured_by || (me?.user.display_name ?? "") });
    }, () => setState("refused"), { enableHighAccuracy: true, timeout: 20000, maximumAge: 0 });
  }

  return (
    <>
      <p className="muted small">{hint}</p>
      <p><Button onClick={readDevice} disabled={state === "reading"}>{t(state === "reading" ? "location.reading" : "location.useDevice")}</Button></p>
      {state === "refused" && <Notice kind="warning">{t("location.refused")}</Notice>}
      <div className="field-row">
        <Field label={t("location.latitude")} type="number" step="0.000001" min={-90} max={90} required={required} value={value.latitude}
          placeholder="-24.628200" onChange={(e) => typed({ latitude: e.target.value })} />
        <Field label={t("location.longitude")} type="number" step="0.000001" min={-180} max={180} required={required} value={value.longitude}
          placeholder="25.923100" onChange={(e) => typed({ longitude: e.target.value })} />
        <Field label={t("location.accuracy")} type="number" step="0.1" min={0} value={value.accuracy_m}
          onChange={(e) => onChange({ ...value, accuracy_m: e.target.value })} />
      </div>
      <div className="field-row">
        <Field label={t("location.capturedBy")} required={required} value={value.captured_by} onChange={(e) => onChange({ ...value, captured_by: e.target.value })} />
        <Field label={t("location.capturedAt")} type="datetime-local" required={required} value={value.captured_at}
          onChange={(e) => onChange({ ...value, captured_at: e.target.value })} />
      </div>
      <p className="muted small">{t("location.recordedAs", { method: t(value.capture_method === "device" ? "location.method.device" : "location.method.manual") })}</p>
    </>
  );
}
