import { existsSync, readdirSync } from "node:fs";
import path from "node:path";
import js from "@eslint/js";
import reactHooks from "eslint-plugin-react-hooks";
import reactRefresh from "eslint-plugin-react-refresh";
import { defineConfig, globalIgnores } from "eslint/config";
import globals from "globals";
import tseslint from "typescript-eslint";
import { featureBoundaries } from "./eslint-rules/feature-boundaries.js";

const src = path.join(import.meta.dirname, "src");
const featuresDir = path.join(src, "features");

// One block per folder in src/features: its files may import only their own feature.
const features = existsSync(featuresDir)
  ? readdirSync(featuresDir, { withFileTypes: true })
      .filter((entry) => entry.isDirectory())
      .map((entry) => entry.name)
  : [];

const local = { rules: { "feature-boundaries": featureBoundaries } };

const NETWORK_NAMES = "/^(fetch|XMLHttpRequest|sendBeacon|WebSocket|EventSource)$/";
const NETWORK_MESSAGE =
  "Direct network calls are forbidden: use the generated hooks from api-client (ADR-0006).";

export default defineConfig([
  // Playwright writes its report and traces here (e2e).
  globalIgnores(["dist", "playwright-report", "test-results"]),
  {
    files: ["**/*.{ts,tsx}"],
    extends: [
      js.configs.recommended,
      tseslint.configs.strictTypeChecked,
      reactHooks.configs.flat["recommended-latest"],
      reactRefresh.configs.vite,
    ],
    languageOptions: {
      ecmaVersion: 2023,
      globals: globals.browser,
      parserOptions: {
        projectService: true,
        tsconfigRootDir: import.meta.dirname,
      },
    },
    rules: {
      // A missing dependency is a stale-closure bug, not a style issue: fail the build.
      "react-hooks/exhaustive-deps": "error",
      // User data is rendered as text (ADR-0006).
      "no-restricted-syntax": [
        "error",
        {
          selector: "JSXAttribute[name.name='dangerouslySetInnerHTML']",
          message: "dangerouslySetInnerHTML is forbidden: render user data as text.",
        },
        {
          selector: "Property[key.name='dangerouslySetInnerHTML']",
          message: "dangerouslySetInnerHTML is forbidden: render user data as text.",
        },
        // A network API reached through any object: `globalThis.window.fetch`, `w.fetch`,
        // `navigator.sendBeacon`, `x["fetch"]`, ``x[`fetch`]``. Best effort (frontend-rules.md).
        {
          selector: `MemberExpression[property.name=${NETWORK_NAMES}], MemberExpression[property.value=${NETWORK_NAMES}], MemberExpression[property.type='TemplateLiteral'][property.quasis.0.value.cooked=${NETWORK_NAMES}]`,
          message: NETWORK_MESSAGE,
        },
        // `const { fetch } = window`, `const { fetch: f } = globalThis as typeof window`.
        {
          selector: `ObjectPattern > Property[key.name=${NETWORK_NAMES}]`,
          message: NETWORK_MESSAGE,
        },
        // `Reflect.get(window, "fetch")`.
        {
          selector: `CallExpression[callee.object.name='Reflect'] > Literal[value=${NETWORK_NAMES}]`,
          message: NETWORK_MESSAGE,
        },
      ],
      // The generated client and its fetch wrapper are the only way to the network (ADR-0006).
      "no-restricted-globals": [
        "error",
        { name: "fetch", message: NETWORK_MESSAGE },
        { name: "XMLHttpRequest", message: NETWORK_MESSAGE },
        // Not used yet; real-time run progress (stage 2) decides by an ADR.
        { name: "WebSocket", message: NETWORK_MESSAGE },
        { name: "EventSource", message: NETWORK_MESSAGE },
      ],
    },
  },
  {
    files: ["src/shared/**/*.{ts,tsx}"],
    plugins: { local },
    rules: { "local/feature-boundaries": ["error", { src }] },
  },
  ...features.map((feature) => ({
    files: [`src/features/${feature}/**/*.{ts,tsx}`],
    plugins: { local },
    rules: { "local/feature-boundaries": ["error", { src, feature }] },
  })),
]);
