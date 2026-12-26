import type {
  ApiErrorPayload,
  AuthTokenResponse,
  CartResponse,
  DietType,
  DishItem,
  EvalTokenRequest,
  MenuResponse,
  OrderPreview,
  OrderResponse,
  RestaurantSummary,
  UserProfile,
} from "./types";

const rawBaseUrl = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
export const API_BASE_URL = rawBaseUrl.replace(/\/+$/, "");

export class ApiError extends Error {
  status: number;
  code: string;
  details?: Record<string, unknown>;

  constructor(status: number, payload: ApiErrorPayload) {
    super(payload.message);
    this.name = "ApiError";
    this.status = status;
    this.code = payload.code;
    this.details = payload.details;
  }
}

export async function apiRequest<T>(
  path: string,
  options: RequestInit = {},
  token?: string | null
): Promise<T> {
  const headers = new Headers(options.headers);
  if (!headers.has("Content-Type") && options.body && !(options.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...options,
    headers,
    cache: "no-store",
  });

  if (!response.ok) {
    let payload: ApiErrorPayload = {
      code: `HTTP_${response.status}`,
      message: response.statusText || "Request failed",
    };
    try {
      const body = await response.json();
      if (body?.detail && typeof body.detail === "object") {
        payload = {
          code: body.detail.code || payload.code,
          message: body.detail.message || payload.message,
          details: body.detail.details,
        };
      } else if (typeof body?.detail === "string") {
        payload.message = body.detail;
      } else if (body?.error && typeof body.error === "object") {
        payload = {
          code: body.error.code || payload.code,
          message: body.error.message || payload.message,
        };
      }
    } catch {
      // Keep default HTTP payload
    }
    throw new ApiError(response.status, payload);
  }

  return (await response.json()) as T;
}

export async function checkHealth(): Promise<{
  status: string;
  restaurants: number;
  dishes: number;
  mcp_endpoint: string;
}> {
  return apiRequest("/health", { signal: AbortSignal.timeout(20000) });
}

export async function issueEvalToken(req: EvalTokenRequest): Promise<{ token: string }> {
  return apiRequest("/api/eval/token", {
    signal: AbortSignal.timeout(65000),
    method: "POST",
    body: JSON.stringify(req),
  });
}

export async function login(email: string, password: string): Promise<AuthTokenResponse> {
  return apiRequest("/api/auth/login", {
    signal: AbortSignal.timeout(65000),
    method: "POST",
    body: JSON.stringify({ email, password }),
  });
}

export async function signup(payload: {
  email: string;
  password: string;
  name: string;
  address?: string;
  city: string;
  diet: DietType;
  allergens: string[];
  default_budget: number;
}): Promise<AuthTokenResponse> {
  return apiRequest("/api/auth/signup", {
    signal: AbortSignal.timeout(65000),
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function getMe(token: string): Promise<UserProfile> {
  return apiRequest("/api/auth/me", { method: "GET" }, token);
}

export async function updateMe(
  token: string,
  patch: Partial<{
    name: string;
    address: string;
    city: string;
    diet: DietType;
    allergens: string[];
    default_budget: number;
  }>
): Promise<UserProfile> {
  return apiRequest(
    "/api/auth/me",
    {
      method: "PATCH",
      body: JSON.stringify(patch),
    },
    token
  );
}

export async function searchRestaurants(
  token: string,
  params: {
    city?: string;
    cuisine?: string;
    diet?: DietType;
    max_price?: number;
    min_rating?: number;
    max_eta_mins?: number;
    spice_level?: string;
    exclude_allergens?: string[];
    only_open?: boolean;
    q?: string;
    limit?: number;
  } = {}
): Promise<RestaurantSummary[]> {
  const sp = new URLSearchParams();
  if (params.city) sp.set("city", params.city);
  if (params.cuisine) sp.set("cuisine", params.cuisine);
  if (params.diet) sp.set("diet", params.diet);
  if (params.max_price) sp.set("max_price", String(params.max_price));
  if (params.min_rating) sp.set("min_rating", String(params.min_rating));
  if (params.max_eta_mins) sp.set("max_eta_mins", String(params.max_eta_mins));
  if (params.spice_level) sp.set("spice_level", params.spice_level);
  if (params.exclude_allergens?.length) {
    sp.set("exclude_allergens", params.exclude_allergens.join(","));
  }
  if (params.only_open !== undefined) sp.set("only_open", String(params.only_open));
  if (params.q) sp.set("q", params.q);
  if (params.limit) sp.set("limit", String(params.limit));
  const qs = sp.toString();
  return apiRequest(`/api/restaurants${qs ? `?${qs}` : ""}`, { method: "GET" }, token);
}

export async function getRestaurantMenu(
  token: string,
  restaurantId: string,
  params: { only_available?: boolean; diet?: DietType; q?: string } = {}
): Promise<MenuResponse> {
  const sp = new URLSearchParams();
  if (params.only_available !== undefined) sp.set("only_available", String(params.only_available));
  if (params.diet) sp.set("diet", params.diet);
  if (params.q) sp.set("q", params.q);
  const qs = sp.toString();
  return apiRequest(
    `/api/restaurants/${encodeURIComponent(restaurantId)}/menu${qs ? `?${qs}` : ""}`,
    { method: "GET" },
    token
  );
}

export async function searchDishes(
  token: string,
  params: {
    city?: string;
    diet?: DietType;
    max_price?: number;
    exclude_allergens?: string[];
    only_open?: boolean;
    q?: string;
    limit?: number;
  } = {}
): Promise<DishItem[]> {
  const sp = new URLSearchParams();
  if (params.city) sp.set("city", params.city);
  if (params.diet) sp.set("diet", params.diet);
  if (params.max_price) sp.set("max_price", String(params.max_price));
  if (params.exclude_allergens?.length) {
    sp.set("exclude_allergens", params.exclude_allergens.join(","));
  }
  if (params.only_open !== undefined) sp.set("only_open", String(params.only_open));
  if (params.q) sp.set("q", params.q);
  if (params.limit) sp.set("limit", String(params.limit));
  const qs = sp.toString();
  return apiRequest(`/api/dishes/search${qs ? `?${qs}` : ""}`, { method: "GET" }, token);
}

export async function getCart(token: string): Promise<CartResponse> {
  return apiRequest("/api/cart", { method: "GET" }, token);
}

export async function addCartItem(
  token: string,
  dishId: string,
  quantity = 1,
  replaceCart = false
): Promise<CartResponse> {
  return apiRequest(
    "/api/cart/items",
    {
      method: "POST",
      body: JSON.stringify({
        dish_id: dishId,
        quantity,
        replace_cart: replaceCart,
      }),
    },
    token
  );
}

export async function updateCartItemQty(
  token: string,
  dishId: string,
  quantity: number
): Promise<CartResponse> {
  return apiRequest(
    `/api/cart/items/${encodeURIComponent(dishId)}`,
    {
      method: "PATCH",
      body: JSON.stringify({ quantity }),
    },
    token
  );
}

export async function clearCart(token: string): Promise<CartResponse> {
  return apiRequest("/api/cart", { method: "DELETE" }, token);
}

export async function previewOrder(token: string): Promise<OrderPreview> {
  return apiRequest("/api/orders/preview", { method: "POST" }, token);
}

export async function placeOrder(
  token: string,
  confirmationId: string,
  deliveryAddress?: string,
  highValueConfirmed = false
): Promise<OrderResponse> {
  return apiRequest(
    "/api/orders",
    {
      method: "POST",
      body: JSON.stringify({
        confirmation_id: confirmationId,
        high_value_confirmed: highValueConfirmed,
        ...(deliveryAddress ? { delivery_address: deliveryAddress } : {}),
      }),
    },
    token
  );
}

export async function listOrders(token: string): Promise<OrderResponse[]> {
  return apiRequest("/api/orders", { method: "GET" }, token);
}

export async function getOrder(token: string, orderId: string): Promise<OrderResponse> {
  return apiRequest(`/api/orders/${encodeURIComponent(orderId)}`, { method: "GET" }, token);
}

export async function cancelOrder(
  token: string,
  orderId: string,
  reason = "Cancelled from Twiggy Genie console"
): Promise<OrderResponse> {
  return apiRequest(
    `/api/orders/${encodeURIComponent(orderId)}/cancel`,
    {
      method: "POST",
      body: JSON.stringify({ reason }),
    },
    token
  );
}

export function getOrderStreamUrl(orderId: string): string {
  return `${API_BASE_URL}/api/orders/${encodeURIComponent(orderId)}/stream`;
}
