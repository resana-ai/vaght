import path from "node:path";
import type { NextConfig } from "next";
import createNextIntlPlugin from "next-intl/plugin";

const withNextIntl = createNextIntlPlugin("./src/i18n/request.ts");

const config: NextConfig = {
  // Keep numeric loopback origins intact so locale rewrites stay in this server.
  skipProxyUrlNormalize: true,
  output: "standalone", // small runtime image
  outputFileTracingRoot: path.join(import.meta.dirname, "../.."),
  transpilePackages: ["@resana/ui"],
  reactCompiler: true,
  cacheComponents: true,
  partialPrefetching: true,
  typedRoutes: true,
  poweredByHeader: false,
  images: { formats: ["image/avif", "image/webp"] },
  async headers() {
    const common = [
      { key: "X-Content-Type-Options", value: "nosniff" },
      { key: "Strict-Transport-Security", value: "max-age=31536000" }, // browsers read it over HTTPS only
      { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
      { key: "Permissions-Policy", value: "camera=(), geolocation=(), microphone=()" },
    ];
    // never inside someone else's page: the dashboard, a manage link and a candidate's link
    const never = [
      { key: "Content-Security-Policy", value: "frame-ancestors 'none'" },
      { key: "X-Frame-Options", value: "DENY" },
    ];
    return [
      { source: "/:path*", headers: common },
      { source: "/app/:path*", headers: never },
      { source: "/ops/:path*", headers: never },
      { source: "/b/:path*", headers: never },
      { source: "/l/:path*", headers: never },
      { source: "/en/app/:path*", headers: never },
      { source: "/en/ops/:path*", headers: never },
      { source: "/me/:path*", headers: never },
      { source: "/en/me/:path*", headers: never },
      { source: "/en/b/:path*", headers: never },
      { source: "/en/l/:path*", headers: never },
      { source: "/api/auth/:path*", headers: never },
    ];
  },
};

export default withNextIntl(config);
