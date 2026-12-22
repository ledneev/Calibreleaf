import type { CellOut } from "api-client";
import { isCanonicalUuid } from "@/shared/lib/uuid";

export type ComparisonView = {
  threshold: number;
  sort: "quality" | "cost" | "latency";
  dir: "asc" | "desc";
  version: string;
};

const defaultThreshold = 85;
export function parseThreshold(text: string) {
  return /^(?:0|[1-9]\d?|100)$/.test(text) ? Number(text) : null;
}

function defaultDir(sort: ComparisonView["sort"]) {
  return sort === "quality" ? "desc" : "asc";
}

export function readView(params: URLSearchParams, cells: CellOut[]): ComparisonView {
  function one(key: string) {
    const values = params.getAll(key);
    return values.length === 1 ? (values[0] ?? "") : "";
  }
  const key = one("sort");
  const sort = key === "cost" || key === "latency" ? key : "quality";
  const dir = one("dir");
  const version = one("promptVersion");
  return {
    threshold: parseThreshold(one("minQuality")) ?? defaultThreshold,
    sort,
    dir: dir === "asc" || dir === "desc" ? dir : defaultDir(sort),
    version:
      isCanonicalUuid(version) && cells.some((c) => c.prompt_version_id === version) ? version : "",
  };
}

export function viewParams(params: URLSearchParams, view: ComparisonView) {
  const next = new URLSearchParams(params);
  const fields = {
    minQuality: view.threshold === defaultThreshold ? "" : String(view.threshold),
    sort: view.sort === "quality" ? "" : view.sort,
    dir: view.dir === defaultDir(view.sort) ? "" : view.dir,
    promptVersion: view.version,
  };
  for (const [key, value] of Object.entries(fields)) {
    if (value) next.set(key, value);
    else next.delete(key);
  }
  return next;
}
