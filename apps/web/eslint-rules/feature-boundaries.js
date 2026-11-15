// Local ESLint rule: a feature never imports another feature, shared code never imports a
// feature (ADR-0006, docs/frontend-rules.md). Both "@/..." and relative specifiers are
// resolved to a path under src/ before they are checked, so "../../other/x" is caught too.
import path from "node:path";

/** @type {import("eslint").Rule.RuleModule} */
export const featureBoundaries = {
  meta: {
    type: "problem",
    docs: { description: "Forbid imports across feature folders and from shared into features" },
    schema: [
      {
        type: "object",
        properties: {
          src: { type: "string" },
          feature: { type: "string" },
        },
        required: ["src"],
        additionalProperties: false,
      },
    ],
    messages: {
      crossFeature:
        'Feature "{{from}}" must not import feature "{{to}}". Move the shared code to src/shared.',
      sharedToFeature: 'src/shared must not import feature "{{to}}".',
    },
  },
  create(context) {
    const { src, feature } = context.options[0];
    const file = context.filename;
    const inShared = path.relative(src, file).split(path.sep)[0] === "shared";
    if (!feature && !inShared) return {};

    /** Feature folder an import specifier points into, or undefined. */
    function targetFeature(specifier) {
      let target;
      if (specifier.startsWith("@/")) target = path.join(src, specifier.slice(2));
      else if (specifier.startsWith(".")) target = path.resolve(path.dirname(file), specifier);
      else return undefined;
      const parts = path.relative(src, target).split(path.sep);
      return parts[0] === "features" && parts[1] ? parts[1] : undefined;
    }

    function check(node) {
      const source = node.source;
      if (!source || source.type !== "Literal" || typeof source.value !== "string") return;
      const to = targetFeature(source.value);
      if (to === undefined) return;
      if (inShared) context.report({ node: source, messageId: "sharedToFeature", data: { to } });
      else if (to !== feature) {
        context.report({ node: source, messageId: "crossFeature", data: { from: feature, to } });
      }
    }

    return {
      ImportDeclaration: check,
      ExportNamedDeclaration: check,
      ExportAllDeclaration: check,
      ImportExpression: check,
    };
  },
};
