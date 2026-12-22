"use client";

import { useEffect, useState } from "react";
import { getOrderStreamUrl } from "@/lib/api";
import { consumeSSEStream } from "@/lib/sse";
import type { OrderEvent, OrderStatus } from "@/lib/types";

export interface UseOrderStreamResult {
  connected: boolean;
  ended: boolean;
  lastError: string | null;
}

const TERMINAL_STATES = new Set<OrderStatus>(["DELIVERED", "CANCELLED"]);

/**
 * Streams live OrderEvents from GET /api/orders/{orderId}/stream.
 * Uses authenticated fetch + SSE parser because browser EventSource cannot attach
 * Authorization: Bearer headers cross-origin. Automatically reconnects on transient drops.
 */
export function useOrderStream(
  token: string | null,
  orderId: string | null,
  currentStatus: OrderStatus | null,
  onEvent: (orderId: string, ev: OrderEvent) => void
): UseOrderStreamResult {
  const [connected, setConnected] = useState(false);
  const [ended, setEnded] = useState(false);
  const [lastError, setLastError] = useState<string | null>(null);

  const terminal = currentStatus !== null && TERMINAL_STATES.has(currentStatus);
  useEffect(() => {
    if (!token || !orderId || terminal) return;

    const abortController = new AbortController();
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
    let isCancelled = false;

    const connect = async () => {
      try {
        const url = getOrderStreamUrl(orderId);
        const resp = await fetch(url, {
          method: "GET",
          headers: {
            Authorization: `Bearer ${token}`,
            Accept: "text/event-stream",
          },
          signal: abortController.signal,
          cache: "no-store",
        });

        if (isCancelled) return;
        if (!resp.ok) {
          throw new Error(`SSE HTTP ${resp.status}`);
        }

        setLastError(null);
        setConnected(true);
        setEnded(false);

        let receivedEnd = false;
        await consumeSSEStream(
          resp,
          (msg) => {
            if (isCancelled) return;
            if (msg.event === "order_event") {
              try {
                const ev = JSON.parse(msg.data) as OrderEvent;
                onEvent(orderId, ev);
                if (TERMINAL_STATES.has(ev.status)) {
                  receivedEnd = true;
                  setEnded(true);
                }
              } catch {
                // Skip malformed event chunk
              }
            } else if (msg.event === "stream_end") {
              receivedEnd = true;
              setEnded(true);
            }
          },
          abortController.signal
        );

        if (isCancelled) return;
        setConnected(false);
        if (!receivedEnd && !isCancelled && !abortController.signal.aborted) {
          reconnectTimer = setTimeout(connect, 2500);
        }
      } catch (err) {
        if (isCancelled) return;
        setConnected(false);
        if (!isCancelled && !abortController.signal.aborted) {
          const message = err instanceof Error ? err.message : "Stream disconnected";
          setLastError(message);
          reconnectTimer = setTimeout(connect, 3500);
        }
      }
    };

    void connect();

    return () => {
      isCancelled = true;
      abortController.abort();
      if (reconnectTimer) clearTimeout(reconnectTimer);
    };
  }, [token, orderId, terminal, onEvent]);

  if (!token || !orderId || terminal) {
    return { connected: false, ended: terminal, lastError: null };
  }

  return { connected, ended, lastError };
}
