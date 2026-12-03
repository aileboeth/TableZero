import { useEffect, useState } from "react";

export type Route =
  | { name: "lobby" }
  | { name: "setup"; gameId: string }
  | { name: "match"; matchId: string }
  | { name: "seat"; matchId: string; seatId: string; token: string | null };

export function parseHash(h: string = location.hash): Route {
  const [path, qs] = h.replace(/^#/, "").split("?");
  const parts = path.split("/").filter(Boolean).map(decodeURIComponent);
  const q = new URLSearchParams(qs ?? "");
  if (parts[0] === "new" && parts[1]) return { name: "setup", gameId: parts[1] };
  if (parts[0] === "match" && parts[1]) return { name: "match", matchId: parts[1] };
  if (parts[0] === "seat" && parts[1] && parts[2]) return { name: "seat", matchId: parts[1], seatId: parts[2], token: q.get("t") };
  return { name: "lobby" };
}

export function href(r: Route): string {
  switch (r.name) {
    case "lobby":
      return "#/";
    case "setup":
      return `#/new/${encodeURIComponent(r.gameId)}`;
    case "match":
      return `#/match/${encodeURIComponent(r.matchId)}`;
    case "seat":
      return `#/seat/${encodeURIComponent(r.matchId)}/${encodeURIComponent(r.seatId)}${r.token ? `?t=${encodeURIComponent(r.token)}` : ""}`;
  }
}

export function go(r: Route) {
  location.hash = href(r);
}

export function useRoute(): Route {
  const [r, setR] = useState(() => parseHash());
  useEffect(() => {
    const on = () => setR(parseHash());
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return r;
}

/* seat tokens issued in this browser (local only) */
const TOK = "tz.seatTokens";
export function rememberSeatTokens(matchId: string, tokens: Record<string, string>) {
  const all = JSON.parse(localStorage.getItem(TOK) ?? "{}");
  all[matchId] = { ...(all[matchId] ?? {}), ...tokens };
  localStorage.setItem(TOK, JSON.stringify(all));
}
export function seatTokenFor(matchId: string, seatId: string): string | null {
  const all = JSON.parse(localStorage.getItem(TOK) ?? "{}");
  return all[matchId]?.[seatId] ?? null;
}
