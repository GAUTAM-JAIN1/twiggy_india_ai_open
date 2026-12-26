"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ApiError,
  API_BASE_URL,
  addCartItem,
  cancelOrder,
  checkHealth,
  clearCart,
  getCart,
  getMe,
  getRestaurantMenu,
  issueEvalToken,
  listOrders,
  login,
  searchDishes,
  searchRestaurants,
  signup,
  updateCartItemQty,
  updateMe,
} from "@/lib/api";
import { GUARDRAIL_ERROR_CODES, formatINR } from "@/lib/format";
import { consumeSSEStream } from "@/lib/sse";
import type {
  CartResponse,
  ChatMessage,
  DietType,
  DishItem,
  EvalTokenRequest,
  OrderEvent,
  OrderPreview,
  OrderResponse,
  RestaurantSummary,
  ToolTrace,
  UserProfile,
} from "@/lib/types";
import { useOrderStream } from "@/hooks/useOrderStream";
import { useVoice } from "@/hooks/useVoice";
import { GroupCart, inviteCode } from "./GroupCart";
import { CityPick } from "./CityPick";
import { ChatPane } from "./ChatPane";

import { ProfileModal } from "./ProfileModal";
import { RightPane, WelcomeCity } from "./RightPane";
import { TopBar, type MobilePane } from "./TopBar";

const TOKEN_STORAGE_KEY = "twiggy_genie_token";
const PERSONA_STORAGE_KEY = "twiggy_genie_persona";

function persistSession(jwt: string | null, profile?: UserProfile) {
  // The token restores the actual profile via /me. Never authorize from cached fields.
  try {
    if (jwt && profile) {
      localStorage.setItem(TOKEN_STORAGE_KEY, jwt);
      localStorage.setItem(PERSONA_STORAGE_KEY, JSON.stringify({
        id: profile.id, city: profile.city, is_eval_user: profile.is_eval_user,
      }));
    } else {
      localStorage.removeItem(TOKEN_STORAGE_KEY);
      localStorage.removeItem(PERSONA_STORAGE_KEY);
    }
  } catch {
    // Storage may be unavailable in private browsing.
  }
}

const EMPTY_CART: CartResponse = {
  cart_id: null,
  restaurant_id: null,
  restaurant_name: null,
  restaurant_is_open: null,
  items: [],
  item_count: 0,
  subtotal_inr: 0,
  tax_inr: 0,
  delivery_fee_inr: 0,
  total_inr: 0,
  cart_hash: null,
  eta_mins: null,
  warnings: [],
};

function makeId(prefix: string): string {
  return `${prefix}_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
}

function classifyToolStatus(payload: unknown): {
  status: "OK" | "GUARDRAIL_BLOCKED" | "ERROR";
  errorCode?: string;
} {
  if (payload && typeof payload === "object") {
    const obj = payload as Record<string, unknown>;
    if (obj.ok === false) {
      const errObj = obj.error as Record<string, unknown> | undefined;
      const code =
        typeof errObj?.code === "string" ? errObj.code : "TOOL_ERROR";
      return {
        status: GUARDRAIL_ERROR_CODES.has(code) ? "GUARDRAIL_BLOCKED" : "ERROR",
        errorCode: code,
      };
    }
    const statusStr =
      typeof obj.status === "string" ? obj.status.toUpperCase() : "";
    if (statusStr === "GUARDRAIL_BLOCKED") {
      return {
        status: "GUARDRAIL_BLOCKED",
        errorCode: String(obj.error_code || "GUARDRAIL_BLOCKED"),
      };
    }
    if (statusStr === "ERROR") {
      return { status: "ERROR", errorCode: String(obj.error_code || "ERROR") };
    }
  }
  return { status: "OK" };
}

export function GenieWorkspace() {
  const [token, setToken] = useState<string | null>(null);
  const [user, setUser] = useState<UserProfile | null>(null);
  const [groupOpen, setGroupOpen] = useState(false);
  useEffect(() => {
    function checkGroup() { if (inviteCode()) setGroupOpen(true); }
    checkGroup();
    window.addEventListener("hashchange", checkGroup);
    return () => window.removeEventListener("hashchange", checkGroup);
  }, []);
  const [bootstrapping, setBootstrapping] = useState(true);
  const [profileModalOpen, setProfileModalOpen] = useState(false);

  const [backendHealth, setBackendHealth] = useState<{
    online: boolean;
    restaurants: number;
    dishes: number;
  } | null>(null);

  const [cart, setCart] = useState<CartResponse>(EMPTY_CART);
  const [cartMutating, setCartMutating] = useState(false);
  const [orders, setOrders] = useState<OrderResponse[]>([]);
  const [focusOrder, setFocusOrder] = useState(0);
  const [selectedOrderId, setSelectedOrderId] = useState<string | null>(null);

  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [sending, setSending] = useState(false);
  const sessionId = useRef("");
  const [homeVersion, setHomeVersion] = useState(0);
  const accountRef = useRef<string | null>(null);
  const [matches, setMatches] = useState<string[]>([]);

  const [quickDishes, setQuickDishes] = useState<DishItem[]>([]);
  const [quickRestaurants, setQuickRestaurants] = useState<RestaurantSummary[]>(
    [],
  );
  const [mobilePane, setMobilePane] = useState<MobilePane>("chat");
  const [toast, setToast] = useState<{
    tone: "error" | "success" | "warn";
    message: string;
    actionLabel?: string;
    onAction?: () => void;
  } | null>(null);

  const chatAbortRef = useRef<AbortController | null>(null);
  const toastTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const showToast = useCallback(
    (
      tone: "error" | "success" | "warn",
      message: string,
      actionLabel?: string,
      onAction?: () => void,
    ) => {
      setToast({ tone, message, actionLabel, onAction });
      if (toastTimerRef.current) clearTimeout(toastTimerRef.current);
      toastTimerRef.current = setTimeout(
        () => setToast(null),
        actionLabel ? 9000 : 4500,
      );
    },
    [],
  );

  // Sync user, cart, orders for a given JWT
  const hydrateSession = useCallback(async (jwt: string, active: () => boolean = () => true) => {
    const [me, cartData, orderList] = await Promise.all([
      getMe(jwt),
      getCart(jwt),
      listOrders(jwt),
    ]);
    if (!active()) return;
    accountRef.current = jwt;
    persistSession(jwt, me);
    setToken(jwt);
    setUser(me);
    setCart(cartData);
    setOrders(orderList);
    const activeOrder = orderList.find(
      (o) => o.status !== "DELIVERED" && o.status !== "CANCELLED",
    );
    setSelectedOrderId((prev) =>
      prev &&
      orderList.some(
        (o) =>
          o.id === prev &&
          o.status !== "DELIVERED" &&
          o.status !== "CANCELLED",
      )
        ? prev
        : (activeOrder?.id ?? null),
    );
  }, []);

  const refreshCart = useCallback(async (jwt: string) => {
    try {
      const next = await getCart(jwt);
      if (accountRef.current === jwt) setCart(next);
    } catch {
      // Ignore transient cart refresh error
    }
  }, []);

  const refreshOrders = useCallback(
    async (jwt: string, focusOrderId?: string) => {
      try {
        const list = await listOrders(jwt);
        if (accountRef.current !== jwt) return;
        setOrders(list);
        if (focusOrderId) {
          setSelectedOrderId(focusOrderId);
        } else {
          const activeOrder = list.find(
            (o) => o.status !== "DELIVERED" && o.status !== "CANCELLED",
          );
          setSelectedOrderId((prev) =>
            prev && list.some((o) => o.id === prev)
              ? prev
              : (activeOrder?.id ?? null),
          );
        }
      } catch {
        // Ignore transient order refresh error
      }
    },
    [],
  );

  // Health probes must not block opening the guest preferences.
  const [healthAttempt, setHealthAttempt] = useState(0);
  useEffect(() => {
    let active = true;
    const probe = async () => {
      for (let attempt = 0; attempt < 3 && active; attempt++) {
        try {
          const h = await checkHealth();
          if (!active) return;
          if (h.status === "ok") {
            setBackendHealth({ online: true, restaurants: h.restaurants, dishes: h.dishes });
            return;
          }
        } catch {
          // Cold starts may time out before the app is ready.
        }
        if (active && attempt < 2) await new Promise((resolve) => setTimeout(resolve, 4000));
      }
      if (active) setBackendHealth({ online: false, restaurants: 0, dishes: 0 });
    };
    void probe();
    return () => { active = false; };
  }, [healthAttempt]);

  useEffect(() => {
    let active = true;
    const init = async () => {
      let saved = null;
      try {
        saved = localStorage.getItem(TOKEN_STORAGE_KEY);
      } catch {
        // In-memory sign-in still works without storage.
      }
      if (saved) {
        try {
          await hydrateSession(saved, () => active);
        } catch (err) {
          if (active && err instanceof ApiError && err.status === 401) persistSession(null);
          if (active) setProfileModalOpen(true);
        }
      } else if (active) {
        setProfileModalOpen(true);
      }
      if (active) setBootstrapping(false);
    };
    void init();
    return () => {
      active = false;
      if (toastTimerRef.current) clearTimeout(toastTimerRef.current);
    };
  }, [hydrateSession]);

  const applyNewSession = useCallback(
    async (newToken: string) => {
      await hydrateSession(newToken);
      sessionId.current = makeId("chat");
      setMessages([]);
      setMatches([]);
      setQuickDishes([]);
      setMobilePane("chat");
      setToast(null);
      setQuickRestaurants([]);

    },
    [hydrateSession],
  );

  // Live SSE updates for the selected order
  const selectedOrder = useMemo(
    () => orders.find((o) => o.id === selectedOrderId) ?? null,
    [orders, selectedOrderId],
  );

  const handleOrderEvent = useCallback((orderId: string, ev: OrderEvent) => {
    if (ev.order_id !== orderId) return;
    // The SSE endpoint replays the timeline on reconnect. Update a single chat
    // entry for this order, without regressing to an earlier status.
    setMessages((prev) => {
      const placed = prev.find((m) => m.placedOrderId === orderId);
      if (!placed || ev.status === "PLACED") return prev;
      const id = "tracking-" + orderId;
      const previous = prev.find((m) => m.id === id);
      if (previous && (previous.orderEventId ?? 0) >= ev.id) return prev;
      const update: ChatMessage = {
        id,
        role: "assistant",
        content: "Order " + orderId.slice(0, 8) + " · " + ev.message,
        timestamp: ev.created_at,
        orderEventId: ev.id,
      };
      return previous
        ? prev.map((m) => (m.id === id ? update : m))
        : [...prev, update];
    });
    setOrders((prev) =>
      prev.map((order) => {
        if (order.id !== orderId) return order;
        if (order.events.some((e) => e.id >= ev.id)) return order;
        const nextEvents = [...order.events, ev];
        const canCancel =
          ev.status === "PLACED" ||
          ev.status === "ACCEPTED" ||
          ev.status === "PREPARING";
        return {
          ...order,
          status: ev.status,
          last_status_at: ev.created_at,
          can_cancel: canCancel,
          events: nextEvents,
        };
      }),
    );
  }, []);

  const streamState = useOrderStream(
    token,
    selectedOrderId,
    selectedOrder?.status ?? null,
    handleOrderEvent,
  );

  const appendTraceMessage = useCallback(
    (content: string, trace: ToolTrace, extra?: Partial<ChatMessage>) => {
      setMessages((prev) => [
        ...prev,
        {
          id: makeId("msg"),
          role: "assistant",
          content,
          timestamp: new Date().toISOString(),
          toolTraces: [trace],
          ...extra,
        },
      ]);
    },
    [],
  );

  // Direct catalog exploration / add
  useEffect(() => {
    let active = true;
    setMatches([]);
    setQuickRestaurants([]);
    setQuickDishes([]);
    async function load() {
      if (!token || !user) return;
      try {
        const [rests, dishes] = await Promise.all([
          searchRestaurants(token, {
            city: user.city,
            only_open: true,
            limit: 20,
          }),
          searchDishes(token, {
            city: user.city,
            diet: user.diet,
            exclude_allergens: user.allergens,
            only_open: true,
            limit: 16,
          }),
        ]);
        if (!active) return;
        setQuickRestaurants(rests);
        setQuickDishes(dishes);
      } catch (err) {
        if (active)
          showToast(
            "error",
            err instanceof Error ? err.message : "Failed to load catalog",
          );
      }
    }
    void load();
    return () => {
      active = false;
    };
  }, [token, user, showToast]);

  const invalidatePreview = useCallback(() => {
    setMessages((prev) => prev.map((m) =>
      m.previewState === "pending" ? { ...m, previewState: "stale" } : m
    ));
  }, []);

  const handleQuickAddDish = useCallback(
    async function addDish(dish: DishItem, replaceCart = false) {
      if (!token) return;
      setCartMutating(true);
      const started = performance.now();
      try {
        const nextCart = await addCartItem(token, dish.id, 1, replaceCart);
        invalidatePreview();
        const latency = Math.round(performance.now() - started);
        setCart(nextCart);
        appendTraceMessage(
          `Added 1× ${dish.name} (${formatINR(dish.price_inr)}) from ${dish.restaurant_name || dish.restaurant_id}.`,
          {
            id: makeId("tool"),
            name: "add_to_cart",
            args: { dish_id: dish.id, quantity: 1, replace_cart: replaceCart },
            result: {
              restaurant_id: nextCart.restaurant_id,
              item_count: nextCart.item_count,
              subtotal_inr: nextCart.subtotal_inr,
            },
            status: "OK",
            latency_ms: latency,
            started_at: started,
          },
        );
        showToast("success", `Added ${dish.name} to cart.`);
      } catch (err) {
        const latency = Math.round(performance.now() - started);
        const code = err instanceof ApiError ? err.code : "CART_ERROR";
        const msg = err instanceof Error ? err.message : "Could not add item";
        appendTraceMessage(`Cart guardrail blocked: ${msg}`, {
          id: makeId("tool"),
          name: "add_to_cart",
          args: { dish_id: dish.id, quantity: 1, replace_cart: replaceCart },
          result: { error: { code, message: msg } },
          status: GUARDRAIL_ERROR_CODES.has(code)
            ? "GUARDRAIL_BLOCKED"
            : "ERROR",
          error_code: code,
          latency_ms: latency,
          started_at: started,
        });
        if (code === "DIFFERENT_RESTAURANT_CART") {
          showToast(
            "warn",
            "Cart has items from another restaurant.",
            "Swap Cart",
            () => {
              void addDish(dish, true);
            },
          );
        } else {
          showToast("error", msg);
        }
      } finally {
        setCartMutating(false);
      }
    },
    [token, appendTraceMessage, showToast, invalidatePreview],
  );

  const handleUpdateQty = useCallback(
    async (dishId: string, quantity: number) => {
      if (!token || cartMutating) return;
      invalidatePreview();
      setCartMutating(true);
      try {
        const next = await updateCartItemQty(
          token,
          dishId,
          Math.max(0, quantity),
        );
        setCart(next);
      } catch (err) {
        showToast(
          "error",
          err instanceof Error ? err.message : "Failed to update quantity",
        );
      } finally {
        setCartMutating(false);
      }
    },
    [token, cartMutating, showToast, invalidatePreview],
  );

  const handleClearCart = useCallback(async () => {
    if (!token || cartMutating) return;
    invalidatePreview();
    setCartMutating(true);
    try {
      const next = await clearCart(token);
      setCart(next);
    } catch (err) {
      showToast(
        "error",
        err instanceof Error ? err.message : "Failed to clear cart",
      );
    } finally {
      setCartMutating(false);
    }
  }, [token, cartMutating, showToast, invalidatePreview]);

  const handleCancelOrder = useCallback(
    async (orderId: string) => {
      if (!token) return;
      try {
        const updated = await cancelOrder(token, orderId);
        setOrders((prev) =>
          prev.map((o) => (o.id === updated.id ? updated : o)),
        );
        showToast(
          "warn",
          `Order #${orderId.slice(0, 8).toUpperCase()} cancelled.`,
        );
      } catch (err) {
        showToast(
          "error",
          err instanceof Error ? err.message : "Cannot cancel order",
        );
      }
    },
    [token, showToast],
  );

  // Voice hook wired after send handler via ref so transcripts auto-send
  const sendMessageRef = useRef<(text: string, live: boolean) => void>(() => {});
  const voice = useVoice(token, user?.city ?? "", (transcript, live) => {
    sendMessageRef.current(transcript, live);
  });

  // Streaming chat connected to POST /api/chat/stream
  const handleSendMessage = useCallback(
    async (rawText: string, confirmationId?: string, spoken = false) => {
      const text = rawText.trim();
      if (!text || !token || chatAbortRef.current) return;
      const voiceMode = voice.beginTurn() || spoken;

      // Append user bubble
      const userMsg: ChatMessage = {
        id: makeId("usr"),
        role: "user",
        content: text,
        timestamp: new Date().toISOString(),
      };
      setMessages((prev) => [...prev, userMsg]);

      const assistantId = makeId("ast");
      setMessages((prev) => [
        ...prev,
        {
          id: assistantId,
          role: "assistant",
          content: "",
          timestamp: new Date().toISOString(),
          toolTraces: [],
          streaming: true,
        },
      ]);

      const controller = new AbortController();
      chatAbortRef.current = controller;
      setSending(true);
      let accumulatedText = "";
      let sseError = false;

      const updateAssistant = (updater: (m: ChatMessage) => ChatMessage) => {
        setMessages((prev) =>
          prev.map((m) => (m.id === assistantId ? updater(m) : m)),
        );
      };

      try {
        if (!sessionId.current) sessionId.current = makeId("chat");
        const resp = await fetch(`${API_BASE_URL}/api/chat/stream`, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Accept: "text/event-stream",
            Authorization: `Bearer ${token}`,
          },
          body: JSON.stringify({
            message: text,
            session_id: sessionId.current,
            confirmation_id: confirmationId,
            voice_mode: voiceMode,
            history: [],
          }),
          signal: controller.signal,
        });

        if (resp.status === 404 || resp.status === 501) {
          updateAssistant((m) => ({
            ...m,
            streaming: false,
            error: "Genie is unavailable. You can still browse the menu.",
          }));
          return;
        }

        if (!resp.ok) {
          throw new Error(`Chat stream HTTP ${resp.status}`);
        }

        const contentType = resp.headers.get("content-type") || "";
        if (!contentType.includes("text/event-stream")) {
          // Support plain JSON fallback response cleanly
          const body = (await resp.json()) as {
            reply?: string;
            content?: string;
            preview?: OrderPreview;
          };
          accumulatedText = body.reply ?? body.content ?? "";
          updateAssistant((m) => ({
            ...m,
            content: accumulatedText,
            preview: body.preview ?? m.preview,
            previewState: body.preview ? "pending" : m.previewState,
            streaming: false,
          }));
          return;
        }

        await consumeSSEStream(
          resp,
          (evt) => {
            if (controller.signal.aborted) return;
            let parsed: Record<string, unknown> = {};
            try {
              parsed = JSON.parse(evt.data) as Record<string, unknown>;
            } catch {
              // Plain text token fallback
              if (
                evt.event === "token" ||
                evt.event === "delta" ||
                evt.event === "message"
              ) {
                accumulatedText += evt.data;
                updateAssistant((m) => ({ ...m, content: accumulatedText }));
              }
              return;
            }

            if (
              evt.event === "token" ||
              evt.event === "delta" ||
              evt.event === "text"
            ) {
              const chunk =
                typeof parsed.text === "string"
                  ? parsed.text
                  : typeof parsed.delta === "string"
                    ? parsed.delta
                    : typeof parsed.content === "string"
                      ? parsed.content
                      : "";
              if (chunk) {
                accumulatedText += chunk;
                updateAssistant((m) => ({ ...m, content: accumulatedText }));
              }
            } else if (
              evt.event === "tool_start" ||
              evt.event === "tool_call"
            ) {
              const traceId = String(
                parsed.id ?? parsed.call_id ?? makeId("tool"),
              );
              const trace: ToolTrace = {
                id: traceId,
                name: String(parsed.name ?? parsed.tool ?? "tool"),
                args: (parsed.args ?? parsed.arguments) as
                  Record<string, unknown> | undefined,
                status: "RUNNING",
                started_at: performance.now(),
              };
              voice.toolStarted(trace.name);
              updateAssistant((m) => ({
                ...m,
                toolTraces: [...(m.toolTraces ?? []), trace],
              }));
            } else if (evt.event === "tool_result") {
              voice.toolEnded();
              const traceId = parsed.id ?? parsed.call_id;
              const toolName = String(parsed.name ?? parsed.tool ?? "");
              const rawResult = parsed.result ?? parsed.output ?? parsed.data;
              const { status, errorCode } = classifyToolStatus(
                parsed.status
                  ? { status: parsed.status, error_code: parsed.error_code }
                  : rawResult,
              );
              if (toolName === "search_restaurants") {
                const data = (
                  rawResult as { data?: { restaurants?: RestaurantSummary[] } }
                )?.data;
                if (data?.restaurants)
                  setMatches(
                    data.restaurants.filter((r) => r.is_open).map((r) => r.id),
                  );
              }
              if (toolName === "preview_order" && status === "OK")
                void refreshCart(token);
              const explicitLatency =
                typeof parsed.latency_ms === "number"
                  ? Math.round(parsed.latency_ms)
                  : undefined;

              updateAssistant((m) => {
                const traces = [...(m.toolTraces ?? [])];
                const idx = traces.findIndex((t) =>
                  traceId
                    ? t.id === String(traceId)
                    : t.name === toolName && t.status === "RUNNING",
                );
                if (idx >= 0) {
                  const prev = traces[idx];
                  traces[idx] = {
                    ...prev,
                    result: rawResult,
                    status,
                    error_code: errorCode,
                    latency_ms:
                      explicitLatency ??
                      Math.round(performance.now() - prev.started_at),
                  };
                } else {
                  traces.push({
                    id: String(traceId ?? makeId("tool")),
                    name: toolName || "tool",
                    args: parsed.args as Record<string, unknown> | undefined,
                    result: rawResult,
                    status,
                    error_code: errorCode,
                    latency_ms: explicitLatency,
                    started_at: performance.now(),
                  });
                }

                // Auto-attach inline preview card if preview_order succeeded
                let nextPreview = m.preview;
                let nextPreviewState = m.previewState;
                if (
                  toolName === "preview_order" &&
                  rawResult &&
                  typeof rawResult === "object"
                ) {
                  const rObj = rawResult as Record<string, unknown>;
                  const maybePreview = (rObj.data ??
                    rObj) as Partial<OrderPreview>;
                  if (maybePreview.confirmation_id) {
                    nextPreview = maybePreview as OrderPreview;
                    nextPreviewState = "pending";
                  }
                }
                return {
                  ...m,
                  toolTraces: traces,
                  preview: nextPreview,
                  previewState: nextPreviewState,
                };
              });
            } else if (
              evt.event === "preview" ||
              evt.event === "preview_card"
            ) {
              const previewData = (parsed.preview ?? parsed) as OrderPreview;
              if (previewData.confirmation_id) {
                updateAssistant((m) => ({
                  ...m,
                  preview: previewData,
                  previewState: "pending",
                }));
              }
            } else if (evt.event === "cart_update") {
              if (Array.isArray(parsed.items)) {
                setCart(parsed as unknown as CartResponse);
              } else {
                void refreshCart(token);
              }
            } else if (evt.event === "done") {
              // Only the server's current pending card can authorize the next turn.
              setMessages((prev) =>
                prev.map((m) =>
                  m.preview &&
                  m.previewState === "pending" &&
                  m.preview.confirmation_id !== parsed.pending_confirmation_id
                    ? {
                        ...m,
                        previewState: text === "no" ? "cancelled" : "expired",
                      }
                    : m,
                ),
              );
            } else if (
              evt.event === "order_update" ||
              evt.event === "order_placed"
            ) {
              if (evt.event === "order_placed") {
                setMessages((prev) =>
                  prev.map((m) =>
                    m.preview &&
                    m.preview.confirmation_id === parsed.confirmation_id
                      ? {
                          ...m,
                          previewState: "confirmed",
                          placedOrderId: String(parsed.id),
                        }
                      : m,
                  ),
                );
              }
              const focusId =
                typeof parsed.order_id === "string"
                  ? parsed.order_id
                  : typeof parsed.id === "string"
                    ? parsed.id
                    : undefined;
              void refreshOrders(token, focusId);
            } else if (evt.event === "error") {
              sseError = true;
              updateAssistant((m) => ({
                ...m,
                error: String(
                  parsed.message ?? parsed.error ?? "Streaming error",
                ),
              }));
            }
          },
          controller.signal,
        );

        // A stream can close successfully with only tool traces. Never
        // automatically replay a turn that could have changed the cart.
        if (!accumulatedText.trim() && !sseError && !controller.signal.aborted) {
          sseError = true;
          updateAssistant((m) => m.preview || m.error ? m : {
            ...m,
            error: "Genie didn’t return a reply. Check your cart and orders before trying again.",
          });
        }
        updateAssistant((m) => ({ ...m, streaming: false }));
      } catch (err) {
        if (controller.signal.aborted) {
          updateAssistant((m) => ({ ...m, streaming: false }));
        } else {
          sseError = true;
          const msg =
            err instanceof Error
              ? err.message
              : "Failed to connect to chat stream";
          updateAssistant((m) => ({ ...m, streaming: false, error: msg }));
        }
      } finally {
        if (chatAbortRef.current === controller) {
          setSending(false);
          chatAbortRef.current = null;
          const reply = controller.signal.aborted
            ? ""
            : accumulatedText || (sseError && voiceMode ? "Sorry, thoda network issue aa gaya, dobara try karein?" : "");
          voice.finishTurn(reply);
        }
      }
    },
    [token, refreshCart, refreshOrders, voice],
  );

  useEffect(() => {
    sendMessageRef.current = (text, live) => {
      void handleSendMessage(text, undefined, live);
    };
  }, [handleSendMessage]);

  const handleStopStream = useCallback(() => {
    chatAbortRef.current?.abort();
  }, []);

  const resetHome = () => {
    chatAbortRef.current?.abort();
    chatAbortRef.current = null;
    voice.stop();
    sessionId.current = makeId("chat");
    setSending(false);
    setMessages([]);
    setMatches([]);
    setToast(null);
    setMobilePane("chat");
    setHomeVersion((v) => v + 1);
    if (token) {
      void refreshCart(token);
      void refreshOrders(token);
    }
  };

  const handleLogout = useCallback(() => {
    persistSession(null);
    accountRef.current = null;
    voice.stop();
    setToken(null);
    setUser(null);
    setCart(EMPTY_CART);
    setOrders([]);
    setSelectedOrderId(null);
    setMessages([]);
    setProfileModalOpen(true);
  }, [voice]);

  const activeOrderCount = useMemo(
    () =>
      orders.filter((o) => o.status !== "DELIVERED" && o.status !== "CANCELLED")
        .length,
    [orders],
  );

  const [checkingMenu, setCheckingMenu] = useState(false);
  async function checkMenu(restaurant?: string) {
    if (!token || checkingMenu || sending) return;
    const session = sessionId.current;
    setCheckingMenu(true);
    try {
      const places = restaurant
        ? quickRestaurants.filter((r) => r.name === restaurant)
        : quickRestaurants;
      for (const place of places) {
        const menu = await getRestaurantMenu(token, place.id, {
          only_available: true,
        });
        if (sessionId.current !== session) return;
        const dish = menu.dishes
          .filter((d) => d.is_available)
          .sort((a, b) => a.price_inr - b.price_inr)
          .find((d) =>
            restaurant
              ? d.diet_compatible && !d.allergen_conflicts.length
              : d.allergens.some((a) => /^peanuts?$/i.test(a)) &&
                !menu.dishes.some(
                  (other) =>
                    other.name === d.name &&
                    !other.allergens.some((a) => /^peanuts?$/i.test(a)),
                ),
          );
        if (!dish) continue;
        setMobilePane("chat");
        await handleSendMessage(
          "Check if " +
            dish.name +
            " from " +
            place.name +
            ". Does it fit my diet, allergies and budget? Do not add anything.",
        );
        return;
      }
      if (restaurant) {
        setMobilePane("chat");
        await handleSendMessage(
          "Check the menu at " +
            restaurant +
            " for options that fit my diet and allergies.",
        );
      } else
        showToast("warn", "No available peanut dish found in the open menus.");
    } catch (err) {
      showToast(
        "error",
        err instanceof Error ? err.message : "Could not check this menu.",
      );
    } finally {
      setCheckingMenu(false);
    }
  }

  const menuRef = useRef(checkMenu);
  useEffect(() => { menuRef.current = checkMenu; });
  const askRestaurant = useCallback((name: string) => void menuRef.current(name), []);

  async function reorder(order: OrderResponse) {
    if (!token || cartMutating || sending) return;
    if (cart.item_count) {
      showToast("warn", "Clear your cart before reordering.");
      return;
    }
    setCartMutating(true);
    try {
      const menu = await getRestaurantMenu(token, order.restaurant_id);
      if (
        !menu.restaurant.is_open ||
        !order.items_snapshot.every((i) =>
          menu.dishes.some(
            (d) =>
              d.id === i.dish_id &&
              d.is_available &&
              d.diet_compatible &&
              !d.allergen_conflicts.length,
          ),
        )
      )
        throw new Error(
          "This order is no longer available with your current preferences.",
        );
      for (const item of order.items_snapshot) {
        setCart(await addCartItem(token, item.dish_id, item.quantity, false));
      }
      setMobilePane("chat");
      await handleSendMessage("Preview my cart");
    } catch (err) {
      await refreshCart(token);
      showToast(
        "error",
        (err instanceof Error ? err.message : "Reorder interrupted.") +
          " Check the cart before continuing.",
      );
    } finally {
      setCartMutating(false);
    }
  }

  if (bootstrapping)
    return (
      <div className="loading">
        <div role="status">
          <h2 className="brand"><span />Twiggy Genie</h2>
          <p>Restoring your cart and orders…</p>
          <button className="secondary" onClick={() => window.location.reload()}>Retry</button>
        </div>
      </div>
    );
  const busy =
    sending ||
    cartMutating ||
    checkingMenu ||
    voice.isRecording ||
    voice.isTranscribing;
  return (
    <div className="workspace" data-tab={mobilePane}>
      {!user && <WelcomeCity />}
      {user && token && (
        <>
          {groupOpen && !profileModalOpen && <GroupCart key={"group-" + user.id} user={user} token={token}
            restaurants={quickRestaurants} close={() => setGroupOpen(false)}
            transfer={(next) => {
              invalidatePreview();
              setCart(next);
              setGroupOpen(false);
              setMobilePane("chat");
              void handleSendMessage("Preview my cart");
            }}/>}
          <TopBar
            onGroup={() => { voice.stop(); setGroupOpen(true); }}
            key={user.id}
            onHome={resetHome}
            user={user}
            token={token}
            online={!!backendHealth?.online}
            orders={orders}
            activeCount={activeOrderCount}
            busy={busy}
            onProfile={() => {
              voice.stop();
              setProfileModalOpen(true);
            }}
            onSelect={(o) => {
              setSelectedOrderId(o.id);
              setFocusOrder((v) => v + 1);
              setMobilePane("right");
            }}
            onReorder={reorder}
          />
          <nav className="tabs mobileTabs">
            <button
              aria-pressed={mobilePane === "chat"}
              onClick={() => setMobilePane("chat")}
            >
              Genie Chat
            </button>
            <button
              aria-pressed={mobilePane === "right"}
              onClick={() => setMobilePane("right")}
            >
              3D City & Cart {cart.item_count || ""}
            </button>
          </nav>
          <ChatPane
            key={"chat" + user.id + homeVersion}
            user={user}
            messages={messages}
            sending={sending || cartMutating || checkingMenu}
            welcomeExtra={!cart.item_count && <CityPick key={user.id + homeVersion} token={token}
              busy={busy} add={dish => void handleQuickAddDish(dish)} />}
            onPeanut={() => void checkMenu()}
            voice={voice}
            cartHash={cart.cart_hash}
            onSendMessage={(text) => void handleSendMessage(text)}
            onStopStream={handleStopStream}
            onConfirmPreview={(id) => void handleSendMessage("confirm", id)}
            onEdit={() => {
              setMobilePane("right");
              void handleSendMessage("no");
            }}
          />
          <RightPane
            key={user.id + user.city + homeVersion}
            user={user}
            token={token}
            cart={cart}
            busy={busy}
            restaurants={quickRestaurants}
            dishes={quickDishes}
            matches={matches}
            onAsk={askRestaurant}
            onAdd={(dish) => void handleQuickAddDish(dish)}
            selectedOrder={selectedOrder}
            focusOrder={focusOrder}
            streamConnected={streamState.connected}
            onUpdateQty={handleUpdateQty}
            onClearCart={handleClearCart}
            onPreviewOrder={() => {
              setMobilePane("chat");
              void handleSendMessage("Preview my cart");
            }}
            onCancelOrder={handleCancelOrder}
            onDismissOrder={() => setSelectedOrderId(null)}
          />
        </>
      )}
      {toast && (
        <div role="status" className={"toast " + toast.tone}>
          {toast.message}
          {toast.onAction && (
            <button
              className="primary"
              onClick={() => {
                toast.onAction?.();
                setToast(null);
              }}
            >
              {toast.actionLabel}
            </button>
          )}
        </div>
      )}
      <ProfileModal
        key={`${user?.id ?? "guest"}-${profileModalOpen}`}
        open={profileModalOpen}
        online={backendHealth?.online}
        retryHealth={() => {
          setBackendHealth(null);
          setHealthAttempt((attempt) => attempt + 1);
        }}
        onLogout={handleLogout}
        user={user}
        dismissible={Boolean(user)}
        onClose={() => setProfileModalOpen(false)}
        onCreatePersona={async (req: EvalTokenRequest) => {
          const { token: newTok } = await issueEvalToken(req);
          await applyNewSession(newTok);
        }}
        onUpdateProfile={async (patch: {
          name: string;
          address: string;
          city: string;
          diet: DietType;
          allergens: string[];
          default_budget: number;
        }) => {
          if (!token) return;
          const updated = await updateMe(token, patch);
          persistSession(token, updated);
          resetHome();
          setQuickDishes([]);
          setQuickRestaurants([]);
          setUser(updated);
          showToast("success", "Guardrail profile updated.");
        }}
        onLogin={async (email, password) => {
          const res = await login(email, password);
          await applyNewSession(res.token);
          showToast("success", `Signed in as ${res.user.name}.`);
        }}
        onSignup={async (payload) => {
          const res = await signup(payload);
          await applyNewSession(res.token);
          showToast("success", `Account created for ${res.user.name}.`);
        }}
      />
    </div>
  );
}
