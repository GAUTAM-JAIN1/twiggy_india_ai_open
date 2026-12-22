"use client";
import { useEffect, useState } from "react";
import { AlertTriangle, ArrowRight, Clock, ShieldCheck } from "lucide-react";
import { formatINR, formatRelativeCountdown } from "@/lib/format";
import type { ChatMessage, OrderPreview } from "@/lib/types";

export function OrderConfirmationCard({
  preview: p,
  state,
  submitting,
  onConfirm,
  onEdit,
}: {
  preview: OrderPreview;
  state: ChatMessage["previewState"];
  submitting: boolean;
  onConfirm: (id: string) => void;
  onEdit: () => void;
}) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (state !== "pending") return;
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, [state]);
  const left = Date.parse(p.expires_at) - now;
  const pending = state === "pending" && left > 0;
  const high =
    p.high_value_order || p.requires_high_value_confirm || p.total_inr > 2000;
  const blocked = p.warnings.some(
    (w) =>
      w.severity === "critical" ||
      ["ALLERGEN_CONFLICT", "DIET_VIOLATION"].includes(w.code),
  );
  return (
    <article className="ticket">
      <div className="between">
        <h3>{p.restaurant_name}</h3>
        <b className="eta">
          <Clock />
          {p.eta_mins} min
        </b>
      </div>
      <details>
        <summary>
          Order preview · <code>#{p.confirmation_id.slice(0, 12)}</code>
        </summary>
        <code>{p.confirmation_id}</code>
      </details>
      <div className="ledger">
        {p.items.map((i) => (
          <div className="between" key={i.dish_id}>
            <strong>
              {i.quantity} × {i.name}
            </strong>
            <b>{formatINR(i.line_total_inr)}</b>
          </div>
        ))}
        {[
          ["Subtotal", p.subtotal_inr],
          ["GST", p.tax_inr],
          ["Delivery", p.delivery_fee_inr],
        ].map(([label, n]) => (
          <div className="between" key={label}>
            {label}
            <b>{formatINR(Number(n))}</b>
          </div>
        ))}
        <div className="between total">
          Total<b>{formatINR(p.total_inr)}</b>
        </div>
      </div>
      {pending ? (
        <>
          {!blocked && (
            <div className="verified">
              <ShieldCheck />
              Diet & allergies checked
            </div>
          )}
          {p.warnings.map((w, i) => (
            <p className={blocked ? "alert" : "warning"} key={i}>
              {w.message}
            </p>
          ))}
          {high && (
            <div className="warning">
              <AlertTriangle />
              Over {formatINR(p.high_value_threshold_inr)} · Confirm twice to
              place this order.
            </div>
          )}
          <div className="timer">
            <div>
              <i style={{ width: Math.min(100, left / 3000) + "%" }} />
            </div>
            <b>{formatRelativeCountdown(p.expires_at, now)}</b>
          </div>
          <div className="row">
            <button
              className="secondary"
              disabled={submitting}
              onClick={onEdit}
            >
              Edit
            </button>
            <button
              className="primary"
              disabled={submitting || blocked}
              onClick={() => onConfirm(p.confirmation_id)}
            >
              Confirm Order · <b>{formatINR(p.total_inr)}</b> <ArrowRight />
            </button>
          </div>
        </>
      ) : (
        <strong>
          {state === "confirmed"
            ? "Order confirmed"
            : state === "stale"
              ? "Cart changed · Preview your updated cart to confirm"
            : state === "cancelled"
              ? "Cancelled"
              : "Preview expired · Request a fresh preview"}
        </strong>
      )}
    </article>
  );
}
