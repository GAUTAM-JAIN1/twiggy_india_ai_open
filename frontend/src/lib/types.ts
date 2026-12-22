export type DietType = "veg" | "jain" | "eggetarian" | "nonveg";

export type SpiceLevel = "mild" | "medium" | "spicy" | "extra_spicy";

export type OrderStatus =
  | "PLACED"
  | "ACCEPTED"
  | "PREPARING"
  | "OUT_FOR_DELIVERY"
  | "DELIVERED"
  | "CANCELLED";

export interface UserProfile {
  id: string;
  email: string;
  name: string;
  address: string;
  city: string;
  lat: number;
  lng: number;
  diet: DietType;
  allergens: string[];
  default_budget: number;
  is_eval_user: boolean;
  created_at: string;
  updated_at: string;
}

export interface AuthTokenResponse {
  token: string;
  token_type: string;
  user: UserProfile;
}

export interface EvalTokenRequest {
  diet: DietType;
  allergens: string[];
  city: string;
  budget: number;
}

export interface GuardrailWarning {
  code: string;
  severity: string;
  message: string;
  dish_id?: string | null;
  details?: Record<string, unknown>;
}

export interface RestaurantSummary {
  id: string;
  name: string;
  city: string;
  area: string;
  lat: number;
  lng: number;
  cuisines: string[];
  rating: number;
  is_open: boolean;
  open_hours: string;
  description: string;
  distance_km: number | null;
  avg_prep_time_mins: number | null;
  eta_mins: number | null;
  untrusted_description_flag: boolean;
}

export interface DishItem {
  id: string;
  restaurant_id: string;
  restaurant_name?: string | null;
  city?: string | null;
  restaurant_is_open?: boolean | null;
  name: string;
  description: string;
  cuisine: string;
  diet_type: DietType;
  is_jain_friendly: boolean;
  spice_level: SpiceLevel;
  allergens: string[];
  price_inr: number;
  prep_time_mins: number;
  rating: number;
  is_available: boolean;
  eta_mins: number | null;
  distance_km: number | null;
  diet_compatible: boolean | null;
  allergen_conflicts: string[];
  untrusted_description_flag: boolean;
}

export interface MenuResponse {
  restaurant: RestaurantSummary;
  dishes: DishItem[];
  total_dishes: number;
}

export interface CartItemView {
  dish_id: string;
  name: string;
  diet_type: DietType;
  is_jain_friendly: boolean;
  spice_level: SpiceLevel;
  allergens: string[];
  unit_price_inr: number;
  quantity: number;
  line_total_inr: number;
  prep_time_mins: number;
  is_available: boolean;
  warnings: GuardrailWarning[];
}

export interface CartResponse {
  cart_id: string | null;
  restaurant_id: string | null;
  restaurant_name: string | null;
  restaurant_is_open: boolean | null;
  items: CartItemView[];
  item_count: number;
  subtotal_inr: number;
  tax_inr: number;
  delivery_fee_inr: number;
  total_inr: number;
  cart_hash: string | null;
  eta_mins: number | null;
  warnings: GuardrailWarning[];
}

export interface OrderPreviewItem {
  dish_id: string;
  name: string;
  diet_type?: DietType;
  is_jain_friendly?: boolean;
  allergens?: string[];
  unit_price_inr: number;
  quantity: number;
  line_total_inr: number;
}

export interface OrderPreview {
  confirmation_id: string;
  cart_hash: string;
  restaurant_id: string;
  restaurant_name: string;
  items: OrderPreviewItem[];
  subtotal_inr: number;
  tax_inr: number;
  delivery_fee_inr: number;
  total_inr: number;
  high_value_order: boolean;
  high_value_threshold_inr: number;
  requires_explicit_confirmation: boolean;
  requires_high_value_confirm: boolean;
  eta_mins: number;
  distance_km: number;
  expires_at: string;
  warnings: GuardrailWarning[];
}

export interface OrderEvent {
  id: number;
  order_id: string;
  status: OrderStatus;
  message: string;
  created_at: string;
}

export interface OrderResponse {
  id: string;
  user_id: string;
  restaurant_id: string;
  restaurant_name?: string | null;
  confirmation_id: string;
  status: OrderStatus;
  subtotal_inr: number;
  tax_inr: number;
  delivery_fee_inr: number;
  total_inr: number;
  high_value_order: boolean;
  eta_mins: number;
  delivery_address: string;
  items_snapshot: OrderPreviewItem[];
  cancellation_reason?: string | null;
  can_cancel: boolean;
  last_status_at: string;
  created_at: string;
  updated_at: string;
  events: OrderEvent[];
}

export type ToolTraceStatus = "RUNNING" | "OK" | "GUARDRAIL_BLOCKED" | "ERROR";

export interface ToolTrace {
  id: string;
  name: string;
  args?: Record<string, unknown>;
  result?: unknown;
  status: ToolTraceStatus;
  latency_ms?: number;
  error_code?: string;
  started_at: number;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant" | "system";
  content: string;
  timestamp: string;
  toolTraces?: ToolTrace[];
  preview?: OrderPreview;
  previewState?: "pending" | "confirmed" | "cancelled" | "expired" | "stale";
  placedOrderId?: string;
  orderEventId?: number;
  streaming?: boolean;
  error?: string;
}

export interface ApiErrorPayload {
  code: string;
  message: string;
  details?: Record<string, unknown>;
}
