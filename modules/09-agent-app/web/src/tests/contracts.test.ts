// The recorded fixtures must match the server's message schemas (E6 for the app side).
// A small checker for the same portable keyword subset the Python contracts helper uses.
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { messages } from "./fixtures";

type Schema = Record<string, unknown>;

function typeOf(v: unknown): string {
  if (v === null) return "null";
  if (Array.isArray(v)) return "array";
  if (typeof v === "number") return Number.isInteger(v) ? "integer" : "number";
  return typeof v;
}

function errors(s: Schema, v: unknown, path = "$"): string[] {
  const out: string[] = [];
  const t = s.type as string | string[] | undefined;
  if (t) {
    const types = Array.isArray(t) ? t : [t];
    const actual = typeOf(v);
    if (!types.includes(actual) && !(actual === "integer" && types.includes("number"))) return [`${path}: ${actual}`];
  }
  if (s.enum && !(s.enum as unknown[]).includes(v)) out.push(`${path}: not in enum`);
  if (typeof v === "string" && s.pattern && !new RegExp(s.pattern as string).test(v)) out.push(`${path}: pattern`);
  if (typeof v === "string" && s.maxLength !== undefined && v.length > (s.maxLength as number)) out.push(`${path}: too long`);
  if (Array.isArray(v)) {
    if (s.minItems !== undefined && v.length < (s.minItems as number)) out.push(`${path}: too few`);
    if (s.items) v.forEach((x, i) => out.push(...errors(s.items as Schema, x, `${path}[${i}]`)));
  }
  if (typeOf(v) === "object") {
    const o = v as Record<string, unknown>;
    for (const r of (s.required as string[]) ?? []) if (!(r in o)) out.push(`${path}.${r}: missing`);
    const props = (s.properties as Record<string, Schema>) ?? {};
    for (const [k, x] of Object.entries(o)) {
      if (props[k]) out.push(...errors(props[k], x, `${path}.${k}`));
      else if (s.additionalProperties === false) out.push(`${path}.${k}: not allowed`);
    }
  }
  return out;
}

const schemaDir = resolve(process.cwd(), "../schemas");   // vitest runs in web/

test.each(Object.entries(messages))("%s fixture matches its schema", (_, message) => {
  const schema = JSON.parse(readFileSync(resolve(schemaDir, `ws_${message.type}.schema.json`), "utf-8"));
  expect(errors(schema, message)).toEqual([]);
});
