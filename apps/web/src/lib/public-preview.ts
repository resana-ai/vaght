/** Preview local booking pages in the host's language. Shared URLs stay canonical. */
export function publicPreviewPath(locale: string, path: string) {
  if (locale !== "en" || !path.startsWith("/") || path.startsWith("//") || /^\/en(?:[/?#]|$)/.test(path)) {
    return path;
  }
  return `/en${path}`;
}
