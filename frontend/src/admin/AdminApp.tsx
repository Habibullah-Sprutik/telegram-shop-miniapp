import { useEffect, useState } from 'react';
import {
  BarChart3,
  Bell,
  Check,
  ImagePlus,
  Lock,
  LogOut,
  MessageSquare,
  Package,
  Plus,
  Printer,
  RefreshCw,
  RotateCcw,
  Search,
  Send,
  Settings as SettingsIcon,
  ShieldCheck,
  ShoppingBag,
  Users,
  X,
} from 'lucide-react';
import type { OrderOut } from '../types';
import { formatQuantity, formatRub } from '../lib/format';
import { getTelegramInitData, initTelegramWebApp } from '../lib/telegram';
import { PhotoLightbox } from '../components/PhotoLightbox';
import {
  type AdminAudience,
  type AdminCategory,
  type AdminProduct,
  type AdminReview,
  type AdminShopSettings,
  type AdminStats,
  adminCheckSession,
  adminLoginMagicLink,
  adminLoginPassword,
  adminLoginTelegram,
  adminPoll2FA,
  adminVerify2FA,
  createAdminCategory,
  createAdminProduct,
  deleteAdminProduct,
  fetchAdminAudience,
  fetchAdminCategories,
  fetchAdminOrders,
  fetchAdminProducts,
  fetchAdminReviews,
  fetchAdminSettings,
  fetchAdminStats,
  getStoredAdminToken,
  issueAdminOzonQuote,
  moderateAdminReview,
  openOrderLabelPdf,
  patchAdminCategory,
  patchAdminOrderStatus,
  quickPatchProductStock,
  remindBuyerOzonPvz,
  saveAdminSettings,
  setStoredAdminToken,
  updateAdminProduct,
  uploadAdminProductPhoto,
} from './adminApi';

type AdminTab = 'stats' | 'orders' | 'audience' | 'products' | 'reviews' | 'settings';

const ORDER_STATUS_OPTIONS = [
  { id: 'new', label: 'Принят' },
  { id: 'assembling', label: 'На сборке' },
  { id: 'delivering', label: 'У курьера' },
  { id: 'completed', label: 'Доставлен' },
  { id: 'cancelled', label: 'Отменён' },
];

export default function AdminApp() {
  const [authorized, setAuthorized] = useState(false);
  const [checkingAuth, setCheckingAuth] = useState(true);
  const [loginInput, setLoginInput] = useState('');
  const [passwordInput, setPasswordInput] = useState('');
  const [twoFaChallengeId, setTwoFaChallengeId] = useState<string | null>(null);
  const [twoFaCode, setTwoFaCode] = useState('');
  const [authError, setAuthError] = useState<string | null>(null);

  const [tab, setTab] = useState<AdminTab>(() => {
    const reqTab = new URLSearchParams(window.location.search).get('tab');
    if (
      reqTab === 'stats' ||
      reqTab === 'orders' ||
      reqTab === 'audience' ||
      reqTab === 'products' ||
      reqTab === 'reviews' ||
      reqTab === 'settings'
    ) {
      return reqTab;
    }
    return 'stats';
  });
  const [notice, setNotice] = useState<string | null>(null);

  // Данные вкладок
  const [stats, setStats] = useState<AdminStats | null>(null);
  const [audience, setAudience] = useState<AdminAudience | null>(null);
  const [orders, setOrders] = useState<OrderOut[]>([]);
  const [ozonFeeDrafts, setOzonFeeDrafts] = useState<Record<string, string>>({});
  const [issuingOzonFor, setIssuingOzonFor] = useState<string | null>(null);
  const [orderStatusFilter, setOrderStatusFilter] = useState('all');
  const [orderSearch, setOrderSearch] = useState('');
  const [debouncedOrderSearch, setDebouncedOrderSearch] = useState('');

  const [categories, setCategories] = useState<AdminCategory[]>([]);
  const [products, setProducts] = useState<AdminProduct[]>([]);
  const [stockDrafts, setStockDrafts] = useState<Record<number, string>>({});
  const [newCategoryName, setNewCategoryName] = useState('');

  // Модалка редактирования/создания товара
  const [editingProduct, setEditingProduct] = useState<Partial<AdminProduct> | null>(null);
  const [uploadingProdPhoto, setUploadingProdPhoto] = useState(false);

  const [reviews, setReviews] = useState<AdminReview[]>([]);
  const [reviewFilter, setReviewFilter] = useState('pending');
  const [lightbox, setLightbox] = useState<{ photos: string[]; index: number } | null>(null);

  const [shopSettings, setShopSettings] = useState<AdminShopSettings | null>(null);
  const [savingSettings, setSavingSettings] = useState(false);

  const showToast = (msg: string) => {
    setNotice(msg);
    window.setTimeout(() => setNotice(null), 3200);
  };

  useEffect(() => {
    initTelegramWebApp();
    const tryAuth = async () => {
      try {
        const params = new URLSearchParams(window.location.search);
        const magic = params.get('tg_magic');
        if (magic) {
          params.delete('tg_magic');
          const nextQs = params.toString();
          window.history.replaceState(
            {},
            '',
            `${window.location.pathname}${nextQs ? `?${nextQs}` : ''}`,
          );
          const magicRes = await adminLoginMagicLink(magic);
          if (magicRes.access_token) {
            setStoredAdminToken(magicRes.access_token);
            setAuthorized(true);
            return;
          }
        }
        if (getStoredAdminToken()) {
          await adminCheckSession();
          setAuthorized(true);
          return;
        }
        const tgInit = getTelegramInitData();
        if (tgInit) {
          const res = await adminLoginTelegram(tgInit);
          setStoredAdminToken(res.access_token);
          setAuthorized(true);
        }
      } catch (err: unknown) {
        setStoredAdminToken('');
        if (err instanceof Error && err.message) {
          setAuthError(err.message);
        }
      } finally {
        setCheckingAuth(false);
      }
    };
    void tryAuth();
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedOrderSearch(orderSearch), 220);
    return () => window.clearTimeout(timer);
  }, [orderSearch]);

  const refreshCurrentTab = async (overrideOrderSearch?: string) => {
    if (!authorized) return;
    try {
      if (tab === 'stats') {
        setStats(await fetchAdminStats());
      } else if (tab === 'orders') {
        setOrders(await fetchAdminOrders(orderStatusFilter, overrideOrderSearch ?? debouncedOrderSearch));
      } else if (tab === 'audience') {
        setAudience(await fetchAdminAudience());
      } else if (tab === 'products') {
        const [cats, prods] = await Promise.all([fetchAdminCategories(), fetchAdminProducts()]);
        setCategories(cats);
        setProducts(prods);
        const drafts: Record<number, string> = {};
        for (const p of prods) drafts[p.id] = String(p.stock_quantity);
        setStockDrafts(drafts);
      } else if (tab === 'reviews') {
        setReviews(await fetchAdminReviews(reviewFilter));
      } else if (tab === 'settings') {
        setShopSettings(await fetchAdminSettings());
      }
    } catch (err: unknown) {
      showToast(err instanceof Error ? err.message : 'Ошибка загрузки данных');
    }
  };

  useEffect(() => {
    void refreshCurrentTab();
  }, [authorized, tab, orderStatusFilter, debouncedOrderSearch, reviewFilter]);

  // Автоматический вход на ПК сразу после нажатия кнопки «Да, это я» в Telegram-боте
  useEffect(() => {
    if (!twoFaChallengeId || authorized) return;
    let cancelled = false;
    const timer = window.setInterval(async () => {
      try {
        const res = await adminPoll2FA(twoFaChallengeId);
        if (cancelled) return;
        if (res.status === 'approved' && res.access_token) {
          setStoredAdminToken(res.access_token);
          setAuthorized(true);
          setTwoFaChallengeId(null);
          setTwoFaCode('');
          setPasswordInput('');
        }
      } catch (err: unknown) {
        if (cancelled) return;
        setTwoFaChallengeId(null);
        setTwoFaCode('');
        setAuthError(err instanceof Error ? err.message : 'Запрос входа отклонён или истёк');
      }
    }, 2000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [twoFaChallengeId, authorized]);

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setAuthError(null);
    try {
      if (twoFaChallengeId) {
        const verified = await adminVerify2FA(twoFaChallengeId, twoFaCode);
        setStoredAdminToken(verified.access_token);
        setAuthorized(true);
        setTwoFaChallengeId(null);
        setTwoFaCode('');
        setPasswordInput('');
        return;
      }
      const res = await adminLoginPassword(loginInput, passwordInput);
      if (res.requires_2fa && res.challenge_id) {
        setTwoFaChallengeId(res.challenge_id);
        setTwoFaCode('');
        return;
      }
      setStoredAdminToken(res.access_token);
      setAuthorized(true);
      setPasswordInput('');
    } catch (err: unknown) {
      setAuthError(err instanceof Error ? err.message : 'Ошибка входа');
    }
  };

  const handleLogout = () => {
    setStoredAdminToken('');
    setAuthorized(false);
  };

  if (checkingAuth) {
    return (
      <div className="min-h-dvh flex items-center justify-center bg-[#F7F6F4] text-xs text-zinc-500">
        Проверка доступа администратора...
      </div>
    );
  }

  if (!authorized) {
    return (
      <div className="min-h-dvh flex items-center justify-center bg-[#F7F6F4] p-4">
        <form
          onSubmit={handleLogin}
          className="w-full max-w-sm bg-white rounded-3xl p-6 space-y-4 shadow-sm border border-zinc-200/60"
        >
          <div className="flex items-center gap-3">
            <img
              src="/assets/brand/orexa-logo.png"
              alt="OREXA"
              className="w-11 h-11 rounded-2xl object-cover"
            />
            <div>
              <h1 className="text-base font-bold text-zinc-900">Панель продавца OREXA</h1>
              <p className="text-xs text-zinc-500">Закрытый вход в управление магазином</p>
            </div>
          </div>

          {twoFaChallengeId ? (
            <div className="space-y-3">
              <div className="p-3 rounded-xl bg-[#FFF2EC] text-xs text-zinc-800 leading-relaxed flex items-start gap-2">
                <ShieldCheck className="w-4 h-4 text-[#FD4A01] shrink-0 mt-0.5" />
                <span>
                  Подтвердите вход в Telegram-боте магазина: нажмите кнопку <b>«Да, это я»</b> в пришедшем сообщении (панель откроется сама) или введите резервный 6-значный код.
                </span>
              </div>
              <input
                type="text"
                inputMode="numeric"
                required
                autoFocus
                maxLength={6}
                placeholder="6-значный код из Telegram"
                value={twoFaCode}
                onChange={(e) => setTwoFaCode(e.target.value.replace(/\D/g, ''))}
                className="w-full px-3.5 py-3 rounded-xl bg-[#F7F6F4] text-center text-base font-bold tracking-widest text-zinc-900 focus:outline-none focus:ring-2 focus:ring-[#FD4A01]/30"
              />
              <button
                type="button"
                onClick={() => {
                  setTwoFaChallengeId(null);
                  setTwoFaCode('');
                  setAuthError(null);
                }}
                className="w-full text-xs text-zinc-500 hover:text-zinc-800"
              >
                ← Вернуться к вводу пароля
              </button>
            </div>
          ) : (
            <div className="space-y-2.5">
              <input
                type="text"
                required
                autoComplete="username"
                placeholder="Логин администратора"
                value={loginInput}
                onChange={(e) => setLoginInput(e.target.value)}
                className="w-full px-3.5 py-2.5 rounded-xl bg-[#F7F6F4] text-sm text-zinc-900 focus:outline-none focus:ring-2 focus:ring-[#FD4A01]/30"
              />
              <input
                type="password"
                required
                autoComplete="current-password"
                placeholder="Пароль"
                value={passwordInput}
                onChange={(e) => setPasswordInput(e.target.value)}
                className="w-full px-3.5 py-2.5 rounded-xl bg-[#F7F6F4] text-sm text-zinc-900 focus:outline-none focus:ring-2 focus:ring-[#FD4A01]/30"
              />
            </div>
          )}

          {authError && (
            <div className="p-3 rounded-xl bg-red-50 text-xs text-red-700 font-medium">
              {authError}
            </div>
          )}

          <button
            type="submit"
            className="w-full py-3 rounded-2xl bg-[#FD4A01] text-white text-sm font-semibold flex items-center justify-center gap-2 shadow-xs"
          >
            <Lock className="w-4 h-4" />
            <span>{twoFaChallengeId ? 'Подтвердить код и войти' : 'Войти в панель'}</span>
          </button>
        </form>
      </div>
    );
  }

  const handleSaveProductModal = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editingProduct) return;
    const rawOldPrice = Number(editingProduct.old_price_per_unit_rub ?? 0);
    const curPrice = Number(editingProduct.price_per_unit_rub ?? 100);
    const payload = {
      category_id: editingProduct.category_id ?? categories[0]?.id ?? 1,
      name: editingProduct.name ?? '',
      short_description: editingProduct.short_description ?? '',
      description: editingProduct.description ?? '',
      composition: editingProduct.composition ?? '',
      shelf_life: editingProduct.shelf_life ?? '',
      unit_type: editingProduct.unit_type ?? 'weight',
      price_per_unit_rub: curPrice,
      old_price_per_unit_rub: rawOldPrice > curPrice ? rawOldPrice : null,
      stock_quantity: Number(editingProduct.stock_quantity ?? 1000),
      allow_jar_packaging: editingProduct.allow_jar_packaging ?? false,
      images: editingProduct.images ?? [],
      popularity_score: Number(editingProduct.popularity_score ?? 50),
      is_active: editingProduct.is_active ?? true,
    };

    try {
      if (editingProduct.id) {
        await updateAdminProduct(editingProduct.id, payload);
        showToast('Товар обновлён');
      } else {
        await createAdminProduct(payload);
        showToast('Товар добавлен в каталог');
      }
      setEditingProduct(null);
      await refreshCurrentTab();
    } catch (err: unknown) {
      showToast(err instanceof Error ? err.message : 'Ошибка сохранения товара');
    }
  };

  const handleUploadProductPhoto = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files ?? []);
    e.target.value = '';
    if (files.length === 0 || !editingProduct) return;
    setUploadingProdPhoto(true);
    try {
      const uploadedUrls: string[] = [];
      for (const file of files) {
        const url = await uploadAdminProductPhoto(file);
        uploadedUrls.push(url);
      }
      setEditingProduct((prev) =>
        prev
          ? {
              ...prev,
              images: [...(prev.images ?? []), ...uploadedUrls],
            }
          : prev,
      );
    } catch (err: unknown) {
      showToast(err instanceof Error ? err.message : 'Ошибка загрузки файла');
    } finally {
      setUploadingProdPhoto(false);
    }
  };

  const handleSaveSettingsForm = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!shopSettings) return;
    setSavingSettings(true);
    try {
      const {
        tbank_keys_configured: _ignored,
        bot_username: _botIgnored,
        max_bot_username: _maxBotIgnored,
        reviews_channel_url: _chanUrlIgnored,
        ...clean
      } = shopSettings;
      const updated = await saveAdminSettings(clean);
      setShopSettings(updated);
      showToast('Настройки магазина сохранены');
    } catch (err: unknown) {
      showToast(err instanceof Error ? err.message : 'Ошибка сохранения настроек');
    } finally {
      setSavingSettings(false);
    }
  };

  return (
    <div className="min-h-dvh bg-[#F7F6F4] text-zinc-900">
      {notice && (
        <div className="fixed bottom-5 right-5 left-4 md:left-auto md:w-80 z-[70] p-3.5 rounded-2xl bg-zinc-900 text-white text-xs font-medium shadow-lg pointer-events-none">
          {notice}
        </div>
      )}

      {/* Верхняя панель управления */}
      <header className="sticky top-0 z-30 bg-white/95 backdrop-blur-md border-b border-zinc-200/70">
        <div className="max-w-5xl mx-auto px-4 py-3 flex items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <img
              src="/assets/brand/orexa-logo.png"
              alt="OREXA"
              className="w-8 h-8 rounded-xl object-cover"
            />
            <div>
              <div className="text-sm font-extrabold leading-none">OREXA · Продавец</div>
              <a href="/" className="text-[11px] text-[#FD4A01] hover:underline">
                Открыть витрину покупателя →
              </a>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => void refreshCurrentTab()}
              className="p-2 rounded-xl bg-[#F7F6F4] text-zinc-700 hover:bg-zinc-200/70"
              title="Обновить"
            >
              <RefreshCw className="w-4 h-4" />
            </button>
            <button
              type="button"
              onClick={handleLogout}
              className="px-3 py-2 rounded-xl bg-zinc-100 text-zinc-700 text-xs font-semibold flex items-center gap-1.5"
            >
              <LogOut className="w-3.5 h-3.5" />
              <span className="hidden sm:inline">Выйти</span>
            </button>
          </div>
        </div>

        {/* Навигация разделов */}
        <div className="max-w-5xl mx-auto px-4 pb-2.5 flex gap-1.5 overflow-x-auto no-scrollbar">
          {(
            [
              { id: 'stats', label: 'Сводка', icon: BarChart3 },
              { id: 'orders', label: 'Заказы и 75×110', icon: ShoppingBag },
              { id: 'audience', label: 'Аудитория и корзины', icon: Users },
              { id: 'products', label: 'Товары и склад', icon: Package },
              { id: 'reviews', label: 'Отзывы', icon: MessageSquare },
              { id: 'settings', label: 'Настройки', icon: SettingsIcon },
            ] as const
          ).map((item) => {
            const Icon = item.icon;
            const active = tab === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => setTab(item.id)}
                className={`shrink-0 px-3.5 py-2 rounded-xl text-xs font-semibold flex items-center gap-1.5 transition ${
                  active ? 'bg-zinc-900 text-white' : 'bg-[#F7F6F4] text-zinc-600 hover:bg-zinc-200/60'
                }`}
              >
                <Icon className="w-3.5 h-3.5" />
                <span>{item.label}</span>
              </button>
            );
          })}
        </div>
      </header>

      <main className="max-w-5xl mx-auto p-4 pb-16 space-y-5">
        {/* 1. СВОДКА */}
        {tab === 'stats' && stats && (
          <div className="space-y-5">
            {(stats.awaiting_ozon_quote_count ?? 0) > 0 && (
              <div className="bg-[#FFF2EC] border border-[#FD4A01]/30 p-4 rounded-2xl flex flex-wrap items-center justify-between gap-3">
                <div className="text-xs text-zinc-800">
                  <b>Ждут расчёта стоимости Ozon Доставки:</b> {stats.awaiting_ozon_quote_count} зак.
                  <span className="text-zinc-500 ml-1.5">
                    (укажите цену пересылки до ПВЗ клиента, чтобы отправить ему единый счёт)
                  </span>
                </div>
                <button
                  type="button"
                  onClick={() => {
                    setOrderStatusFilter('awaiting_ozon');
                    setTab('orders');
                  }}
                  className="px-4 py-2 rounded-xl bg-[#FD4A01] text-white text-xs font-semibold"
                >
                  Перейти к расчёту →
                </button>
              </div>
            )}
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
              <div className="bg-white p-4 rounded-2xl shadow-2xs">
                <div className="text-xs text-zinc-500">Выручка (оплачено)</div>
                <div className="text-xl font-extrabold mt-1">{formatRub(stats.total_revenue_rub)}</div>
                <div className="text-[11px] text-zinc-400 mt-0.5">
                  Сегодня: {formatRub(stats.today_revenue_rub)}
                </div>
              </div>
              <div className="bg-white p-4 rounded-2xl shadow-2xs">
                <div className="text-xs text-zinc-500">Заказов в работе</div>
                <div className="text-xl font-extrabold text-[#FD4A01] mt-1">
                  {stats.active_orders_count}
                </div>
                <div className="text-[11px] text-zinc-400 mt-0.5">
                  Всего оплачено: {stats.paid_orders_count}
                </div>
              </div>
              <div className="bg-white p-4 rounded-2xl shadow-2xs">
                <div className="text-xs text-zinc-500">На благотворительность</div>
                <div className="text-xl font-extrabold text-emerald-700 mt-1">
                  {formatRub(stats.total_charity_rub)}
                </div>
                <div className="text-[11px] text-zinc-400 mt-0.5">Накоплено с заказов</div>
              </div>
              <div className="bg-white p-4 rounded-2xl shadow-2xs">
                <div className="text-xs text-zinc-500">Отзывов ждут проверки</div>
                <div className="text-xl font-extrabold mt-1">{stats.pending_reviews_count}</div>
                <button
                  type="button"
                  onClick={() => setTab('reviews')}
                  className="text-[11px] text-[#FD4A01] font-semibold mt-0.5"
                >
                  Перейти к модерации →
                </button>
              </div>
            </div>

            <div className="grid md:grid-cols-2 gap-4">
              <div className="bg-white p-4 rounded-2xl shadow-2xs space-y-3">
                <h2 className="text-sm font-bold">Популярные товары</h2>
                {stats.top_products.length === 0 ? (
                  <p className="text-xs text-zinc-400">Пока нет оплаченных заказов</p>
                ) : (
                  <div className="space-y-2">
                    {stats.top_products.map((tp) => (
                      <div key={tp.product_id} className="flex items-center justify-between text-xs">
                        <span className="font-medium text-zinc-800 truncate pr-2">
                          {tp.product_name}
                        </span>
                        <span className="text-zinc-500 shrink-0">
                          {tp.orders_count} зак. · <b>{formatRub(tp.revenue_rub)}</b>
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              <div className="bg-white p-4 rounded-2xl shadow-2xs space-y-3">
                <h2 className="text-sm font-bold">Заканчиваются на складе</h2>
                {stats.low_stock_products.length === 0 ? (
                  <p className="text-xs text-emerald-700">Все активные позиции в достаточном запасе</p>
                ) : (
                  <div className="space-y-2">
                    {stats.low_stock_products.map((lp) => (
                      <div key={lp.id} className="flex items-center justify-between text-xs">
                        <span className="font-medium text-zinc-800">{lp.name}</span>
                        <span className="px-2 py-0.5 rounded-md bg-red-50 text-red-700 font-semibold">
                          Остаток: {formatQuantity(lp.unit_type, lp.stock_quantity)}
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          </div>
        )}

        {/* 2. ЗАКАЗЫ И ПЕЧАТЬ 75×110 */}
        {tab === 'orders' && (
          <div className="space-y-4">
            <div className="bg-white p-3.5 rounded-2xl shadow-2xs flex flex-col sm:flex-row gap-2.5">
              <div className="relative flex-1">
                <Search className="w-4 h-4 text-zinc-400 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
                <input
                  type="text"
                  placeholder="Поиск по номеру, телефону, имени или адресу..."
                  value={orderSearch}
                  onChange={(e) => setOrderSearch(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') {
                      setDebouncedOrderSearch(orderSearch);
                      void refreshCurrentTab(orderSearch);
                    }
                  }}
                  className="w-full pl-9 pr-8 py-2 rounded-xl bg-[#F7F6F4] text-xs focus:outline-none focus:ring-2 focus:ring-[#FD4A01]/25"
                />
                {orderSearch && (
                  <button
                    type="button"
                    onClick={() => {
                      setOrderSearch('');
                      setDebouncedOrderSearch('');
                    }}
                    className="absolute right-2.5 top-1/2 -translate-y-1/2 text-zinc-400 hover:text-zinc-600"
                  >
                    <X className="w-3.5 h-3.5" />
                  </button>
                )}
              </div>
              <div className="flex gap-1.5 overflow-x-auto no-scrollbar">
                {[
                  { id: 'all', label: 'Все' },
                  { id: 'awaiting_ozon', label: 'Ждут расчёта Ozon' },
                  { id: 'active', label: 'В работе' },
                  { id: 'new', label: 'Новые' },
                  { id: 'assembling', label: 'Сборка' },
                  { id: 'delivering', label: 'Доставка' },
                  { id: 'completed', label: 'Доставлены' },
                  { id: 'cancelled', label: 'Отменены' },
                ].map((f) => (
                  <button
                    key={f.id}
                    type="button"
                    onClick={() => setOrderStatusFilter(f.id)}
                    className={`shrink-0 px-3 py-1.5 rounded-xl text-xs font-semibold ${
                      orderStatusFilter === f.id ? 'bg-[#FD4A01] text-white' : 'bg-[#F7F6F4] text-zinc-600'
                    }`}
                  >
                    {f.label}
                  </button>
                ))}
              </div>
            </div>

            {orders.length === 0 ? (
              <div className="bg-white p-8 rounded-2xl text-center text-xs text-zinc-500">
                Заказов по выбранному фильтру нет
              </div>
            ) : (
              <div className="space-y-3">
                {orders.map((o) => (
                  <div key={o.id} className="bg-white p-4 rounded-2xl shadow-2xs space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <span className="text-base font-extrabold">#{o.order_number}</span>
                        <span className="text-xs text-zinc-400 ml-2">
                          {new Date(o.created_at).toLocaleString('ru-RU')}
                        </span>
                        <span
                          className={`ml-2 px-2 py-0.5 rounded-md text-[11px] font-semibold ${
                            o.delivery_method === 'ozon_russia'
                              ? 'bg-blue-50 text-blue-700'
                              : 'bg-zinc-100 text-zinc-700'
                          }`}
                        >
                          {o.delivery_method === 'ozon_russia' ? 'OZON ДОСТАВКА' : 'ЯНИНО-1'}
                        </span>
                        <span
                          className={`ml-1.5 px-2 py-0.5 rounded-md text-[11px] font-semibold ${
                            o.payment_status === 'paid'
                              ? 'bg-emerald-50 text-emerald-700'
                              : o.payment_status === 'awaiting_delivery_quote'
                                ? 'bg-sky-50 text-sky-700'
                                : o.payment_status === 'cancelled' || o.payment_status === 'refunded'
                                  ? 'bg-zinc-100 text-zinc-500'
                                  : 'bg-amber-50 text-amber-700'
                          }`}
                        >
                          {o.payment_status === 'paid'
                            ? 'Оплачен'
                            : o.payment_status === 'awaiting_delivery_quote'
                              ? 'Ждёт расчёта ПВЗ'
                              : o.payment_status === 'refunded'
                                ? 'Возврат'
                                : o.payment_status === 'cancelled'
                                  ? 'Отменён'
                                  : 'Ожидает оплаты'}
                        </span>
                      </div>

                      <div className="flex flex-wrap items-center gap-2">
                        {o.payment_status === 'paid' && o.order_status !== 'cancelled' && (
                          <button
                            type="button"
                            onClick={async () => {
                              if (
                                !window.confirm(
                                  `Оформить возврат по заказу #${o.order_number} на сумму ${o.total_payable_rub} ₽?\n\n• Остатки товаров вернутся на склад\n• Списанные/начисленные баллы пересчитаются\n• При активной кассе Т-Банка отправится запрос автовозврата (/v2/Cancel)`,
                                )
                              ) {
                                return;
                              }
                              try {
                                await patchAdminOrderStatus(o.order_number, 'cancelled');
                                showToast(`Возврат по заказу #${o.order_number} оформлен`);
                                await refreshCurrentTab();
                              } catch (err: unknown) {
                                showToast(err instanceof Error ? err.message : 'Ошибка оформления возврата');
                              }
                            }}
                            className="px-3 py-2 rounded-xl bg-red-50 text-red-700 hover:bg-red-100 text-xs font-semibold flex items-center gap-1.5"
                          >
                            <RotateCcw className="w-3.5 h-3.5" />
                            <span>Оформить возврат</span>
                          </button>
                        )}

                        <button
                          type="button"
                          onClick={() =>
                            openOrderLabelPdf(o.id, o.order_number).catch((err: unknown) =>
                              showToast(err instanceof Error ? err.message : 'Ошибка PDF'),
                            )
                          }
                          className="px-3 py-2 rounded-xl bg-zinc-900 text-white text-xs font-semibold flex items-center gap-1.5"
                        >
                          <Printer className="w-3.5 h-3.5 text-[#FD4A01]" />
                          <span>Стикер 75×110 PDF</span>
                        </button>

                        <select
                          value={o.order_status}
                          onChange={async (e) => {
                            const nextStatus = e.target.value;
                            if (
                              nextStatus === 'cancelled' &&
                              o.payment_status === 'paid' &&
                              !window.confirm(
                                `Заказ #${o.order_number} уже оплачен (${o.total_payable_rub} ₽). Отменить заказ, вернуть остатки на склад и запросить возврат средств?`,
                              )
                            ) {
                              return;
                            }
                            try {
                              await patchAdminOrderStatus(o.order_number, nextStatus);
                              showToast(`Статус #${o.order_number} обновлён`);
                              await refreshCurrentTab();
                            } catch (err: unknown) {
                              showToast(err instanceof Error ? err.message : 'Ошибка смены статуса');
                            }
                          }}
                          className="px-3 py-2 rounded-xl bg-[#F7F6F4] text-xs font-semibold focus:outline-none"
                        >
                          {ORDER_STATUS_OPTIONS.map((opt) => (
                            <option key={opt.id} value={opt.id}>
                              {opt.label}
                            </option>
                          ))}
                        </select>
                      </div>
                    </div>

                    <div className="text-xs text-zinc-700 grid sm:grid-cols-2 gap-1.5 bg-[#F7F6F4] p-3 rounded-xl">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <b>Клиент:</b> <span>{o.customer_name}</span> ·{' '}
                        <a href={`tel:${o.customer_phone}`} className="text-[#FD4A01] font-semibold">
                          {o.customer_phone}
                        </a>
                        {o.buyer_platform === 'max' ? (
                          <span className="px-2 py-0.5 rounded-md bg-indigo-50 text-indigo-700 font-semibold">
                            MAX{o.buyer_tg_username ? ` · @${o.buyer_tg_username}` : ''}
                            {o.buyer_max_user_id ? ` · ID ${o.buyer_max_user_id}` : ''}
                          </span>
                        ) : (
                          <a
                            href={
                              o.buyer_tg_username
                                ? `https://t.me/${o.buyer_tg_username}`
                                : o.buyer_tg_id
                                  ? `tg://user?id=${o.buyer_tg_id}`
                                  : undefined
                            }
                            target="_blank"
                            rel="noreferrer"
                            className="px-2 py-0.5 rounded-md bg-sky-50 text-sky-800 font-semibold border border-sky-200/70 hover:border-[#FD4A01]"
                          >
                            Telegram
                            {o.buyer_tg_username ? ` · @${o.buyer_tg_username}` : ''}
                            {o.buyer_tg_id ? ` · ID ${o.buyer_tg_id}` : ''}
                          </a>
                        )}
                      </div>
                      <div>
                        <b>{o.delivery_method === 'ozon_russia' ? 'Город / ПВЗ:' : 'Адрес:'}</b>{' '}
                        {o.delivery_address}
                        {o.total_weight_grams ? (
                          <span className="ml-2 text-zinc-500">
                            · Вес: <b>{o.total_weight_grams} г</b>
                          </span>
                        ) : null}
                      </div>
                      {o.tbank_payment_id && (
                        <div className="sm:col-span-2 text-[11px] text-zinc-500">
                          <b>Транзакция Т-Банка (для сверки в Т-Бизнес):</b>{' '}
                          <code className="px-1.5 py-0.5 rounded bg-white border border-zinc-200 text-zinc-800">
                            {o.tbank_payment_id}
                          </code>
                        </div>
                      )}
                      {o.comment && (
                        <div className="sm:col-span-2 text-zinc-500">
                          <b>Комментарий:</b> {o.comment}
                        </div>
                      )}
                    </div>

                    {o.delivery_method === 'ozon_russia' &&
                      o.payment_status !== 'paid' &&
                      o.payment_status !== 'refunded' &&
                      o.order_status !== 'cancelled' && (
                        <div className="p-3 rounded-xl bg-[#FFF2EC] border border-[#FD4A01]/25 space-y-2.5 text-xs">
                          <div className="font-bold text-zinc-900">
                            Расчёт Ozon Доставки и выставление единого счёта
                          </div>
                          <div className="flex flex-wrap items-center gap-2">
                            <input
                              type="number"
                              min={0}
                              max={50000}
                              placeholder="Цена доставки Ozon, ₽"
                              value={
                                ozonFeeDrafts[o.order_number] ??
                                (o.delivery_fee_rub > 0 ? String(o.delivery_fee_rub) : '')
                              }
                              onChange={(e) =>
                                setOzonFeeDrafts({
                                  ...ozonFeeDrafts,
                                  [o.order_number]: e.target.value,
                                })
                              }
                              className="w-48 px-3 py-2 rounded-xl bg-white border border-zinc-200 text-xs font-semibold focus:outline-none"
                            />
                            <button
                              type="button"
                              disabled={issuingOzonFor === o.order_number}
                              onClick={async () => {
                                const rawVal = ozonFeeDrafts[o.order_number] ?? String(o.delivery_fee_rub || '');
                                const parsed = Number(rawVal);
                                if (!rawVal.trim() || Number.isNaN(parsed) || parsed < 0) {
                                  showToast('Введите стоимость доставки Ozon в рублях');
                                  return;
                                }
                                setIssuingOzonFor(o.order_number);
                                try {
                                  const updated = await issueAdminOzonQuote(
                                    o.order_number,
                                    Math.round(parsed),
                                  );
                                  showToast(
                                    `Единый счёт на ${updated.total_payable_rub} ₽ отправлен покупателю`,
                                  );
                                  await refreshCurrentTab();
                                } catch (err: unknown) {
                                  showToast(
                                    err instanceof Error ? err.message : 'Ошибка выставления счёта',
                                  );
                                } finally {
                                  setIssuingOzonFor(null);
                                }
                              }}
                              className="px-3.5 py-2 rounded-xl bg-[#FD4A01] text-white text-xs font-semibold flex items-center gap-1.5 disabled:opacity-50"
                            >
                              <Send className="w-3.5 h-3.5" />
                              <span>
                                {o.payment_status === 'pending'
                                  ? 'Обновить счёт'
                                  : 'Выставить счёт покупателю'}
                              </span>
                            </button>
                            <button
                              type="button"
                              onClick={async () => {
                                try {
                                  const res = await remindBuyerOzonPvz(o.order_number);
                                  showToast(
                                    res.ok
                                      ? 'Напоминание выбрать ПВЗ отправлено покупателю'
                                      : 'Не удалось доставить напоминание',
                                  );
                                } catch (err: unknown) {
                                  showToast(
                                    err instanceof Error ? err.message : 'Ошибка отправки напоминания',
                                  );
                                }
                              }}
                              className="px-3 py-2 rounded-xl bg-white text-zinc-700 border border-zinc-200 text-xs font-semibold flex items-center gap-1.5"
                            >
                              <Bell className="w-3.5 h-3.5 text-[#FD4A01]" />
                              <span>Напомнить про ПВЗ</span>
                            </button>
                          </div>
                        </div>
                      )}

                    <div className="divide-y divide-zinc-100 text-xs">
                      {o.items.map((it) => (
                        <div key={it.id} className="py-1.5 flex justify-between gap-2">
                          <span>
                            <b>{it.product_name_snapshot}</b> · {formatQuantity(it.unit_type, it.quantity)} ·{' '}
                            <span className="text-zinc-500">
                              {it.packaging_type === 'bag'
                                ? 'Пакет'
                                : it.packaging_type === 'jar_500g'
                                  ? 'Банка 500 г'
                                  : 'Банка 1 кг'}
                            </span>
                          </span>
                          <span className="font-semibold">{formatRub(it.line_total_rub)}</span>
                        </div>
                      ))}
                    </div>

                    <div className="flex justify-between items-center pt-1 text-xs border-t border-zinc-100">
                      <span className="text-emerald-700">
                        Благотворительность: {formatRub(o.charity_amount_rub)}
                      </span>
                      <span className="text-sm font-extrabold">Итого: {formatRub(o.total_payable_rub)}</span>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {/* 2.5. АУДИТОРИЯ БОТОВ И СОХРАНЁННЫЕ КОРЗИНЫ */}
        {tab === 'audience' && audience && (
          <div className="space-y-5">
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
              <div className="bg-white p-4 rounded-2xl shadow-2xs">
                <div className="text-xs text-zinc-500">Всего людей в ботах</div>
                <div className="text-xl font-extrabold mt-1">{audience.total_users}</div>
                <div className="text-[11px] text-zinc-400 mt-0.5">
                  Telegram: {audience.telegram_users} · MAX: {audience.max_users}
                </div>
              </div>
              <div className="bg-white p-4 rounded-2xl shadow-2xs">
                <div className="text-xs text-zinc-500">Активны за 24 часа</div>
                <div className="text-xl font-extrabold text-emerald-700 mt-1">
                  {audience.active_24h}
                </div>
                <div className="text-[11px] text-zinc-400 mt-0.5">Заходили в бот или витрину</div>
              </div>
              <div className="bg-white p-4 rounded-2xl shadow-2xs">
                <div className="text-xs text-zinc-500">Активны за 7 дней</div>
                <div className="text-xl font-extrabold mt-1">{audience.active_7d}</div>
                <div className="text-[11px] text-zinc-400 mt-0.5">Уникальных покупателей</div>
              </div>
              <div className="bg-white p-4 rounded-2xl shadow-2xs">
                <div className="text-xs text-zinc-500">Сохранённые корзины</div>
                <div className="text-xl font-extrabold text-[#FD4A01] mt-1">
                  {audience.saved_carts_count}
                </div>
                <div className="text-[11px] text-zinc-400 mt-0.5">
                  На сумму {formatRub(audience.saved_carts_total_rub)}
                </div>
              </div>
            </div>

            {/* Неоформленные сохранённые корзины */}
            <div className="bg-white p-4 rounded-2xl shadow-2xs space-y-3">
              <h2 className="text-sm font-bold">
                Что сейчас лежит в корзинах покупателей ({audience.saved_carts.length})
              </h2>
              {audience.saved_carts.length === 0 ? (
                <p className="text-xs text-zinc-400">
                  Сейчас нет неоформленных корзин с товарами. Как только покупатель в Telegram или MAX добавит позиции в корзину, они отобразятся здесь.
                </p>
              ) : (
                <div className="space-y-3">
                  {audience.saved_carts.map((sc) => (
                    <div
                      key={sc.user_id}
                      className="p-3.5 rounded-xl bg-[#F7F6F4] space-y-2 text-xs"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="font-bold text-zinc-900">{sc.first_name}</span>
                          <span
                            className={`px-2 py-0.5 rounded-md text-[10px] font-semibold ${
                              sc.platform === 'max'
                                ? 'bg-indigo-50 text-indigo-700'
                                : 'bg-sky-50 text-sky-700'
                            }`}
                          >
                            {sc.platform === 'max' ? 'MAX' : 'Telegram'}
                          </span>
                          {sc.username && (
                            <span className="text-zinc-500">@{sc.username}</span>
                          )}
                          {sc.phone && (
                            <a
                              href={`tel:${sc.phone}`}
                              className="text-[#FD4A01] font-semibold"
                            >
                              {sc.phone}
                            </a>
                          )}
                        </div>
                        <div className="text-zinc-500">
                          {sc.cart_updated_at
                            ? `Обновлена: ${new Date(sc.cart_updated_at).toLocaleString('ru-RU')}`
                            : ''}
                        </div>
                      </div>

                      <div className="divide-y divide-zinc-200/70 bg-white rounded-xl px-3 py-1.5">
                        {sc.items.map((it, idx) => (
                          <div
                            key={`${it.product_id}-${idx}`}
                            className="py-1.5 flex items-center justify-between gap-2"
                          >
                            <span>
                              <b>{it.product_name}</b> · {formatQuantity(it.unit_type, it.quantity)} ·{' '}
                              <span className="text-zinc-500">
                                {it.packaging_type === 'bag'
                                  ? 'Пакет'
                                  : it.packaging_type === 'jar_500g'
                                    ? 'Банка 500 г'
                                    : 'Банка 1 кг'}
                              </span>
                            </span>
                            <span className="font-semibold">{formatRub(it.line_total_rub)}</span>
                          </div>
                        ))}
                      </div>

                      <div className="flex items-center justify-between pt-0.5 text-xs">
                        <span className="text-zinc-500">Вес корзины: ~{sc.cart_weight_grams} г</span>
                        <span className="font-extrabold text-zinc-900">
                          Сумма: {formatRub(sc.cart_total_rub)}
                        </span>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* Покупатели и статистика их покупок */}
            <div className="bg-white p-4 rounded-2xl shadow-2xs space-y-3">
              <h2 className="text-sm font-bold">
                Покупатели и кто что покупает ({audience.recent_users.length})
              </h2>
              {audience.recent_users.length === 0 ? (
                <p className="text-xs text-zinc-400">Пользователей пока нет</p>
              ) : (
                <div className="divide-y divide-zinc-100 text-xs">
                  {audience.recent_users.map((u) => (
                    <div
                      key={u.user_id}
                      className="py-3 space-y-1.5"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="font-semibold text-zinc-900">{u.first_name}</span>
                          <span
                            className={`px-1.5 py-0.5 rounded text-[10px] font-semibold ${
                              u.platform === 'max'
                                ? 'bg-indigo-50 text-indigo-700'
                                : 'bg-sky-50 text-sky-700'
                            }`}
                          >
                            {u.platform === 'max' ? 'MAX' : 'TG'}
                          </span>
                          {u.username && <span className="text-zinc-500">@{u.username}</span>}
                          {u.phone && <span className="text-zinc-600">· {u.phone}</span>}
                        </div>
                        <div className="text-zinc-600 flex flex-wrap items-center gap-3">
                          <span>
                            Заказов: <b>{u.paid_orders_count}</b>
                            {(u.total_spent_rub ?? 0) > 0 && (
                              <span className="text-emerald-700 ml-1">
                                ({formatRub(u.total_spent_rub ?? 0)})
                              </span>
                            )}
                          </span>
                          <span>Баллы: <b>{u.bonus_balance_rub} ₽</b></span>
                          {u.paid_orders_count > 0 && (u.phone || u.first_name) && (
                            <button
                              type="button"
                              onClick={() => {
                                const q = u.phone || u.first_name;
                                setOrderStatusFilter('all');
                                setOrderSearch(q);
                                setDebouncedOrderSearch(q);
                                setTab('orders');
                              }}
                              className="text-[#FD4A01] font-semibold hover:underline"
                            >
                              Открыть заказы →
                            </button>
                          )}
                          {u.last_seen_at && (
                            <span className="text-[11px] text-zinc-400">
                              {new Date(u.last_seen_at).toLocaleString('ru-RU')}
                            </span>
                          )}
                        </div>
                      </div>
                      {u.purchased_summary && (
                        <div className="text-[11px] text-zinc-500">
                          <span className="font-semibold text-zinc-600">Покупал:</span>{' '}
                          {u.purchased_summary}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        )}

        {/* 3. ТОВАРЫ И СКЛАД */}
        {tab === 'products' && (
          <div className="space-y-5">
            {/* Категории */}
            <div className="bg-white p-4 rounded-2xl shadow-2xs space-y-3">
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-bold">Категории витрины</h2>
              </div>
              <div className="flex flex-wrap gap-2">
                {categories.map((cat) => (
                  <div
                    key={cat.id}
                    className={`px-3 py-1.5 rounded-xl border text-xs flex items-center gap-2 ${
                      cat.is_active ? 'border-zinc-200 bg-white' : 'border-zinc-200 bg-zinc-100 opacity-60'
                    }`}
                  >
                    <span className="font-semibold">{cat.name}</span>
                    <button
                      type="button"
                      onClick={async () => {
                        await patchAdminCategory(cat.id, { is_active: !cat.is_active });
                        await refreshCurrentTab();
                      }}
                      className="text-[11px] text-[#FD4A01] font-semibold"
                    >
                      {cat.is_active ? 'Скрыть' : 'Включить'}
                    </button>
                  </div>
                ))}
              </div>
              <form
                onSubmit={async (e) => {
                  e.preventDefault();
                  if (!newCategoryName.trim()) return;
                  await createAdminCategory({ name: newCategoryName, sort_order: (categories.length + 1) * 10 });
                  setNewCategoryName('');
                  await refreshCurrentTab();
                }}
                className="flex gap-2"
              >
                <input
                  type="text"
                  placeholder="Новая категория..."
                  value={newCategoryName}
                  onChange={(e) => setNewCategoryName(e.target.value)}
                  className="flex-1 px-3 py-2 rounded-xl bg-[#F7F6F4] text-xs focus:outline-none"
                />
                <button
                  type="submit"
                  className="px-4 py-2 rounded-xl bg-zinc-900 text-white text-xs font-semibold"
                >
                  + Добавить
                </button>
              </form>
            </div>

            {/* Список товаров */}
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-bold">Товары ({products.length})</h2>
              <button
                type="button"
                onClick={() =>
                  setEditingProduct({
                    category_id: categories[0]?.id ?? 1,
                    unit_type: 'weight',
                    price_per_unit_rub: 100,
                    stock_quantity: 5000,
                    allow_jar_packaging: false,
                    images: [],
                    popularity_score: 50,
                    is_active: true,
                  })
                }
                className="px-4 py-2.5 rounded-xl bg-[#FD4A01] text-white text-xs font-semibold flex items-center gap-1.5 shadow-xs"
              >
                <Plus className="w-4 h-4" />
                <span>Новый товар</span>
              </button>
            </div>

            <div className="space-y-2.5">
              {products.map((p) => (
                <div
                  key={p.id}
                  className={`bg-white p-3.5 rounded-2xl shadow-2xs flex flex-col sm:flex-row sm:items-center justify-between gap-3 ${
                    !p.is_active ? 'opacity-60' : ''
                  }`}
                >
                  <div className="flex items-center gap-3 min-w-0">
                    {p.images[0] ? (
                      <button
                        type="button"
                        onClick={() => setLightbox({ photos: p.images, index: 0 })}
                        className="w-12 h-12 rounded-xl overflow-hidden shrink-0 border border-zinc-200 cursor-zoom-in"
                      >
                        <img
                          src={p.images[0]}
                          alt={p.name}
                          className="w-full h-full object-cover"
                        />
                      </button>
                    ) : (
                      <div className="w-12 h-12 rounded-xl bg-[#F7F6F4] flex items-center justify-center text-[10px] font-bold text-zinc-400 shrink-0">
                        Фото
                      </div>
                    )}
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5">
                        <span className="text-xs font-bold text-zinc-900 truncate">{p.name}</span>
                        {(p.discount_percent ?? 0) > 0 && (
                          <span className="px-1.5 py-0.5 rounded bg-[#FFF2EC] text-[#FD4A01] text-[10px] font-bold shrink-0">
                            -{p.discount_percent}%
                          </span>
                        )}
                      </div>
                      <div className="text-[11px] text-zinc-500">
                        {p.category_name} · <b>{formatRub(p.price_per_unit_rub)}</b>
                        {p.old_price_per_unit_rub && p.old_price_per_unit_rub > p.price_per_unit_rub && (
                          <span className="text-zinc-400 line-through ml-1">
                            {formatRub(p.old_price_per_unit_rub)}
                          </span>
                        )}{' '}
                        / {p.unit_type === 'weight' ? '100 г' : '1 шт.'}
                      </div>
                    </div>
                  </div>

                  <div className="flex items-center gap-2 shrink-0">
                    <div className="flex items-center gap-1 bg-[#F7F6F4] px-2 py-1 rounded-xl">
                      <input
                        type="number"
                        min={0}
                        value={stockDrafts[p.id] ?? p.stock_quantity}
                        onChange={(e) =>
                          setStockDrafts({ ...stockDrafts, [p.id]: e.target.value })
                        }
                        className="w-20 text-xs font-semibold text-right bg-transparent focus:outline-none"
                      />
                      <span className="text-[11px] text-zinc-400">
                        {p.unit_type === 'weight' ? 'г' : 'шт'}
                      </span>
                      <button
                        type="button"
                        onClick={async () => {
                          const val = Number(stockDrafts[p.id] ?? p.stock_quantity);
                          await quickPatchProductStock(p.id, val);
                          showToast(`Остаток «${p.name}» сохранён`);
                          await refreshCurrentTab();
                        }}
                        className="ml-1 p-1 rounded-lg bg-white text-emerald-700 shadow-2xs"
                        title="Сохранить остаток"
                      >
                        <Check className="w-3.5 h-3.5" />
                      </button>
                    </div>

                    <button
                      type="button"
                      onClick={() => setEditingProduct(p)}
                      className="px-3 py-2 rounded-xl bg-zinc-100 text-xs font-semibold text-zinc-800"
                    >
                      Изменить
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* 4. МОДЕРАЦИЯ ОТЗЫВОВ */}
        {tab === 'reviews' && (
          <div className="space-y-4">
            <div className="flex gap-1.5">
              {[
                { id: 'pending', label: 'На проверке' },
                { id: 'approved', label: 'Опубликованные' },
                { id: 'rejected', label: 'Отклонённые' },
                { id: 'all', label: 'Все' },
              ].map((f) => (
                <button
                  key={f.id}
                  type="button"
                  onClick={() => setReviewFilter(f.id)}
                  className={`px-3.5 py-2 rounded-xl text-xs font-semibold ${
                    reviewFilter === f.id ? 'bg-[#FD4A01] text-white' : 'bg-white text-zinc-600'
                  }`}
                >
                  {f.label}
                </button>
              ))}
            </div>

            {reviews.length === 0 ? (
              <div className="bg-white p-8 rounded-2xl text-center text-xs text-zinc-500">
                В этом списке отзывов нет
              </div>
            ) : (
              <div className="space-y-3">
                {reviews.map((rev) => {
                  const revPhotos =
                    rev.photo_urls && rev.photo_urls.length > 0
                      ? rev.photo_urls
                      : rev.photo_url
                        ? [rev.photo_url]
                        : [];
                  return (
                    <div key={rev.id} className="bg-white p-4 rounded-2xl shadow-2xs space-y-2.5">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="text-xs flex flex-wrap items-center gap-1.5">
                          <b>{rev.product_name}</b>
                          <span className="text-zinc-400">· заказ #{rev.order_number} · от</span>
                          <b>{rev.author_name}</b>
                          {rev.author_username && (
                            <span className="text-zinc-500">(@{rev.author_username})</span>
                          )}
                          <span
                            className={`px-1.5 py-0.5 rounded text-[10px] font-semibold ${
                              rev.author_platform === 'max'
                                ? 'bg-indigo-50 text-indigo-700'
                                : 'bg-sky-50 text-sky-700'
                            }`}
                          >
                            {rev.author_platform === 'max' ? 'MAX' : 'Telegram'}
                          </span>
                        </div>
                        <span className="text-amber-500 text-xs font-bold">
                          {'★'.repeat(rev.rating)}
                        </span>
                      </div>
                      {rev.text && <p className="text-xs text-zinc-700 leading-relaxed">{rev.text}</p>}
                      {revPhotos.length > 0 && (
                        <div className="flex flex-wrap gap-2 pt-0.5">
                          {revPhotos.map((pUrl, pIdx) => (
                            <button
                              key={pUrl + pIdx}
                              type="button"
                              onClick={() => setLightbox({ photos: revPhotos, index: pIdx })}
                              title="Нажмите для увеличения"
                              className="w-24 h-24 rounded-xl overflow-hidden border border-zinc-200 hover:border-[#FD4A01] cursor-zoom-in transition"
                            >
                              <img
                                src={pUrl}
                                alt={`Фото отзыва ${pIdx + 1}`}
                                className="w-full h-full object-cover"
                              />
                            </button>
                          ))}
                        </div>
                      )}
                      <div className="flex gap-2 pt-1">
                        <button
                          type="button"
                          onClick={async () => {
                            await moderateAdminReview(rev.id, 'approved');
                            showToast('Отзыв опубликован и рейтинг пересчитан');
                            await refreshCurrentTab();
                          }}
                          className="px-4 py-2 rounded-xl bg-emerald-600 text-white text-xs font-semibold"
                        >
                          Одобрить
                        </button>
                        <button
                          type="button"
                          onClick={async () => {
                            await moderateAdminReview(rev.id, 'rejected');
                            showToast('Отзыв отклонён');
                            await refreshCurrentTab();
                          }}
                          className="px-4 py-2 rounded-xl bg-zinc-100 text-zinc-700 text-xs font-semibold"
                        >
                          Отклонить
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        )}

        {/* 5. НАСТРОЙКИ МАГАЗИНА */}
        {tab === 'settings' && shopSettings && (
          <form
            onSubmit={handleSaveSettingsForm}
            className="bg-white p-5 rounded-2xl shadow-2xs space-y-5"
          >
            <h2 className="text-sm font-bold">Тарифы, доставка, лояльность и оплата</h2>

            <div className="grid sm:grid-cols-2 gap-4 text-xs">
              <label className="space-y-1">
                <span className="font-semibold text-zinc-600">Цена пластиковой банки 500 г (₽)</span>
                <input
                  type="number"
                  min={0}
                  value={shopSettings.jar_500g_price_rub}
                  onChange={(e) =>
                    setShopSettings({ ...shopSettings, jar_500g_price_rub: Number(e.target.value) })
                  }
                  className="w-full px-3 py-2.5 rounded-xl bg-[#F7F6F4]"
                />
              </label>

              <label className="space-y-1">
                <span className="font-semibold text-zinc-600">Цена пластиковой банки 1 кг (₽)</span>
                <input
                  type="number"
                  min={0}
                  value={shopSettings.jar_1kg_price_rub}
                  onChange={(e) =>
                    setShopSettings({ ...shopSettings, jar_1kg_price_rub: Number(e.target.value) })
                  }
                  className="w-full px-3 py-2.5 rounded-xl bg-[#F7F6F4]"
                />
              </label>

              <label className="space-y-1">
                <span className="font-semibold text-zinc-600">
                  Бесплатная доставка по Янино-1 от (₽)
                </span>
                <input
                  type="number"
                  min={0}
                  value={shopSettings.yanino_free_delivery_from_rub}
                  onChange={(e) =>
                    setShopSettings({
                      ...shopSettings,
                      yanino_free_delivery_from_rub: Number(e.target.value),
                    })
                  }
                  className="w-full px-3 py-2.5 rounded-xl bg-[#F7F6F4]"
                />
              </label>

              <label className="space-y-1">
                <span className="font-semibold text-zinc-600">
                  Стоимость доставки ниже порога (₽)
                </span>
                <input
                  type="number"
                  min={0}
                  value={shopSettings.yanino_delivery_fee_rub}
                  onChange={(e) =>
                    setShopSettings({
                      ...shopSettings,
                      yanino_delivery_fee_rub: Number(e.target.value),
                    })
                  }
                  className="w-full px-3 py-2.5 rounded-xl bg-[#F7F6F4]"
                />
              </label>

              <label className="space-y-1">
                <span className="font-semibold text-zinc-600">
                  Процент на благотворительность (%)
                </span>
                <input
                  type="number"
                  min={0}
                  max={100}
                  value={shopSettings.charity_percent}
                  onChange={(e) =>
                    setShopSettings({ ...shopSettings, charity_percent: Number(e.target.value) })
                  }
                  className="w-full px-3 py-2.5 rounded-xl bg-[#F7F6F4]"
                />
              </label>

              <label className="space-y-1">
                <span className="font-semibold text-zinc-600">Кэшбэк баллами с покупки (%)</span>
                <input
                  type="number"
                  min={0}
                  max={100}
                  value={shopSettings.bonus_cashback_percent}
                  onChange={(e) =>
                    setShopSettings({
                      ...shopSettings,
                      bonus_cashback_percent: Number(e.target.value),
                    })
                  }
                  className="w-full px-3 py-2.5 rounded-xl bg-[#F7F6F4]"
                />
              </label>

              <label className="space-y-1">
                <span className="font-semibold text-zinc-600">
                  Бонус другу по рефералке (баллов)
                </span>
                <input
                  type="number"
                  min={0}
                  value={shopSettings.referral_friend_bonus_rub}
                  onChange={(e) =>
                    setShopSettings({
                      ...shopSettings,
                      referral_friend_bonus_rub: Number(e.target.value),
                    })
                  }
                  className="w-full px-3 py-2.5 rounded-xl bg-[#F7F6F4]"
                />
              </label>

              <label className="space-y-1">
                <span className="font-semibold text-zinc-600">
                  Бонус пригласившему после оплаты друга
                </span>
                <input
                  type="number"
                  min={0}
                  value={shopSettings.referral_inviter_bonus_rub}
                  onChange={(e) =>
                    setShopSettings({
                      ...shopSettings,
                      referral_inviter_bonus_rub: Number(e.target.value),
                    })
                  }
                  className="w-full px-3 py-2.5 rounded-xl bg-[#F7F6F4]"
                />
              </label>

              <label className="space-y-1">
                <span className="font-semibold text-zinc-600">
                  Информационный канал бренда в Telegram
                </span>
                <input
                  type="url"
                  placeholder="https://t.me/orexa_channel"
                  value={shopSettings.tg_channel_url ?? ''}
                  onChange={(e) =>
                    setShopSettings({ ...shopSettings, tg_channel_url: e.target.value })
                  }
                  className="w-full px-3 py-2.5 rounded-xl bg-[#F7F6F4]"
                />
              </label>

              <label className="space-y-1">
                <span className="font-semibold text-zinc-600">
                  Информационный канал бренда в MAX
                </span>
                <input
                  type="url"
                  placeholder="https://max.ru/join/..."
                  value={shopSettings.max_channel_url ?? ''}
                  onChange={(e) =>
                    setShopSettings({ ...shopSettings, max_channel_url: e.target.value })
                  }
                  className="w-full px-3 py-2.5 rounded-xl bg-[#F7F6F4]"
                />
              </label>

              <label className="space-y-1">
                <span className="font-semibold text-zinc-600">Ссылка на бота магазина в MAX</span>
                <input
                  type="url"
                  placeholder="https://max.ru/orexa_max_bot"
                  value={shopSettings.max_bot_url ?? ''}
                  onChange={(e) =>
                    setShopSettings({ ...shopSettings, max_bot_url: e.target.value })
                  }
                  className="w-full px-3 py-2.5 rounded-xl bg-[#F7F6F4]"
                />
              </label>

              <label className="space-y-1">
                <span className="font-semibold text-zinc-600">Ссылка на магазин Ozon (архив/справка)</span>
                <input
                  type="url"
                  value={shopSettings.ozon_url}
                  onChange={(e) => setShopSettings({ ...shopSettings, ozon_url: e.target.value })}
                  className="w-full px-3 py-2.5 rounded-xl bg-[#F7F6F4]"
                />
              </label>

              <label className="space-y-1">
                <span className="font-semibold text-zinc-600">
                  Ссылка на Wildberries (если есть)
                </span>
                <input
                  type="url"
                  placeholder="https://www.wildberries.ru/..."
                  value={shopSettings.wb_url}
                  onChange={(e) => setShopSettings({ ...shopSettings, wb_url: e.target.value })}
                  className="w-full px-3 py-2.5 rounded-xl bg-[#F7F6F4]"
                />
              </label>

              <label className="space-y-1">
                <span className="font-semibold text-zinc-600">
                  ТГ-канал для автопубликации отзывов (по желанию)
                </span>
                <input
                  type="text"
                  placeholder="@orexa_reviews или -100..."
                  value={shopSettings.reviews_channel_id}
                  onChange={(e) =>
                    setShopSettings({ ...shopSettings, reviews_channel_id: e.target.value })
                  }
                  className="w-full px-3 py-2.5 rounded-xl bg-[#F7F6F4]"
                />
              </label>

              <label className="space-y-1">
                <span className="font-semibold text-zinc-600">
                  Контакт поддержки в Telegram (@ник продавца)
                </span>
                <input
                  type="text"
                  placeholder="@orexa_support (если пусто — чат внутри бота)"
                  value={shopSettings.support_tg_username}
                  onChange={(e) =>
                    setShopSettings({ ...shopSettings, support_tg_username: e.target.value })
                  }
                  className="w-full px-3 py-2.5 rounded-xl bg-[#F7F6F4]"
                />
              </label>

              <label className="space-y-1">
                <span className="font-semibold text-zinc-600">
                  ID приватной группы поддержки с Темами
                </span>
                <input
                  type="text"
                  placeholder="-100... (или команда /bind_support в группе)"
                  value={shopSettings.support_forum_chat_id}
                  onChange={(e) =>
                    setShopSettings({ ...shopSettings, support_forum_chat_id: e.target.value })
                  }
                  className="w-full px-3 py-2.5 rounded-xl bg-[#F7F6F4]"
                />
                <span className="text-[11px] text-zinc-400 block">
                  Добавьте бота админом в закрытую группу с включёнными Темами и напишите там /bind_support
                </span>
              </label>

              <label className="space-y-1">
                <span className="font-semibold text-zinc-600">Режим интернет-эквайринга</span>
                <select
                  value={shopSettings.payment_mode}
                  onChange={(e) =>
                    setShopSettings({
                      ...shopSettings,
                      payment_mode: e.target.value as AdminShopSettings['payment_mode'],
                    })
                  }
                  className="w-full px-3 py-2.5 rounded-xl bg-[#F7F6F4]"
                >
                  <option value="demo">Демо-режим (тест без банка)</option>
                  <option value="tbank_test">Т-Банк · Тестовый терминал</option>
                  <option value="tbank_live">Т-Банк · Боевая оплата (СБП и карты)</option>
                </select>
                <span className="text-[11px] text-zinc-400 block">
                  Ключи Т-Банка в .env:{' '}
                  {shopSettings.tbank_keys_configured ? 'прописаны' : 'пока не заданы'}
                </span>
                {shopSettings.payment_mode === 'tbank_live' && !shopSettings.tbank_send_receipt && (
                  <span className="text-[11px] text-amber-700 bg-amber-50 px-2.5 py-1.5 rounded-lg block mt-1">
                    Внимание: для боевого приёма оплат на ИП по 54-ФЗ включите передачу фискального чека (Receipt) ниже.
                  </span>
                )}
              </label>
            </div>

            <div className="pt-3 border-t border-zinc-100 space-y-3 text-xs">
              <label className="flex items-center gap-2 font-semibold cursor-pointer">
                <input
                  type="checkbox"
                  checked={shopSettings.tbank_send_receipt}
                  onChange={(e) =>
                    setShopSettings({ ...shopSettings, tbank_send_receipt: e.target.checked })
                  }
                  className="w-4 h-4 accent-[#FD4A01]"
                />
                <span>Передавать фискальный чек 54-ФЗ (Receipt) в онлайн-кассу Т-Банка</span>
              </label>

              {shopSettings.tbank_send_receipt && (
                <div className="grid sm:grid-cols-2 gap-4 pl-6">
                  <label className="space-y-1">
                    <span className="font-semibold text-zinc-600">Система налогообложения ИП</span>
                    <select
                      value={shopSettings.tbank_taxation}
                      onChange={(e) =>
                        setShopSettings({
                          ...shopSettings,
                          tbank_taxation: e.target.value as AdminShopSettings['tbank_taxation'],
                        })
                      }
                      className="w-full px-3 py-2.5 rounded-xl bg-[#F7F6F4]"
                    >
                      <option value="usn_income">УСН Доходы (6%)</option>
                      <option value="usn_income_outcome">УСН Доходы минус расходы (15%)</option>
                      <option value="patent">Патент (ПСН)</option>
                      <option value="osn">Общая (ОСН)</option>
                      <option value="esn">ЕСХН</option>
                    </select>
                  </label>

                  <label className="space-y-1">
                    <span className="font-semibold text-zinc-600">Ставка НДС в чеке</span>
                    <select
                      value={shopSettings.tbank_vat}
                      onChange={(e) =>
                        setShopSettings({
                          ...shopSettings,
                          tbank_vat: e.target.value as AdminShopSettings['tbank_vat'],
                        })
                      }
                      className="w-full px-3 py-2.5 rounded-xl bg-[#F7F6F4]"
                    >
                      <option value="none">Без НДС (стандарт для ИП на УСН/Патенте)</option>
                      <option value="vat5">НДС 5%</option>
                      <option value="vat7">НДС 7%</option>
                      <option value="vat10">НДС 10%</option>
                      <option value="vat20">НДС 20%</option>
                      <option value="vat22">НДС 22%</option>
                      <option value="vat0">НДС 0%</option>
                    </select>
                  </label>
                </div>
              )}
            </div>

            <div className="pt-3 border-t border-zinc-100 space-y-3 text-xs">
              <div className="font-bold text-zinc-900">
                Реквизиты продавца ИП (для витрины, оферты и проверки Т-Банком)
              </div>
              <div className="grid sm:grid-cols-3 gap-3">
                <label className="space-y-1">
                  <span className="font-semibold text-zinc-600">Наименование ИП / ООО</span>
                  <input
                    type="text"
                    placeholder="ИП Фамилия Имя Отчество"
                    value={shopSettings.seller_legal_name}
                    onChange={(e) =>
                      setShopSettings({ ...shopSettings, seller_legal_name: e.target.value })
                    }
                    className="w-full px-3 py-2.5 rounded-xl bg-[#F7F6F4]"
                  />
                </label>
                <label className="space-y-1">
                  <span className="font-semibold text-zinc-600">ИНН (10 или 12 цифр)</span>
                  <input
                    type="text"
                    placeholder="780000000000"
                    value={shopSettings.seller_inn}
                    onChange={(e) =>
                      setShopSettings({ ...shopSettings, seller_inn: e.target.value })
                    }
                    className="w-full px-3 py-2.5 rounded-xl bg-[#F7F6F4]"
                  />
                </label>
                <label className="space-y-1">
                  <span className="font-semibold text-zinc-600">ОГРНИП / ОГРН (15 или 13 цифр)</span>
                  <input
                    type="text"
                    placeholder="324780000000000"
                    value={shopSettings.seller_ogrnip}
                    onChange={(e) =>
                      setShopSettings({ ...shopSettings, seller_ogrnip: e.target.value })
                    }
                    className="w-full px-3 py-2.5 rounded-xl bg-[#F7F6F4]"
                  />
                </label>
              </div>
            </div>

            <div className="pt-2 border-t border-zinc-100 space-y-2.5 text-xs">
              <label className="flex items-center gap-2 font-semibold cursor-pointer">
                <input
                  type="checkbox"
                  checked={shopSettings.pickup_enabled}
                  onChange={(e) =>
                    setShopSettings({ ...shopSettings, pickup_enabled: e.target.checked })
                  }
                  className="w-4 h-4 accent-[#FD4A01]"
                />
                <span>Разрешить самовывоз в Янино-1</span>
              </label>
              {shopSettings.pickup_enabled && (
                <input
                  type="text"
                  placeholder="Точный адрес и часы самовывоза"
                  value={shopSettings.pickup_address}
                  onChange={(e) =>
                    setShopSettings({ ...shopSettings, pickup_address: e.target.value })
                  }
                  className="w-full px-3.5 py-2.5 rounded-xl bg-[#F7F6F4]"
                />
              )}
            </div>

            <button
              type="submit"
              disabled={savingSettings}
              className="px-6 py-3 rounded-2xl bg-[#FD4A01] text-white text-xs font-semibold shadow-xs"
            >
              {savingSettings ? 'Сохраняем...' : 'Сохранить все настройки'}
            </button>
          </form>
        )}
      </main>

      {/* Модальное окно создания / редактирования товара */}
      {editingProduct && (
        <div
          className="fixed inset-0 z-50 bg-black/45 backdrop-blur-[2px] flex items-center justify-center p-4 overflow-y-auto"
          onClick={() => setEditingProduct(null)}
        >
          <form
            onSubmit={handleSaveProductModal}
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-lg bg-white rounded-3xl p-5 space-y-3.5 max-h-[92dvh] overflow-y-auto"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-base font-bold">
                {editingProduct.id ? 'Редактирование товара' : 'Новый товар'}
              </h3>
              <button
                type="button"
                onClick={() => setEditingProduct(null)}
                className="w-8 h-8 rounded-full bg-zinc-100 flex items-center justify-center"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="grid sm:grid-cols-2 gap-2.5 text-xs">
              <label className="space-y-1 sm:col-span-2">
                <span className="font-semibold text-zinc-600">Название товара</span>
                <input
                  type="text"
                  required
                  value={editingProduct.name ?? ''}
                  onChange={(e) => setEditingProduct({ ...editingProduct, name: e.target.value })}
                  className="w-full px-3 py-2 rounded-xl bg-[#F7F6F4]"
                />
              </label>

              <label className="space-y-1">
                <span className="font-semibold text-zinc-600">Категория</span>
                <select
                  value={editingProduct.category_id ?? categories[0]?.id}
                  onChange={(e) =>
                    setEditingProduct({ ...editingProduct, category_id: Number(e.target.value) })
                  }
                  className="w-full px-3 py-2 rounded-xl bg-[#F7F6F4]"
                >
                  {categories.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
                </select>
              </label>

              <label className="space-y-1">
                <span className="font-semibold text-zinc-600">Тип учёта</span>
                <select
                  value={editingProduct.unit_type ?? 'weight'}
                  onChange={(e) =>
                    setEditingProduct({
                      ...editingProduct,
                      unit_type: e.target.value as 'weight' | 'piece',
                    })
                  }
                  className="w-full px-3 py-2 rounded-xl bg-[#F7F6F4]"
                >
                  <option value="weight">На развес (шаг 100 г)</option>
                  <option value="piece">Поштучно (1 шт.)</option>
                </select>
              </label>

              <label className="space-y-1">
                <span className="font-semibold text-zinc-600">
                  Цена за {editingProduct.unit_type === 'piece' ? '1 шт.' : '100 г'} (₽)
                </span>
                <input
                  type="number"
                  min={1}
                  required
                  value={editingProduct.price_per_unit_rub ?? 100}
                  onChange={(e) =>
                    setEditingProduct({
                      ...editingProduct,
                      price_per_unit_rub: Number(e.target.value),
                    })
                  }
                  className="w-full px-3 py-2 rounded-xl bg-[#F7F6F4]"
                />
              </label>

              <label className="space-y-1">
                <span className="font-semibold text-zinc-600">
                  Старая цена до скидки (₽, для акции)
                </span>
                <input
                  type="number"
                  min={0}
                  placeholder="Оставьте пустым без скидки"
                  value={editingProduct.old_price_per_unit_rub ?? ''}
                  onChange={(e) =>
                    setEditingProduct({
                      ...editingProduct,
                      old_price_per_unit_rub: e.target.value ? Number(e.target.value) : null,
                    })
                  }
                  className="w-full px-3 py-2 rounded-xl bg-[#F7F6F4]"
                />
              </label>

              <label className="space-y-1 sm:col-span-2">
                <span className="font-semibold text-zinc-600">
                  Остаток ({editingProduct.unit_type === 'piece' ? 'в штуках' : 'в граммах'})
                </span>
                <input
                  type="number"
                  min={0}
                  required
                  value={editingProduct.stock_quantity ?? 0}
                  onChange={(e) =>
                    setEditingProduct({
                      ...editingProduct,
                      stock_quantity: Number(e.target.value),
                    })
                  }
                  className="w-full px-3 py-2 rounded-xl bg-[#F7F6F4]"
                />
              </label>

              <label className="space-y-1 sm:col-span-2">
                <span className="font-semibold text-zinc-600">Краткое описание (в каталоге)</span>
                <input
                  type="text"
                  value={editingProduct.short_description ?? ''}
                  onChange={(e) =>
                    setEditingProduct({ ...editingProduct, short_description: e.target.value })
                  }
                  className="w-full px-3 py-2 rounded-xl bg-[#F7F6F4]"
                />
              </label>

              <label className="space-y-1 sm:col-span-2">
                <span className="font-semibold text-zinc-600">
                  Полное описание (до 10 000 символов)
                </span>
                <textarea
                  rows={4}
                  value={editingProduct.description ?? ''}
                  onChange={(e) =>
                    setEditingProduct({ ...editingProduct, description: e.target.value })
                  }
                  className="w-full px-3 py-2 rounded-xl bg-[#F7F6F4] resize-y"
                />
              </label>

              <label className="space-y-1">
                <span className="font-semibold text-zinc-600">Состав</span>
                <input
                  type="text"
                  value={editingProduct.composition ?? ''}
                  onChange={(e) =>
                    setEditingProduct({ ...editingProduct, composition: e.target.value })
                  }
                  className="w-full px-3 py-2 rounded-xl bg-[#F7F6F4]"
                />
              </label>

              <label className="space-y-1">
                <span className="font-semibold text-zinc-600">Срок хранения</span>
                <input
                  type="text"
                  value={editingProduct.shelf_life ?? ''}
                  onChange={(e) =>
                    setEditingProduct({ ...editingProduct, shelf_life: e.target.value })
                  }
                  className="w-full px-3 py-2 rounded-xl bg-[#F7F6F4]"
                />
              </label>
            </div>

            {/* Фото и видео товара */}
            <div className="space-y-2 text-xs">
              <div className="font-semibold text-zinc-600">
                Фото и видео товара (количество не ограничено, видео MP4/MOV/WEBM до 30 МБ)
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {(editingProduct.images ?? []).map((imgUrl, idx) => {
                  const isVid = /\.(mp4|webm|mov|m4v)(\?|$)/i.test(imgUrl);
                  return (
                    <div key={imgUrl + idx} className="relative">
                      {isVid ? (
                        <div className="relative w-16 h-16 rounded-xl overflow-hidden border border-zinc-200 bg-zinc-900">
                          <video
                            src={imgUrl}
                            muted
                            playsInline
                            preload="metadata"
                            className="w-full h-full object-cover"
                          />
                          <span className="absolute bottom-1 inset-x-1 text-center rounded bg-black/70 text-white text-[8px] font-bold py-0.5">
                            ВИДЕО
                          </span>
                        </div>
                      ) : (
                        <img
                          src={imgUrl}
                          alt="Товар"
                          className="w-16 h-16 rounded-xl object-cover border border-zinc-200"
                        />
                      )}
                      <button
                        type="button"
                        onClick={() =>
                          setEditingProduct({
                            ...editingProduct,
                            images: (editingProduct.images ?? []).filter((_, i) => i !== idx),
                          })
                        }
                        className="absolute -top-1.5 -right-1.5 w-5 h-5 rounded-full bg-zinc-900 text-white text-[10px]"
                      >
                        ×
                      </button>
                    </div>
                  );
                })}

                <label className="w-20 h-16 px-1.5 rounded-xl bg-[#F7F6F4] border border-dashed border-zinc-300 flex flex-col items-center justify-center cursor-pointer text-zinc-500 text-center">
                  <ImagePlus className="w-4 h-4 text-[#FD4A01]" />
                  <span className="text-[10px] mt-0.5 leading-tight">
                    {uploadingProdPhoto ? 'Загрузка...' : 'Фото / Видео'}
                  </span>
                  <input
                    type="file"
                    multiple
                    accept="image/jpeg,image/png,image/webp,video/mp4,video/webm,video/quicktime"
                    onChange={handleUploadProductPhoto}
                    className="hidden"
                  />
                </label>
              </div>
            </div>

            <div className="flex flex-wrap gap-4 text-xs pt-1">
              <label className="flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={editingProduct.allow_jar_packaging ?? false}
                  onChange={(e) =>
                    setEditingProduct({ ...editingProduct, allow_jar_packaging: e.target.checked })
                  }
                  className="accent-[#FD4A01]"
                />
                <span>Доступна фасовка в банки 500г/1кг</span>
              </label>
              <label className="flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={editingProduct.is_active ?? true}
                  onChange={(e) =>
                    setEditingProduct({ ...editingProduct, is_active: e.target.checked })
                  }
                  className="accent-[#FD4A01]"
                />
                <span>Показывать в витрине</span>
              </label>
            </div>

            <div className="flex gap-2">
              {editingProduct.id && (
                <button
                  type="button"
                  onClick={async () => {
                    try {
                      const res = await deleteAdminProduct(editingProduct.id!);
                      showToast(res.archived ? 'Товар перенесён в архив (был в заказах)' : 'Товар удалён');
                      setEditingProduct(null);
                      await refreshCurrentTab();
                    } catch (err: unknown) {
                      showToast(err instanceof Error ? err.message : 'Ошибка удаления');
                    }
                  }}
                  className="px-4 py-3 rounded-2xl bg-red-50 text-red-600 text-xs font-semibold"
                >
                  Удалить
                </button>
              )}
              <button
                type="submit"
                className="flex-1 py-3 rounded-2xl bg-[#FD4A01] text-white text-sm font-semibold"
              >
                Сохранить товар
              </button>
            </div>
          </form>
        </div>
      )}

      {lightbox && (
        <PhotoLightbox
          photos={lightbox.photos}
          initialIndex={lightbox.index}
          onClose={() => setLightbox(null)}
        />
      )}
    </div>
  );
}
