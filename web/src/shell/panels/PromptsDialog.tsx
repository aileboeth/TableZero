import { useEffect, useState } from "react";
import { api, errorText } from "../api/client";
import type { SeatInfo, SeatPromptBundle } from "../api/types";
import { adapterMeta } from "../constants";
import { href, rememberSeatTokens, seatTokenFor } from "../router";
import { Avatar, CopyBlock, Modal, useToast } from "../ui/kit";
import { Btn, Chip, Segmented } from "../ui/motion";

type Flavor = "powershell" | "bash" | "mcp" | "join";

export function PromptsDialog({
  open,
  onClose,
  matchId,
  seats,
  initial,
  footer,
  tokens,
}: {
  open: boolean;
  onClose: () => void;
  matchId: string;
  seats: SeatInfo[];
  initial?: Record<string, SeatPromptBundle>;
  footer?: React.ReactNode;
  tokens?: Record<string, string>;
}) {
  const external = seats.filter((s) => s.adapter_type === "cli" || s.adapter_type === "mcp" || s.adapter_type === "human_web");
  const [prompts, setPrompts] = useState<Record<string, SeatPromptBundle>>(initial ?? {});
  const [sel, setSel] = useState<string>(external[0]?.seat_id ?? seats[0]?.seat_id ?? "");
  const [flavor, setFlavor] = useState<Flavor>("powershell");
  const toast = useToast();

  useEffect(() => {
    if (!open || initial) return;
    api
      .god<{ prompts: Record<string, SeatPromptBundle> }>("GET", `/api/v1/matches/${matchId}/prompts`)
      .then((r) => setPrompts(r.prompts))
      .catch((e) => toast(errorText(e), "err"));
  }, [open, matchId, initial, toast]);

  useEffect(() => {
    const s = seats.find((x) => x.seat_id === sel);
    if (s?.adapter_type === "mcp") setFlavor("mcp");
    else if (flavor === "mcp") setFlavor("powershell");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sel]);

  const seat = seats.find((s) => s.seat_id === sel);
  const p = prompts[sel];

  const rotate = async () => {
    try {
      const r = await api.god<any>("POST", `/api/v1/matches/${matchId}/god/seats/${sel}/rotate-token`);
      const bundle: SeatPromptBundle = r.prompts ?? r.prompt ?? r;
      if (r.seat_token) rememberSeatTokens(matchId, { [sel]: r.seat_token });
      setPrompts((x) => ({ ...x, [sel]: { ...x[sel], ...bundle, token_available: true, needs_rotate: false } }));
      toast("座位令牌已重签");
    } catch (e) {
      toast(errorText(e), "err");
    }
  };

  const text = (() => {
    if (!p) return "";
    if (flavor === "join") return String(p.join_command_ps ?? p.join_command ?? "");
    return String((p as any)[flavor] ?? (p as any).prompts?.[flavor] ?? "");
  })();

  const humanToken = tokens?.[sel] ?? (p?.seat_token as string | undefined) ?? seatTokenFor(matchId, sel) ?? undefined;
  const humanLink = seat?.adapter_type === "human_web" && humanToken ? location.origin + location.pathname + href({ name: "seat", matchId, seatId: sel, token: humanToken }) : null;

  return (
    <Modal open={open} onClose={onClose} title="进场指令" width={820}>
      <p className="muted" style={{ marginTop: 0, fontSize: 13 }}>
        把下面整段提示词发给对应的 CLI 智能体（Claude Code / Codex / Antigravity…），它会自己用 <span className="kbd">arena.py</span> 入座并循环行动。真人座位直接打开链接。
      </p>
      <div className="row wrap" style={{ gap: 6, marginBottom: 14 }}>
        {seats.map((s) => (
          <Chip key={s.seat_id} active={sel === s.seat_id} layoutGroup="prompt-seat" onClick={() => setSel(s.seat_id)}>
            <i className="dot" style={{ color: s.avatar_color }} />
            {s.display_name}
            <span style={{ opacity: 0.55, fontSize: 11 }}>{adapterMeta(s.adapter_type).short}</span>
          </Chip>
        ))}
      </div>
      {seat && (
        <div className="col" style={{ gap: 14 }}>
          <div className="row" style={{ gap: 10 }}>
            <Avatar name={seat.display_name} color={seat.avatar_color} />
            <div className="col grow" style={{ gap: 0 }}>
              <b>{seat.display_name}</b>
              <span className="muted" style={{ fontSize: 12 }}>
                {adapterMeta(seat.adapter_type).desc}
              </span>
            </div>
            <Btn size="sm" onClick={rotate}>
              重签令牌
            </Btn>
          </div>
          {humanLink && <CopyBlock label="真人席位链接（在浏览器打开即可下场）" text={humanLink} compact />}
          {(seat.adapter_type === "rule_bot" || seat.adapter_type === "api_hosted") && (
            <div className="glass" style={{ padding: 14, borderRadius: 14, fontSize: 13 }}>
              这个座位由后端托管，不需要进场指令。可以在上帝控制台把它热切换成 CLI / 真人座位。
            </div>
          )}
          {p && p.needs_rotate && !p.token_available && (
            <div className="pill warn" style={{ height: "auto", padding: "8px 12px", whiteSpace: "normal" }}>
              明文令牌已不在内存里（刷新或重启过），点「重签令牌」生成新指令。
            </div>
          )}
          {(seat.adapter_type === "cli" || seat.adapter_type === "mcp") && (
            <>
              <Segmented
                id="flavor"
                value={flavor}
                onChange={setFlavor}
                options={[
                  { value: "powershell", label: "PowerShell 提示词" },
                  { value: "bash", label: "Bash 提示词" },
                  { value: "mcp", label: "MCP 提示词" },
                  { value: "join", label: "仅入座命令" },
                ]}
              />
              {text ? <CopyBlock text={text} /> : <div className="empty">没有可用的指令，试试「重签令牌」</div>}
            </>
          )}
        </div>
      )}
      {footer && <div style={{ marginTop: 18 }}>{footer}</div>}
    </Modal>
  );
}
