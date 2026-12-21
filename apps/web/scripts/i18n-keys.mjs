#!/usr/bin/env node
// Lists the message keys the source uses, per namespace, and checks the message files against them.
// Static keys must exist in both languages; dynamic keys (`t(`x.${k}`)`) are checked by prefix.
// Usage: node scripts/i18n-keys.mjs [--list] [--check]
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";

const root = new URL("../src", import.meta.url).pathname;
const files = [];
(function walk(dir) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) walk(p);
    else if (/\.(tsx?|mjs)$/.test(name) && !/\.(test|spec)\./.test(name) && !p.includes("/api/schema")) files.push(p);
  }
})(root);

const used = new Map(); // "ns.key" -> files
const dynamic = new Map(); // "ns.prefix" -> files
const add = (map, key, file) => map.set(key, [...(map.get(key) ?? []), file.replace(root + "/", "")]);

for (const file of files) {
  const src = readFileSync(file, "utf8");
  // variable -> namespace, e.g. `const t = await getTranslations("book")` or `useTranslations("book")`
  const scopes = [
    ...src.matchAll(
      /(?:const|let)\s+(\w+)\s*=\s*(?:await\s+)?(?:useTranslations|getTranslations)\(\s*(?:\{\s*locale[^}]*namespace:\s*)?["'`]([\w.]+)["'`]/g,
    ),
  ];
  const ns = new Map(scopes.map((m) => [m[1], m[2]]));
  // `getTranslations({locale, namespace: "x"})`
  for (const m of src.matchAll(
    /(?:const|let)\s+(\w+)\s*=\s*(?:await\s+)?getTranslations\(\s*\{[^}]*namespace:\s*["'`]([\w.]+)["'`]/g,
  ))
    ns.set(m[1], m[2]);
  for (const [variable, namespace] of ns) {
    const call = new RegExp(`\\b${variable}(?:\\.rich|\\.raw|\\.has)?\\(\\s*(["'\`])([^"'\`]+)\\1`, "g");
    for (const m of src.matchAll(call)) {
      const key = m[2];
      if (m[1] === "`" && key.includes("${")) add(dynamic, `${namespace}.${key.slice(0, key.indexOf("${"))}`, file);
      else add(used, `${namespace}.${key}`, file);
    }
  }
}

const flat = (obj, prefix = "") =>
  Object.entries(obj).flatMap(([k, v]) => (v && typeof v === "object" ? flat(v, `${prefix}${k}.`) : [`${prefix}${k}`]));
const load = (l) => new Set(flat(JSON.parse(readFileSync(join(root, `i18n/messages/${l}.json`), "utf8"))));

if (process.argv.includes("--list")) {
  for (const k of [...used.keys()].sort()) console.log(k);
  for (const k of [...dynamic.keys()].sort()) console.log(`${k}*`);
}

if (process.argv.includes("--check")) {
  let bad = 0;
  const fa = load("fa");
  const en = load("en");
  for (const [lang, set] of [
    ["fa", fa],
    ["en", en],
  ]) {
    for (const [key, where] of used)
      if (!set.has(key)) {
        console.error(`missing in ${lang}: ${key}  (${where[0]})`);
        bad++;
      }
    for (const [prefix, where] of dynamic)
      if (![...set].some((k) => k.startsWith(prefix))) {
        console.error(`missing in ${lang}: ${prefix}*  (${where[0]})`);
        bad++;
      }
  }
  for (const k of fa)
    if (!en.has(k)) {
      console.error(`only in fa: ${k}`);
      bad++;
    }
  for (const k of en)
    if (!fa.has(k)) {
      console.error(`only in en: ${k}`);
      bad++;
    }
  if (bad) {
    console.error(`${bad} problem(s)`);
    process.exit(1);
  }
  console.log(`ok: ${used.size} static keys, ${dynamic.size} dynamic prefixes, ${fa.size} messages per language`);
}
