import path from "node:path";

import type { NextConfig } from "next";

// Local, owner-only viewer (docs/12, decision 0040). No telemetry: the scripts set
// NEXT_TELEMETRY_DISABLED. Pages fetch the API on the server, so the browser never
// talks to it.
const config: NextConfig = {
  // The repo root, so design/tokens.css is imported from its one place.
  turbopack: { root: path.join(import.meta.dirname, "..") },
  poweredByHeader: false,
  reactStrictMode: true,
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "Cache-Control", value: "no-store" },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "no-referrer" },
          { key: "X-Frame-Options", value: "DENY" },
        ],
      },
    ];
  },
};

export default config;
