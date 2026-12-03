import { AnimatePresence, motion } from "motion/react";
import { useCallback, useEffect, useState } from "react";
import { api, errorText } from "../api/client";
import { Modal, useToast } from "../ui/kit";
import { Btn, Toggle, spring } from "../ui/motion";

export interface VaultKey {
  key_ref: string;
  name: string;
  masked: string;
  source: string;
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
    if (open) refresh();
  }, [open, refresh]);
  return { keys, refresh };
}

export function KeysButton() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Btn onClick={() => setOpen(true)}>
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
  const [persist, setPersist] = useState(false);
  const [busy, setBusy] = useState(false);
  const toast = useToast();

  const save = async () => {
    setBusy(true);
    try {
      await api.god("POST", "/api/v1/god/keys", { key_name: name.trim() || "default", api_key: key.trim(), persist_env_local: persist });
      setKey("");
      setName("");
      toast("密钥已存入");
      refresh();
    } catch (e) {
      toast(errorText(e), "err");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal open={open} onClose={onClose} title="BYOK 密钥库" width={560}>
      <p className="muted" style={{ marginTop: 0, fontSize: 13 }}>
        密钥只保存在后端内存（可选写入 <span className="kbd">.env.local</span>），前端永不回显明文。API 托管座位用 <span className="kbd">vault:名称</span> 引用。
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
              <span className="pill">{k.source}</span>
              <span className="grow" />
              <Btn
                size="xs"
                variant="danger"
                onClick={async () => {
                  try {
                    await api.god("DELETE", `/api/v1/god/keys/${encodeURIComponent(k.name)}`);
                    refresh();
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
        {!keys.length && <div className="empty" style={{ padding: 14 }}>还没有密钥</div>}
      </div>
      <div className="col" style={{ gap: 12 }}>
        <div className="row" style={{ gap: 10 }}>
          <div className="field" style={{ width: 160 }}>
            <label>名称</label>
            <input className="input" value={name} onChange={(e) => setName(e.target.value)} placeholder="xai / openai…" />
          </div>
          <div className="field grow">
            <label>API Key</label>
            <input className="input mono" type="password" value={key} onChange={(e) => setKey(e.target.value)} placeholder="sk-…" autoComplete="off" />
          </div>
        </div>
        <div className="row between">
          <label className="row" style={{ gap: 10, fontSize: 13 }}>
            <Toggle checked={persist} onChange={setPersist} /> 同时写入 .env.local（重启后保留）
          </label>
          <Btn variant="primary" disabled={!key.trim() || busy} onClick={save}>
            存入
          </Btn>
        </div>
      </div>
    </Modal>
  );
}
