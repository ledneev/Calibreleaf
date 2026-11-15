import path from "node:path";
import { RuleTester } from "eslint";
import { featureBoundaries } from "./feature-boundaries.js";

const src = path.resolve("/repo/apps/web/src");
const inFeature = (feature, rel) => path.join(src, "features", feature, rel);

const tester = new RuleTester({ languageOptions: { ecmaVersion: 2023, sourceType: "module" } });

tester.run("feature-boundaries", featureBoundaries, {
  valid: [
    // Own feature, by alias and relatively.
    {
      filename: inFeature("projects", "components/List.tsx"),
      options: [{ src, feature: "projects" }],
      code: 'import { x } from "@/features/projects/hooks/useX"; import { y } from "../hooks/useY";',
    },
    // Shared code and packages are always allowed.
    {
      filename: inFeature("projects", "components/List.tsx"),
      options: [{ src, feature: "projects" }],
      code: 'import { Button } from "@/shared/ui/button"; import { cn } from "../../../shared/lib/cn"; import React from "react";',
    },
    // A sub-folder that happens to share a name with another feature is still own code.
    {
      filename: inFeature("projects", "components/List.tsx"),
      options: [{ src, feature: "projects" }],
      code: 'import { z } from "./datasets/Row";',
    },
    // Shared imports shared.
    {
      filename: path.join(src, "shared/ui/button.tsx"),
      options: [{ src }],
      code: 'import { cn } from "@/shared/lib/cn";',
    },
    // Files outside features and shared (the router) may compose features.
    {
      filename: path.join(src, "router.tsx"),
      options: [{ src }],
      code: 'import { Page } from "./features/projects/Page";',
    },
  ],
  invalid: [
    {
      filename: inFeature("projects", "components/List.tsx"),
      options: [{ src, feature: "projects" }],
      code: 'import { d } from "@/features/datasets/hooks/useD";',
      errors: [{ messageId: "crossFeature", data: { from: "projects", to: "datasets" } }],
    },
    {
      filename: inFeature("projects", "components/List.tsx"),
      options: [{ src, feature: "projects" }],
      code: 'import { d } from "../../datasets/hooks/useD";',
      errors: [{ messageId: "crossFeature" }],
    },
    {
      filename: inFeature("projects", "List.tsx"),
      options: [{ src, feature: "projects" }],
      code: 'export { d } from "../datasets"; export * from "@/features/datasets/api"; const m = import("../datasets/lazy");',
      errors: [
        { messageId: "crossFeature" },
        { messageId: "crossFeature" },
        { messageId: "crossFeature" },
      ],
    },
    {
      filename: path.join(src, "shared/ui/button.tsx"),
      options: [{ src }],
      code: 'import { p } from "../../features/projects/x"; import { q } from "@/features/projects/y";',
      errors: [{ messageId: "sharedToFeature" }, { messageId: "sharedToFeature" }],
    },
  ],
});
