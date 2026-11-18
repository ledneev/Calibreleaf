import type { DatasetLimits } from "api-client";
import {
  defaultDatasetName,
  fileSizeCeiling,
  isJsonLines,
  parseDatasetText,
  uploadBody,
} from "./dataset-file";

const DATASET: DatasetLimits = {
  max_bytes: 1000,
  max_rows: 3,
  max_columns: 2,
  max_value_chars: 5,
};
const LIMITS = { dataset: DATASET, column: { max_chars: 4, max_bytes: 8 } };
const json = (value: unknown) => JSON.stringify(value);

describe("reading a dataset file", () => {
  test("JSON: an array of flat objects, columns in first-seen order", () => {
    expect(
      parseDatasetText(
        json([
          { q: "a", n: 1 },
          { n: 2, q: null },
        ]),
        false,
        LIMITS,
      ),
    ).toEqual({
      ok: true,
      items: [
        { q: "a", n: 1 },
        { n: 2, q: null },
      ],
      columns: ["q", "n"],
    });
  });

  test("JSON Lines: one object per line, blank lines and CRLF are fine, a BOM is dropped", () => {
    const text = '﻿{"q":"a"}\r\n\r\n{"q":"b"}\n';
    expect(parseDatasetText(text, true, LIMITS)).toMatchObject({
      ok: true,
      items: [{ q: "a" }, { q: "b" }],
    });
  });

  test("JSON Lines: the broken line is named", () => {
    expect(parseDatasetText('{"q":"a"}\n{"q":', true, LIMITS)).toEqual({
      ok: false,
      problem: "not_json",
      line: 2,
    });
  });

  test.each([
    ["not JSON", "{", "not_json"],
    ["an object instead of a list (Р-3-2)", json({ items: [{ q: "a" }] }), "not_a_list"],
    ["an empty list", "[]", "no_items"],
    ["too many rows", json([{}, {}, {}, {}]), "too_many_rows"],
    ["an item that is not an object", json([{ q: "a" }, ["a"]]), "item_not_an_object"],
    ["null as an item", json([null]), "item_not_an_object"],
    ["a nested value", json([{ q: { a: 1 } }]), "nested_value"],
    ["a list as a value", json([{ q: [1] }]), "nested_value"],
    ["too many columns", json([{ a: 1, b: 2 }, { c: 3 }]), "too_many_columns"],
    ["an empty column name", json([{ "  ": 1 }]), "invalid_column_name"],
    ["a column name over the limit", json([{ abcde: 1 }]), "invalid_column_name"],
    ["two keys that are one column", json([{ a: 1, "a ": 2 }]), "duplicate_column"],
    ["a value over the limit", json([{ q: "abcdef" }]), "value_too_long"],
  ])("%s", (_case, text, problem) => {
    expect(parseDatasetText(text, false, LIMITS)).toMatchObject({ ok: false, problem });
  });

  test("very deep nesting is not a crash", () => {
    const deep = "[".repeat(100_000) + "]".repeat(100_000);
    expect(parseDatasetText(deep, false, LIMITS).ok).toBe(false);
  });

  test("value lengths in code points, as written (not normalized)", () => {
    // Five emoji: ten UTF-16 units, five code points.
    expect(parseDatasetText(json([{ q: "😀😀😀😀😀" }]), false, LIMITS).ok).toBe(true);
    // "e" + combining acute five times: ten code points before NFC.
    const decomposed = ("e" + String.fromCodePoint(0x301)).repeat(5);
    expect(parseDatasetText(json([{ q: decomposed }]), false, LIMITS)).toMatchObject({
      problem: "value_too_long",
    });
  });

  test("without limits only the shape is checked (the server decides the rest)", () => {
    expect(parseDatasetText(json([{ q: "abcdefgh", a: 1, b: 2 }]), false, undefined).ok).toBe(true);
  });

  test("keys are sent as written; the server normalizes them", () => {
    expect(parseDatasetText(json([{ " q ": 1 }]), false, LIMITS)).toMatchObject({
      items: [{ " q ": 1 }],
      columns: ["q"],
    });
  });
});

describe("sizes", () => {
  test("the body is measured in UTF-8 bytes of what is sent, not the file", () => {
    // A small file can make a big body: Cyrillic is two bytes per letter, and JSON escaping
    // of quotes adds bytes; a pretty-printed file is bigger than its body.
    const items = [{ q: "ёжик" }];
    const { body, bytes } = uploadBody("Имя", items);
    expect(body).toBe('{"name":"Имя","items":[{"q":"ёжик"}]}');
    expect(bytes).toBe(new TextEncoder().encode(body).length);
    expect(bytes).toBeGreaterThan(body.length);
    const pretty = JSON.stringify(items, null, 8);
    expect(new TextEncoder().encode(pretty).length).toBeGreaterThan(uploadBody("x", items).bytes);
  });

  test("the file ceiling is twice the body limit (Р-3-5)", () => {
    expect(fileSizeCeiling(DATASET)).toBe(2000);
  });
});

describe("file names", () => {
  test.each([
    ["tickets.jsonl", true, "tickets"],
    ["tickets.NDJSON", true, "tickets"],
    ["tickets.json", false, "tickets"],
    ["tickets.v2.json", false, "tickets.v2"],
    ["tickets", false, "tickets"],
  ])("%s", (fileName, lines, name) => {
    expect(isJsonLines(fileName)).toBe(lines);
    expect(defaultDatasetName(fileName)).toBe(name);
  });
});

describe("keys that are names of Object.prototype (security review LOW-1)", () => {
  test("__proto__ is a field like any other and is sent", () => {
    const result = parseDatasetText('[{"__proto__":"x","a":1}]', false, undefined);
    expect(result).toMatchObject({ ok: true, columns: ["__proto__", "a"] });
    if (!result.ok) throw new Error("expected items");
    expect(uploadBody("n", result.items).body).toBe(
      '{"name":"n","items":[{"__proto__":"x","a":1}]}',
    );
  });

  test("__proto__ with null keeps the item a plain object", () => {
    const result = parseDatasetText('[{"__proto__":null}]', false, undefined);
    if (!result.ok) throw new Error("expected items");
    expect(Object.getPrototypeOf(result.items[0])).toBe(Object.prototype);
  });
});
