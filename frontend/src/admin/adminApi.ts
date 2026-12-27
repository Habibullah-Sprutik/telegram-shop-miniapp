import type { OrderOut, ProductListItem, PublicSettings } from '../types';

export interface AdminCategory {
  id: number;
  slug: string;
  name: string;
  sort_order: number;
  is_active: boolean;
}

export interface AdminProduct extends ProductListItem {
  description: string;
  composition: string;
  shelf_life: string;
  is_active: boolean;
}

export interface AdminReview {
  id: number;
  order_id: number;
  order_number: string;
  product_id: number;
  product_name: string;
  author_name: string;
  author_username?: string | null;
  author_platform?: string;
  rating: number;
  text: string;
  photo_url: string | null;
  photo_urls?: string[];
  status: string;
  created_at: string;
}

export interface AdminShopSettings extends PublicSettings {
  payment_mode: 'demo' | 'tbank_test' | 'tbank_live';
  tbank_send_receipt: boolean;
  tbank_taxation: 'osn' | 'usn_income' | 'usn_income_outcome' | 'patent' | 'envd' | 'esn';
  tbank_vat: 'none' | 'vat0' | 'vat5' | 'vat7' | 'vat10' | 'vat20' | 'vat22';
  reviews_channel_id: string;
  support_forum_chat_id: string;
  tbank_keys_configured: boolean;
}

export interface AdminStats {
  paid_orders_count: number;
  active_orders_count: number;
  awaiting_ozon_quote_count?: number;
  total_revenue_rub: number;
  today_revenue_rub: number;
  total_charity_rub: number;
  pending_reviews_count: number;
  low_stock_products: AdminProduct[];
  top_products: Array<{
    product_id: number;
    product_name: string;
    orders_count: number;
    revenue_rub: number;
  }>;
}

export interface AdminSavedCartLine {
  product_id: number;
  product_name: string;
  unit_type: string;
  quantity: number;
  packaging_type: string;
  line_total_rub: number;
}

export interface AdminSavedCartUser {
  user_id: number;
  platform: string;
  tg_id: number;
  max_user_id?: number | null;
  first_name: string;
  username?: string | null;
  phone?: string | null;
  cart_total_rub: number;
  cart_weight_grams: number;
  cart_updated_at?: string | null;
  last_seen_at?: string | null;
  items: AdminSavedCartLine[];
}

export interface AdminRecentUser {
  user_id: number;
  platform: string;
  tg_id: number;
  max_user_id?: number | null;
  first_name: string;
  username?: string | null;
  phone?: string | null;
  bonus_balance_rub: number;
  paid_orders_count: number;
  total_spent_rub?: number;
  purchased_summary?: string;
  last_seen_at?: string | null;
  created_at: string;
}

export interface AdminAudience {
  total_users: number;
  telegram_users: number;
  max_users: number;
  active_24h: number;
  active_7d: number;
  saved_carts_count: number;
  saved_carts_total_rub: number;
  saved_carts: AdminSavedCartUser[];
  recent_users: AdminRecentUser[];
}

export interface AdminLoginResponse {
  access_token: string;
  requires_2fa?: boolean;
  challenge_id?: string;
}

const ADMIN_TOKEN_KEY = 'orexa_admin_jwt';

export function getStoredAdminToken(): string {
  return localStorage.getItem(ADMIN_TOKEN_KEY) ?? '';
}

export function setStoredAdminToken(token: string): void {
  if (token) {
    localStorage.setItem(ADMIN_TOKEN_KEY, token);
  } else {
    localStorage.removeItem(ADMIN_TOKEN_KEY);
  }
}

async function adminReq<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);
  const token = getStoredAdminToken();
  if (token) headers.set('Authorization', `Bearer ${token}`);
  if (!headers.has('Content-Type') && init?.body && !(init.body instanceof FormData)) {
    headers.set('Content-Type', 'application/json');
  }

  const res = await fetch(path, { ...init, headers });
  if (!res.ok) {
    if (
      res.status === 401 &&
      !path.startsWith('/api/admin/auth/')
    ) {
      setStoredAdminToken('');
    }
    let msg = `Ошибка (${res.status})`;
    try {
      const data = (await res.json()) as { detail?: unknown };
      if (typeof data.detail === 'string') {
        msg = data.detail;
      } else if (Array.isArray(data.detail) && data.detail.length > 0) {
        const first = data.detail[0] as { msg?: string };
        if (first?.msg) {
          msg = first.msg.replace(/^Value error,\s*/i, '');
        }
      }
    } catch {
      // ignore
    }
    throw new Error(msg);
  }
  if (res.status === 204) {
    return undefined as T;
  }
  return (await res.json()) as T;
}

export function adminLoginPassword(login: string, password: string): Promise<AdminLoginResponse> {
  return adminReq('/api/admin/auth/login', {
    method: 'POST',
    body: JSON.stringify({ login, password }),
  });
}

export function adminVerify2FA(challengeId: string, code: string): Promise<AdminLoginResponse> {
  return adminReq('/api/admin/auth/verify-2fa', {
    method: 'POST',
    body: JSON.stringify({ challenge_id: challengeId, code }),
  });
}

export function adminPoll2FA(
  challengeId: string,
): Promise<{ status: 'pending' | 'approved'; access_token: string }> {
  const sp = new URLSearchParams({ challenge_id: challengeId });
  return adminReq(`/api/admin/auth/poll-2fa?${sp.toString()}`);
}

export function adminLoginMagicLink(magicToken: string): Promise<AdminLoginResponse> {
  return adminReq('/api/admin/auth/magic', {
    method: 'POST',
    body: JSON.stringify({ magic_token: magicToken }),
  });
}

export function adminLoginTelegram(initData: string): Promise<{ access_token: string }> {
  return adminReq('/api/admin/auth/telegram', {
    method: 'POST',
    body: JSON.stringify({ init_data: initData }),
  });
}

export function adminCheckSession(): Promise<{ ok: boolean; sub: string }> {
  return adminReq('/api/admin/auth/me');
}

export function fetchAdminStats(): Promise<AdminStats> {
  return adminReq('/api/admin/stats');
}

export function fetchAdminOrders(statusFilter: string, q: string): Promise<OrderOut[]> {
  const sp = new URLSearchParams({ status_filter: statusFilter });
  if (q.trim()) sp.set('q', q.trim());
  return adminReq(`/api/admin/orders?${sp.toString()}`);
}

export function patchAdminOrderStatus(orderNumber: string, orderStatus: string): Promise<OrderOut> {
  return adminReq(`/api/admin/orders/${encodeURIComponent(orderNumber)}/status`, {
    method: 'PATCH',
    body: JSON.stringify({ order_status: orderStatus }),
  });
}

export function issueAdminOzonQuote(orderNumber: string, deliveryFeeRub: number): Promise<OrderOut> {
  return adminReq(`/api/admin/orders/${encodeURIComponent(orderNumber)}/ozon-quote`, {
    method: 'POST',
    body: JSON.stringify({ delivery_fee_rub: deliveryFeeRub }),
  });
}

export function remindBuyerOzonPvz(orderNumber: string): Promise<{ ok: boolean }> {
  return adminReq(`/api/admin/orders/${encodeURIComponent(orderNumber)}/ozon-remind`, {
    method: 'POST',
  });
}

export function fetchAdminAudience(): Promise<AdminAudience> {
  return adminReq('/api/admin/audience');
}

export async function openOrderLabelPdf(orderId: number, orderNumber: string): Promise<void> {
  const token = getStoredAdminToken();
  const res = await fetch(`/api/admin/orders/${orderId}/label.pdf`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!res.ok) {
    throw new Error('Не удалось сформировать этикетку 75×110');
  }
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const win = window.open(url, '_blank');
  if (!win) {
    const a = document.createElement('a');
    a.href = url;
    a.download = `orexa_label_${orderNumber}.pdf`;
    a.click();
  }
}

export function fetchAdminCategories(): Promise<AdminCategory[]> {
  return adminReq('/api/admin/categories');
}

export function createAdminCategory(payload: { name: string; sort_order: number }): Promise<AdminCategory> {
  return adminReq('/api/admin/categories', {
    method: 'POST',
    body: JSON.stringify({ ...payload, is_active: true }),
  });
}

export function patchAdminCategory(
  id: number,
  payload: Partial<{ name: string; sort_order: number; is_active: boolean }>,
): Promise<AdminCategory> {
  return adminReq(`/api/admin/categories/${id}`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  });
}

export function fetchAdminProducts(): Promise<AdminProduct[]> {
  return adminReq('/api/admin/products');
}

export async function uploadAdminProductPhoto(file: File): Promise<string> {
  const form = new FormData();
  form.append('file', file);
  const data = await adminReq<{ image_url: string }>('/api/admin/products/upload-photo', {
    method: 'POST',
    body: form,
  });
  return data.image_url;
}

export function createAdminProduct(payload: Record<string, unknown>): Promise<AdminProduct> {
  return adminReq('/api/admin/products', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export function updateAdminProduct(id: number, payload: Record<string, unknown>): Promise<AdminProduct> {
  return adminReq(`/api/admin/products/${id}`, {
    method: 'PUT',
    body: JSON.stringify(payload),
  });
}

export function quickPatchProductStock(id: number, stockQuantity: number): Promise<AdminProduct> {
  return adminReq(`/api/admin/products/${id}/stock`, {
    method: 'PATCH',
    body: JSON.stringify({ stock_quantity: stockQuantity }),
  });
}

export function deleteAdminProduct(id: number): Promise<{ deleted: boolean; archived: boolean }> {
  return adminReq(`/api/admin/products/${id}`, {
    method: 'DELETE',
  });
}

export function fetchAdminReviews(statusFilter: string): Promise<AdminReview[]> {
  return adminReq(`/api/admin/reviews?status_filter=${encodeURIComponent(statusFilter)}`);
}

export function moderateAdminReview(id: number, status: 'approved' | 'rejected'): Promise<AdminReview> {
  return adminReq(`/api/admin/reviews/${id}`, {
    method: 'PATCH',
    body: JSON.stringify({ status }),
  });
}

export function fetchAdminSettings(): Promise<AdminShopSettings> {
  return adminReq('/api/admin/settings');
}

export function saveAdminSettings(
  payload: Omit<
    AdminShopSettings,
    'tbank_keys_configured' | 'bot_username' | 'max_bot_username' | 'reviews_channel_url'
  >,
): Promise<AdminShopSettings> {
  return adminReq('/api/admin/settings', {
    method: 'PUT',
    body: JSON.stringify(payload),
  });
}
