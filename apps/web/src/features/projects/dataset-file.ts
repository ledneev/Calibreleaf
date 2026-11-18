import type { DatasetLimits, TextLimit } from "api-client";
import { normalizedText } from "@/shared/lib/text-limit";

// A dataset file read in the browser and checked before it is sent, the way the server checks it
// (routers/datasets.py parse_upload, services/datasets.py parse_items): the same rules in the
// same order, so a refusal is explained before 10 MB travel. The server still decides: hidden
// characters, invalid Unicode and column names it refuses are its job only.
// JSON.parse turns numbers beyond 2^53 into the nearest double (decision Р-3-4: accepted).

export type FileProblem =
  | "file_too_large"
  | "not_json"
  | "not_a_list"
  | "no_items"
  | "too_many_rows"
  | "item_not_an_object"
  | "nested_value"
  | "invalid_column_name"
  | "too_many_columns"
  | "duplicate_column"
  | "value_too_long"
  | "payload_too_large";

export type Scalar = string | number | boolean | null;
export type Item = Record<string, Scalar>;

export type ReadResult =
  | { ok: true; items: Item[]; columns: string[] }
  | { ok: false; problem: FileProblem; line?: number };

/** A file bigger than this is refused before it is read: it could never fit (decision Р-3-5). */
export function fileSizeCeiling(limits: DatasetLimits): number {
  return 2 * limits.max_bytes;
}

export function isJsonLines(fileName: string): boolean {
  return /\.(jsonl|ndjson)$/i.test(fileName);
}

/** The file name without its extension, as a default dataset name. */
export function defaultDatasetName(fileName: string): string {
  return fileName.replace(/\.(jsonl|ndjson|json)$/i, "");
}

/**
 * The items of a JSON file (an array of objects, decision Р-3-2) or a JSON Lines file (one object
 * per line, blank lines skipped). A byte order mark is dropped.
 */
export function parseDatasetText(
  text: string,
  jsonLines: boolean,
  limits: { dataset: DatasetLimits; column: TextLimit } | undefined,
): ReadResult {
  const source = text.startsWith("﻿") ? text.slice(1) : text;
  let rows: unknown[];
  if (jsonLines) {
    rows = [];
    const lines = source.split(/\r?\n/);
    for (const [index, line] of lines.entries()) {
      if (line.trim() === "") continue;
      const parsed = parseJson(line);
      if (!parsed.ok) return { ok: false, problem: "not_json", line: index + 1 };
      rows.push(parsed.value);
    }
  } else {
    const parsed = parseJson(source);
    if (!parsed.ok) return { ok: false, problem: "not_json" };
    if (!Array.isArray(parsed.value)) return { ok: false, problem: "not_a_list" };
    rows = parsed.value as unknown[];
  }
  return checkItems(rows, limits);
}

function parseJson(text: string): { ok: true; value: unknown } | { ok: false } {
  try {
    return { ok: true, value: JSON.parse(text) as unknown };
  } catch {
    // SyntaxError, or a RangeError on very deep nesting: both are not a readable file.
    return { ok: false };
  }
}

function checkItems(
  rows: unknown[],
  limits: { dataset: DatasetLimits; column: TextLimit } | undefined,
): ReadResult {
  if (rows.length === 0) return { ok: false, problem: "no_items" };
  if (limits !== undefined && rows.length > limits.dataset.max_rows) {
    return { ok: false, problem: "too_many_rows" };
  }
  const columns = new Map<string, null>();
  const names = new Map<string, string>(); // key as written -> normalized column name
  const items: Item[] = [];
  for (const row of rows) {
    if (typeof row !== "object" || row === null || Array.isArray(row)) {
      return { ok: false, problem: "item_not_an_object" };
    }
    const seen = new Set<string>();
    const item: Item = {};
    for (const [key, value] of Object.entries(row as Record<string, unknown>)) {
      let name = names.get(key);
      if (name === undefined) {
        name = normalizedText(key);
        if (name === "" || (limits !== undefined && tooLong(name, limits.column))) {
          return { ok: false, problem: "invalid_column_name" };
        }
        names.set(key, name);
        columns.set(name, null);
        if (limits !== undefined && columns.size > limits.dataset.max_columns) {
          return { ok: false, problem: "too_many_columns" };
        }
      }
      if (seen.has(name)) return { ok: false, problem: "duplicate_column" };
      seen.add(name);
      if (value !== null && typeof value === "object")
        return { ok: false, problem: "nested_value" };
      if (
        typeof value === "string" &&
        limits !== undefined &&
        // Python len: code points of the value as written, not normalized.
        Array.from(value).length > limits.dataset.max_value_chars
      ) {
        return { ok: false, problem: "value_too_long" };
      }
      // Keys are sent as written: the server normalizes them itself. Defined, not assigned: an
      // assignment to "__proto__" would call the prototype's setter and drop the field.
      Object.defineProperty(item, key, {
        value: value as Scalar,
        enumerable: true,
        writable: true,
        configurable: true,
      });
    }
    items.push(item);
  }
  return { ok: true, items, columns: [...columns.keys()] };
}

function tooLong(text: string, limit: TextLimit): boolean {
  return (
    Array.from(text).length > limit.max_chars ||
    new TextEncoder().encode(text).length > limit.max_bytes
  );
}

/** The request body exactly as it is sent, and its size in UTF-8 bytes (the server's limit). */
export function uploadBody(name: string, items: Item[]): { body: string; bytes: number } {
  const body = JSON.stringify({ name, items });
  return { body, bytes: new TextEncoder().encode(body).length };
}
