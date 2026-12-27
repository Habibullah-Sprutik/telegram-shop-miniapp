import { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  ArrowLeft,
  ArrowUpRight,
  Camera,
  Check,
  ChevronRight,
  Copy,
  HeartHandshake,
  MapPin,
  MessageCircleQuestion,
  Pencil,
  Plus,
  RotateCcw,
  Share2,
  Sparkles,
  Star,
  Trash2,
  X,
} from 'lucide-react';
import type { BuyerProfile, OrderOut, PackagingType, ProductListItem, PublicSettings } from '../types';
import {
  cancelUnpaidOrderApi,
  confirmDemoPaymentApi,
  createSavedAddressApi,
  deleteSavedAddressApi,
  fetchBuyerProfile,
  repeatOrderApi,
  submitReviewApi,
  updateOrderContactApi,
  uploadReviewPhotoApi,
} from '../lib/api';
import { formatPhoneInput, formatQuantity, formatRub } from '../lib/format';
import { closeMiniAppToChat, getPlatform, hapticSuccess, hapticTap, isInsideMessenger, openExternalUrl } from '../lib/telegram';
import { LegalSheet } from './LegalSheet';
import { PhotoLightbox } from './PhotoLightbox';
import { YaninoMapPicker } from './YaninoMapPicker';

interface Props {
  settings: PublicSettings | null;
  onRepeatToCart: (
    items: Array<{ product: ProductListItem; quantity: number; packaging_type: PackagingType }>,
  ) => void;
}

const STATUS_BADGES: Record<string, { label: string; cls: string }> = {
  new: { label: 'Принят', cls: 'bg-blue-50 text-blue-700' },
  assembling: { label: 'На сборке', cls: 'bg-amber-50 text-amber-700' },
  delivering: { label: 'У курьера', cls: 'bg-indigo-50 text-indigo-700' },
  completed: { label: 'Доставлен', cls: 'bg-emerald-50 text-emerald-700' },
  cancelled: { label: 'Отменён', cls: 'bg-zinc-100 text-zinc-500' },
};

const REVIEW_STATUS_LABELS: Record<string, { label: string; cls: string }> = {
  pending: { label: 'На проверке', cls: 'bg-amber-50 text-amber-700' },
  approved: { label: 'Опубликован', cls: 'bg-emerald-50 text-emerald-700' },
  rejected: { label: 'Отклонён', cls: 'bg-zinc-100 text-zinc-500' },
};

export function ProfileView({ settings, onRepeatToCart }: Props) {
  const [profile, setProfile] = useState<BuyerProfile | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [section, setSection] = useState<'orders' | 'addresses' | 'reviews'>('orders');
  const [showBonusHistory, setShowBonusHistory] = useState(false);
  const [showLegalSheet, setShowLegalSheet] = useState(false);
  const [copiedRef, setCopiedRef] = useState(false);
  const [toast, setToast] = useState<string | null>(null);

  // Редактирование адреса/телефона активного заказа (до передачи курьеру)
  const [editingOrder, setEditingOrder] = useState<OrderOut | null>(null);
  const [editOrderName, setEditOrderName] = useState('');
  const [editOrderPhone, setEditOrderPhone] = useState('');
  const [editOrderAddr, setEditOrderAddr] = useState('');
  const [editOrderComment, setEditOrderComment] = useState('');
  const [savingOrderContact, setSavingOrderContact] = useState(false);
  const [editOrderError, setEditOrderError] = useState<string | null>(null);

  // Добавление адреса
  const [addingAddress, setAddingAddress] = useState(false);
  const [newAddressLine, setNewAddressLine] = useState('');
  const [newAddressComment, setNewAddressComment] = useState('');
  const [addressError, setAddressError] = useState<string | null>(null);

  // Модалка отзыва
  const [reviewTarget, setReviewTarget] = useState<{
    orderId: number;
    orderNumber: string;
    productId: number;
    productName: string;
  } | null>(null);
  const [reviewRating, setReviewRating] = useState<number>(5);
  const [reviewText, setReviewText] = useState('');
  const [reviewPhotos, setReviewPhotos] = useState<string[]>([]);
  const [showReviewUsername, setShowReviewUsername] = useState(false);
  const [uploadingPhoto, setUploadingPhoto] = useState(false);
  const [submittingReview, setSubmittingReview] = useState(false);
  const [reviewError, setReviewError] = useState<string | null>(null);
  const [lightbox, setLightbox] = useState<{ photos: string[]; index: number } | null>(null);

  const loadProfile = () => {
    if (!isInsideMessenger()) {
      setProfile(null);
      setError(null);
      setLoading(false);
      return;
    }
    setLoading(true);
    fetchBuyerProfile()
      .then((data) => {
        setProfile(data);
        setError(null);
      })
      .catch((err: unknown) => {
        setError(err instanceof Error ? err.message : 'Не удалось загрузить профиль');
      })
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    loadProfile();
  }, []);

  const showNotice = (msg: string) => {
    setToast(msg);
    window.setTimeout(() => setToast(null), 3500);
  };

  const copyReferral = async () => {
    if (!profile) return;
    hapticTap();
    try {
      await navigator.clipboard.writeText(profile.referral_link);
      setCopiedRef(true);
      window.setTimeout(() => setCopiedRef(false), 2000);
    } catch {
      showNotice(profile.referral_link);
    }
  };

  const shareReferral = async () => {
    if (!profile) return;
    hapticTap();
    const text = `Заказываю орехи, сухофрукты и специи в OREXA. По моей ссылке дарят +${profile.referral_friend_bonus_rub} баллов на первый заказ:`;
    if (getPlatform() === 'max' || profile.platform === 'max') {
      if (navigator.share) {
        try {
          await navigator.share({ title: 'OREXA', text, url: profile.referral_link });
          return;
        } catch {
          // fallback to copy
        }
      }
      await copyReferral();
      showNotice('Ссылка для друга скопирована');
      return;
    }
    const shareUrl = `https://t.me/share/url?url=${encodeURIComponent(profile.referral_link)}&text=${encodeURIComponent(text)}`;
    openExternalUrl(shareUrl);
  };

  const handleRepeatOrder = async (order: OrderOut) => {
    hapticTap();
    try {
      const res = await repeatOrderApi(order.order_number);
      if (res.added_items.length === 0) {
        showNotice('Товаров из этого заказа сейчас нет в наличии');
        return;
      }
      hapticSuccess();
      if (res.unavailable_names.length > 0) {
        showNotice(`В корзину добавлено. Нет в наличии: ${res.unavailable_names.join(', ')}`);
      }
      onRepeatToCart(res.added_items);
    } catch (err: unknown) {
      showNotice(err instanceof Error ? err.message : 'Не удалось повторить заказ');
    }
  };

  const handleCancelOrder = async (orderNumber: string) => {
    hapticTap();
    try {
      await cancelUnpaidOrderApi(orderNumber);
      showNotice(`Заказ #${orderNumber} отменён`);
      loadProfile();
    } catch (err: unknown) {
      showNotice(err instanceof Error ? err.message : 'Не удалось отменить заказ');
    }
  };

  const handlePayDemo = async (orderNumber: string) => {
    hapticTap();
    try {
      await confirmDemoPaymentApi(orderNumber);
      hapticSuccess();
      showNotice(`Заказ #${orderNumber} оплачен`);
      loadProfile();
    } catch (err: unknown) {
      showNotice(err instanceof Error ? err.message : 'Ошибка оплаты');
    }
  };

  const handleAddAddress = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newAddressLine.trim()) return;
    setAddressError(null);
    try {
      await createSavedAddressApi({
        address_line: newAddressLine,
        comment: newAddressComment,
        is_default: true,
      });
      setNewAddressLine('');
      setNewAddressComment('');
      setAddressError(null);
      setAddingAddress(false);
      loadProfile();
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : 'Ошибка сохранения адреса';
      setAddressError(msg);
      showNotice(msg);
    }
  };

  const handleDeleteAddress = async (id: number) => {
    hapticTap();
    try {
      await deleteSavedAddressApi(id);
      setProfile((prev) =>
        prev ? { ...prev, addresses: prev.addresses.filter((a) => a.id !== id) } : prev,
      );
      loadProfile();
    } catch (err: unknown) {
      showNotice(err instanceof Error ? err.message : 'Ошибка удаления');
    }
  };

  const handlePhotoUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files ?? []);
    e.target.value = '';
    if (files.length === 0) return;

    const remainingSlots = 5 - reviewPhotos.length;
    if (remainingSlots <= 0) {
      showNotice('Можно прикрепить максимум 5 фото');
      return;
    }

    setUploadingPhoto(true);
    setReviewError(null);
    try {
      const batch = files.slice(0, remainingSlots);
      const uploaded: string[] = [];
      for (const file of batch) {
        const url = await uploadReviewPhotoApi(file);
        uploaded.push(url);
      }
      setReviewPhotos((prev) => [...prev, ...uploaded].slice(0, 5));
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : 'Ошибка загрузки фото';
      setReviewError(msg);
      showNotice(msg);
    } finally {
      setUploadingPhoto(false);
    }
  };

  const handleSubmitReview = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!reviewTarget) return;
    setSubmittingReview(true);
    setReviewError(null);
    try {
      await submitReviewApi({
        order_id: reviewTarget.orderId,
        product_id: reviewTarget.productId,
        rating: reviewRating,
        text: reviewText,
        photo_url: reviewPhotos[0] ?? null,
        photo_urls: reviewPhotos,
        show_username: showReviewUsername,
      });
      hapticSuccess();
      setReviewTarget(null);
      setReviewText('');
      setReviewPhotos([]);
      setShowReviewUsername(false);
      setReviewRating(5);
      showNotice('Спасибо! Отзыв отправлен на модерацию');
      loadProfile();
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : 'Не удалось отправить отзыв';
      setReviewError(msg);
      showNotice(msg);
    } finally {
      setSubmittingReview(false);
    }
  };

  if (loading && !profile) {
    return (
      <div className="p-4 space-y-3">
        <div className="h-32 rounded-2xl bg-white animate-pulse" />
        <div className="h-28 rounded-2xl bg-white animate-pulse" />
        <div className="h-44 rounded-2xl bg-white animate-pulse" />
      </div>
    );
  }

  const botHandleClean = (settings?.bot_username || 'orexa_shop_bot').replace(/^@/, '');
  const tgBotOpenUrl = `https://t.me/${botHandleClean}`;
  const maxBotOpenUrl = settings?.max_bot_url || 'https://max.ru/orexa_max_bot';
  const tgChannelUrl = settings?.tg_channel_url || 'https://t.me/orexa_channel';
  const maxChannelUrl =
    settings?.max_channel_url || 'https://max.ru/join/orexa_channel';

  if (error || !profile) {
    return (
      <div className="p-4 pb-28 space-y-3 animate-view-enter">
        <div className="bg-white rounded-3xl p-6 text-center space-y-4 shadow-2xs">
          <div className="space-y-1.5">
            <h2 className="text-base font-bold text-zinc-900">
              {error || 'Откройте магазин внутри Telegram или MAX для оформления заказа'}
            </h2>
            <p className="text-xs text-zinc-500 leading-relaxed">
              Внутри мессенджера автоматически подключаются ваши заказы, бонусные баллы, сохранённые адреса и уведомления о доставке.
            </p>
          </div>

          <div className="space-y-2 pt-1">
            <a
              href={tgBotOpenUrl}
              target="_blank"
              rel="noreferrer"
              className="w-full py-3 px-4 rounded-2xl bg-[#FD4A01] text-white text-xs font-semibold flex items-center justify-center gap-1.5 shadow-xs press-card"
            >
              <span>Открыть магазин в Telegram</span>
              <ArrowUpRight className="w-4 h-4" />
            </a>
            <a
              href={maxBotOpenUrl}
              target="_blank"
              rel="noreferrer"
              className="w-full py-3 px-4 rounded-2xl bg-zinc-900 text-white text-xs font-semibold flex items-center justify-center gap-1.5 press-card"
            >
              <span>Открыть магазин в MAX</span>
              <ArrowUpRight className="w-4 h-4" />
            </a>
          </div>

          {(tgChannelUrl || maxChannelUrl) && (
            <div className="pt-3 border-t border-zinc-100 space-y-2">
              <div className="text-[11px] font-medium text-zinc-400">Наши информационные каналы</div>
              <div className="grid grid-cols-2 gap-2">
                {tgChannelUrl && (
                  <a
                    href={tgChannelUrl}
                    target="_blank"
                    rel="noreferrer"
                    className="py-2 px-3 rounded-xl bg-[#F7F6F4] text-zinc-800 text-xs font-semibold flex items-center justify-center gap-1 press-card"
                  >
                    <span>Канал в Telegram</span>
                    <ArrowUpRight className="w-3.5 h-3.5 text-[#FD4A01]" />
                  </a>
                )}
                {maxChannelUrl && (
                  <a
                    href={maxChannelUrl}
                    target="_blank"
                    rel="noreferrer"
                    className="py-2 px-3 rounded-xl bg-[#F7F6F4] text-zinc-800 text-xs font-semibold flex items-center justify-center gap-1 press-card"
                  >
                    <span>Канал в MAX</span>
                    <ArrowUpRight className="w-3.5 h-3.5 text-[#FD4A01]" />
                  </a>
                )}
              </div>
            </div>
          )}
        </div>

        <button
          type="button"
          onClick={() => setShowLegalSheet(true)}
          className="w-full py-3 px-4 rounded-2xl bg-white text-xs font-medium text-zinc-500 hover:text-zinc-800 shadow-2xs text-center press-card"
        >
          О магазине, реквизиты ИП, возврат и Политика 152-ФЗ
        </button>

        {showLegalSheet && (
          <LegalSheet settings={settings} onClose={() => setShowLegalSheet(false)} />
        )}
      </div>
    );
  }

  const reviewedKeySet = new Set(
    profile.my_reviews.map((r) => `${r.order_id}:${r.product_id}`),
  );

  const isMaxProfile = profile.platform === 'max' || getPlatform() === 'max';
  const supportHandle = (
    settings?.support_tg_username ||
    settings?.bot_username ||
    'orexa_shop_bot'
  ).replace(/^@/, '');
  const supportUrl = isMaxProfile ? maxBotOpenUrl : `https://t.me/${supportHandle}`;

  // Отдельное окно «История бонусных баллов» с кнопкой Назад
  if (showBonusHistory) {
    return (
      <div className="p-4 pb-28 space-y-4 animate-view-enter">
        <button
          type="button"
          onClick={() => {
            hapticTap();
            setShowBonusHistory(false);
          }}
          className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-white text-zinc-800 text-xs font-semibold shadow-2xs press-card"
        >
          <ArrowLeft className="w-4 h-4 text-[#FD4A01]" />
          <span>Назад в профиль</span>
        </button>

        <div className="bg-white rounded-3xl p-5 space-y-2 shadow-2xs">
          <div className="flex items-center gap-1.5 text-xs font-semibold text-[#FD4A01]">
            <Sparkles className="w-4 h-4" />
            <span>Ваш бонусный счёт</span>
          </div>
          <div className="text-2xl font-extrabold text-zinc-900 tabular-nums">
            {profile.bonus_balance_rub} баллов
          </div>
          <p className="text-xs text-zinc-500 leading-relaxed">
            1 балл = 1 ₽. Начисляем <b>{profile.bonus_cashback_percent}%</b> кэшбэка с каждого оплаченного заказа и{' '}
            <b>+{profile.referral_inviter_bonus_rub} баллов</b> за приглашённого друга.
          </p>
        </div>

        <div className="bg-white rounded-2xl p-4 space-y-3 shadow-2xs">
          <h2 className="text-sm font-bold text-zinc-900">История начислений и списаний</h2>
          {profile.bonus_history.length === 0 ? (
            <p className="text-xs text-zinc-500 py-4 text-center">
              Операций с баллами пока не было. После первой оплаты здесь появится начисленный кэшбэк.
            </p>
          ) : (
            <div className="divide-y divide-zinc-100">
              {profile.bonus_history.map((bh) => {
                const bhDate = new Date(bh.created_at).toLocaleDateString('ru-RU', {
                  day: '2-digit',
                  month: 'short',
                  hour: '2-digit',
                  minute: '2-digit',
                });
                return (
                  <div key={bh.id} className="py-2.5 flex items-center justify-between gap-3 text-xs">
                    <div className="min-w-0">
                      <div className="font-medium text-zinc-800 leading-snug">{bh.reason}</div>
                      <div className="text-[11px] text-zinc-400 mt-0.5">{bhDate}</div>
                    </div>
                    <span
                      className={`font-bold shrink-0 tabular-nums ${
                        bh.amount_rub > 0 ? 'text-emerald-600' : 'text-zinc-600'
                      }`}
                    >
                      {bh.amount_rub > 0 ? `+${bh.amount_rub}` : bh.amount_rub} ₽
                    </span>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>
    );
  }

  return (
    <div className="p-4 pb-28 space-y-4 animate-view-enter">
      {toast &&
        createPortal(
          <div className="fixed top-4 inset-x-4 z-[80] max-w-[448px] mx-auto p-3 rounded-2xl bg-zinc-900 text-white text-xs font-medium shadow-lg text-center pointer-events-none">
            {toast}
          </div>,
          document.body,
        )}

      {/* Карточка покупателя + Баллы (кликабельное окно истории) + Благотворительность */}
      <div className="bg-white rounded-2xl p-4 space-y-3.5 shadow-2xs">
        <div className="flex items-center justify-between gap-2">
          <div>
            <h1 className="text-base font-bold text-zinc-900">
              {profile.first_name || 'Покупатель OREXA'}
            </h1>
            <p className="text-xs text-zinc-400">
              {profile.phone || (profile.username ? `@${profile.username}` : `ID ${profile.tg_id}`)}
            </p>
          </div>
          <a
            href={supportUrl}
            target="_blank"
            rel="noreferrer"
            onClick={(e) => {
              hapticTap();
              if (isInsideMessenger()) {
                e.preventDefault();
                // Если поддержка работает прямо внутри самого чата бота (в MAX или в ТГ без отдельного @support),
                // сворачиваем Mini App обратно в открытый чат с ботом
                const hasDedicatedTgAdmin = !isMaxProfile && Boolean(settings?.support_tg_username?.trim());
                if (!hasDedicatedTgAdmin && closeMiniAppToChat()) {
                  return;
                }
                openExternalUrl(supportUrl);
              }
            }}
            className="px-3 py-1.5 rounded-xl bg-[#F7F6F4] text-zinc-800 text-xs font-semibold flex items-center gap-1.5 press-card"
          >
            <MessageCircleQuestion className="w-3.5 h-3.5 text-[#FD4A01]" />
            <span>Поддержка</span>
          </a>
        </div>

        <div className="grid grid-cols-2 gap-2.5">
          <button
            type="button"
            onClick={() => {
              hapticTap();
              setShowBonusHistory(true);
            }}
            className="p-3 rounded-xl bg-[#FFF2EC] text-left press-card transition border border-[#FD4A01]/15"
          >
            <div className="flex items-center justify-between text-[11px] font-semibold text-[#FD4A01]">
              <span className="flex items-center gap-1">
                <Sparkles className="w-3.5 h-3.5" />
                <span>Баллы</span>
              </span>
              <span className="inline-flex items-center text-[10px]">
                История <ChevronRight className="w-3 h-3" />
              </span>
            </div>
            <div className="text-lg font-extrabold text-zinc-900 mt-1 tabular-nums">
              {profile.bonus_balance_rub} ₽
            </div>
            <div className="text-[10px] text-zinc-500">
              Кэшбэк {profile.bonus_cashback_percent}% с покупок
            </div>
          </button>

          <div className="p-3 rounded-xl bg-emerald-50/90 border border-emerald-200/50">
            <div className="flex items-center gap-1.5 text-[11px] font-semibold text-emerald-700">
              <HeartHandshake className="w-3.5 h-3.5" />
              <span>Доброе дело</span>
            </div>
            <div className="text-lg font-extrabold text-zinc-900 mt-1 tabular-nums">
              {formatRub(profile.charity_total_rub)}
            </div>
            <div className="text-[10px] text-zinc-500">Ваш вклад с покупок</div>
          </div>
        </div>
      </div>

      {/* Главное наверху: Вкладки Заказы / Адреса / Отзывы (чтобы заказы сразу были перед глазами) */}
      <div className="grid grid-cols-3 gap-1 bg-white p-1 rounded-xl shadow-2xs border border-zinc-200/60">
        {(
          [
            { id: 'orders', label: `Заказы (${profile.orders.length})` },
            { id: 'addresses', label: `Адреса (${profile.addresses.length})` },
            { id: 'reviews', label: `Отзывы (${profile.my_reviews.length})` },
          ] as const
        ).map((tab) => (
          <button
            key={tab.id}
            type="button"
            onClick={() => {
              hapticTap();
              setSection(tab.id);
            }}
            className={`py-2 rounded-lg text-xs font-semibold transition ${
              section === tab.id ? 'bg-zinc-900 text-white shadow-2xs' : 'text-zinc-500'
            }`}
          >
            {tab.label}
          </button>
        ))}
      </div>

      {/* Раздел 1: История заказов */}
      {section === 'orders' && (
        <div className="space-y-3">
          {profile.orders.length === 0 ? (
            <div className="bg-white rounded-2xl p-6 text-center text-xs text-zinc-500">
              У вас пока нет заказов. Оформите первый заказ в витрине.
            </div>
          ) : (
            profile.orders.map((order) => {
              const isOzon = order.delivery_method === 'ozon_russia';
              const isAwaitingOzonQuote =
                order.payment_status === 'awaiting_delivery_quote' && order.order_status !== 'cancelled';
              const st =
                isOzon && order.order_status === 'delivering'
                  ? { label: 'Передан в Ozon', cls: 'bg-indigo-50 text-indigo-700' }
                  : (STATUS_BADGES[order.order_status] ?? {
                      label: order.order_status,
                      cls: 'bg-zinc-100 text-zinc-600',
                    });
              const isUnpaid =
                (order.payment_status === 'pending' || order.payment_status === 'awaiting_delivery_quote') &&
                order.order_status !== 'cancelled';
              const isDemoPay = order.payment_url?.includes('demo_pay=');
              const canReview =
                order.payment_status === 'paid' && order.order_status === 'completed';
              const dateStr = new Date(order.created_at).toLocaleDateString('ru-RU', {
                day: '2-digit',
                month: 'short',
                hour: '2-digit',
                minute: '2-digit',
              });

              return (
                <div
                  key={order.id}
                  className={`bg-white rounded-2xl p-4 space-y-3 shadow-2xs ${
                    isUnpaid ? 'ring-1 ring-[#FD4A01]/35' : ''
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div>
                      <span className="text-sm font-bold text-zinc-900">
                        Заказ #{order.order_number}
                      </span>
                      <span className="text-[11px] text-zinc-400 ml-2">{dateStr}</span>
                    </div>
                    <div className="flex items-center gap-1.5 shrink-0">
                      {order.payment_status === 'paid' && order.order_status !== 'cancelled' && (
                        <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-50 text-emerald-700">
                          Оплачен
                        </span>
                      )}
                      <span
                        className={`px-2.5 py-0.5 rounded-full text-[11px] font-semibold ${
                          isAwaitingOzonQuote
                            ? 'bg-sky-50 text-sky-700'
                            : isUnpaid
                              ? 'bg-amber-50 text-amber-700'
                              : st.cls
                        }`}
                      >
                        {isAwaitingOzonQuote
                          ? 'Расчёт доставки Ozon'
                          : isUnpaid
                            ? 'Ожидает оплаты'
                            : st.label}
                      </span>
                    </div>
                  </div>

                  {isAwaitingOzonQuote && (
                    <div className="p-2.5 rounded-xl bg-[#FFF2EC] text-[11px] text-zinc-700 leading-relaxed">
                      Продавец оформит посылку на ваш номер в Ozon и напишет в чат. После выбора вами ПВЗ в приложении Ozon здесь появится единая кнопка оплаты.
                    </div>
                  )}

                  <div className="space-y-1.5 text-xs border-t border-b border-zinc-100 py-2.5">
                    {order.items.map((it) => {
                      const alreadyReviewed =
                        it.product_id !== null &&
                        reviewedKeySet.has(`${order.id}:${it.product_id}`);

                      return (
                        <div key={it.id} className="flex items-center justify-between gap-2">
                          <div className="min-w-0">
                            <span className="text-zinc-800 font-medium">
                              {it.product_name_snapshot}
                            </span>{' '}
                            <span className="text-zinc-400">
                              ({formatQuantity(it.unit_type, it.quantity)})
                            </span>
                          </div>
                          <div className="flex items-center gap-2 shrink-0">
                            <span className="font-semibold text-zinc-700">
                              {formatRub(it.line_total_rub)}
                            </span>
                            {canReview && it.product_id !== null && !alreadyReviewed && (
                              <button
                                type="button"
                                onClick={() => {
                                  setReviewError(null);
                                  setReviewTarget({
                                    orderId: order.id,
                                    orderNumber: order.order_number,
                                    productId: it.product_id!,
                                    productName: it.product_name_snapshot,
                                  });
                                }}
                                className="px-2 py-1 rounded-lg bg-[#FFF2EC] text-[#FD4A01] text-[11px] font-semibold"
                              >
                                Оценить
                              </button>
                            )}
                            {alreadyReviewed && (
                              <span className="text-[10px] text-emerald-600 font-medium">
                                Оценён
                              </span>
                            )}
                          </div>
                        </div>
                      );
                    })}
                  </div>

                  <div className="flex items-center justify-between text-xs">
                    <span className="text-zinc-500 truncate pr-2">{order.delivery_address}</span>
                    <span className="text-sm font-bold text-zinc-900 shrink-0">
                      {formatRub(order.total_payable_rub)}
                    </span>
                  </div>

                  <div className="space-y-2 pt-0.5">
                    {isUnpaid && isDemoPay && (
                      <button
                        type="button"
                        onClick={() => handlePayDemo(order.order_number)}
                        className="w-full py-2.5 rounded-xl bg-[#FD4A01] text-white text-xs font-semibold press-card"
                      >
                        Оплатить (демо) · {formatRub(order.total_payable_rub)}
                      </button>
                    )}
                    {isUnpaid && order.payment_url && !isDemoPay && (
                      <button
                        type="button"
                        onClick={() => openExternalUrl(order.payment_url!)}
                        className="w-full py-2.5 rounded-xl bg-[#FD4A01] text-white text-xs font-semibold press-card"
                      >
                        Оплатить заказ · {formatRub(order.total_payable_rub)}
                      </button>
                    )}

                    <div className="flex gap-2">
                      {isUnpaid &&
                        order.order_status === 'new' &&
                        !(isOzon && order.payment_status === 'pending') && (
                          <button
                            type="button"
                            onClick={() => {
                              hapticTap();
                              setEditOrderError(null);
                              setEditingOrder(order);
                              setEditOrderName(order.customer_name);
                              setEditOrderPhone(formatPhoneInput(order.customer_phone));
                              setEditOrderAddr(order.delivery_address);
                              setEditOrderComment(order.comment);
                            }}
                            className="flex-1 py-2 px-3 rounded-xl bg-[#FFF2EC] text-[#FD4A01] text-xs font-semibold flex items-center justify-center gap-1.5 press-card whitespace-nowrap"
                          >
                            <Pencil className="w-3.5 h-3.5 shrink-0" />
                            <span>Изменить данные</span>
                          </button>
                        )}

                      {isUnpaid ? (
                        <button
                          type="button"
                          onClick={() => handleCancelOrder(order.order_number)}
                          className="flex-1 py-2 px-3 rounded-xl bg-zinc-100 text-zinc-600 text-xs font-semibold press-card whitespace-nowrap"
                        >
                          Отменить
                        </button>
                      ) : (
                        <button
                          type="button"
                          onClick={() => handleRepeatOrder(order)}
                          className="flex-1 py-2 px-3 rounded-xl bg-[#F7F6F4] hover:bg-zinc-200/70 text-zinc-900 text-xs font-semibold flex items-center justify-center gap-1.5 transition press-card whitespace-nowrap"
                        >
                          <RotateCcw className="w-3.5 h-3.5 text-[#FD4A01] shrink-0" />
                          <span>Повторить заказ</span>
                        </button>
                      )}
                    </div>
                  </div>
                </div>
              );
            })
          )}
        </div>
      )}

      {/* Раздел 2: Сохранённые адреса */}
      {section === 'addresses' && (
        <div className="space-y-3">
          {profile.addresses.map((addr) => (
            <div
              key={addr.id}
              className="bg-white rounded-2xl p-3.5 flex items-start justify-between gap-3 shadow-2xs"
            >
              <div className="flex items-start gap-2.5 min-w-0">
                <MapPin className="w-4 h-4 text-[#FD4A01] mt-0.5 shrink-0" />
                <div className="min-w-0">
                  <div className="text-xs font-semibold text-zinc-900">{addr.address_line}</div>
                  {addr.comment && (
                    <div className="text-[11px] text-zinc-400 mt-0.5">{addr.comment}</div>
                  )}
                </div>
              </div>
              <button
                type="button"
                onClick={() => handleDeleteAddress(addr.id)}
                className="text-zinc-400 hover:text-red-500 p-1"
              >
                <Trash2 className="w-4 h-4" />
              </button>
            </div>
          ))}

          {addingAddress ? (
            <form
              onSubmit={handleAddAddress}
              className="bg-white rounded-2xl p-4 space-y-2.5 shadow-2xs animate-view-enter"
            >
              <YaninoMapPicker
                value={newAddressLine}
                onChange={(val) => {
                  setNewAddressLine(val);
                  setAddressError(null);
                }}
                placeholder="пос. Янино-1, улица, дом, квартира"
                required
                defaultOpenMap
              />
              <input
                type="text"
                placeholder="Домофон, подъезд, этаж"
                value={newAddressComment}
                onChange={(e) => setNewAddressComment(e.target.value)}
                className="w-full px-3.5 py-2.5 rounded-xl bg-[#F7F6F4] text-xs text-zinc-900 focus:outline-none focus:ring-2 focus:ring-[#FD4A01]/30"
              />
              {addressError && (
                <div className="p-2.5 rounded-xl bg-red-50 text-xs text-red-700 font-medium">
                  {addressError}
                </div>
              )}
              <div className="flex gap-2">
                <button
                  type="submit"
                  className="flex-1 py-2.5 rounded-xl bg-[#FD4A01] text-white text-xs font-semibold press-card"
                >
                  Сохранить адрес
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setAddingAddress(false);
                    setAddressError(null);
                  }}
                  className="px-4 py-2.5 rounded-xl bg-zinc-100 text-zinc-600 text-xs font-semibold press-card"
                >
                  Отмена
                </button>
              </div>
            </form>
          ) : (
            <button
              type="button"
              onClick={() => {
                setAddressError(null);
                setAddingAddress(true);
              }}
              className="w-full py-3 rounded-2xl bg-white text-zinc-800 text-xs font-semibold flex items-center justify-center gap-1.5 shadow-2xs"
            >
              <Plus className="w-4 h-4 text-[#FD4A01]" />
              <span>Добавить адрес доставки</span>
            </button>
          )}
        </div>
      )}

      {/* Раздел 3: Мои отзывы */}
      {section === 'reviews' && (
        <div className="space-y-3">
          {profile.my_reviews.length === 0 ? (
            <div className="bg-white rounded-2xl p-6 text-center text-xs text-zinc-500">
              После получения заказа вы сможете оценить купленные продукты прямо из карточки заказа.
            </div>
          ) : (
            profile.my_reviews.map((rev) => {
              const badge = REVIEW_STATUS_LABELS[rev.status] ?? {
                label: rev.status,
                cls: 'bg-zinc-100 text-zinc-600',
              };
              return (
                <div key={rev.id} className="bg-white rounded-2xl p-4 space-y-2 shadow-2xs">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-bold text-zinc-900">{rev.product_name}</span>
                    <span className={`px-2 py-0.5 rounded-full text-[10px] font-semibold ${badge.cls}`}>
                      {badge.label}
                    </span>
                  </div>
                  <div className="text-amber-500 text-xs font-bold">{'★'.repeat(rev.rating)}</div>
                  {rev.text && <p className="text-xs text-zinc-600 leading-relaxed">{rev.text}</p>}
                  {(() => {
                    const rPhotos =
                      rev.photo_urls && rev.photo_urls.length > 0
                        ? rev.photo_urls
                        : rev.photo_url
                          ? [rev.photo_url]
                          : [];
                    if (rPhotos.length === 0) return null;
                    return (
                      <div className="flex flex-wrap gap-1.5 pt-1">
                        {rPhotos.map((pUrl, pIdx) => (
                          <button
                            key={pUrl + pIdx}
                            type="button"
                            onClick={() => setLightbox({ photos: rPhotos, index: pIdx })}
                            className="w-18 h-18 rounded-xl overflow-hidden border border-zinc-200 active:scale-95 transition"
                          >
                            <img src={pUrl} alt="Фото к отзыву" className="w-full h-full object-cover" />
                          </button>
                        ))}
                      </div>
                    );
                  })()}
                </div>
              );
            })
          )}
        </div>
      )}

      {/* Реферальная программа и официальные каналы */}
      <div className="bg-white rounded-2xl p-4 space-y-2.5 shadow-2xs">
        <div className="text-xs font-bold text-zinc-900">Пригласите друзей в OREXA</div>
        <p className="text-xs text-zinc-500 leading-relaxed">
          Друг получит <b>+{profile.referral_friend_bonus_rub} баллов</b> на первый заказ, а вам начислится{' '}
          <b>+{profile.referral_inviter_bonus_rub} баллов</b> после его первой покупки.
        </p>
        <div className="grid grid-cols-2 gap-2 pt-0.5">
          <button
            type="button"
            onClick={copyReferral}
            className="py-2.5 px-3 rounded-xl bg-[#F7F6F4] text-zinc-800 text-xs font-semibold flex items-center justify-center gap-1.5 active:scale-95 transition"
          >
            {copiedRef ? <Check className="w-3.5 h-3.5 text-emerald-600" /> : <Copy className="w-3.5 h-3.5" />}
            <span>{copiedRef ? 'Скопировано' : 'Скопировать'}</span>
          </button>
          <button
            type="button"
            onClick={shareReferral}
            className="py-2.5 px-3 rounded-xl bg-[#FD4A01] text-white text-xs font-semibold flex items-center justify-center gap-1.5 active:scale-95 transition"
          >
            <Share2 className="w-3.5 h-3.5" />
            <span>Поделиться</span>
          </button>
        </div>
      </div>

      {(tgChannelUrl || maxChannelUrl) && (
        <div className="bg-white rounded-2xl p-4 space-y-2.5 shadow-2xs">
          <div className="text-xs font-bold text-zinc-900">Наши каналы и свежие поставки</div>
          <div className="grid grid-cols-2 gap-2">
            {(isMaxProfile
              ? [
                  maxChannelUrl ? { label: 'Канал в MAX', url: maxChannelUrl } : null,
                  tgChannelUrl ? { label: 'Канал в Telegram', url: tgChannelUrl } : null,
                ]
              : [
                  tgChannelUrl ? { label: 'Канал в Telegram', url: tgChannelUrl } : null,
                  maxChannelUrl ? { label: 'Канал в MAX', url: maxChannelUrl } : null,
                ]
            )
              .filter((x): x is { label: string; url: string } => x !== null)
              .map((ch) => (
                <button
                  key={ch.label}
                  type="button"
                  onClick={() => {
                    hapticTap();
                    openExternalUrl(ch.url);
                  }}
                  className="py-2.5 px-3 rounded-xl bg-[#F7F6F4] text-zinc-900 text-xs font-semibold flex items-center justify-center gap-1.5 press-card"
                >
                  <span>{ch.label}</span>
                  <ArrowUpRight className="w-3.5 h-3.5 text-[#FD4A01]" />
                </button>
              ))}
          </div>
        </div>
      )}

      {/* Модальное окно исправления адреса / телефона активного заказа */}
      {editingOrder &&
        createPortal(
          <div
            className="fixed inset-0 z-[70] bg-black/45 backdrop-blur-[2px] flex items-end justify-center animate-backdrop"
            onClick={() => setEditingOrder(null)}
          >
            <form
              onSubmit={async (e) => {
                e.preventDefault();
                setSavingOrderContact(true);
                setEditOrderError(null);
                try {
                  await updateOrderContactApi(editingOrder.order_number, {
                    customer_name: editOrderName,
                    customer_phone: editOrderPhone,
                    delivery_address: editOrderAddr,
                    comment: editOrderComment,
                  });
                  hapticSuccess();
                  setEditingOrder(null);
                  showNotice('Новые данные переданы продавцу на сборку');
                  loadProfile();
                } catch (err: unknown) {
                  const msg = err instanceof Error ? err.message : 'Не удалось обновить данные';
                  setEditOrderError(msg);
                  showNotice(msg);
                } finally {
                  setSavingOrderContact(false);
                }
              }}
              onClick={(e) => e.stopPropagation()}
              className="w-full max-w-[480px] max-h-[88dvh] overflow-y-auto bg-white rounded-t-3xl p-5 pb-8 space-y-3.5 animate-sheet-up shadow-2xl"
            >
              <div className="flex items-center justify-between">
                <div>
                  <div className="text-xs text-zinc-400">Заказ #{editingOrder.order_number}</div>
                  <h3 className="text-base font-bold text-zinc-900">Исправить контакты и адрес</h3>
                </div>
                <button
                  type="button"
                  onClick={() => setEditingOrder(null)}
                  className="w-8 h-8 rounded-full bg-zinc-100 flex items-center justify-center text-zinc-600"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>

              <div className="grid grid-cols-2 gap-2">
                <input
                  type="text"
                  required
                  placeholder="Имя получателя"
                  value={editOrderName}
                  onChange={(e) => setEditOrderName(e.target.value)}
                  className="w-full px-3.5 py-2.5 rounded-xl bg-[#F7F6F4] text-xs text-zinc-900 focus:outline-none"
                />
                <input
                  type="tel"
                  required
                  placeholder="+7 (999) 000-00-00"
                  value={editOrderPhone}
                  onChange={(e) => setEditOrderPhone(formatPhoneInput(e.target.value))}
                  className="w-full px-3.5 py-2.5 rounded-xl bg-[#F7F6F4] text-xs text-zinc-900 focus:outline-none"
                />
              </div>

              {editingOrder.delivery_method === 'courier_yanino' && (
                <YaninoMapPicker
                  value={editOrderAddr}
                  onChange={(val) => {
                    setEditOrderAddr(val);
                    setEditOrderError(null);
                  }}
                  required
                />
              )}
              {editingOrder.delivery_method === 'ozon_russia' && (
                <input
                  type="text"
                  required
                  placeholder="Город доставки (для ПВЗ Ozon)"
                  value={editOrderAddr}
                  onChange={(e) => {
                    setEditOrderAddr(e.target.value);
                    setEditOrderError(null);
                  }}
                  className="w-full px-3.5 py-2.5 rounded-xl bg-[#F7F6F4] text-xs text-zinc-900 focus:outline-none"
                />
              )}

              <input
                type="text"
                placeholder="Комментарий (домофон, подъезд, этаж)"
                value={editOrderComment}
                onChange={(e) => setEditOrderComment(e.target.value)}
                className="w-full px-3.5 py-2.5 rounded-xl bg-[#F7F6F4] text-xs text-zinc-900 focus:outline-none"
              />

              {editOrderError && (
                <div className="p-2.5 rounded-xl bg-red-50 text-xs text-red-700 font-medium">
                  {editOrderError}
                </div>
              )}

              <button
                type="submit"
                disabled={savingOrderContact}
                className="w-full py-3.5 rounded-2xl bg-[#FD4A01] text-white text-sm font-semibold disabled:opacity-50 press-card"
              >
                {savingOrderContact ? 'Сохраняем...' : 'Сохранить изменения'}
              </button>
            </form>
          </div>,
          document.body,
        )}

      {/* Юридическая информация, реквизиты ИП, возврат и Политика 152-ФЗ */}
      <button
        type="button"
        onClick={() => setShowLegalSheet(true)}
        className="w-full py-3 px-4 rounded-2xl bg-white text-xs font-medium text-zinc-500 hover:text-zinc-800 shadow-2xs text-center press-card"
      >
        О магазине, реквизиты ИП, возврат и Политика 152-ФЗ
      </button>

      {showLegalSheet && (
        <LegalSheet settings={settings} onClose={() => setShowLegalSheet(false)} />
      )}

      {/* Модальное окно отправки отзыва */}
      {reviewTarget &&
        createPortal(
          <div
            className="fixed inset-0 z-[70] bg-black/45 backdrop-blur-[2px] flex items-end justify-center animate-backdrop"
            onClick={() => setReviewTarget(null)}
          >
            <form
              onSubmit={handleSubmitReview}
              onClick={(e) => e.stopPropagation()}
              className="w-full max-w-[480px] max-h-[88dvh] overflow-y-auto bg-white rounded-t-3xl p-5 pb-8 space-y-4 animate-sheet-up shadow-2xl"
            >
              <div className="flex items-center justify-between">
                <div>
                  <div className="text-xs text-zinc-400">Заказ #{reviewTarget.orderNumber}</div>
                  <h3 className="text-base font-bold text-zinc-900">{reviewTarget.productName}</h3>
                </div>
                <button
                  type="button"
                  onClick={() => setReviewTarget(null)}
                  className="w-8 h-8 rounded-full bg-zinc-100 flex items-center justify-center text-zinc-600"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>

              <div className="flex items-center justify-center gap-2 py-2">
                {[1, 2, 3, 4, 5].map((star) => (
                  <button
                    key={star}
                    type="button"
                    onClick={() => {
                      hapticTap();
                      setReviewRating(star);
                    }}
                    className="p-1 active:scale-110 transition"
                  >
                    <Star
                      className={`w-8 h-8 ${
                        star <= reviewRating
                          ? 'fill-amber-400 text-amber-400'
                          : 'text-zinc-300'
                      }`}
                    />
                  </button>
                ))}
              </div>

              <textarea
                rows={3}
                placeholder="Поделитесь впечатлениями о свежести, вкусе и упаковке..."
                value={reviewText}
                onChange={(e) => setReviewText(e.target.value)}
                className="w-full p-3.5 rounded-2xl bg-[#F7F6F4] text-xs text-zinc-900 placeholder:text-zinc-400 focus:outline-none focus:ring-2 focus:ring-[#FD4A01]/30 resize-none"
              />

              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold text-zinc-600">
                    Фотографии к отзыву ({reviewPhotos.length}/5)
                  </span>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  {reviewPhotos.map((pUrl, idx) => (
                    <div key={pUrl + idx} className="relative">
                      <img
                        src={pUrl}
                        alt="Превью"
                        onClick={() => setLightbox({ photos: reviewPhotos, index: idx })}
                        className="w-14 h-14 rounded-xl object-cover border border-zinc-200 cursor-pointer"
                      />
                      <button
                        type="button"
                        onClick={() =>
                          setReviewPhotos((prev) => prev.filter((_, i) => i !== idx))
                        }
                        className="absolute -top-1.5 -right-1.5 w-5 h-5 rounded-full bg-zinc-900 text-white flex items-center justify-center text-[10px]"
                      >
                        ×
                      </button>
                    </div>
                  ))}

                  {reviewPhotos.length < 5 && (
                    <label className="px-3.5 py-2.5 rounded-xl bg-[#F7F6F4] text-xs font-semibold text-zinc-700 flex items-center gap-1.5 cursor-pointer">
                      <Camera className="w-4 h-4 text-[#FD4A01]" />
                      <span>{uploadingPhoto ? 'Загружаем...' : 'Добавить фото'}</span>
                      <input
                        type="file"
                        multiple
                        accept="image/jpeg,image/png,image/webp"
                        onChange={handlePhotoUpload}
                        className="hidden"
                      />
                    </label>
                  )}
                </div>
              </div>

              {profile.username && (
                <label className="flex items-center gap-2.5 p-3 rounded-xl bg-[#F7F6F4] cursor-pointer select-none">
                  <input
                    type="checkbox"
                    checked={showReviewUsername}
                    onChange={(e) => setShowReviewUsername(e.target.checked)}
                    className="w-4 h-4 rounded accent-[#FD4A01]"
                  />
                  <span className="text-xs text-zinc-700 leading-snug">
                    Показать мой <b>@{profile.username}</b> в отзыве и канале магазина
                  </span>
                </label>
              )}

              {reviewError && (
                <div className="p-2.5 rounded-xl bg-red-50 text-xs text-red-700 font-medium">
                  {reviewError}
                </div>
              )}

              <button
                type="submit"
                disabled={submittingReview || uploadingPhoto}
                className="w-full py-3.5 rounded-2xl bg-[#FD4A01] text-white text-sm font-semibold disabled:opacity-50 press-card"
              >
                {submittingReview ? 'Отправляем...' : 'Отправить отзыв'}
              </button>
            </form>
          </div>,
          document.body,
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
