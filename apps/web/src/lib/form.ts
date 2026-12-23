/** Reading form fields the way people type them in Iran: Persian digits, separators, spaces. */

/** Text field: trimmed, empty → undefined. */
export function text(form: FormData, name: string): string | undefined {
  const value = form.get(name);
  if (typeof value !== "string") return undefined;
  const trimmed = value.trim();
  return trimmed === "" ? undefined : trimmed;
}

/** Checkbox / switch: "on" (or "true") → true. */
export function flag(form: FormData, name: string): boolean {
  const value = form.get(name);
  return value === "on" || value === "true";
}

/** Persian and Arabic digits → Latin; thousands separators and spaces removed. */
export function latin(raw: string): string {
  return raw
    .replace(/[۰-۹]/g, (d) => String("۰۱۲۳۴۵۶۷۸۹".indexOf(d)))
    .replace(/[٠-٩]/g, (d) => String("٠١٢٣٤٥٦٧٨٩".indexOf(d)))
    .replace(/[,٬\s]/g, "");
}

/** Integer field (Persian digits and separators accepted). */
export function int(form: FormData, name: string): number | undefined {
  const raw = text(form, name);
  if (raw === undefined) return undefined;
  const value = Number(latin(raw));
  return Number.isFinite(value) ? Math.trunc(value) : undefined;
}

/** Toman typed in a form → integer Rials for the API. */
export function rials(form: FormData, name: string): number | undefined {
  const toman = int(form, name);
  return toman === undefined ? undefined : toman * 10;
}

export function list(form: FormData, name: string): string[] {
  return form.getAll(name).filter((v): v is string => typeof v === "string" && v !== "");
}
