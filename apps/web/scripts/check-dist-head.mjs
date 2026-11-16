// Run after `vite build` (the web `build` script does): fails unless dist/index.html loads
// /theme-init.js once, as a classic blocking script in <head>, before any stylesheet that Vite
// inserted, so the stored theme is set before the first paint (ADR-0006). Also checks that the
// file itself was copied from public/ unchanged.
import { readFileSync } from "node:fs";
import path from "node:path";

const dist = path.resolve(import.meta.dirname, "..", "dist");
const html = readFileSync(path.join(dist, "index.html"), "utf8");
const problems = [];

const head = /<head>([\s\S]*?)<\/head>/i.exec(html)?.[1];
if (head === undefined) problems.push("no <head> in dist/index.html");
else {
  const tags = [...head.matchAll(/<(script|link|style)\b[^>]*>/gi)].map((m) => m[0]);
  const init = tags.filter((tag) => /\bsrc="\/theme-init\.js"/.test(tag));
  if (init.length !== 1)
    problems.push(`expected one theme-init.js tag in <head>, found ${init.length}`);
  else {
    const tag = init[0];
    if (/\b(async|defer|type|nomodule)\b/i.test(tag)) problems.push(`not a classic script: ${tag}`);
    const index = tags.indexOf(tag);
    const styleBefore = tags
      .slice(0, index)
      .find((t) => /^<style\b/i.test(t) || /\brel="?stylesheet/i.test(t));
    if (styleBefore) problems.push(`a stylesheet comes first: ${styleBefore}`);
  }
}

const source = readFileSync(path.resolve(import.meta.dirname, "..", "public", "theme-init.js"));
const copied = readFileSync(path.join(dist, "theme-init.js"));
if (!source.equals(copied)) problems.push("dist/theme-init.js differs from public/theme-init.js");

if (problems.length > 0) {
  for (const problem of problems) console.error(`check-dist-head: ${problem}`);
  process.exit(1);
}
console.log("check-dist-head: theme-init.js is in <head> before every stylesheet");
