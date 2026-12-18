// Shared ESLint flat config for the Next.js apps (eslint-config-next: core web vitals + TypeScript).
import next from "eslint-config-next/core-web-vitals";
import ts from "eslint-config-next/typescript";

/** @param {{ ignores?: string[] }} [options] */
export function nextConfig(options = {}) {
  return [
    {
      ignores: [
        ".next/**",
        "coverage/**",
        "playwright-report/**",
        "test-results/**",
        "src/lib/api/schema.d.ts",
        ...(options.ignores ?? []),
      ],
    },
    ...next,
    ...ts,
    {
      rules: {
        "@typescript-eslint/no-unused-vars": ["error", { argsIgnorePattern: "^_", varsIgnorePattern: "^_" }],
        "react/no-danger": "off",
      },
    },
  ];
}
