"use client";
import { useEffect, useState } from "react";
import { apiRequest } from "@/lib/api";
import type { DishItem } from "@/lib/types";
import { formatINR } from "@/lib/format";

type Pick = {dish: DishItem; label: string; temperature: number | null; total: number};

export function CityPick({token, busy, add}: {token: string; busy: boolean; add: (dish: DishItem) => void}) {
  const [pick, setPick] = useState<Pick | null>(null);
  useEffect(()=>{
    const c = new AbortController();
    apiRequest<Pick | null>("/api/pick", {signal:c.signal}, token)
      .then(setPick).catch(()=>setPick(null));
    return ()=>c.abort();
  },[token]);
  if (!pick) return null;
  return <div className="cityPick">
    <div><small>{pick.label} pick {pick.temperature !== null && <> · {pick.temperature}°C · <a href="https://open-meteo.com/" target="_blank" rel="noreferrer">Open-Meteo</a></>}</small>
      <strong>{pick.dish.name}</strong><small>{pick.dish.restaurant_name} · {pick.dish.eta_mins} min · incl. fees</small>
    </div>
    <button disabled={busy} onClick={()=>add(pick.dish)}>+ {formatINR(pick.total)}</button>
  </div>;
}
