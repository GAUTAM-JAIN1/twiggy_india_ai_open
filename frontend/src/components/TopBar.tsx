"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import { ChevronDown, Copy, History, Users, ShieldCheck, X } from "lucide-react";
import { API_BASE_URL } from "@/lib/api";
import { DIET_META, formatINR, ORDER_STATUS_META } from "@/lib/format";
import type { OrderResponse, UserProfile } from "@/lib/types";

export type MobilePane = "chat" | "right";

export function Sheet({
  children,
  title,
  close,
  kind = "",
}: {
  children: ReactNode;
  title: string;
  close: () => void;
  kind?: string;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const el = ref.current!;
    el.showModal();
    return () => el.close();
  }, []);
  return (
    <dialog
      ref={ref}
      aria-label={title}
      className={"sheet " + kind}
      onCancel={(e) => { e.preventDefault(); close(); }}
      onClick={(e) => {
        if (e.target === ref.current) close();
      }}
    >
      <section>
        <div className="between">
          <h2>{title}</h2>
          <button className="icon" aria-label="Close" onClick={close}>
            <X />
          </button>
        </div>
        {children}
      </section>
    </dialog>
  );
}

function MCPInfo({
  token,
  tools,
  mlReady,
}: {
  token: string;
  tools: string[] | null;
  mlReady: boolean | null;
}) {
  const [client, setClient] = useState("Cursor");
  const [message, setMessage] = useState("");
  const url = API_BASE_URL + "/mcp";
  const cursor = client === "Cursor";
  const config = JSON.stringify(
    {
      mcpServers: {
        twiggy: cursor
          ? { url, headers: { Authorization: "Bearer <token>" } }
          : {
              command: "npx",
              args: [
                "-y",
                "mcp-remote",
                url,
                "--header",
                "Authorization:Bearer ${TWIGGY_TOKEN}",
              ],
              env: { TWIGGY_TOKEN: "<token>" },
            },
      },
    },
    null,
    2,
  );
  async function copy() {
    try {
      await navigator.clipboard.writeText(config.replace("<token>", token));
      setMessage("Copied with your private token");
    } catch {
      setMessage("Clipboard unavailable. Allow clipboard access and retry.");
    }
  }
  return (
    <>
      <p>
        {url} ·{" "}
        {tools === null
          ? "Checking…"
          : tools.length
            ? tools.length + " tools online"
            : "Unavailable"}
      </p>
      {mlReady && (
        <p className="text-xs opacity-75">
          Local ML Active · NLU + Recommender + Injection Guard
        </p>
      )}
      <div className="chips">
        {tools?.map((t) => (
          <span key={t}>{t}</span>
        ))}
      </div>
      <div className="tabs">
        {["Cursor", "Claude Desktop"].map((c) => (
          <button
            key={c}
            aria-pressed={client === c}
            onClick={() => {
              setClient(c);
              setMessage("");
            }}
          >
            {c}
          </button>
        ))}
      </div>
      <pre>{config}</pre>
      <p>
        The copied configuration includes your private bearer token. Keep it
        local.
      </p>
      <button className="primary" onClick={copy}>
        <Copy />
        {message || "Copy " + client + " config"}
      </button>
    </>
  );
}

interface Props {
  user: UserProfile;
  token: string;
  online: boolean;
  orders: OrderResponse[];
  onSelect: (order: OrderResponse) => void;
  onReorder: (order: OrderResponse) => void;
  busy: boolean;
  onGroup: () => void;
  onProfile: () => void;
  onHome: () => void;
  activeCount: number;
}

export function TopBar({
  user,
  token,
  online,
  orders,
  onSelect,
  onReorder,
  busy,
  onGroup,
  onProfile,
  onHome,
  activeCount,
}: Props) {
  const [panel, setPanel] = useState<"orders" | "mcp" | null>(null);
  const [tools, setTools] = useState<string[] | null>(null);
  const [mlReady, setMlReady] = useState<boolean | null>(null);
  useEffect(() => {
    let active = true;
    async function load() {
      try {
        const response = await fetch(API_BASE_URL + "/mcp", {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Accept: "application/json, text/event-stream",
            Authorization: "Bearer " + token,
          },
          body: JSON.stringify({
            jsonrpc: "2.0",
            id: 1,
            method: "tools/list",
            params: {},
          }),
        });
        const json = await response.json();
        if (active)
          setTools(
            json.result.tools.map((tool: { name: string }) => tool.name),
          );
      } catch {
        if (active) setTools([]);
      }
      try {
        const mlResp = await fetch(API_BASE_URL + "/api/ml/status");
        if (!mlResp.ok) return;
        const mlJson = (await mlResp.json()) as {
          models_loaded?: Record<string, boolean>;
        };
        const loaded = mlJson.models_loaded;
        if (active && loaded) {
          setMlReady(
            Boolean(
              loaded.injection_classifier &&
                loaded.nlu_bundle &&
                loaded.city_recommender,
            ),
          );
        }
      } catch {
        // Silent graceful fallback if ML status endpoint is unreachable.
      }
    }
    void load();
    return () => {
      active = false;
    };
  }, [token]);
  const safety = [
    user.city,
    user.diet === "veg" ? "Veg" : DIET_META[user.diet].label,
    ...user.allergens.map(
      (a) => "No " + a[0].toUpperCase() + a.slice(1).replaceAll("_", " "),
    ),
  ].join(" · ");
  return (
    <header className="topbar">
      <button className="brand cursor-pointer" type="button" onClick={onHome} title="Start a new chat">
        <span />
        Twiggy Genie
      </button>
      <button
        className="safety"
        title={safety + " · " + formatINR(user.default_budget)}
        disabled={busy}
        onClick={onProfile}
      >
        <ShieldCheck />
        <span>{safety}</span>
        <b>· {formatINR(user.default_budget)}</b>
        <ChevronDown />
      </button>
      <button className="icon groupLaunch" title="Group order" aria-label="Group order" disabled={busy} onClick={onGroup}>
        <Users/><span>Group</span>
      </button>
      <button
        className="icon history"
        aria-label="Orders"
        title="Orders"
        onClick={() => setPanel("orders")}
      >
        <History />
        {activeCount > 0 && <i>{activeCount}</i>}
      </button>
      <button className="mcp" onClick={() => setPanel("mcp")}>
        <i className={online && tools?.length ? "online" : ""} />
        MCP
      </button>
      {panel === "mcp" && (
        <Sheet
          kind="popover"
          title="MCP connection"
          close={() => setPanel(null)}
        >
          <MCPInfo token={token} tools={tools} mlReady={mlReady} />
        </Sheet>
      )}
      {panel === "orders" && (
        <Sheet title="Your orders" close={() => setPanel(null)}>
          {!orders.length && <p>Your orders will appear here.</p>}
          {orders.map((o) => (
            <article className="meal" key={o.id}>
              <small>
                {new Date(o.created_at).toLocaleDateString("en-IN", {
                  day: "numeric", month: "short", year: "numeric", timeZone: "Asia/Kolkata",
                })} ·{" "}
                {ORDER_STATUS_META[o.status].label}
              </small>
              <div className="between">
                <h3>{o.restaurant_name}</h3>
                <b>{formatINR(o.total_inr)}</b>
              </div>
              <p>
                {o.items_snapshot
                  .map((i) => i.quantity + " × " + i.name)
                  .join(", ")}
              </p>
              <div className="row">
                <button
                  className="secondary"
                  onClick={() => {
                    setPanel(null);
                    onSelect(o);
                  }}
                >
                  View order
                </button>
                <button
                  className="primary"
                  disabled={busy}
                  onClick={() => {
                    setPanel(null);
                    onReorder(o);
                  }}
                >
                  Reorder
                </button>
              </div>
            </article>
          ))}
        </Sheet>
      )}
    </header>
  );
}
