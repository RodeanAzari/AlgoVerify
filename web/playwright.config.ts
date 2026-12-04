import { defineConfig } from "@playwright/test";

// Browser tests against a local stack: the viewer API on the sample database and the
// built web app (make e2e). Both bind to 127.0.0.1 only.
export default defineConfig({
  testDir: "e2e",
  fullyParallel: false,
  reporter: "list",
  use: { baseURL: "http://127.0.0.1:3000" },
  projects: [
    { name: "desktop", use: { viewport: { width: 1440, height: 1000 } } },
    { name: "phone", use: { viewport: { width: 390, height: 844 }, hasTouch: true } },
  ],
  webServer: [
    {
      command: "cd .. && uv run python -m api.app",
      url: "http://127.0.0.1:8000/api/chain",
      reuseExistingServer: true,
      timeout: 60_000,
    },
    {
      command: "pnpm build && pnpm start",
      url: "http://127.0.0.1:3000/app/strategies",
      reuseExistingServer: true,
      timeout: 180_000,
    },
  ],
});
