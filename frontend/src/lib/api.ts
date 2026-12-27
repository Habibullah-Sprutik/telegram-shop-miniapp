import type {
  BuyerProfile,
  CartQuote,
  Category,
  DeliveryMethodType,
  GeocodeSuggestion,
  OrderOut,
  PackagingType,
  ProductDetail,
  ProductListItem,
  PublicSettings,
  RepeatOrderResponse,
  SavedAddress,
  SortOption,
  UserReviewSummary,
} from '../types';
import { getMaxInitData, getTelegramInitData } from './telegram';

function applyMessengerAuthHeaders(headers: Headers): void {
  const tgData = getTelegramInitData();
  if (tgData) {
    headers.set('X-Telegram-Init-Data', tgData);
    return;
  }
  const maxData = getMaxInitData();
  if (maxData) {
    headers.set('X-Max-Init-Data', maxData);
  }
}

async function apiRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);
  if (!headers.has('Content-Type') && init?.body) {
    headers.set('Content-Type', 'application/json');
  }
  applyMessengerAuthHeaders(headers);

  const res = await fetch(path, { ...init, headers });
  if (!res.ok) {
    let message = `Ошибка запроса (${res.status})`;
    try {
      const errBody = (await res.json()) as { detail?: unknown };
      if (typeof errBody.detail === 'string') {
        message = errBody.detail;
      } else if (Array.isArray(errBody.detail) && errBody.detail.length > 0) {
        const first = errBody.detail[0] as { msg?: string };
        if (first?.msg) {
          message = first.msg.replace(/^Value error,\s*/i, '');
        }
      }
    } catch {
      // Оставляем дефолтный текст
    }
    throw new Error(message);
  }
  if (res.status === 204) {
    return undefined as T;
  }
  return (await res.json()) as T;
}

export function fetchCategories(): Promise<Category[]> {
  return apiRequest<Category[]>('/api/categories');
}

export function fetchPublicSettings(): Promise<PublicSettings> {
  return apiRequest<PublicSettings>('/api/settings/public');
}

export function fetchProducts(params: {
  category?: string;
  q?: string;
  inStockOnly?: boolean;
  sort?: SortOption;
}): Promise<ProductListItem[]> {
  const sp = new URLSearchParams();
  if (params.category && params.category !== 'all') sp.set('category', params.category);
  if (params.q && params.q.trim()) sp.set('q', params.q.trim());
  if (params.inStockOnly) sp.set('in_stock_only', 'true');
  if (params.sort) sp.set('sort', params.sort);
  const qs = sp.toString();
  return apiRequest<ProductListItem[]>(`/api/products${qs ? `?${qs}` : ''}`);
}

export function fetchProductDetail(slugOrId: string | number): Promise<ProductDetail> {
  return apiRequest<ProductDetail>(`/api/products/${slugOrId}`);
}

export function fetchCartQuote(payload: {
  items: Array<{ product_id: number; quantity: number; packaging_type: PackagingType }>;
  delivery_method: DeliveryMethodType;
  use_bonuses: boolean;
}): Promise<CartQuote> {
  return apiRequest<CartQuote>('/api/cart/quote', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export function createOrderApi(payload: {
  items: Array<{ product_id: number; quantity: number; packaging_type: PackagingType }>;
  delivery_method: DeliveryMethodType;
  use_bonuses: boolean;
  customer_name: string;
  customer_phone: string;
  delivery_address: string;
  comment: string;
}): Promise<OrderOut> {
  return apiRequest<OrderOut>('/api/orders', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export function syncSavedCartApi(
  items: Array<{ product_id: number; quantity: number; packaging_type: PackagingType }>,
): Promise<{ ok: boolean; items_count: number }> {
  return apiRequest<{ ok: boolean; items_count: number }>('/api/profile/cart', {
    method: 'PUT',
    body: JSON.stringify({ items }),
  });
}

export function confirmDemoPaymentApi(orderNumber: string): Promise<OrderOut> {
  return apiRequest<OrderOut>(`/api/payments/demo/${encodeURIComponent(orderNumber)}/confirm`, {
    method: 'POST',
  });
}

export function fetchOrderByNumberApi(orderNumber: string): Promise<OrderOut> {
  return apiRequest<OrderOut>(`/api/orders/${encodeURIComponent(orderNumber)}`);
}

export function fetchBuyerProfile(): Promise<BuyerProfile> {
  return apiRequest<BuyerProfile>('/api/profile');
}

export function createSavedAddressApi(payload: {
  address_line: string;
  comment: string;
  is_default?: boolean;
}): Promise<SavedAddress> {
  return apiRequest<SavedAddress>('/api/profile/addresses', {
    method: 'POST',
    body: JSON.stringify({ is_default: true, ...payload }),
  });
}

export function deleteSavedAddressApi(addressId: number): Promise<void> {
  return apiRequest<void>(`/api/profile/addresses/${addressId}`, {
    method: 'DELETE',
  });
}

export function repeatOrderApi(orderNumber: string): Promise<RepeatOrderResponse> {
  return apiRequest<RepeatOrderResponse>(
    `/api/profile/orders/${encodeURIComponent(orderNumber)}/repeat`,
    { method: 'POST' },
  );
}

export function cancelUnpaidOrderApi(orderNumber: string): Promise<OrderOut> {
  return apiRequest<OrderOut>(
    `/api/profile/orders/${encodeURIComponent(orderNumber)}/cancel`,
    { method: 'POST' },
  );
}

export function updateOrderContactApi(
  orderNumber: string,
  payload: {
    customer_name: string;
    customer_phone: string;
    delivery_address: string;
    comment: string;
  },
): Promise<OrderOut> {
  return apiRequest<OrderOut>(
    `/api/profile/orders/${encodeURIComponent(orderNumber)}/contact`,
    {
      method: 'PATCH',
      body: JSON.stringify(payload),
    },
  );
}

export async function uploadReviewPhotoApi(file: File): Promise<string> {
  const form = new FormData();
  form.append('file', file);
  const headers = new Headers();
  applyMessengerAuthHeaders(headers);

  const res = await fetch('/api/profile/reviews/upload-photo', {
    method: 'POST',
    headers,
    body: form,
  });
  if (!res.ok) {
    let msg = 'Не удалось загрузить фото';
    try {
      const data = (await res.json()) as { detail?: string };
      if (data.detail) msg = data.detail;
    } catch {
      // ignore
    }
    throw new Error(msg);
  }
  const body = (await res.json()) as { photo_url: string };
  return body.photo_url;
}

export function fetchGeocodeSearch(q: string): Promise<GeocodeSuggestion[]> {
  return apiRequest<GeocodeSuggestion[]>(`/api/geocode/search?q=${encodeURIComponent(q)}`);
}

export function fetchGeocodeReverse(lat: number, lon: number): Promise<GeocodeSuggestion> {
  return apiRequest<GeocodeSuggestion>(`/api/geocode/reverse?lat=${lat}&lon=${lon}`);
}

export function submitReviewApi(payload: {
  order_id: number;
  product_id: number;
  rating: number;
  text: string;
  photo_url?: string | null;
  photo_urls?: string[];
  show_username?: boolean;
}): Promise<UserReviewSummary> {
  return apiRequest<UserReviewSummary>('/api/profile/reviews', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}
