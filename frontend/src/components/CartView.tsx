import { useEffect, useMemo, useState } from 'react';
import {
  ArrowUpRight,
  CheckCircle2,
  HeartHandshake,
  MapPin,
  Minus,
  Plus,
  ShoppingBag,
  Sparkles,
  Trash2,
  Truck,
} from 'lucide-react';
import type {
  BuyerProfile,
  CartLocalItem,
  DeliveryMethodType,
  OrderOut,
  PackagingType,
  PublicSettings,
} from '../types';
import {
  confirmDemoPaymentApi,
  createOrderApi,
  fetchBuyerProfile,
  fetchCartQuote,
  fetchOrderByNumberApi,
} from '../lib/api';
import {
  calcItemBaseCostRub,
  calcPackagingCost,
  formatPhoneInput,
  formatQuantity,
  formatRub,
} from '../lib/format';
import { getTelegramUser, hapticSuccess, hapticTap, isInsideMessenger, openExternalUrl } from '../lib/telegram';
import { LegalSheet } from './LegalSheet';
import { YaninoMapPicker } from './YaninoMapPicker';

interface Props {
  items: CartLocalItem[];
  settings: PublicSettings | null;
  onUpdateQuantity: (uid: string, nextQty: number) => void;
  onUpdatePackaging: (uid: string, nextPkg: PackagingType) => void;
  onRemoveItem: (uid: string) => void;
  onClearCart: () => void;
  onGoCatalog: () => void;
}

export function CartView({
  items,
  settings,
  onUpdateQuantity,
  onUpdatePackaging,
  onRemoveItem,
  onClearCart,
  onGoCatalog,
}: Props) {
  const [zone, setZone] = useState<'yanino' | 'intercity'>('yanino');
  const [deliveryMethod, setDeliveryMethod] = useState<DeliveryMethodType>('courier_yanino');
  const [useBonuses, setUseBonuses] = useState(false);
  const [ozonCity, setOzonCity] = useState('');
  const effectiveMethod: DeliveryMethodType = zone === 'intercity' ? 'ozon_russia' : deliveryMethod;

  const tgUser = getTelegramUser();
  const [customerName, setCustomerName] = useState(tgUser?.first_name ?? '');
  const [customerPhone, setCustomerPhone] = useState('');
  const [deliveryAddress, setDeliveryAddress] = useState('');
  const [comment, setComment] = useState('');
  const [profileData, setProfileData] = useState<BuyerProfile | null>(null);

  const [serverBonusBalance, setServerBonusBalance] = useState<number | null>(null);
  const [quoteError, setQuoteError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [createdOrder, setCreatedOrder] = useState<OrderOut | null>(null);
  const [confirmingDemo, setConfirmingDemo] = useState(false);
  const [showLegalSheet, setShowLegalSheet] = useState(false);

  useEffect(() => {
    let cancelled = false;
    fetchBuyerProfile()
      .then((prof) => {
        if (cancelled) return;
        setProfileData(prof);
        setServerBonusBalance(prof.bonus_balance_rub);
        setCustomerName((prev) => prev || prof.first_name || '');
        setCustomerPhone((prev) => prev || (prof.phone ? formatPhoneInput(prof.phone) : ''));
        const defAddr = prof.addresses.find((a) => a.is_default) ?? prof.addresses[0];
        if (defAddr) {
          setDeliveryAddress((prev) => prev || defAddr.address_line);
          setComment((prev) => prev || defAddr.comment);
        }
      })
      .catch(() => {
        // Гость вне профиля
      });
    return () => {
      cancelled = true;
    };
  }, []);

  // Мгновенный локальный расчёт сумм без задержки сети и без прыжков интерфейса
  const totals = useMemo(() => {
    let itemsSubtotalRub = 0;
    let packagingTotalRub = 0;

    for (const it of items) {
      itemsSubtotalRub += calcItemBaseCostRub(
        it.product.unit_type,
        it.product.price_per_unit_rub,
        it.quantity,
      );
      packagingTotalRub += calcPackagingCost(
        it.product.unit_type,
        it.quantity,
        it.packaging_type,
        settings,
      ).priceRub;
    }

    const goodsTotalRub = itemsSubtotalRub + packagingTotalRub;
    const freeThreshold = settings?.yanino_free_delivery_from_rub ?? 700;
    const baseDeliveryFee = settings?.yanino_delivery_fee_rub ?? 150;

    const deliveryFeeRub =
      effectiveMethod === 'courier_yanino'
        ? goodsTotalRub >= freeThreshold
          ? 0
          : baseDeliveryFee
        : 0;

    const remainingForFree =
      effectiveMethod === 'courier_yanino' ? Math.max(0, freeThreshold - goodsTotalRub) : 0;
    const progressPct = Math.min(100, Math.round((goodsTotalRub / Math.max(1, freeThreshold)) * 100));

    const availableBonusRub = serverBonusBalance ?? profileData?.bonus_balance_rub ?? 0;
    const maxBonusPct = settings?.max_bonus_pay_percent ?? 30;
    const grossTotal = goodsTotalRub + deliveryFeeRub;

    let bonusSpentRub = 0;
    if (useBonuses && availableBonusRub > 0) {
      const maxByPct = Math.floor((goodsTotalRub * maxBonusPct) / 100);
      const maxLeavingMinPay = Math.max(0, grossTotal - 10);
      bonusSpentRub = Math.min(availableBonusRub, maxByPct, maxLeavingMinPay);
    }

    const totalPayableRub = grossTotal - bonusSpentRub;
    const charityPct = settings?.charity_percent ?? 5;
    const cashbackPct = settings?.bonus_cashback_percent ?? 5;

    const charityAmountRub =
      totalPayableRub > 0 && charityPct > 0
        ? Math.max(1, Math.floor((totalPayableRub * charityPct) / 100))
        : 0;
    const bonusEarnedRub = Math.floor((totalPayableRub * cashbackPct) / 100);

    return {
      itemsSubtotalRub,
      packagingTotalRub,
      goodsTotalRub,
      freeThreshold,
      deliveryFeeRub,
      remainingForFree,
      progressPct,
      availableBonusRub,
      bonusSpentRub,
      totalPayableRub,
      charityAmountRub,
      bonusEarnedRub,
    };
  }, [items, settings, effectiveMethod, useBonuses, serverBonusBalance, profileData]);

  // Фоновая проверка остатков на сервере с debounce (не дёргает вёрстку)
  useEffect(() => {
    if (items.length === 0) {
      setQuoteError(null);
      return;
    }

    let cancelled = false;
    const timer = window.setTimeout(() => {
      fetchCartQuote({
        items: items.map((it) => ({
          product_id: it.product.id,
          quantity: it.quantity,
          packaging_type: it.packaging_type,
        })),
        delivery_method: effectiveMethod,
        use_bonuses: useBonuses,
      })
        .then((q) => {
          if (!cancelled) {
            setServerBonusBalance(q.available_bonus_rub);
            setQuoteError(null);
          }
        })
        .catch((err: unknown) => {
          if (!cancelled) {
            setQuoteError(err instanceof Error ? err.message : 'Ошибка проверки остатков');
          }
        });
    }, 200);

    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [items, effectiveMethod, useBonuses]);

  // Автоматически обновляем экран созданного заказа при возврате покупателя из браузера Т-Банка в Mini App
  useEffect(() => {
    if (!createdOrder || createdOrder.payment_status !== 'pending') return;
    let stopped = false;

    const checkStatus = () => {
      fetchOrderByNumberApi(createdOrder.order_number)
        .then((fresh) => {
          if (stopped) return;
          if (
            fresh.payment_status !== createdOrder.payment_status ||
            fresh.order_status !== createdOrder.order_status
          ) {
            if (fresh.payment_status === 'paid') {
              hapticSuccess();
            }
            setCreatedOrder(fresh);
          }
        })
        .catch(() => {});
    };

    const intervalId = window.setInterval(() => {
      if (document.visibilityState === 'visible') {
        checkStatus();
      }
    }, 3500);
    const onVisible = () => {
      if (document.visibilityState === 'visible') {
        checkStatus();
      }
    };
    document.addEventListener('visibilitychange', onVisible);
    window.addEventListener('focus', checkStatus);

    return () => {
      stopped = true;
      window.clearInterval(intervalId);
      document.removeEventListener('visibilitychange', onVisible);
      window.removeEventListener('focus', checkStatus);
    };
  }, [createdOrder]);

  if (createdOrder) {
    const isDemoUrl = createdOrder.payment_url?.includes('demo_pay=');
    const isPaid = createdOrder.payment_status === 'paid';
    const isAwaitingOzon = createdOrder.payment_status === 'awaiting_delivery_quote';

    const handleConfirmDemo = async () => {
      setConfirmingDemo(true);
      try {
        const updated = await confirmDemoPaymentApi(createdOrder.order_number);
        hapticSuccess();
        setCreatedOrder(updated);
      } catch (err: unknown) {
        setSubmitError(err instanceof Error ? err.message : 'Не удалось подтвердить оплату');
      } finally {
        setConfirmingDemo(false);
      }
    };

    return (
      <div className="p-4 space-y-4 animate-view-enter">
        <div className="bg-white rounded-3xl p-6 text-center space-y-4 shadow-xs">
          <div className="w-14 h-14 rounded-2xl bg-[#FFF2EC] text-[#FD4A01] flex items-center justify-center mx-auto">
            <CheckCircle2 className="w-8 h-8" />
          </div>
          <div>
            <h2 className="text-xl font-bold text-zinc-900">
              {isPaid
                ? `Заказ #${createdOrder.order_number} оплачен`
                : isAwaitingOzon
                  ? `Заявка #${createdOrder.order_number} принята`
                  : `Заказ #${createdOrder.order_number} создан`}
            </h2>
            <p className="text-xs text-zinc-500 mt-1">
              {isPaid
                ? 'Чек отправлен в чат. Мы уже приступаем к сборке.'
                : isAwaitingOzon
                  ? 'Мы рассчитаем доставку Ozon и пришлём кнопку оплаты в этот чат.'
                  : 'Завершите оплату, чтобы заказ сразу ушёл на сборку.'}
            </p>
          </div>

          {isAwaitingOzon && (
            <div className="bg-[#FFF2EC] rounded-2xl p-4 text-left space-y-1.5 text-xs text-zinc-700 leading-relaxed">
              <div className="font-bold text-zinc-900">Что дальше</div>
              <p>
                1. Продавец вручную оформит посылку на ваш номер в Ozon (обычно в течение 15-60 минут в рабочее время) и пришлёт уведомление в этот чат.
              </p>
              <p>
                2. Когда заявка появится в приложении Ozon, откройте её и выберите удобный пункт выдачи на карте.
              </p>
              <p>
                3. Сразу после выбора ПВЗ вам в бот придёт одна кнопка оплаты: товары и доставка одним чеком.
              </p>
            </div>
          )}

          <div className="bg-[#F7F6F4] rounded-2xl p-4 text-left space-y-2 text-xs">
            <div className="flex justify-between">
              <span className="text-zinc-500">
                {isAwaitingOzon ? 'Товары (без доставки Ozon)' : 'Сумма к оплате'}
              </span>
              <span className="font-bold text-zinc-900">{formatRub(createdOrder.total_payable_rub)}</span>
            </div>
            {createdOrder.charity_amount_rub > 0 && (
              <div className="flex justify-between text-emerald-700">
                <span>На благотворительность с заказа</span>
                <span className="font-semibold">{formatRub(createdOrder.charity_amount_rub)}</span>
              </div>
            )}
            {createdOrder.bonus_earned_rub > 0 && (
              <div className="flex justify-between text-zinc-700">
                <span>Кэшбэк баллами</span>
                <span className="font-semibold">+{createdOrder.bonus_earned_rub} баллов</span>
              </div>
            )}
          </div>

          {submitError && (
            <div className="p-3 rounded-xl bg-red-50 text-xs text-red-700 font-medium text-left">
              {submitError}
            </div>
          )}

          {!isPaid && createdOrder.payment_url && !isDemoUrl && (
            <button
              type="button"
              onClick={() => openExternalUrl(createdOrder.payment_url!)}
              className="w-full py-3.5 rounded-2xl bg-[#FD4A01] text-white font-semibold text-sm shadow-xs press-card"
            >
              Оплатить через СБП / Т-Банк ({formatRub(createdOrder.total_payable_rub)})
            </button>
          )}

          {!isPaid && isDemoUrl && (
            <button
              type="button"
              disabled={confirmingDemo}
              onClick={handleConfirmDemo}
              className="w-full py-3.5 rounded-2xl bg-[#FD4A01] text-white font-semibold text-sm shadow-xs disabled:opacity-60 press-card"
            >
              {confirmingDemo
                ? 'Подтверждаем...'
                : `Подтвердить демо-оплату (${formatRub(createdOrder.total_payable_rub)})`}
            </button>
          )}

          <button
            type="button"
            onClick={() => {
              setCreatedOrder(null);
              onGoCatalog();
            }}
            className="w-full py-3 rounded-2xl bg-zinc-100 text-zinc-800 font-semibold text-xs press-card"
          >
            Вернуться в витрину
          </button>
        </div>
      </div>
    );
  }

  if (items.length === 0) {
    return (
      <div className="p-6 flex flex-col items-center justify-center min-h-[65dvh] text-center animate-view-enter">
        <div className="w-16 h-16 rounded-3xl bg-white shadow-2xs flex items-center justify-center text-zinc-400 mb-4">
          <ShoppingBag className="w-7 h-7 stroke-[1.7]" />
        </div>
        <h2 className="text-lg font-bold text-zinc-900">В корзине пока пусто</h2>
        <p className="text-xs text-zinc-500 mt-1 max-w-[240px] leading-relaxed">
          Выберите орехи, сухофрукты или специи от 100 г в каталоге.
        </p>
        <button
          type="button"
          onClick={onGoCatalog}
          className="mt-5 px-6 py-3 rounded-2xl bg-[#FD4A01] text-white text-xs font-semibold shadow-xs press-card"
        >
          Перейти к витрине
        </button>
      </div>
    );
  }

  const handleCheckout = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitError(null);
    setSubmitting(true);
    try {
      const order = await createOrderApi({
        items: items.map((it) => ({
          product_id: it.product.id,
          quantity: it.quantity,
          packaging_type: it.packaging_type,
        })),
        delivery_method: effectiveMethod,
        use_bonuses: useBonuses,
        customer_name: customerName,
        customer_phone: customerPhone,
        delivery_address: effectiveMethod === 'ozon_russia' ? ozonCity : deliveryAddress,
        comment,
      });
      hapticSuccess();
      onClearCart();
      setCreatedOrder(order);
    } catch (err: unknown) {
      setSubmitError(err instanceof Error ? err.message : 'Не удалось оформить заказ');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="p-4 pb-28 space-y-4 animate-view-enter">
      {/* Заголовок корзины */}
      <div className="flex items-center justify-between">
        <h1 className="text-lg font-bold text-zinc-900">Корзина</h1>
        <button
          type="button"
          onClick={onClearCart}
          className="text-xs font-medium text-zinc-400 hover:text-zinc-600 flex items-center gap-1"
        >
          <Trash2 className="w-3.5 h-3.5" />
          <span>Очистить</span>
        </button>
      </div>

      {/* Позиции (стабильный uid исключает любые перестановки и прыжки при смене тары/веса) */}
      <div className="bg-white rounded-2xl divide-y divide-zinc-100 shadow-2xs">
        {items.map((it) => {
          const isWeight = it.product.unit_type === 'weight';
          const step = isWeight ? 100 : 1;
          const minQty = isWeight ? 100 : 1;
          const base = calcItemBaseCostRub(
            it.product.unit_type,
            it.product.price_per_unit_rub,
            it.quantity,
          );
          const pkg = calcPackagingCost(
            it.product.unit_type,
            it.quantity,
            it.packaging_type,
            settings,
          );

          return (
            <div key={it.uid} className="p-3.5 space-y-2.5">
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <div className="text-sm font-semibold text-zinc-900 leading-snug">
                    {it.product.name}
                  </div>
                  <div className="text-[11px] text-zinc-500 mt-0.5 tabular-nums">
                    {formatQuantity(it.product.unit_type, it.quantity)}
                    {it.product.allow_jar_packaging
                      ? ` · ${pkg.label}${pkg.priceRub > 0 ? ` (+${pkg.priceRub} ₽)` : ''}`
                      : ''}
                  </div>
                </div>
                <div className="text-sm font-bold text-zinc-900 shrink-0 tabular-nums">
                  {formatRub(base + pkg.priceRub)}
                </div>
              </div>

              <div className="flex items-center justify-between gap-2">
                {it.product.allow_jar_packaging ? (
                  <div className="inline-flex rounded-xl bg-[#F7F6F4] p-0.5 text-[11px] font-medium">
                    {(
                      [
                        { id: 'bag', label: 'Пакет' },
                        { id: 'jar_500g', label: 'Банка 500г' },
                        { id: 'jar_1kg', label: 'Банка 1кг' },
                      ] as const
                    ).map((opt) => (
                      <button
                        key={opt.id}
                        type="button"
                        onClick={() => {
                          hapticTap();
                          onUpdatePackaging(it.uid, opt.id);
                        }}
                        className={`px-2 py-1 rounded-lg transition-colors duration-150 ${
                          it.packaging_type === opt.id
                            ? 'bg-white text-zinc-900 shadow-2xs font-semibold'
                            : 'text-zinc-500'
                        }`}
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                ) : (
                  <span className="text-[11px] text-zinc-400">
                    {isWeight ? 'На развес (шаг 100 г)' : 'Поштучно'}
                  </span>
                )}

                <div className="inline-flex items-center gap-1.5 bg-[#F7F6F4] rounded-xl px-1.5 py-1">
                  <button
                    type="button"
                    onClick={() => {
                      hapticTap();
                      if (it.quantity <= minQty) {
                        onRemoveItem(it.uid);
                      } else {
                        onUpdateQuantity(it.uid, it.quantity - step);
                      }
                    }}
                    className="w-6 h-6 rounded-lg bg-white flex items-center justify-center text-zinc-700 shadow-2xs active:scale-95 transition"
                  >
                    <Minus className="w-3.5 h-3.5" />
                  </button>
                  <span className="text-xs font-semibold text-zinc-900 min-w-[50px] text-center tabular-nums">
                    {formatQuantity(it.product.unit_type, it.quantity)}
                  </span>
                  <button
                    type="button"
                    disabled={it.quantity + step > it.product.stock_quantity}
                    onClick={() => {
                      hapticTap();
                      onUpdateQuantity(it.uid, it.quantity + step);
                    }}
                    className="w-6 h-6 rounded-lg bg-white flex items-center justify-center text-zinc-700 disabled:text-zinc-300 shadow-2xs active:scale-95 transition"
                  >
                    <Plus className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>
            </div>
          );
        })}
      </div>

      {/* Переключатель зоны доставки: Янино-1 или Другой город (Ozon) */}
      <div className="bg-white rounded-2xl p-3.5 space-y-3.5 shadow-2xs">
        <div className="grid grid-cols-2 gap-1.5 bg-[#F7F6F4] p-1 rounded-xl">
          <button
            type="button"
            onClick={() => setZone('yanino')}
            className={`py-2 rounded-lg text-xs font-semibold transition ${
              zone === 'yanino' ? 'bg-white text-zinc-900 shadow-2xs' : 'text-zinc-500'
            }`}
          >
            Пос. Янино-1
          </button>
          <button
            type="button"
            onClick={() => setZone('intercity')}
            className={`py-2 rounded-lg text-xs font-semibold transition ${
              zone === 'intercity' ? 'bg-white text-zinc-900 shadow-2xs' : 'text-zinc-500'
            }`}
          >
            Другой город РФ
          </button>
        </div>

        <form onSubmit={handleCheckout} className="space-y-3.5">
          {zone === 'intercity' ? (
            <div className="bg-[#FFF2EC] p-3 rounded-xl space-y-1 text-xs text-zinc-700 leading-relaxed">
              <div className="font-bold text-zinc-900 flex items-center gap-1.5">
                <Truck className="w-4 h-4 text-[#FD4A01] shrink-0" />
                <span>Ozon Доставка в удобный ПВЗ (единая оплата)</span>
              </div>
              <p>
                Укажите телефон от вашего приложения Ozon и город. Мы отправим заявку в Ozon, вы выберете свой ПВЗ на карте, после чего в бот придёт <b>один общий счёт</b> (товары + доставка).
              </p>
            </div>
          ) : (
            <>
              {/* Шкала бесплатной доставки по Янино-1 */}
              <div className="bg-[#F7F6F4] p-3 rounded-xl space-y-2">
                <div className="flex items-center justify-between text-xs tabular-nums">
                  <span className="font-medium text-zinc-700 flex items-center gap-1.5">
                    <Truck className="w-4 h-4 text-[#FD4A01]" />
                    {totals.remainingForFree === 0
                      ? 'Бесплатная доставка по Янино-1'
                      : `До бесплатной доставки ещё ${formatRub(totals.remainingForFree)}`}
                  </span>
                  <span className="text-[11px] font-semibold text-zinc-500">
                    от {formatRub(totals.freeThreshold)}
                  </span>
                </div>
                <div className="h-1.5 rounded-full bg-zinc-200 overflow-hidden">
                  <div
                    className={`h-full transition-all duration-300 ${
                      totals.remainingForFree === 0 ? 'bg-emerald-500' : 'bg-[#FD4A01]'
                    }`}
                    style={{ width: `${totals.progressPct}%` }}
                  />
                </div>
              </div>

              {settings?.pickup_enabled && (
                <div className="grid grid-cols-2 gap-1.5 bg-[#F7F6F4] p-1 rounded-xl">
                  <button
                    type="button"
                    onClick={() => setDeliveryMethod('courier_yanino')}
                    className={`py-1.5 rounded-lg text-xs font-semibold ${
                      deliveryMethod === 'courier_yanino' ? 'bg-white text-zinc-900 shadow-2xs' : 'text-zinc-500'
                    }`}
                  >
                    Доставка курьером
                  </button>
                  <button
                    type="button"
                    onClick={() => setDeliveryMethod('pickup_yanino')}
                    className={`py-1.5 rounded-lg text-xs font-semibold ${
                      deliveryMethod === 'pickup_yanino' ? 'bg-white text-zinc-900 shadow-2xs' : 'text-zinc-500'
                    }`}
                  >
                    Самовывоз
                  </button>
                </div>
              )}
            </>
          )}

          {/* Поля контактов и адрес / город */}
          <div className="space-y-2.5">
            <div className="grid grid-cols-2 gap-2">
              <input
                type="text"
                required
                placeholder="Ваше имя"
                value={customerName}
                onChange={(e) => setCustomerName(e.target.value)}
                className="w-full px-3.5 py-2.5 rounded-xl bg-[#F7F6F4] text-sm text-zinc-900 placeholder:text-zinc-400 focus:outline-none focus:ring-2 focus:ring-[#FD4A01]/30"
              />
              <input
                type="tel"
                required
                placeholder={zone === 'intercity' ? 'Телефон из Ozon' : '+7 (999) 000-00-00'}
                value={customerPhone}
                onChange={(e) => setCustomerPhone(formatPhoneInput(e.target.value))}
                className="w-full px-3.5 py-2.5 rounded-xl bg-[#F7F6F4] text-sm text-zinc-900 placeholder:text-zinc-400 focus:outline-none focus:ring-2 focus:ring-[#FD4A01]/30"
              />
            </div>

            {zone === 'intercity' ? (
              <div className="relative">
                <MapPin className="w-4 h-4 text-[#FD4A01] absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
                <input
                  type="text"
                  required
                  placeholder="Город доставки (например: г. Москва)"
                  value={ozonCity}
                  onChange={(e) => setOzonCity(e.target.value)}
                  className="w-full pl-9 pr-3.5 py-2.5 rounded-xl bg-[#F7F6F4] text-sm text-zinc-900 placeholder:text-zinc-400 focus:outline-none focus:ring-2 focus:ring-[#FD4A01]/30"
                />
              </div>
            ) : deliveryMethod === 'courier_yanino' ? (
              <div className="space-y-2">
                {profileData && profileData.addresses.length > 0 && (
                  <div className="flex items-center gap-1.5 overflow-x-auto no-scrollbar pb-0.5">
                    {profileData.addresses.map((addr) => {
                      const active = deliveryAddress === addr.address_line;
                      return (
                        <button
                          key={addr.id}
                          type="button"
                          onClick={() => {
                            hapticTap();
                            setDeliveryAddress(addr.address_line);
                            if (addr.comment) setComment(addr.comment);
                          }}
                          className={`shrink-0 max-w-[230px] truncate px-2.5 py-1.5 rounded-lg text-[11px] font-medium transition ${
                            active
                              ? 'bg-[#FFF2EC] text-[#FD4A01] border border-[#FD4A01]/40'
                              : 'bg-[#F7F6F4] text-zinc-700 hover:bg-zinc-200/70'
                          }`}
                        >
                          {addr.address_line}
                        </button>
                      );
                    })}
                  </div>
                )}

                <YaninoMapPicker
                  value={deliveryAddress}
                  onChange={setDeliveryAddress}
                  required
                />
              </div>
            ) : (
              <div className="p-3 rounded-xl bg-[#F7F6F4] text-xs text-zinc-700">
                Адрес самовывоза: <span className="font-semibold">{settings?.pickup_address}</span>
              </div>
            )}

            <input
              type="text"
              placeholder={
                zone === 'intercity'
                  ? 'Комментарий к заказу (необязательно)'
                  : 'Комментарий (домофон, подъезд, этаж)'
              }
              value={comment}
              onChange={(e) => setComment(e.target.value)}
              className="w-full px-3.5 py-2.5 rounded-xl bg-[#F7F6F4] text-sm text-zinc-900 placeholder:text-zinc-400 focus:outline-none focus:ring-2 focus:ring-[#FD4A01]/30"
            />
          </div>

          {totals.availableBonusRub > 0 && (
            <label className="flex items-center justify-between p-3 rounded-xl bg-[#F7F6F4] cursor-pointer">
              <div className="flex items-center gap-2">
                <Sparkles className="w-4 h-4 text-[#FD4A01]" />
                <div>
                  <div className="text-xs font-semibold text-zinc-900">
                    Списать баллы ({totals.availableBonusRub} доступно)
                  </div>
                  <div className="text-[11px] text-zinc-500">
                    До {settings?.max_bonus_pay_percent ?? 30}% стоимости корзины
                  </div>
                </div>
              </div>
              <input
                type="checkbox"
                checked={useBonuses}
                onChange={(e) => setUseBonuses(e.target.checked)}
                className="w-4 h-4 accent-[#FD4A01]"
              />
            </label>
          )}

          {totals.charityAmountRub > 0 && (
            <div className="p-3 rounded-xl bg-emerald-50/80 border border-emerald-200/70 flex items-center gap-2.5">
              <div className="w-8 h-8 rounded-lg bg-emerald-100 text-emerald-700 flex items-center justify-center shrink-0">
                <HeartHandshake className="w-4 h-4" />
              </div>
              <div className="text-xs text-emerald-950 leading-snug tabular-nums">
                С вашей покупки <b>{formatRub(totals.charityAmountRub)}</b> (
                {settings?.charity_percent ?? 5}%) направим на благотворительность.
              </div>
            </div>
          )}

          {/* Итоговая сводка */}
          <div className="space-y-1.5 pt-2 border-t border-zinc-100 text-xs tabular-nums">
            <div className="flex justify-between text-zinc-500">
              <span>Товары</span>
              <span>{formatRub(totals.itemsSubtotalRub)}</span>
            </div>
            {totals.packagingTotalRub > 0 && (
              <div className="flex justify-between text-zinc-500">
                <span>Упаковка (банки)</span>
                <span>+{formatRub(totals.packagingTotalRub)}</span>
              </div>
            )}
            <div className="flex justify-between text-zinc-500">
              <span>{zone === 'intercity' ? 'Доставка Ozon в ПВЗ' : 'Доставка по Янино-1'}</span>
              <span>
                {zone === 'intercity'
                  ? 'рассчитаем по ПВЗ'
                  : totals.deliveryFeeRub === 0
                    ? 'Бесплатно'
                    : formatRub(totals.deliveryFeeRub)}
              </span>
            </div>
            {totals.bonusSpentRub > 0 && (
              <div className="flex justify-between text-[#FD4A01] font-medium">
                <span>Списано баллов</span>
                <span>-{formatRub(totals.bonusSpentRub)}</span>
              </div>
            )}
            {totals.bonusEarnedRub > 0 && (
              <div className="flex justify-between text-zinc-500">
                <span>Начислим кэшбэк</span>
                <span>+{totals.bonusEarnedRub} баллов</span>
              </div>
            )}
            <div className="flex justify-between text-base font-bold text-zinc-900 pt-1.5">
              <span>{zone === 'intercity' ? 'Товары (до расчёта ПВЗ)' : 'К оплате'}</span>
              <span>{formatRub(totals.totalPayableRub)}</span>
            </div>
          </div>

          {(quoteError || submitError) && (
            <div className="p-3 rounded-xl bg-red-50 text-xs text-red-700 font-medium space-y-2.5">
              <div>{submitError || quoteError}</div>
              {!isInsideMessenger() && (
                <div className="grid grid-cols-2 gap-2 pt-0.5">
                  <a
                    href={`https://t.me/${(settings?.bot_username || 'orexa_shop_bot').replace(/^@/, '')}`}
                    target="_blank"
                    rel="noreferrer"
                    className="py-2.5 px-3 rounded-xl bg-[#FD4A01] text-white text-xs font-semibold flex items-center justify-center gap-1 press-card"
                  >
                    <span>В Telegram</span>
                    <ArrowUpRight className="w-3.5 h-3.5" />
                  </a>
                  <a
                    href={settings?.max_bot_url || 'https://max.ru/orexa_max_bot'}
                    target="_blank"
                    rel="noreferrer"
                    className="py-2.5 px-3 rounded-xl bg-zinc-900 text-white text-xs font-semibold flex items-center justify-center gap-1 press-card"
                  >
                    <span>В MAX</span>
                    <ArrowUpRight className="w-3.5 h-3.5" />
                  </a>
                </div>
              )}
            </div>
          )}

          <button
            type="submit"
            disabled={submitting || Boolean(quoteError)}
            className="w-full py-3.5 px-5 rounded-2xl bg-[#FD4A01] active:bg-[#E04100] disabled:opacity-50 text-white font-semibold text-sm flex items-center justify-between shadow-sm press-card tabular-nums"
          >
            <span>
              {submitting
                ? 'Оформляем...'
                : zone === 'intercity'
                  ? 'Отправить на расчёт Ozon'
                  : 'Оплатить заказ (СБП / Карта)'}
            </span>
            <span>{formatRub(totals.totalPayableRub)}</span>
          </button>

          <p className="text-[11px] text-zinc-400 leading-relaxed text-center pt-0.5">
            Оформляя заказ, вы соглашаетесь с{' '}
            <button
              type="button"
              onClick={() => setShowLegalSheet(true)}
              className="underline text-zinc-600 font-medium hover:text-[#FD4A01]"
            >
              условиями оферты, возврата и Политикой 152-ФЗ
            </button>
          </p>
        </form>
      </div>

      {showLegalSheet && (
        <LegalSheet settings={settings} onClose={() => setShowLegalSheet(false)} />
      )}
    </div>
  );
}
