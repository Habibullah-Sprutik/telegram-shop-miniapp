import { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { ArrowUpRight, BadgeCheck, Check, ChevronLeft, ChevronRight, Minus, Package, Play, Plus, Star, X } from 'lucide-react';
import type { PackagingType, ProductDetail, ProductListItem, PublicSettings } from '../types';
import { fetchProductDetail } from '../lib/api';
import { calcItemBaseCostRub, calcPackagingCost, formatQuantity, formatRub, isVideoMediaUrl } from '../lib/format';
import { getPlatform, hapticTap, isInsideMessenger, openExternalUrl } from '../lib/telegram';
import { PhotoLightbox } from './PhotoLightbox';
import { ProductVisual } from './ProductVisual';

interface Props {
  product: ProductListItem | null;
  settings: PublicSettings | null;
  initialQuantity?: number;
  initialPackaging?: PackagingType;
  onClose: () => void;
  onAddToCart: (product: ProductListItem, quantity: number, packaging: PackagingType) => void;
}

const WEIGHT_PRESETS = [100, 200, 500, 1000];

export function ProductSheet({
  product,
  settings,
  initialQuantity,
  initialPackaging,
  onClose,
  onAddToCart,
}: Props) {
  const [detail, setDetail] = useState<ProductDetail | null>(null);
  const [activeImageIdx, setActiveImageIdx] = useState(0);
  const [quantity, setQuantity] = useState<number>(200);
  const [packaging, setPackaging] = useState<PackagingType>('bag');
  const [lightbox, setLightbox] = useState<{ photos: string[]; index: number } | null>(null);

  useEffect(() => {
    if (!product) {
      setDetail(null);
      return;
    }
    setActiveImageIdx(0);
    const defaultQty =
      initialQuantity ??
      (product.unit_type === 'weight' ? Math.min(200, Math.max(100, product.stock_quantity)) : 1);
    setQuantity(defaultQty);
    setPackaging(initialPackaging ?? 'bag');

    let cancelled = false;
    fetchProductDetail(product.slug)
      .then((d) => {
        if (!cancelled) setDetail(d);
      })
      .catch(() => {
        // Базовые данные карточки уже есть из списка
      });

    return () => {
      cancelled = true;
    };
  }, [product, initialQuantity, initialPackaging]);

  if (!product) return null;

  const isWeight = product.unit_type === 'weight';
  const step = isWeight ? 100 : 1;
  const minQty = isWeight ? 100 : 1;
  const maxQty = product.stock_quantity;

  const baseCost = calcItemBaseCostRub(product.unit_type, product.price_per_unit_rub, quantity);
  const pkgInfo = calcPackagingCost(product.unit_type, quantity, packaging, settings);
  const totalLineRub = baseCost + pkgInfo.priceRub;

  const jar500 = settings?.jar_500g_price_rub ?? 40;
  const jar1000 = settings?.jar_1kg_price_rub ?? 50;

  const changeQty = (next: number) => {
    if (next < minQty || next > maxQty) return;
    hapticTap();
    setQuantity(next);
  };

  const images = detail?.images ?? product.images;

  return createPortal(
    <div
      className="fixed inset-0 z-[65] bg-black/45 backdrop-blur-[2px] flex items-end justify-center animate-backdrop"
      onClick={onClose}
    >
      <div
        className="w-full max-w-[480px] max-h-[90dvh] bg-white rounded-t-3xl flex flex-col overflow-hidden animate-sheet-up shadow-2xl relative"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="absolute top-2 left-1/2 -translate-x-1/2 w-10 h-1 rounded-full bg-white/85 shadow-2xs z-20 pointer-events-none" />
        {/* Верхняя область фото и видео товара */}
        <div className="relative h-64 bg-[#F7F6F4] shrink-0">
          {images.length > 0 ? (
            (() => {
              const activeMedia = images[activeImageIdx] ?? images[0];
              if (isVideoMediaUrl(activeMedia)) {
                return (
                  <video
                    key={activeMedia}
                    src={activeMedia}
                    controls
                    playsInline
                    preload="metadata"
                    className="w-full h-full object-contain bg-zinc-950"
                  />
                );
              }
              const photoOnlyList = images.filter((u) => !isVideoMediaUrl(u));
              return (
                <img
                  src={activeMedia}
                  alt={product.name}
                  onClick={() => {
                    const pIdx = photoOnlyList.indexOf(activeMedia);
                    if (photoOnlyList.length > 0) {
                      setLightbox({ photos: photoOnlyList, index: Math.max(0, pIdx) });
                    }
                  }}
                  className="w-full h-full object-cover cursor-zoom-in"
                />
              );
            })()
          ) : (
            <ProductVisual
              categorySlug={product.category_slug}
              name={product.name}
              images={[]}
            />
          )}

          <button
            type="button"
            onClick={onClose}
            aria-label="Закрыть"
            className="absolute top-3.5 right-3.5 w-9 h-9 rounded-full bg-white/90 text-zinc-800 shadow-sm flex items-center justify-center active:scale-95 transition z-10"
          >
            <X className="w-5 h-5" />
          </button>

          {images.length > 1 && (
            <>
              <button
                type="button"
                aria-label="Предыдущий слайд"
                onClick={() => setActiveImageIdx((prev) => (prev - 1 + images.length) % images.length)}
                className="absolute left-2.5 top-1/2 -translate-y-1/2 w-8 h-8 rounded-full bg-white/85 text-zinc-800 shadow-xs flex items-center justify-center active:scale-95 transition z-10"
              >
                <ChevronLeft className="w-4 h-4" />
              </button>
              <button
                type="button"
                aria-label="Следующий слайд"
                onClick={() => setActiveImageIdx((prev) => (prev + 1) % images.length)}
                className="absolute right-2.5 top-1/2 -translate-y-1/2 w-8 h-8 rounded-full bg-white/85 text-zinc-800 shadow-xs flex items-center justify-center active:scale-95 transition z-10"
              >
                <ChevronRight className="w-4 h-4" />
              </button>

              <div className="absolute bottom-3 inset-x-0 flex justify-center items-center gap-1.5 pointer-events-none z-10">
                {images.map((mediaUrl, idx) => {
                  const isVid = isVideoMediaUrl(mediaUrl);
                  return (
                    <button
                      key={idx}
                      type="button"
                      onClick={() => setActiveImageIdx(idx)}
                      className={`pointer-events-auto rounded-full transition-all flex items-center justify-center ${
                        isVid
                          ? idx === activeImageIdx
                            ? 'px-2 h-4 bg-[#FD4A01] text-white text-[9px] font-bold gap-0.5 shadow-xs'
                            : 'px-1.5 h-4 bg-black/65 text-white text-[9px] font-semibold gap-0.5'
                          : idx === activeImageIdx
                            ? 'w-5 h-1.5 bg-[#FD4A01]'
                            : 'w-1.5 h-1.5 bg-white/80 shadow-2xs'
                      }`}
                    >
                      {isVid && (
                        <>
                          <Play className="w-2 h-2 fill-current" />
                          <span>Видео</span>
                        </>
                      )}
                    </button>
                  );
                })}
              </div>
            </>
          )}
        </div>

        {/* Прокручиваемый контент */}
        <div className="p-5 overflow-y-auto space-y-5">
          <div>
            <div className="flex items-center justify-between gap-2 mb-1">
              <span className="text-xs font-medium text-zinc-500">{product.category_name}</span>
              {product.reviews_count > 0 && (
                <span className="inline-flex items-center gap-1 text-xs font-medium text-amber-600">
                  <Star className="w-3.5 h-3.5 fill-amber-400 text-amber-400" />
                  {(product.rating_avg_x10 / 10).toFixed(1)} ({product.reviews_count})
                </span>
              )}
            </div>
            <h2 className="text-xl font-bold text-zinc-900 leading-snug">{product.name}</h2>
            <div className="mt-2 flex items-baseline flex-wrap gap-2">
              <span className="text-lg font-bold text-zinc-900">
                {formatRub(product.price_per_unit_rub)}{' '}
                <span className="text-sm font-normal text-zinc-500">
                  / {isWeight ? '100 г' : '1 шт.'}
                </span>
              </span>
              {product.old_price_per_unit_rub &&
                product.old_price_per_unit_rub > product.price_per_unit_rub && (
                  <span className="text-sm text-zinc-400 line-through">
                    {formatRub(product.old_price_per_unit_rub)}
                  </span>
                )}
              {(product.discount_percent ?? 0) > 0 && (
                <span className="px-2 py-0.5 rounded-md bg-[#FFF2EC] text-[#FD4A01] text-xs font-bold">
                  -{product.discount_percent}%
                </span>
              )}
              {product.price_per_kg_rub !== null && (
                <span className="text-xs text-zinc-400">
                  {formatRub(product.price_per_kg_rub)} за 1 кг
                </span>
              )}
            </div>
          </div>

          {/* Выбор веса / количества */}
          {product.in_stock ? (
            <div className="space-y-3 bg-[#F7F6F4] p-3.5 rounded-2xl">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold uppercase tracking-wide text-zinc-500">
                  {isWeight ? 'Выберите вес' : 'Количество'}
                </span>
                <span className="text-xs text-zinc-500">
                  В наличии: {formatQuantity(product.unit_type, product.stock_quantity)}
                </span>
              </div>

              {isWeight && (
                <div className="grid grid-cols-4 gap-2">
                  {WEIGHT_PRESETS.map((preset) => {
                    const disabled = preset > maxQty;
                    const active = quantity === preset;
                    return (
                      <button
                        key={preset}
                        type="button"
                        disabled={disabled}
                        onClick={() => changeQty(preset)}
                        className={`py-2 rounded-xl text-xs font-semibold transition ${
                          active
                            ? 'bg-zinc-900 text-white shadow-xs'
                            : disabled
                              ? 'bg-zinc-200/60 text-zinc-400 cursor-not-allowed'
                              : 'bg-white text-zinc-700 hover:bg-zinc-100'
                        }`}
                      >
                        {preset >= 1000 ? `${preset / 1000} кг` : `${preset} г`}
                      </button>
                    );
                  })}
                </div>
              )}

              <div className="flex items-center justify-between bg-white rounded-xl p-1.5 border border-zinc-200/70">
                <button
                  type="button"
                  disabled={quantity <= minQty}
                  onClick={() => changeQty(quantity - step)}
                  className="w-10 h-10 rounded-lg flex items-center justify-center text-zinc-800 disabled:text-zinc-300 active:bg-zinc-100 transition"
                >
                  <Minus className="w-4 h-4" />
                </button>
                <div className="text-center">
                  <div className="text-base font-bold text-zinc-900">
                    {formatQuantity(product.unit_type, quantity)}
                  </div>
                  {isWeight && (
                    <div className="text-[11px] text-zinc-400">шаг 100 г · {formatRub(baseCost)}</div>
                  )}
                </div>
                <button
                  type="button"
                  disabled={quantity + step > maxQty}
                  onClick={() => changeQty(quantity + step)}
                  className="w-10 h-10 rounded-lg flex items-center justify-center text-zinc-800 disabled:text-zinc-300 active:bg-zinc-100 transition"
                >
                  <Plus className="w-4 h-4" />
                </button>
              </div>
            </div>
          ) : (
            <div className="p-3.5 rounded-2xl bg-zinc-100 text-sm text-zinc-600 text-center font-medium">
              Товар временно закончился
            </div>
          )}

          {/* Выбор упаковки (Пакет / Банка 500 г / Банка 1 кг) */}
          {product.in_stock && product.allow_jar_packaging && (
            <div className="space-y-2.5">
              <div className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-zinc-500">
                <Package className="w-3.5 h-3.5" />
                <span>Фасовка</span>
              </div>

              <div className="grid grid-cols-3 gap-2">
                {(
                  [
                    { id: 'bag', title: 'Пакет', sub: '0 ₽' },
                    {
                      id: 'jar_500g',
                      title: 'Банка 500 г',
                      sub: `+${calcPackagingCost(product.unit_type, quantity, 'jar_500g', settings).priceRub || jar500} ₽`,
                    },
                    {
                      id: 'jar_1kg',
                      title: 'Банка 1 кг',
                      sub: `+${calcPackagingCost(product.unit_type, quantity, 'jar_1kg', settings).priceRub || jar1000} ₽`,
                    },
                  ] as const
                ).map((opt) => {
                  const selected = packaging === opt.id;
                  return (
                    <button
                      key={opt.id}
                      type="button"
                      onClick={() => {
                        hapticTap();
                        setPackaging(opt.id);
                      }}
                      className={`p-2.5 rounded-xl border text-left transition relative ${
                        selected
                          ? 'border-[#FD4A01] bg-[#FFF2EC]'
                          : 'border-zinc-200 bg-white hover:border-zinc-300'
                      }`}
                    >
                      <div className="flex items-center justify-between">
                        <span className="text-xs font-semibold text-zinc-900">{opt.title}</span>
                        {selected && <Check className="w-3.5 h-3.5 text-[#FD4A01]" />}
                      </div>
                      <div className="text-[11px] font-medium text-zinc-500 mt-0.5">{opt.sub}</div>
                    </button>
                  );
                })}
              </div>

              {packaging !== 'bag' && (
                <p className="text-xs text-zinc-500 leading-relaxed bg-zinc-50 px-3 py-2 rounded-xl">
                  В банку можно заказать любой объём от 100 г. Плотная многоразовая банка потом удобно пригодится дома под крупы, муку или специи.
                </p>
              )}
            </div>
          )}

          {/* Описание, состав и срок хранения */}
          <div className="space-y-3 text-sm text-zinc-700 border-t border-zinc-100 pt-4">
            <p className="leading-relaxed">
              {detail?.description || product.short_description}
            </p>
            {detail?.composition && (
              <div>
                <span className="text-xs font-semibold text-zinc-400 uppercase block mb-0.5">
                  Состав
                </span>
                <p className="text-xs text-zinc-700">{detail.composition}</p>
              </div>
            )}
            {detail?.shelf_life && (
              <div>
                <span className="text-xs font-semibold text-zinc-400 uppercase block mb-0.5">
                  Срок и условия хранения
                </span>
                <p className="text-xs text-zinc-700">{detail.shelf_life}</p>
              </div>
            )}
          </div>

          {/* Отзывы покупателей */}
          {(() => {
            const isMax = getPlatform() === 'max';
            const channelLink = isMax
              ? settings?.max_channel_url || ''
              : settings?.reviews_channel_url || '';
            const channelLabel = isMax ? 'Наш канал в MAX' : 'Канал отзывов';
            const hasReviews = Boolean(detail && detail.reviews.length > 0);
            if (!hasReviews && !channelLink) return null;

            return (
              <div className="space-y-2.5 border-t border-zinc-100 pt-4">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-sm font-bold text-zinc-900">
                    Отзывы покупателей{hasReviews ? ` (${detail!.reviews.length})` : ''}
                  </h3>
                  {channelLink && (
                    <a
                      href={channelLink}
                      target="_blank"
                      rel="noreferrer"
                      onClick={(e) => {
                        hapticTap();
                        if (isInsideMessenger()) {
                          e.preventDefault();
                          openExternalUrl(channelLink);
                        }
                      }}
                      className="text-xs font-semibold text-[#FD4A01] inline-flex items-center gap-0.5"
                    >
                      <span>{channelLabel}</span>
                      <ArrowUpRight className="w-3.5 h-3.5" />
                    </a>
                  )}
                </div>

                {hasReviews ? (
                  <div className="space-y-2">
                    {detail!.reviews.map((rev) => {
                      const revDate = new Date(rev.created_at).toLocaleDateString('ru-RU', {
                        day: '2-digit',
                        month: 'short',
                      });
                      const revPhotos =
                        rev.photo_urls && rev.photo_urls.length > 0
                          ? rev.photo_urls
                          : rev.photo_url
                            ? [rev.photo_url]
                            : [];
                      const revPlatLabel = rev.author_platform === 'max' ? 'MAX' : 'Telegram';
                      return (
                        <div key={rev.id} className="p-3 rounded-xl bg-[#F7F6F4] space-y-1.5">
                          <div className="flex items-center justify-between gap-2 text-xs">
                            <div className="flex items-center gap-1.5 min-w-0">
                              <span className="font-semibold text-zinc-900 truncate">
                                {rev.author_name.replace('(локальный тест)', '').trim() || 'Покупатель'}
                              </span>
                              {!isMax &&
                                rev.author_platform !== 'max' &&
                                rev.author_username &&
                                rev.author_username !== 'local_buyer' && (
                                  <a
                                    href={`https://t.me/${rev.author_username}`}
                                    target="_blank"
                                    rel="noreferrer"
                                    onClick={(e) => {
                                      if (isInsideMessenger()) {
                                        e.preventDefault();
                                        openExternalUrl(`https://t.me/${rev.author_username}`);
                                      }
                                    }}
                                    className="text-[11px] font-semibold text-[#FD4A01] shrink-0"
                                  >
                                    @{rev.author_username}
                                  </a>
                                )}
                            </div>
                            <div className="flex items-center gap-1.5 shrink-0">
                              <span className="text-amber-500 font-semibold">
                                {'★'.repeat(rev.rating)}
                              </span>
                              <span className="text-[10px] text-zinc-400">{revDate}</span>
                            </div>
                          </div>

                          <div className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-emerald-50 text-emerald-700 text-[10px] font-semibold">
                            <BadgeCheck className="w-3 h-3" />
                            <span>
                              {rev.review_number ? `Отзыв №${rev.review_number} · ` : ''}
                              {rev.purchased_label ? `Купил(а) ${rev.purchased_label}` : 'Реальный заказ'}
                              {` · ${revPlatLabel}`}
                            </span>
                          </div>

                          {rev.text && (
                            <p className="text-xs text-zinc-600 leading-relaxed">{rev.text}</p>
                          )}
                          {revPhotos.length > 0 && (
                            <div className="flex flex-wrap gap-1.5 pt-1">
                              {revPhotos.map((pUrl, pIdx) => (
                                <button
                                  key={pUrl + pIdx}
                                  type="button"
                                  onClick={() => setLightbox({ photos: revPhotos, index: pIdx })}
                                  className="w-18 h-18 rounded-xl overflow-hidden border border-zinc-200/80 active:scale-95 transition"
                                >
                                  <img
                                    src={pUrl}
                                    alt="Фото покупателя"
                                    className="w-full h-full object-cover"
                                  />
                                </button>
                              ))}
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                ) : (
                  <p className="text-xs text-zinc-500">
                    На этот товар пока нет отзывов. Посмотрите фото и оценки наших покупателей в канале магазина.
                  </p>
                )}
              </div>
            );
          })()}
        </div>

        {/* Нижняя закреплённая кнопка добавления */}
        {product.in_stock && (
          <div className="p-4 bg-white border-t border-zinc-100 shrink-0">
            <button
              type="button"
              onClick={() => {
                hapticTap();
                onAddToCart(product, quantity, packaging);
                onClose();
              }}
              className="w-full py-3.5 px-5 rounded-2xl bg-[#FD4A01] active:bg-[#E04100] text-white font-semibold text-sm flex items-center justify-between shadow-sm transition"
            >
              <span>Добавить в корзину</span>
              <span>{formatRub(totalLineRub)}</span>
            </button>
          </div>
        )}
      </div>

      {lightbox && (
        <PhotoLightbox
          photos={lightbox.photos}
          initialIndex={lightbox.index}
          onClose={() => setLightbox(null)}
        />
      )}
    </div>,
    document.body,
  );
}
