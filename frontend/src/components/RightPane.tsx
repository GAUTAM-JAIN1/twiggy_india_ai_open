"use client";
import dynamic from "next/dynamic";
import { useEffect, useState } from "react";
import {
  BookOpen,
  ChevronDown,
  Minus,
  Plus,
  ShieldCheck,
  ShoppingBag,
  Trash2,
  Bike,
} from "lucide-react";
import { getRestaurantMenu } from "@/lib/api";
import { formatINR, ORDER_STATUS_META } from "@/lib/format";
import type {
  CartResponse,
  DishItem,
  OrderResponse,
  OrderStatus,
  RestaurantSummary,
  UserProfile,
} from "@/lib/types";
import { SceneBoundary } from "./SceneBoundary";
import { Sheet } from "./TopBar";
const City = dynamic(() => import("./CityStage3D"), { ssr: false });

interface Props {
  token: string;
  user: UserProfile;
  cart: CartResponse;
  busy: boolean;
  restaurants: RestaurantSummary[];
  dishes: DishItem[];
  matches: string[];
  onAsk: (text: string) => void;
  onAdd: (dish: DishItem) => void;
  selectedOrder: OrderResponse | null;
  streamConnected: boolean;
  onUpdateQty: (id: string, n: number) => void;
  onClearCart: () => void;
  onPreviewOrder: () => void;
  onCancelOrder: (id: string) => void;
  onDismissOrder?: () => void;
  focusOrder: number;
}

export function WelcomeCity() {
  return (
    <div className="map welcomeCity">
      <SceneBoundary fallback={null}>
        <City
          restaurants={[]}
          city=""
          matches={[]}
          target={null}
          onAsk={() => {}}
          busy
        />
      </SceneBoundary>
    </div>
  );
}

function Menu({
  token,
  restaurants,
  dishes,
  busy,
  onAdd,
  close,
}: Props & { close: () => void }) {
  const [id, setId] = useState("");
  const [menu, setMenu] = useState<DishItem[]>([]);
  const [status, setStatus] = useState("");
  useEffect(() => {
    if (!id) return;
    let current = true;
    setStatus("Checking menu…");
    getRestaurantMenu(token, id, { only_available: true })
      .then(({ dishes }) => {
        if (!current) return;
        const items = dishes.filter(
          (d) =>
            d.is_available && d.diet_compatible && !d.allergen_conflicts.length,
        );
        setMenu(items);
        setStatus(items.length ? "" : "No matching dishes here.");
      })
      .catch(() => {
        if (current) setStatus("Menu unavailable. Try another restaurant.");
      });
    return () => {
      current = false;
    };
  }, [token, id]);
  return (
    <Sheet title="Browse Menu" close={close}>
      <select
        value={id}
        aria-label="Restaurant"
        onChange={(e) => {
          setId(e.target.value);
          setMenu([]);
        }}
      >
        <option value="">Picks for you</option>
        {restaurants.map((r) => (
          <option key={r.id} value={r.id}>
            {r.name}
          </option>
        ))}
      </select>
      {id && status && <p>{status}</p>}
      {(id ? menu : dishes).map((d) => (
        <article key={d.id} className="meal between">
          <div>
            <small>{d.restaurant_name || d.cuisine}</small>
            <h3>{d.name}</h3>
            <b>
              {formatINR(d.price_inr)} · {d.eta_mins} min
            </b>
          </div>
          <button
            className="secondary"
            disabled={busy}
            onClick={() => {
              onAdd(d);
              close();
            }}
          >
            Add <Plus />
          </button>
        </article>
      ))}
    </Sheet>
  );
}

const stages: OrderStatus[] = [
  "PLACED",
  "ACCEPTED",
  "PREPARING",
  "OUT_FOR_DELIVERY",
  "DELIVERED",
];
export function RightPane(props: Props) {
  const {
    user,
    cart,
    busy,
    restaurants,
    matches,
    onAsk,
    selectedOrder: order,
    streamConnected,
    onUpdateQty,
    onClearCart,
    onPreviewOrder,
    onCancelOrder,
    onDismissOrder,
  } = props;
  const [menu, setMenu] = useState(false);
  const [collapsed, setCollapsed] = useState(false);
  const orderId = order?.id;
  const focusOrder = props.focusOrder;
  const [tracking, setTracking] = useState(!!order && !cart.item_count);
  const [lastOrder, setLastOrder] = useState({ orderId, focusOrder });
  useEffect(() => {
    setCollapsed(false);
    if (cart.item_count) setTracking(false);
  }, [cart.cart_hash, cart.item_count]);
  if (lastOrder.orderId !== orderId || lastOrder.focusOrder !== focusOrder) {
    setLastOrder({ orderId, focusOrder });
    setTracking(!!orderId);
    setCollapsed(false);
  }
  const tracker = tracking ? order : null;
  const status = tracker?.status;
  const chosen = tracker ? tracker.restaurant_id : cart.restaurant_id;
  const target = tracker?.status === "CANCELLED" ? null : chosen;
  const eta = tracker ? tracker.eta_mins : cart.eta_mins;
  const active = !!tracker || !!cart.item_count;
  const live =
    !status ||
    streamConnected ||
    status === "DELIVERED" ||
    status === "CANCELLED";
  const isTerminal = status === "DELIVERED" || status === "CANCELLED";
  const label = status
    ? ORDER_STATUS_META[status].label
    : cart.item_count
      ? "Delivery preview"
      : "Exploring " + user.city;
  return (
    <section className="map" aria-label="Delivery city">
      <SceneBoundary
        fallback={
          <div className="simpleMap">
            {restaurants.map((r) => (
              <button key={r.id} disabled={busy} onClick={() => onAsk(r.name)}>
                {r.name}
              </button>
            ))}
          </div>
        }
      >
        <City
          restaurants={restaurants}
          city={user.city}
          matches={matches}
          target={target}
          status={status}
          onAsk={onAsk}
          busy={busy}
        />
      </SceneBoundary>
      <div className="mapStatus">
        <i className={live ? "online" : ""} />
        {label}
        {!status && !!eta && <b>· {eta} min ETA</b>}
      </div>
      <div className={"glass " + (active && !collapsed ? "expanded" : "")}>
        <div className="cartBar">
          <button
            className="cartButton"
            aria-expanded={active && !collapsed}
            onClick={() => (active ? setCollapsed(!collapsed) : setMenu(true))}
          >
            <span>{tracker ? <Bike /> : <ShoppingBag />}</span>
            <div>
              <h3>{tracker ? "Live Tracker" : "Live Cart"}</h3>
              <small>
                {tracker
                  ? tracker.restaurant_name
                  : cart.item_count
                    ? cart.item_count +
                      (cart.item_count === 1 ? " item" : " items")
                    : "No items yet"}
              </small>
            </div>
            {active && (
              <>
                <b>{formatINR(tracker ? tracker.total_inr : cart.total_inr)}</b>
                <ChevronDown />
              </>
            )}
          </button>
          <button className="menuButton" onClick={() => setMenu(true)}>
            <BookOpen />
            Browse Menu
          </button>
        </div>
        {active && !collapsed && (
          <div className="cartBody">
            {tracker ? (
              <div>
                <div className="between">
                  <small>
                    <code>#{tracker.id.slice(0, 8)}</code>
                  </small>
                  <strong>{ORDER_STATUS_META[tracker.status].label}</strong>
                </div>
                {status !== "CANCELLED" && (
                  <ol className="timeline">
                    {stages.map((s, i) => (
                      <li
                        key={s}
                        className={
                          i <= stages.indexOf(tracker.status) ? "done" : ""
                        }
                      >
                        <i />
                        {
                          [
                            "Placed",
                            "Accepted",
                            "Preparing",
                            "On the way",
                            "Delivered",
                          ][i]
                        }
                      </li>
                    ))}
                  </ol>
                )}
                {tracker.items_snapshot.map((i) => (
                  <div key={i.dish_id} className="between">
                    {i.quantity} × {i.name}
                    <b>{formatINR(i.line_total_inr)}</b>
                  </div>
                ))}
                <div className="between">
                  <small>GST {formatINR(tracker.tax_inr)} · Delivery {formatINR(tracker.delivery_fee_inr)}</small>
                  <b>Total {formatINR(tracker.total_inr)}</b>
                </div>
                <div className="row">
                  <button
                    className="secondary"
                    onClick={() => setTracking(false)}
                  >
                    View cart {cart.item_count || ""}
                  </button>
                  {tracker.can_cancel && (
                    <button
                      disabled={busy}
                      onClick={() => onCancelOrder(tracker.id)}
                    >
                      Cancel order
                    </button>
                  )}
                  {isTerminal && (
                    <button
                      className="primary"
                      aria-label="Dismiss finished order tracker"
                      onClick={() => {
                        setTracking(false);
                        setCollapsed(false);
                        onDismissOrder?.();
                      }}
                    >
                      Done
                    </button>
                  )}
                </div>
              </div>
            ) : (
              <>
                <div className="between">
                  <strong>{cart.restaurant_name}</strong>
                  <button
                    aria-label="Clear cart"
                    disabled={busy}
                    onClick={onClearCart}
                  >
                    <Trash2 />
                  </button>
                </div>
                {cart.items.map((i) => (
                  <div key={i.dish_id} className="between item">
                    {i.name}
                    <div className="stepper">
                      <button
                        aria-label={"Remove one " + i.name}
                        disabled={busy}
                        onClick={() => onUpdateQty(i.dish_id, i.quantity - 1)}
                      >
                        <Minus />
                      </button>
                      {i.quantity}
                      <button
                        aria-label={"Add one " + i.name}
                        disabled={busy}
                        onClick={() => onUpdateQty(i.dish_id, i.quantity + 1)}
                      >
                        <Plus />
                      </button>
                    </div>
                    <b>{formatINR(i.line_total_inr)}</b>
                  </div>
                ))}
                {cart.warnings.length ? (
                  cart.warnings.map((w, i) => (
                    <p key={i} className="alert">
                      {w.message}
                    </p>
                  ))
                ) : (
                  <div className="verified">
                    <ShieldCheck />
                    Diet & allergies checked
                  </div>
                )}
                <div className="between">
                  <small>GST & delivery</small>
                  <b>{formatINR(cart.tax_inr + cart.delivery_fee_inr)}</b>
                </div>
                <div className="between">
                  <h3>Total</h3>
                  <b>{formatINR(cart.total_inr)}</b>
                </div>
                <button
                  className="primary"
                  disabled={busy}
                  onClick={onPreviewOrder}
                >
                  Preview order
                </button>
              </>
            )}
          </div>
        )}
        {!tracker && order && (
          <button
            className="trackLink"
            onClick={() => {
              setTracking(true);
              setCollapsed(false);
            }}
          >
            View order · {ORDER_STATUS_META[order.status].label}
          </button>
        )}
      </div>
      {menu && <Menu {...props} close={() => setMenu(false)} />}
    </section>
  );
}
