"use client";
import { Check, ChevronDown, LoaderCircle, ShieldAlert, X } from "lucide-react";
import { useState } from "react";
import type { ToolTrace } from "@/lib/types";

export function ToolCallTrace({ traces }: { traces: ToolTrace[] }) {
  const [open, setOpen] = useState("");
  const selected = traces.find((t) => t.id === open);
  return (
    <>
      <div className="traces">
        {traces.map((t) => {
          const Icon = {
            RUNNING: LoaderCircle,
            OK: Check,
            GUARDRAIL_BLOCKED: ShieldAlert,
            ERROR: X,
          }[t.status];
          return (
            <button
              key={t.id}
              data-status={t.status}
              title={t.status}
              aria-expanded={t.id === open}
              onClick={() => setOpen(open === t.id ? "" : t.id)}
            >
              <Icon />
              {t.name}
              {t.status === "GUARDRAIL_BLOCKED" ? " · Blocked" : ""}
              {t.latency_ms != null && <b>{t.latency_ms}ms</b>}
              <ChevronDown />
            </button>
          );
        })}
      </div>
      {selected && (
        <div className="payload">
          <pre>
            Arguments{"\n"}
            {JSON.stringify(selected.args ?? {}, null, 2)}
          </pre>
          <pre>
            Result{"\n"}
            {JSON.stringify(selected.result ?? selected.status, null, 2)}
          </pre>
        </div>
      )}
    </>
  );
}
