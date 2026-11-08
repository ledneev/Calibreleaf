import { defineConfig } from "orval";

export default defineConfig({
  benchpress: {
    input: "./openapi.json",
    output: {
      target: "./src/generated/api.ts",
      client: "fetch",
      mode: "single",
      clean: true,
    },
  },
});
