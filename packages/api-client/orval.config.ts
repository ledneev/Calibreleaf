import { defineConfig } from "orval";

export default defineConfig({
  benchpress: {
    input: "./openapi.json",
    output: {
      target: "./src/generated/api.ts",
      client: "react-query",
      httpClient: "fetch",
      mode: "single",
      clean: true,
      // Path parameters come from the address bar: encode them (orval wraps each one in
      // encodeURIComponent). The fetch wrapper also refuses anything that is not a plain path.
      urlEncodeParameters: true,
      override: {
        // Every request goes through the one hand-written wrapper (ADR-0006, API layer).
        mutator: { path: "./src/fetcher.ts", name: "apiFetch" },
        // Hooks get the parsed body only; status and headers of failures live in ApiError.
        fetch: { includeHttpResponseReturnType: false },
      },
    },
  },
});
