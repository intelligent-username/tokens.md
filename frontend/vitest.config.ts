import path from "path";
import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./lib/api/__tests__/setup.ts"],
    include: [
      "lib/**/__tests__/**/*.test.ts",
      "lib/**/__tests__/**/*.test.tsx",
      "lib/hooks/__tests__/**/*.test.ts"
    ],
    coverage: {
      provider: "v8",
      include: ["lib/api/**/*.ts", "lib/hooks/**/*.ts", "lib/errors.ts"],
      exclude: ["lib/api/types/**", "lib/api/__tests__/**", "lib/hooks/__tests__/**"],
      reporter: ["text", "text-summary"],
      thresholds: {
        lines: 50,
        functions: 50,
        branches: 40,
        statements: 50,
      },
    },
  },
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "."),
    },
  },
});
