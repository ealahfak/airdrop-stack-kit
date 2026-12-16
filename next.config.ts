import type { NextConfig } from "next";

// Security headers (nosniff, X-Frame-Options, Referrer-Policy) are deliberately NOT set
// di sini: set di reverse proxy (nginx/Apache/Caddy) supaya ikut ke response redirect
// and error. If you do not use the proxy, add headers() here.
const nextConfig: NextConfig = {
  outputFileTracingRoot: __dirname,
};

export default nextConfig;
