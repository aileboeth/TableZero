import { useCallback, useEffect, useState } from "react";
import { api } from "./client";
import type { GameManifest, MatchSummary } from "./types";

let gamesCache: GameManifest[] | null = null;
let gamesPromise: Promise<GameManifest[]> | null = null;

export function loadGames(): Promise<GameManifest[]> {
  if (gamesCache) return Promise.resolve(gamesCache);
  if (!gamesPromise) {
    gamesPromise = api
      .public<{ games: GameManifest[] }>("GET", "/api/v1/games")
      .then((r) => (gamesCache = r.games))
      .catch((e) => {
        gamesPromise = null;
        throw e;
      });
  }
  return gamesPromise;
}

export function useGames() {
  const [games, setGames] = useState<GameManifest[] | null>(gamesCache);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let alive = true;
    loadGames()
      .then((g) => alive && setGames(g))
      .catch((e) => alive && setError(String(e?.message ?? e)));
    return () => {
      alive = false;
    };
  }, []);
  return { games, error };
}

export function useManifest(gameId: string | null | undefined) {
  const { games } = useGames();
  return games?.find((g) => g.game_id === gameId) ?? null;
}

export function useMatches(pollMs = 4000) {
  const [matches, setMatches] = useState<MatchSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const refresh = useCallback(async () => {
    try {
      const r = await api.god<{ matches: MatchSummary[] }>("GET", "/api/v1/matches?limit=60");
      setMatches(r.matches);
      setError(null);
    } catch (e: any) {
      setError(String(e?.message ?? e));
    }
  }, []);
  useEffect(() => {
    refresh();
    const t = setInterval(refresh, pollMs);
    return () => clearInterval(t);
  }, [refresh, pollMs]);
  return { matches, error, refresh };
}
