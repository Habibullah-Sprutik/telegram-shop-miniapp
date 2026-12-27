import { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowUpDown, Search, ShoppingBag, Star, Store, UserRound, X } from 'lucide-react';
import type {
  CartLocalItem,
  Category,
  PackagingType,
  ProductListItem,
  PublicSettings,
  SortOption,
} from './types';
import { fetchCategories, fetchProducts, fetchPublicSettings, syncSavedCartApi } from './lib/api';
import { calcItemBaseCostRub, calcPackagingCost, formatQuantity, formatRub } from './lib/format';
import { hapticTap, initTelegramWebApp, isInsideMessenger } from './lib/telegram';
import { ProductVisual } from './components/ProductVisual';
import { ProductSheet } from './components/ProductSheet';
import { CartView } from './components/CartView';
import { ProfileView } from './components/ProfileView';
import { LegalSheet } from './components/LegalSheet';

const CART_STORAGE_KEY = 'orexa_cart_v1';

function makeCartUid(): string {
  if (typeof crypto !== 'undefined' && crypto.randomUUID) {
    return crypto.randomUUID();
  }
  return `ci_${Date.now()}_${Math.random().toString(36).slice(2, 9)}`;
}

export function App() {
  const [activeTab, setActiveTab] = useState<'catalog' | 'cart' | 'profile'>('catalog');
  const [categories, setCategories] = useState<Category[]>([]);
  const [settings, setSettings] = useState<PublicSettings | null>(null);

  const [selectedCategory, setSelectedCategory] = useState<string>('all');
  const [searchQuery, setSearchQuery] = useState<string>('');
  const [debouncedQuery, setDebouncedQuery] = useState<string>('');
  const [sortBy, setSortBy] = useState<SortOption>('popular');
  const [inStockOnly, setInStockOnly] = useState<boolean>(false);

  const [products, setProducts] = useState<ProductListItem[]>([]);
  const [loadingCatalog, setLoadingCatalog] = useState<boolean>(true);
  const [hasLoadedCatalog, setHasLoadedCatalog] = useState<boolean>(false);
  const [openedProduct, setOpenedProduct] = useState<ProductListItem | null>(null);
  const [showLegalSheet, setShowLegalSheet] = useState<boolean>(false);
  const [paymentBanner, setPaymentBanner] = useState<{
    status: 'success' | 'fail';
    orderNumber: string;
  } | null>(null);

  const [cart, setCart] = useState<CartLocalItem[]>(() => {
    try {
      const saved = localStorage.getItem(CART_STORAGE_KEY);
      if (!saved) return [];
      const raw = JSON.parse(saved) as Array<Partial<CartLocalItem>>;
      return raw
        .filter((x): x is CartLocalItem => Boolean(x && x.product && x.quantity && x.packaging_type))
        .map((x) => ({
          ...x,
          uid: x.uid || makeCartUid(),
        }));
    } catch {
      return [];
    }
  });

  useEffect(() => {
    initTelegramWebApp();
    const sp = new URLSearchParams(window.location.search);
    const payState = sp.get('payment');
    const payOrder = sp.get('order');
    if ((payState === 'success' || payState === 'fail') && payOrder) {
      setPaymentBanner({
        status: payState,
        orderNumber: payOrder.replace(/-R[0-9_]+$/, ''),
      });
      if (isInsideMessenger()) {
        setActiveTab('profile');
      }
      sp.delete('payment');
      sp.delete('order');
      const rest = sp.toString();
      window.history.replaceState({}, '', `${window.location.pathname}${rest ? `?${rest}` : ''}`);
    }
    Promise.all([fetchCategories(), fetchPublicSettings()])
      .then(([cats, cfg]) => {
        setCategories(cats);
        setSettings(cfg);
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedQuery(searchQuery), 180);
    return () => window.clearTimeout(timer);
  }, [searchQuery]);

  useEffect(() => {
    if (activeTab !== 'catalog') return;
    let cancelled = false;
    if (!hasLoadedCatalog) {
      setLoadingCatalog(true);
    }
    fetchProducts({
      category: selectedCategory,
      q: debouncedQuery,
      inStockOnly,
      sort: sortBy,
    })
      .then((rows) => {
        if (cancelled) return;
        setProducts(rows);
        setHasLoadedCatalog(true);
        // Синхронизируем цены и остатки в сохранённой корзине по свежим данным каталога
        const byId = new Map(rows.map((p) => [p.id, p]));
        setCart((prev) => {
          let changed = false;
          const updated = prev
            .map((it) => {
              const fresh = byId.get(it.product.id);
              if (!fresh) return it;
              if (
                fresh.price_per_unit_rub !== it.product.price_per_unit_rub ||
                fresh.stock_quantity !== it.product.stock_quantity ||
                fresh.in_stock !== it.product.in_stock
              ) {
                changed = true;
                const clampedQty = fresh.in_stock
                  ? Math.min(it.quantity, fresh.stock_quantity)
                  : it.quantity;
                return { ...it, product: fresh, quantity: clampedQty };
              }
              return it;
            })
            .filter((it) => it.product.in_stock);
          return changed || updated.length !== prev.length ? updated : prev;
        });
      })
      .finally(() => {
        if (!cancelled) setLoadingCatalog(false);
      });

    return () => {
      cancelled = true;
    };
  }, [activeTab, selectedCategory, debouncedQuery, inStockOnly, sortBy]);

  useEffect(() => {
    try {
      localStorage.setItem(CART_STORAGE_KEY, JSON.stringify(cart));
    } catch {
      // Игнорируем переполнение localStorage
    }
  }, [cart]);

  // Автосинхронизация корзины с сервером (внутри Telegram/MAX): корзина не теряется между устройствами,
  // а продавец видит в админке, что люди положили в корзину, но не оформили
  const cartSyncFirstRun = useRef(true);
  useEffect(() => {
    if (!isInsideMessenger()) return;
    if (cartSyncFirstRun.current) {
      cartSyncFirstRun.current = false;
      if (cart.length === 0) return;
    }
    const timer = window.setTimeout(() => {
      syncSavedCartApi(
        cart.map((it) => ({
          product_id: it.product.id,
          quantity: it.quantity,
          packaging_type: it.packaging_type,
        })),
      ).catch(() => {});
    }, 1500);
    return () => window.clearTimeout(timer);
  }, [cart]);

  const addToCart = (product: ProductListItem, quantity: number, packaging: PackagingType) => {
    setCart((prev) => {
      const idx = prev.findIndex(
        (x) => x.product.id === product.id && x.packaging_type === packaging,
      );
      if (idx === -1) {
        return [...prev, { uid: makeCartUid(), product, quantity, packaging_type: packaging }];
      }
      const next = [...prev];
      const combined = Math.min(product.stock_quantity, next[idx].quantity + quantity);
      next[idx] = { ...next[idx], product, quantity: combined };
      return next;
    });
  };

  const updateCartQty = (uid: string, nextQty: number) => {
    setCart((prev) =>
      prev.map((it) =>
        it.uid === uid
          ? { ...it, quantity: Math.min(it.product.stock_quantity, Math.max(1, nextQty)) }
          : it,
      ),
    );
  };

  // Меняем тару СТРОГО НА МЕСТЕ (in-place), чтобы карточка не улетала вниз и экран не прыгал!
  const updateCartPackaging = (uid: string, nextPkg: PackagingType) => {
    setCart((prev) => {
      const targetIdx = prev.findIndex((it) => it.uid === uid);
      if (targetIdx === -1 || prev[targetIdx].packaging_type === nextPkg) return prev;

      const target = prev[targetIdx];
      const duplicateIdx = prev.findIndex(
        (it, i) => i !== targetIdx && it.product.id === target.product.id && it.packaging_type === nextPkg,
      );

      if (duplicateIdx !== -1) {
        // Если точно такой же товар в такой же таре уже есть в другой строке — аккуратно складываем вес
        const next = [...prev];
        next[duplicateIdx] = {
          ...next[duplicateIdx],
          quantity: Math.min(
            target.product.stock_quantity,
            next[duplicateIdx].quantity + target.quantity,
          ),
        };
        next.splice(targetIdx, 1);
        return next;
      }

      const next = [...prev];
      next[targetIdx] = { ...target, packaging_type: nextPkg };
      return next;
    });
  };

  const removeCartItem = (uid: string) => {
    setCart((prev) => prev.filter((it) => it.uid !== uid));
  };

  const clearCart = () => setCart([]);

  const handleRepeatToCart = (
    repeatedItems: Array<{
      product: ProductListItem;
      quantity: number;
      packaging_type: PackagingType;
    }>,
  ) => {
    setCart(
      repeatedItems.map((it) => ({
        uid: makeCartUid(),
        product: it.product,
        quantity: it.quantity,
        packaging_type: it.packaging_type,
      })),
    );
    setActiveTab('cart');
  };

  const cartSummary = useMemo(() => {
    let count = 0;
    let totalRub = 0;
    const byProductId: Record<number, number> = {};

    for (const it of cart) {
      count += 1;
      byProductId[it.product.id] = (byProductId[it.product.id] ?? 0) + it.quantity;
      const base = calcItemBaseCostRub(it.product.unit_type, it.product.price_per_unit_rub, it.quantity);
      const pkg = calcPackagingCost(it.product.unit_type, it.quantity, it.packaging_type, settings);
      totalRub += base + pkg.priceRub;
    }
    return { count, totalRub, byProductId };
  }, [cart, settings]);

  const cycleSort = () => {
    hapticTap();
    setSortBy((prev) => {
      if (prev === 'popular') return 'price_asc';
      if (prev === 'price_asc') return 'price_desc';
      return 'popular';
    });
  };

  const sortLabel =
    sortBy === 'popular' ? 'Популярные' : sortBy === 'price_asc' ? 'Дешевле' : 'Дороже';

  return (
    <div className="min-h-dvh bg-[#F7F6F4] flex justify-center">
      <div className="w-full max-w-[480px] min-h-dvh flex flex-col relative bg-[#F7F6F4]">
        {/* Шапка бренда */}
        <header className="sticky top-0 z-30 bg-[#F7F6F4]/92 backdrop-blur-md px-4 pt-3 pb-2.5 border-b border-zinc-200/60">
          <div className="flex items-center justify-between gap-3">
            <div className="flex items-center gap-2.5">
              <img
                src="/assets/brand/orexa-logo.png"
                alt="OREXA"
                className="w-9 h-9 rounded-xl object-cover shadow-2xs"
              />
              <div>
                <div className="text-base font-extrabold tracking-tight text-zinc-900 leading-none">
                  OREXA
                </div>
                <div className="text-[11px] text-zinc-500 mt-0.5">
                  Янино-1: от {formatRub(settings?.yanino_free_delivery_from_rub ?? 700)} бесплатно
                </div>
              </div>
            </div>

            {activeTab === 'catalog' && (
              <button
                type="button"
                onClick={() => {
                  hapticTap();
                  setInStockOnly((v) => !v);
                }}
                className={`px-2.5 py-1.5 rounded-xl text-[11px] font-semibold transition press-card ${
                  inStockOnly
                    ? 'bg-zinc-900 text-white'
                    : 'bg-white text-zinc-600 border border-zinc-200/80'
                }`}
              >
                В наличии
              </button>
            )}
          </div>

          {activeTab === 'catalog' && (
            <div className="mt-3 space-y-2.5">
              <div className="flex gap-2">
                <div className="relative flex-1">
                  <Search className="w-4 h-4 text-zinc-400 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
                  <input
                    type="text"
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    placeholder="Найти курагу, миндаль, специи, мёд..."
                    className="w-full pl-9 pr-8 py-2 rounded-xl bg-white border border-zinc-200/70 text-xs text-zinc-900 placeholder:text-zinc-400 focus:outline-none focus:ring-2 focus:ring-[#FD4A01]/25"
                  />
                  {searchQuery && (
                    <button
                      type="button"
                      onClick={() => setSearchQuery('')}
                      className="absolute right-2.5 top-1/2 -translate-y-1/2 text-zinc-400 hover:text-zinc-600"
                    >
                      <X className="w-3.5 h-3.5" />
                    </button>
                  )}
                </div>

                <button
                  type="button"
                  onClick={cycleSort}
                  className="px-3 py-2 rounded-xl bg-white border border-zinc-200/70 text-xs font-medium text-zinc-700 flex items-center gap-1.5 shrink-0 press-card"
                >
                  <ArrowUpDown className="w-3.5 h-3.5 text-[#FD4A01]" />
                  <span>{sortLabel}</span>
                </button>
              </div>

              <div className="flex gap-1.5 overflow-x-auto no-scrollbar pb-0.5">
                <button
                  type="button"
                  onClick={() => {
                    hapticTap();
                    setSelectedCategory('all');
                  }}
                  className={`shrink-0 px-3.5 py-1.5 rounded-full text-xs font-semibold transition press-card ${
                    selectedCategory === 'all'
                      ? 'bg-[#FD4A01] text-white shadow-2xs'
                      : 'bg-white text-zinc-700 border border-zinc-200/70'
                  }`}
                >
                  Все
                </button>
                {categories.map((cat) => {
                  const active = selectedCategory === cat.slug;
                  return (
                    <button
                      key={cat.id}
                      type="button"
                      onClick={() => {
                        hapticTap();
                        setSelectedCategory(cat.slug);
                      }}
                      className={`shrink-0 px-3.5 py-1.5 rounded-full text-xs font-semibold transition press-card ${
                        active
                          ? 'bg-[#FD4A01] text-white shadow-2xs'
                          : 'bg-white text-zinc-700 border border-zinc-200/70'
                      }`}
                    >
                      {cat.name}
                    </button>
                  );
                })}
              </div>
            </div>
          )}
        </header>

        {/* Контент активной вкладки */}
        <main className="flex-1">
          {paymentBanner && (
            <div className="px-4 pt-3">
              <div
                className={`p-3.5 rounded-2xl flex items-start justify-between gap-3 text-xs shadow-2xs ${
                  paymentBanner.status === 'success'
                    ? 'bg-emerald-50 border border-emerald-200 text-emerald-950'
                    : 'bg-amber-50 border border-amber-200 text-amber-950'
                }`}
              >
                <div className="space-y-1">
                  <div className="font-bold">
                    {paymentBanner.status === 'success'
                      ? `Оплата по заказу #${paymentBanner.orderNumber} принята!`
                      : `Оплата заказа #${paymentBanner.orderNumber} не завершена`}
                  </div>
                  <div className="text-[11px] opacity-80 leading-relaxed">
                    {paymentBanner.status === 'success'
                      ? 'Чек и уведомление о начале сборки уже отправлены вам в чат бота.'
                      : 'Деньги не списаны. Вы можете оплатить заказ повторно в чате бота или во вкладке Профиль.'}
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => setPaymentBanner(null)}
                  className="p-1 text-zinc-500 hover:text-zinc-800 shrink-0"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>
            </div>
          )}
          {activeTab === 'catalog' && (
            <div className="p-4 pb-32 animate-view-enter">
              {loadingCatalog ? (
                <div className="grid grid-cols-2 gap-3">
                  {Array.from({ length: 6 }).map((_, i) => (
                    <div key={i} className="bg-white rounded-2xl h-64 animate-pulse" />
                  ))}
                </div>
              ) : products.length === 0 ? (
                <div className="py-16 text-center space-y-2">
                  <p className="text-sm font-semibold text-zinc-800">Ничего не нашлось</p>
                  <p className="text-xs text-zinc-500">Попробуйте изменить запрос или категорию</p>
                </div>
              ) : (
                <div className="grid grid-cols-2 gap-3">
                  {products.map((item) => {
                    const inCartQty = cartSummary.byProductId[item.id] ?? 0;
                    const isWeight = item.unit_type === 'weight';

                    return (
                      <div
                        key={item.id}
                        onClick={() => {
                          hapticTap();
                          setOpenedProduct(item);
                        }}
                        className={`bg-white rounded-2xl overflow-hidden flex flex-col shadow-2xs press-card cursor-pointer ${
                          !item.in_stock ? 'opacity-65' : ''
                        }`}
                      >
                        <div className="aspect-square relative bg-[#F7F6F4]">
                          <ProductVisual
                            categorySlug={item.category_slug}
                            name={item.name}
                            images={item.images}
                          />
                          {!item.in_stock && (
                            <span className="absolute top-2 left-2 px-2 py-0.5 rounded-md bg-zinc-900/80 text-white text-[10px] font-semibold">
                              Нет в наличии
                            </span>
                          )}
                          {item.in_stock && (item.discount_percent ?? 0) > 0 && (
                            <span className="absolute top-2 left-2 px-2 py-0.5 rounded-md bg-[#FD4A01] text-white text-[10px] font-bold shadow-2xs">
                              -{item.discount_percent}%
                            </span>
                          )}
                          {item.in_stock && item.reviews_count > 0 && (
                            <span className="absolute bottom-2 left-2 px-1.5 py-0.5 rounded-md bg-white/92 backdrop-blur-xs text-[10px] font-bold text-zinc-800 flex items-center gap-0.5 shadow-2xs">
                              <Star className="w-2.5 h-2.5 fill-amber-400 text-amber-400" />
                              {(item.rating_avg_x10 / 10).toFixed(1)}
                            </span>
                          )}
                          {inCartQty > 0 && (
                            <span className="absolute top-2 right-2 px-2 py-0.5 rounded-md bg-[#FD4A01] text-white text-[10px] font-bold shadow-xs">
                              {formatQuantity(item.unit_type, inCartQty)}
                            </span>
                          )}
                        </div>

                        <div className="p-3 flex-1 flex flex-col justify-between gap-2.5">
                          <div>
                            <h3 className="text-xs font-semibold text-zinc-900 line-clamp-2 leading-snug">
                              {item.name}
                            </h3>
                            <p className="text-[11px] text-zinc-400 line-clamp-1 mt-0.5">
                              {item.short_description}
                            </p>
                          </div>

                          <div className="space-y-2">
                            <div className="tabular-nums">
                              <div className="flex items-baseline flex-wrap gap-1.5 leading-none">
                                <span className="text-sm font-bold text-zinc-900">
                                  {formatRub(item.price_per_unit_rub)}
                                </span>
                                {item.old_price_per_unit_rub &&
                                  item.old_price_per_unit_rub > item.price_per_unit_rub && (
                                    <span className="text-[11px] text-zinc-400 line-through">
                                      {formatRub(item.old_price_per_unit_rub)}
                                    </span>
                                  )}
                                <span className="text-[11px] font-normal text-zinc-500">
                                  / {isWeight ? '100 г' : 'шт.'}
                                </span>
                              </div>
                              {item.price_per_kg_rub !== null && (
                                <div className="text-[10px] text-zinc-400 mt-0.5">
                                  {formatRub(item.price_per_kg_rub)} за 1 кг
                                </div>
                              )}
                            </div>

                            <button
                              type="button"
                              disabled={!item.in_stock}
                              onClick={(e) => {
                                e.stopPropagation();
                                hapticTap();
                                setOpenedProduct(item);
                              }}
                              className={`w-full py-2 rounded-xl text-xs font-semibold transition ${
                                !item.in_stock
                                  ? 'bg-zinc-100 text-zinc-400 cursor-not-allowed'
                                  : inCartQty > 0
                                    ? 'bg-[#FFF2EC] text-[#FD4A01]'
                                    : 'bg-[#F7F6F4] text-zinc-900 hover:bg-zinc-200/70'
                              }`}
                            >
                              {!item.in_stock
                                ? 'Раскуплено'
                                : inCartQty > 0
                                  ? 'Добавить ещё'
                                  : isWeight
                                    ? 'Выбрать вес'
                                    : 'В корзину'}
                            </button>
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}

              {/* Компактный юридический подвал витрины (реквизиты ИП, Оферта, оплата, возврат и 152-ФЗ) */}
              <footer className="mt-8 pt-4 border-t border-zinc-200/70 text-center space-y-1.5">
                {settings?.seller_legal_name && (
                  <div className="text-[11px] text-zinc-400 leading-relaxed">
                    {settings.seller_legal_name}
                    {settings.seller_inn ? ` · ИНН ${settings.seller_inn}` : ''}
                    {settings.seller_ogrnip ? ` · ОГРНИП ${settings.seller_ogrnip}` : ''}
                  </div>
                )}
                <button
                  type="button"
                  onClick={() => setShowLegalSheet(true)}
                  className="text-[11px] font-medium text-zinc-500 hover:text-zinc-800 underline underline-offset-2"
                >
                  Оферта, оплата (СБП / МИР / Т-Банк), доставка, возврат и 152-ФЗ
                </button>
              </footer>
            </div>
          )}

          {activeTab === 'cart' && (
            <CartView
              items={cart}
              settings={settings}
              onUpdateQuantity={updateCartQty}
              onUpdatePackaging={updateCartPackaging}
              onRemoveItem={removeCartItem}
              onClearCart={clearCart}
              onGoCatalog={() => setActiveTab('catalog')}
            />
          )}

          {activeTab === 'profile' && (
            <ProfileView settings={settings} onRepeatToCart={handleRepeatToCart} />
          )}
        </main>

        {/* Плавающая плашка корзины поверх каталога */}
        {activeTab === 'catalog' && cartSummary.count > 0 && (
          <div className="fixed bottom-16 inset-x-0 z-30 flex justify-center px-4 pointer-events-none">
            <div className="w-full max-w-[448px] pointer-events-auto animate-pill-up">
              <button
                type="button"
                onClick={() => {
                  hapticTap();
                  setActiveTab('cart');
                }}
                className="w-full py-3.5 px-4 rounded-2xl bg-zinc-900 text-white shadow-lg flex items-center justify-between text-xs font-semibold press-card tabular-nums"
              >
                <span className="flex items-center gap-2">
                  <ShoppingBag className="w-4 h-4 text-[#FD4A01]" />
                  <span>В корзине {cartSummary.count} поз.</span>
                </span>
                <span>Оформить · {formatRub(cartSummary.totalRub)}</span>
              </button>
            </div>
          </div>
        )}

        {/* Нижняя навигация Mini App */}
        <nav className="fixed bottom-0 inset-x-0 z-30 flex justify-center bg-white/95 backdrop-blur-md border-t border-zinc-200/70">
          <div className="w-full max-w-[480px] grid grid-cols-3 py-1.5 px-2">
            <button
              type="button"
              onClick={() => {
                hapticTap();
                setActiveTab('catalog');
              }}
              className={`flex flex-col items-center gap-0.5 py-1 text-[11px] font-semibold transition ${
                activeTab === 'catalog' ? 'text-[#FD4A01]' : 'text-zinc-400'
              }`}
            >
              <Store className="w-5 h-5" />
              <span>Витрина</span>
            </button>

            <button
              type="button"
              onClick={() => {
                hapticTap();
                setActiveTab('cart');
              }}
              className={`flex flex-col items-center gap-0.5 py-1 text-[11px] font-semibold relative transition ${
                activeTab === 'cart' ? 'text-[#FD4A01]' : 'text-zinc-400'
              }`}
            >
              <div className="relative">
                <ShoppingBag className="w-5 h-5" />
                {cartSummary.count > 0 && (
                  <span className="absolute -top-1.5 -right-2.5 min-w-[16px] h-4 px-1 rounded-full bg-[#FD4A01] text-white text-[10px] font-bold flex items-center justify-center">
                    {cartSummary.count}
                  </span>
                )}
              </div>
              <span>Корзина</span>
            </button>

            <button
              type="button"
              onClick={() => {
                hapticTap();
                setActiveTab('profile');
              }}
              className={`flex flex-col items-center gap-0.5 py-1 text-[11px] font-semibold transition ${
                activeTab === 'profile' ? 'text-[#FD4A01]' : 'text-zinc-400'
              }`}
            >
              <UserRound className="w-5 h-5" />
              <span>Профиль</span>
            </button>
          </div>
        </nav>

        <ProductSheet
          product={openedProduct}
          settings={settings}
          onClose={() => setOpenedProduct(null)}
          onAddToCart={addToCart}
        />

        {showLegalSheet && (
          <LegalSheet settings={settings} onClose={() => setShowLegalSheet(false)} />
        )}
      </div>
    </div>
  );
}
