// Display-only cleanup of internal seat ids inside prose.
//
// Plugins and bots write things like "Orbit(seat_2) 通过走廊" or "惜败给 seat_2" because the
// ids are what models act on. Viewers should read names. Only strings that contain other text
// are rewritten: a value that is exactly "seat_3" is an id and stays untouched, and so are
// object keys and JSON-looking strings (raw model output shown for debugging).

const EXACT_ID = /^seat_\d+$/;
const NAME_WITH_ID = /([^\s()（）「」【】，。,:：]{1,24})\s?[（(]\s*(seat_\d+)\s*[)）]/g;
const BARE_ID = /\bseat_(\d+)\b/g;

export type SeatNames = Map<string, string>;

export function seatNamesFrom(seats: { seat_id: string; display_name: string }[] | undefined | null): SeatNames {
  return new Map((seats ?? []).map((s) => [s.seat_id, s.display_name]));
}

export function humanizeSeatRefs(text: string, names: SeatNames): string {
  if (!text.includes("seat_") || EXACT_ID.test(text)) return text;
  const head = text.trimStart()[0];
  if (head === "{" || head === "[") return text;
  return text
    .replace(NAME_WITH_ID, (whole, name: string, sid: string) => {
      const known = names.get(sid);
      return !known || known === name ? name : whole;
    })
    .replace(BARE_ID, (sid, n: string) => names.get(sid) ?? `${n}号`);
}

// Values under these keys are machine data (ids, tokens, schemas, commands), never prose.
const MACHINE_KEY = /(token|_ids?$|^id$|schema|command|prompt|powershell|bash|^mcp$|url$)/i;

/** Deep copy with every prose string humanized (keys, ids and machine fields untouched). */
export function humanizeDeep<T>(value: T, names: SeatNames): T {
  if (typeof value === "string") return humanizeSeatRefs(value, names) as T;
  if (Array.isArray(value)) return value.map((v) => humanizeDeep(v, names)) as T;
  if (value && typeof value === "object") {
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(value as Record<string, unknown>)) {
      out[k] = MACHINE_KEY.test(k) ? v : humanizeDeep(v, names);
    }
    return out as T;
  }
  return value;
}
