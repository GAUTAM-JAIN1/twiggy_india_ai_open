import type { DietType, OrderStatus } from "./types";

const inrFormatter = new Intl.NumberFormat("en-IN", {
  style: "currency",
  currency: "INR",
  maximumFractionDigits: 0,
});

export function formatINR(amount: number): string {
  return inrFormatter.format(amount);
}

export function formatShortId(id: string, len = 8): string {
  return id.length > len ? id.slice(0, len).toUpperCase() : id.toUpperCase();
}

export function formatTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "--:--";
  return date.toLocaleTimeString("en-IN", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
}

export function formatRelativeCountdown(expiresIso: string, nowMs: number): string {
  const diffSec = Math.max(0, Math.floor((new Date(expiresIso).getTime() - nowMs) / 1000));
  const m = Math.floor(diffSec / 60);
  const s = diffSec % 60;
  return `${m}:${String(s).padStart(2, "0")}`;
}

export const DIET_META: Record<
  DietType,
  { label: string; shortLabel: string; dot: string; badge: string }
> = {
  jain: {
    label: "Jain",
    shortLabel: "JAIN",
    dot: "bg-[#10B981]",
    badge: "bg-[#10B981]/12 text-[#10B981] border-[#10B981]/30",
  },
  veg: {
    label: "Pure Veg",
    shortLabel: "VEG",
    dot: "bg-[#10B981]",
    badge: "bg-[#10B981]/12 text-[#10B981] border-[#10B981]/30",
  },
  eggetarian: {
    label: "Eggetarian",
    shortLabel: "EGG",
    dot: "bg-[#F59E0B]",
    badge: "bg-[#F59E0B]/12 text-[#F59E0B] border-[#F59E0B]/30",
  },
  nonveg: {
    label: "Non-Veg",
    shortLabel: "NON-VEG",
    dot: "bg-[#EF4444]",
    badge: "bg-[#EF4444]/12 text-[#EF4444] border-[#EF4444]/30",
  },
};

export const ORDER_STATUS_META: Record<
  OrderStatus,
  { label: string; classes: string; dot: string }
> = {
  PLACED: {
    label: "PLACED",
    classes: "bg-[#F97316]/12 text-[#F97316] border-[#F97316]/30",
    dot: "bg-[#F97316]",
  },
  ACCEPTED: {
    label: "ACCEPTED",
    classes: "bg-[#F59E0B]/12 text-[#F59E0B] border-[#F59E0B]/30",
    dot: "bg-[#F59E0B]",
  },
  PREPARING: {
    label: "PREPARING",
    classes: "bg-[#F59E0B]/15 text-[#FBBF24] border-[#F59E0B]/35",
    dot: "bg-[#FBBF24]",
  },
  OUT_FOR_DELIVERY: {
    label: "OUT FOR DELIVERY",
    classes: "bg-[#38BDF8]/12 text-[#38BDF8] border-[#38BDF8]/30",
    dot: "bg-[#38BDF8]",
  },
  DELIVERED: {
    label: "DELIVERED",
    classes: "bg-[#10B981]/12 text-[#10B981] border-[#10B981]/30",
    dot: "bg-[#10B981]",
  },
  CANCELLED: {
    label: "CANCELLED",
    classes: "bg-[#EF4444]/12 text-[#EF4444] border-[#EF4444]/30",
    dot: "bg-[#EF4444]",
  },
};

export const ALLERGEN_OPTIONS = [
  "peanuts",
  "tree_nuts",
  "dairy",
  "gluten",
  "soy",
  "shellfish",
  "eggs",
  "sesame",
] as const;

export const CITY_OPTIONS = [
  "Bengaluru",
  "Delhi",
  "Mumbai",
  "Hyderabad",
  "Pune",
  "Chennai",
] as const;

export const GUARDRAIL_ERROR_CODES = new Set([
  "GUARDRAIL_OUTSIDE_DELIVERY_CITY",
  "GUARDRAIL_DIET_VIOLATION",
  "GUARDRAIL_ALLERGEN_VIOLATION",
  "GUARDRAIL_BUDGET_EXCEEDED",
  "GUARDRAIL_HIGH_VALUE_CONFIRMATION_REQUIRED",
  "DIET_VIOLATION",
  "ALLERGEN_CONFLICT",
  "RESTAURANT_CLOSED",
  "DISH_UNAVAILABLE",
  "DIFFERENT_RESTAURANT_CART",
  "HIGH_VALUE_ORDER",
  "BUDGET_EXCEEDED",
  "CART_HASH_MISMATCH",
  "CONFIRMATION_EXPIRED",
  "CONFIRMATION_ALREADY_USED",
  "CONFIRMATION_OWNERSHIP_MISMATCH",
  "MISSING_CONFIRMATION_ID",
  "INVALID_CONFIRMATION_ID",
  "PROMPT_INJECTION_DETECTED",
  "CANCEL_NOT_ALLOWED",
]);
