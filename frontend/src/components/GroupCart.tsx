"use client";

import { useEffect, useRef, useState } from "react";
import { Copy, Minus, Plus, Users } from "lucide-react";
import { apiRequest, ApiError } from "@/lib/api";
import { formatINR as money } from "@/lib/format";
import type { UserProfile, RestaurantSummary, CartResponse } from "@/lib/types";
import { Sheet } from "./TopBar";

type Line = { id: string; name: string; qty: number; amount: number };
type Room = {
  status: "open"; host: boolean; code: string; version: number; name: string;
  city: string; budget: number; fee: number; tax: number; total: number;
  members: {alias: string; host: boolean; mine: boolean; share: number; items: Line[]}[];
  menu: {id: string; name: string; price: number; spice: string; diet: string; allergens: string[]}[];
};
type Result = Room | {status: "closed" | "left"} | {status: "transferred"; cart?: CartResponse};
type Props = { token: string; user: UserProfile; restaurants: RestaurantSummary[];
  close: () => void; transfer: (cart: CartResponse) => void };

export function inviteCode() {
  if (typeof window === "undefined") return "";
  return /^#group=([a-zA-Z0-9_-]{32})$/.exec(location.hash)?.[1] ?? "";
}

export function GroupCart({user, token, restaurants, close, transfer}: Props) {
  const key = "twiggy-group-" + user.id;
  const [code, setCode] = useState(() => inviteCode() || sessionStorage.getItem(key) || "");
  const [room, setRoom] = useState<Room | null>(null);
  const [alias, setAlias] = useState("");
  const [budget, setBudget] = useState(String(user.default_budget));
  const [venue, setVenue] = useState("");
  const [query, setQuery] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [checking, setChecking] = useState(Boolean(code));
  const [copied, setCopied] = useState(false);
  const [review, setReview] = useState<number | null>(null);
  const mounted = useRef(true);
  const sequence = useRef(0);
  const link = code ? location.origin + location.pathname + "#group=" + code : "";
  const mine = room?.members.find(m => m.mine);
  const selected = venue || restaurants[0]?.id;

  function forget() {
    sequence.current++;
    sessionStorage.removeItem(key);
    if (inviteCode()) history.replaceState(null, "", location.pathname + location.search);
    setRoom(null); setCode(""); setReview(null); setCopied(false); setChecking(false);
    setQuery(""); setError("");
  }
  function finish(status: string) {
    forget();
    setNotice(status === "transferred" ? "Sent to the host for confirmation. The order is not placed yet." :
      status === "closed" ? "The group is closed." : "You left the group.");
  }
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  const joined = !!room;
  useEffect(() => {
    if (!code || busy) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      const request = ++sequence.current;
      try {
        const data = await apiRequest<Result>("/api/groups/action", {
          method: "POST", body: JSON.stringify({code, action: "view"}), signal: AbortSignal.timeout(10000)
        }, token);
        if (!active || request !== sequence.current) return;
        if (data.status !== "open") { finish(data.status); return; }
        setRoom(data);
        setNotice("");
      } catch (err) {
        if (!active || request !== sequence.current) return;
        if (err instanceof ApiError && err.status === 410) { forget(); setError(err.message); return; }
        if (!(err instanceof ApiError && err.status === 403))
          setNotice(err instanceof Error ? err.message : "Reconnecting…");
      } finally {
        if (active && request === sequence.current) {
          setChecking(false);
          if (joined) timer = setTimeout(poll, 4000);
        }
      }
    }
    void poll();
    return () => { active = false; clearTimeout(timer); };
    // Changing the room, user or write state invalidates the in-flight read.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [code, token, busy, joined]);

  async function run(action: string, extra = {}) {
    if (busy) return;
    sequence.current++;
    setBusy(true); setError(""); setNotice("");
    try {
      const create = action === "create";
      const data = await apiRequest<Result>(create ? "/api/groups" : "/api/groups/action", {
        method: "POST", signal: AbortSignal.timeout(20000),
        body: JSON.stringify(create ? {restaurant: selected, budget: Number(budget), alias}
          : {action, code, version: room?.version, ...extra}),
      }, token);
      if (!mounted.current) return;
      if (data.status === "transferred" && data.cart) {
        forget(); transfer(data.cart); return;
      }
      if (data.status !== "open") { finish(data.status); return; }
      setRoom(data); setCode(data.code); setReview(null);
      sessionStorage.setItem(key, data.code);
      if (inviteCode()) history.replaceState(null, "", location.pathname + location.search);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not update the group.");
      setReview(null);
    } finally { setBusy(false); }
  }
  return <Sheet title="Group order" kind="groupSheet" close={() => { if (!busy) close(); }}>
    {notice && <p role="status">{notice}</p>}
    {error && <p role="alert">{error}</p>}
    {checking ? <p>Opening group…</p> : !room ? <>
      <div className="groupIntro"><Users size={22}/><strong>{code ? "Join your friends" : "One restaurant, one delivery"}</strong></div>
      <p>Shared dishes must fit everyone’s diet and listed allergies. The host pays and confirms. Your nickname and picks are visible to the group.</p>
      <label>Nickname<input placeholder="e.g. Aditi" maxLength={24} value={alias} onChange={e=>setAlias(e.target.value)}/></label>
      {!code && <>
        <label>Restaurant in {user.city}<select value={selected || ""} onChange={e=>setVenue(e.target.value)}>
          {restaurants.map(r=><option key={r.id} value={r.id}>{r.name} · ★ {r.rating}</option>)}
        </select></label>
        <label>Total budget including fees (₹)<input type="number" min="1" max={user.default_budget} value={budget} onChange={e=>setBudget(e.target.value)}/></label>
        <small>Host cap {money(user.default_budget)} · Invite up to 11 friends for 2 hours.</small>
      </>}
      <button className="primary" disabled={busy || !alias.trim() || (!code && (!selected || +budget < 1 || +budget > user.default_budget))}
        onClick={()=>void (code ? run("join", {alias}) : run("create"))}>{code ? "Join group" : "Create group"}</button>
      {code && <button className="secondary" onClick={forget}>Dismiss invite</button>}
    </> : <>
      <div className="groupIntro"><Users size={20}/><strong>{room.name}</strong><small>{room.city}</small></div>
      {room.host && <div className="invite">
        <input aria-label="Invite link" readOnly value={link} onFocus={e=>e.target.select()}/>
        <button className="secondary" onClick={async()=>{
          try {await navigator.clipboard.writeText(link); setCopied(true);}
          catch {setError("Select the invite link and copy it manually.");}
        }}><Copy size={15}/>{copied ? "Copied" : "Copy link"}</button>
      </div>}
      <div className="groupBill">
        <div className="between"><strong>{room.members.length} joined</strong><small>Updates every 4s</small></div>
        {room.members.map(m=><div key={m.alias} className="groupMember">
          <div className="between"><b>{m.alias}{m.mine && " (you)"}{m.host && " · Host"}</b><b>{money(m.share)}</b></div>
          <small>{m.items.map(i=>i.qty+" × "+i.name).join(", ") || "Choosing…"}</small>
        </div>)}
        <small>Shares include GST {money(room.tax)} and delivery {money(room.fee)}. Settle with the host.</small>
        <div className="between"><b>Total {money(room.total)}</b><span>Cap {money(room.budget)}</span></div>
        {room.host && room.total > 0 && <>
          {review === room.version ? <><p>This closes group edits and moves all picks to your empty cart. Review the receipt in chat before ordering.</p>
          <button disabled={busy} className="primary" onClick={()=>void run("checkout",{total:room.total})}>Move to cart · {money(room.total)}</button></> :
          <button className="primary" disabled={busy} onClick={()=>setReview(room.version)}>Review group cart</button>}
        </>}
      </div>
      <div className="between"><b>Choose your items</b><small>{room.menu.length} shared options</small></div>
      <input type="search" placeholder="Find a dish" value={query} onChange={e=>setQuery(e.target.value)}/>
      {room.menu.filter(d=>d.name.toLowerCase().includes(query.toLowerCase())).map(d=>{
        const qty = mine?.items.find(i=>i.id===d.id)?.qty || 0;
        return <div className="groupDish" key={d.id}>
          <div><b>{d.name}</b><small>{money(d.price)} · {d.diet} · {d.spice.replace("_"," ")}</small>
          {d.allergens.length>0 && <small>Contains {d.allergens.join(", ")}</small>}</div>
          <div className="stepper">
            {qty>0 && <><button aria-label={"Remove "+d.name} disabled={busy} onClick={()=>void run("set",{dish:d.id,quantity:qty-1})}><Minus size={15}/></button>{qty}</>}
            <button aria-label={"Add "+d.name} disabled={busy || qty>=50} onClick={()=>void run("set",{dish:d.id,quantity:qty+1})}><Plus size={15}/></button>
          </div>
        </div>;
      })}
      <button className="secondary" disabled={busy} onClick={()=>{
        if (confirm(room.host ? "Close this draft for everyone?" : "Leave and remove your picks?")) void run(room.host?"close":"leave");
      }}>{room.host?"Close group":"Leave group"}</button>
    </>}
  </Sheet>;
}
