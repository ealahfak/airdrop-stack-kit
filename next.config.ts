import type { NextConfig } from "next";

// Security headers (nosniff, X-Frame-Options, Referrer-Policy) sengaja TIDAK di-set
// di sini: set di reverse proxy (nginx/Apache/Caddy) supaya ikut ke response redirect
// dan error. Kalau tidak pakai proxy, tambahkan headers() di sini.
const nextConfig: NextConfig = {
  outputFileTracingRoot: __dirname,
};

export default nextConfig;
