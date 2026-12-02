const nf = new Intl.NumberFormat("en-US");
export const fmtInt = (v: number | null | undefined) => (typeof v === "number" ? nf.format(v) : "—");
export const fmtPct = (v: number | null | undefined, digits = 1) =>
  typeof v === "number" ? `${v.toFixed(digits)}%` : "—";
export function fmtBytesKb(kb: number | null | undefined) {
  if (typeof kb !== "number") return "—";
  return kb >= 1024 ? `${(kb / 1024).toFixed(1)} MB` : `${kb.toFixed(1)} KB`;
}
export function fmtValue(v: unknown): string {
  if (v === null || v === undefined || v === "") return "—";
  if (typeof v === "number") return Number.isInteger(v) ? nf.format(v) : nf.format(Number(v.toFixed(2)));
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}
export function humanize(key: string) {
  const s = key.replace(/[_-]+/g, " ").trim();
  return s.charAt(0).toUpperCase() + s.slice(1);
}
/** Accepts an ISO string or an epoch value in seconds or milliseconds. */
export function fmtWhen(when: string | number | null | undefined) {
  if (when === null || when === undefined || when === "") return "—";
  let date: Date;
  if (typeof when === "number") {
    date = new Date(when < 1e11 ? when * 1000 : when);
  } else {
    const numeric = Number(when);
    date = Number.isFinite(numeric) && when.trim() !== ""
      ? new Date(numeric < 1e11 ? numeric * 1000 : numeric)
      : new Date(when.includes("T") || when.includes("Z") ? when : when.replace(" ", "T"));
  }
  return isNaN(date.getTime())
    ? String(when)
    : date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

/** Backend file names carry upload hashes and run IDs; show the original-looking name. */
export function displayName(name: string | null | undefined) {
  if (!name) return "";
  const dot = name.lastIndexOf(".");
  const ext = dot > 0 ? name.slice(dot) : "";
  const base = (dot > 0 ? name.slice(0, dot) : name)
    .replace(/^cleaned_/, "")
    .replace(/^[0-9a-f]{32}_/i, "")
    .replace(/_review_[0-9a-f]+$/i, "")
    .replace(/_[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i, "");
  return (base || name) + ext;
}
