export type UnitType = 'weight' | 'piece';
export type PackagingType = 'bag' | 'jar_500g' | 'jar_1kg';
export type DeliveryMethodType = 'courier_yanino' | 'pickup_yanino' | 'ozon_russia';
export type SortOption = 'popular' | 'price_asc' | 'price_desc';

export interface Category {
  id: number;
  slug: string;
  name: string;
  sort_order: number;
}

export interface ProductListItem {
  id: number;
  category_id: number;
  category_slug: string;
  category_name: string;
  slug: string;
  name: string;
  short_description: string;
  unit_type: UnitType;
  price_per_unit_rub: number;
  old_price_per_unit_rub?: number | null;
  discount_percent?: number;
  price_per_kg_rub: number | null;
  stock_quantity: number;
  in_stock: boolean;
  allow_jar_packaging: boolean;
  images: string[];
  popularity_score: number;
  rating_avg_x10: number;
  reviews_count: number;
}

export interface ReviewItem {
  id: number;
  review_number?: number;
  author_name: string;
  author_username?: string | null;
  author_platform?: string;
  order_number?: string;
  purchased_label?: string;
  rating: number;
  text: string;
  photo_url: string | null;
  photo_urls?: string[];
  created_at: string;
}

export interface ProductDetail extends ProductListItem {
  description: string;
  composition: string;
  shelf_life: string;
  reviews: ReviewItem[];
}

export interface PublicSettings {
  jar_500g_price_rub: number;
  jar_1kg_price_rub: number;
  yanino_free_delivery_from_rub: number;
  yanino_delivery_fee_rub: number;
  yanino_min_order_rub: number;
  pickup_enabled: boolean;
  pickup_address: string;
  ozon_url: string;
  wb_url: string;
  charity_percent: number;
  bonus_cashback_percent: number;
  max_bonus_pay_percent: number;
  referral_inviter_bonus_rub: number;
  referral_friend_bonus_rub: number;
  support_tg_username: string;
  bot_username: string;
  max_bot_username?: string;
  reviews_channel_url?: string;
  tg_channel_url?: string;
  max_channel_url?: string;
  max_bot_url?: string;
  seller_legal_name: string;
  seller_inn: string;
  seller_ogrnip: string;
}

export interface CartLocalItem {
  uid: string; // постоянный ID строки корзины, чтобы карточка никогда не прыгала при смене тары
  product: ProductListItem;
  quantity: number; // граммы (100, 200...) или штуки (1, 2...)
  packaging_type: PackagingType;
}

export interface GeocodeSuggestion {
  label: string;
  lat: number;
  lon: number;
}

export interface CartLineQuote {
  product_id: number;
  product_name: string;
  unit_type: UnitType;
  quantity: number;
  unit_price_rub: number;
  item_cost_rub: number;
  packaging_type: PackagingType;
  packaging_units_count: number;
  packaging_price_rub: number;
  line_total_rub: number;
}

export interface CartQuote {
  lines: CartLineQuote[];
  items_subtotal_rub: number;
  packaging_total_rub: number;
  goods_total_rub: number;
  delivery_fee_rub: number;
  amount_to_free_delivery_rub: number;
  available_bonus_rub: number;
  bonus_spent_rub: number;
  total_payable_rub: number;
  charity_amount_rub: number;
  bonus_earned_rub: number;
}

export interface OrderItemOut {
  id: number;
  product_id: number | null;
  product_name_snapshot: string;
  unit_type: string;
  quantity: number;
  unit_price_rub: number;
  packaging_type: string;
  packaging_price_rub: number;
  line_total_rub: number;
}

export interface OrderOut {
  id: number;
  order_number: string;
  customer_name: string;
  customer_phone: string;
  delivery_method: string;
  delivery_address: string;
  comment: string;
  items_subtotal_rub: number;
  packaging_total_rub: number;
  delivery_fee_rub: number;
  bonus_spent_rub: number;
  total_payable_rub: number;
  charity_amount_rub: number;
  bonus_earned_rub: number;
  payment_status: string;
  order_status: string;
  payment_url: string | null;
  tbank_payment_id?: string | null;
  created_at: string;
  paid_at: string | null;
  total_weight_grams?: number;
  buyer_platform?: string;
  buyer_tg_id?: number | null;
  buyer_max_user_id?: number | null;
  buyer_tg_username?: string | null;
  items: OrderItemOut[];
}

export interface SavedAddress {
  id: number;
  address_line: string;
  comment: string;
  is_default: boolean;
}

export interface BonusLedgerItem {
  id: number;
  amount_rub: number;
  reason: string;
  created_at: string;
}

export interface UserReviewSummary {
  id: number;
  order_id: number;
  product_id: number;
  product_name: string;
  rating: number;
  text: string;
  photo_url: string | null;
  photo_urls?: string[];
  status: string;
  created_at: string;
}

export interface BuyerProfile {
  tg_id: number;
  platform?: string;
  first_name: string;
  username: string | null;
  phone: string | null;
  bonus_balance_rub: number;
  charity_total_rub: number;
  referral_link: string;
  referral_inviter_bonus_rub: number;
  referral_friend_bonus_rub: number;
  bonus_cashback_percent: number;
  addresses: SavedAddress[];
  bonus_history: BonusLedgerItem[];
  orders: OrderOut[];
  my_reviews: UserReviewSummary[];
}

export interface RepeatOrderResponse {
  added_items: Array<{
    product: ProductListItem;
    quantity: number;
    packaging_type: PackagingType;
  }>;
  unavailable_names: string[];
}
