import { AnimatePresence, motion } from "motion/react";
import { useCallback, useEffect, useState } from "react";
import { api, errorText } from "../api/client";
import { Modal, useToast } from "../ui/kit";
import { Btn, spring } from "../ui/motion";

export interface VaultKey {
  key_ref: string;
  name: string;
  masked: string;
  source: string;
}

const VAULT_KEYS_SYNC_EVENT = "tz:vault-keys-changed";

const SOURCE_LABEL: Record<string, string> = {
  local: "本地永久",
  env_file: ".env",
  env: "环境变量",
  vault: "仅内存",
};

export function notifyVaultKeysChanged() {
  window.dispatchEvent(new Event(VAULT_KEYS_SYNC_EVENT));
}

export function useVaultKeys(open = true) {
  const [keys, setKeys] = useState<VaultKey[]>([]);
  const refresh = useCallback(async () => {
    try {
      const r = await api.god<{ keys: VaultKey[] }>("GET", "/api/v1/god/keys");
      setKeys(r.keys);
    } catch {
      /* ignore */
    }
  }, []);
  useEffect(() => {
    if (open) void refresh();
  }, [open, refresh]);
  useEffect(() => {
    const sync = () => {
      if (open) void refresh();
    };
    window.addEventListener(VAULT_KEYS_SYNC_EVENT, sync);
    return () => window.removeEventListener(VAULT_KEYS_SYNC_EVENT, sync);
  }, [open, refresh]);
  return { keys, refresh };
}

export function KeysButton({ size }: { size?: "xs" | "sm" | "md" }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Btn size={size} onClick={() => setOpen(true)}>
        <KeyIcon /> 密钥库
      </Btn>
      <KeysDialog open={open} onClose={() => setOpen(false)} />
    </>
  );
}

function KeyIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
      <circle cx="8" cy="15" r="4" />
      <path d="M10.8 12.2 20 3m-3 3 3 3m-6 0 2 2" />
    </svg>
  );
}

export function KeysDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { keys, refresh } = useVaultKeys(open);
  const [name, setName] = useState("");
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState(false);
  const toast = useToast();

  const save = async () => {
    if (!key.trim() || busy) return;
    setBusy(true);
    try {
      await api.god("POST", "/api/v1/god/keys", {
        key_name: name.trim() || "default",
        api_key: key.trim(),
        persist_local: true,
      });
      setKey("");
      setName("");
      toast("密钥已永久保存到本地密钥库");
      await refresh();
      notifyVaultKeysChanged();
    } catch (e) {
      toast(errorText(e), "err");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal open={open} onClose={onClose} title="BYOK 密钥库" width={560}>
      <p className="muted" style={{ marginTop: 0, fontSize: 13, lineHeight: 1.6 }}>
        密钥会<strong>永久保存在本机</strong> <span className="kbd">data/key_vault.json</span>（重启服务自动加载，已忽略 Git，前端永不回显明文）。API 托管座位用{" "}
        <span className="kbd">vault:名称</span> 绑定即可长期复用。
      </p>
      <div className="col" style={{ gap: 8, marginBottom: 18 }}>
        <AnimatePresence initial={false}>
          {keys.map((k) => (
            <motion.div
              key={k.key_ref}
              layout
              initial={{ opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, x: -20 }}
              transition={spring.cascade}
              className="glass row"
              style={{ padding: "10px 14px", borderRadius: 14 }}
            >
              <b className="mono" style={{ fontSize: 13 }}>
                {k.key_ref}
              </b>
              <span className="mono muted" style={{ fontSize: 12 }}>
                {k.masked}
              </span>
              <span className="pill">{SOURCE_LABEL[k.source] ?? k.source}</span>
              <span className="grow" />
              <Btn
                size="xs"
                variant="danger"
                onClick={async () => {
                  try {
                    await api.god("DELETE", `/api/v1/god/keys/${encodeURIComponent(k.name)}`);
                    await refresh();
                    notifyVaultKeysChanged();
                    toast(`已删除密钥 ${k.key_ref}`);
                  } catch (e) {
                    toast(errorText(e), "err");
                  }
                }}
              >
                删除
              </Btn>
            </motion.div>
          ))}
        </AnimatePresence>
        {!keys.length && <div className="empty" style={{ padding: 14 }}>还没有保存的密钥</div>}
      </div>
      <div className="col" style={{ gap: 12 }}>
        <div className="row" style={{ gap: 10 }}>
          <div className="field" style={{ width: 170 }}>
            <label>名称</label>
            <input
              className="input"
              value={name}
              onChange={(e) => setName(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && key.trim()) {
                  e.preventDefault();
                  void save();
                }
              }}
              placeholder="如 yp / bailian / xai"
            />
          </div>
          <div className="field grow">
            <label>API Key</label>
            <input
              className="input mono"
              type="password"
              value={key}
              onChange={(e) => setKey(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && key.trim()) {
                  e.preventDefault();
                  void save();
                }
              }}
              placeholder="sk-…"
              autoComplete="off"
            />
          </div>
        </div>
        <div className="row between">
          <span className="muted" style={{ fontSize: 12 }}>
            存入后永久留在本机，删除前重启不丢失
          </span>
          <Btn variant="primary" disabled={!key.trim() || busy} onClick={() => void save()}>
            {busy ? "保存中…" : "永久存入"}
          </Btn>
        </div>
      </div>
    </Modal>
  );
}
