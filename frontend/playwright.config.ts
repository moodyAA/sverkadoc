import { defineConfig, devices } from "@playwright/test";

const baseURL = "http://127.0.0.1:8080";

export default defineConfig({
  testDir: "../tests/e2e",
  fullyParallel: true,
  reporter: "list",
  use: {
    baseURL,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"] },
    },
  ],
});
