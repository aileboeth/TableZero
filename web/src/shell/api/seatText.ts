// Display-only cleanup of internal seat ids inside prose.
//
// Plugins and bots write things like "Orbit(seat_2) 通过走廊" or "惜败给 seat_2" because the
// ids are what models act on. Viewers should read names. Only strings that contain other text
// are rewritten: a value that is exactly "seat_3" is an id and stays untouched, and so are
// object keys and JSON-looking strings (raw model output shown for debugging).

const EXACT_ID = /^seat_\d+$/;
const PAREN_ID = /[ \t]?[（(]\s*(seat_\d+)\s*[)）]/g;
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
    .replace(PAREN_ID, (whole, sid: string, offset: number, full: string) => {
      const known = names.get(sid);
      // When the text immediately before "(seat_N)" already ends with this seat's display name
      // (including names with spaces/punctuation like "Grok 2" or after "、" / Chinese prose),
      // drop the redundant "(seat_N)" suffix completely.
      if (known && full.slice(0, offset).endsWith(known)) return "";
      return whole;
    })
    .replace(BARE_ID, (sid, n: string) => names.get(sid) ?? `${n}号`);
}

// Values under these keys are machine data (ids, tokens, refs, schemas, commands), never prose.
const MACHINE_KEY = /(token|_ids?$|^id$|schema|command|prompt|powershell|bash|^mcp$|url$|_ref$|key_ref|adapter_config)/i;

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
