import { createPortal } from 'react-dom';
import { FileText, ShieldCheck, X } from 'lucide-react';
import type { PublicSettings } from '../types';
import { getPlatform } from '../lib/telegram';

interface Props {
  settings: PublicSettings | null;
  onClose: () => void;
}

export function LegalSheet({ settings, onClose }: Props) {
  const isMax = getPlatform() === 'max';
  const botHandle = `@${(settings?.bot_username || 'orexa_shop_bot').replace(/^@/, '')}`;
  const supportHandle = settings?.support_tg_username
    ? `@${settings.support_tg_username.replace(/^@/, '')}`
    : botHandle;
  const supportChatLabel = isMax ? 'чат бота OREXA в MAX' : `чат поддержки ${supportHandle}`;

  return createPortal(
    <div
      className="fixed inset-0 z-[70] bg-black/45 flex items-end justify-center animate-backdrop-in"
      onClick={onClose}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-[480px] max-h-[88dvh] bg-white rounded-t-3xl p-5 pb-8 overflow-y-auto space-y-4 animate-sheet-up"
      >
        <div className="flex items-center justify-between gap-3 sticky top-0 bg-white pb-2 border-b border-zinc-100">
          <div className="flex items-center gap-2">
            <ShieldCheck className="w-5 h-5 text-[#FD4A01]" />
            <h3 className="text-sm font-bold text-zinc-900">
              О магазине, оплата, возврат и 152-ФЗ
            </h3>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="w-8 h-8 rounded-full bg-[#F7F6F4] flex items-center justify-center text-zinc-600"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* 1. Реквизиты продавца */}
        <section className="p-3.5 rounded-2xl bg-[#F7F6F4] text-xs space-y-1 text-zinc-700">
          <div className="font-bold text-zinc-900 flex items-center gap-1.5">
            <FileText className="w-3.5 h-3.5 text-[#FD4A01]" />
            <span>Информация о продавце</span>
          </div>
          {settings?.seller_legal_name ? (
            <>
              <div>
                Продавец: <b>{settings.seller_legal_name}</b>
              </div>
              {settings.seller_inn && (
                <div>
                  ИНН: <b>{settings.seller_inn}</b>
                </div>
              )}
              {settings.seller_ogrnip && (
                <div>
                  ОГРНИП / ОГРН: <b>{settings.seller_ogrnip}</b>
                </div>
              )}
            </>
          ) : (
            <div className="text-zinc-500">
              Магазин натуральных продуктов <b>OREXA</b> (реквизиты ИП указываются владельцем в настройках магазина перед включением боевой кассы).
            </div>
          )}
          <div>
            {isMax ? (
              <>
                Связь и поддержка покупателей: <b>чат бота OREXA в MAX</b> и в Telegram ({supportHandle})
              </>
            ) : (
              <>
                Связь и поддержка покупателей в Telegram: <b>{supportHandle}</b>
                {settings?.max_bot_url ? ' · и в мессенджере MAX (OREXA)' : ''}
              </>
            )}
          </div>
        </section>

        {/* 2. Публичная оферта, оплата и чек 54-ФЗ */}
        <section className="space-y-1.5 text-xs text-zinc-600 leading-relaxed">
          <h4 className="font-bold text-zinc-900">1. Заказ, оплата и чек 54-ФЗ</h4>
          <p>
            Оформление заказа в приложении OREXA является акцептом публичной оферты розничной купли-продажи дистанционным способом (ст. 494 ГК РФ, ст. 26.1 Закона РФ «О защите прав потребителей», Постановление Правительства РФ № 2463).
          </p>
          <p>
            Все цены указаны в рублях РФ. Безналичная оплата принимается через Систему быстрых платежей (СБП), банковскими картами «Мир», Visa, Mastercard (банков РФ) и T-Pay на внешней защищённой платёжной странице интернет-эквайринга АО «ТБанк» (данные карт в магазине не вводятся и не хранятся). После оплаты покупателю направляется электронный кассовый чек по 54-ФЗ.
          </p>
        </section>

        {/* 3. Условия и регионы доставки */}
        <section className="space-y-1.5 text-xs text-zinc-600 leading-relaxed">
          <h4 className="font-bold text-zinc-900">2. Способы, сроки и условия доставки</h4>
          <p>
            <b>Курьерская доставка по г.п. Янино-1 (Ленинградская обл.):</b> в день заказа или на следующий день по согласованию с покупателем. Бесплатно при сумме товаров от{' '}
            {settings?.yanino_free_delivery_from_rub ?? 700} ₽ (при заказе до порога стоимость доставки составляет{' '}
            {settings?.yanino_delivery_fee_rub ?? 150} ₽). Оплата производится при оформлении заказа.
          </p>
          <p>
            <b>Доставка в другие города РФ:</b> осуществляется в пункты выдачи заказов через сервис «Ozon Доставка» (ориентировочный срок пересылки 2–14 дней в зависимости от региона). Стоимость доставки рассчитывается до выбранного покупателем ПВЗ в приложении Ozon и включается в единый счёт заказа до момента оплаты.
          </p>
        </section>

        {/* 4. Условия отмены и возврата */}
        <section className="space-y-1.5 text-xs text-zinc-600 leading-relaxed">
          <h4 className="font-bold text-zinc-900">3. Отмена заказа и возврат средств</h4>
          <p>
            До передачи заказа в доставку покупатель вправе отменить заказ в профиле либо через {supportChatLabel} с полным возвратом уплаченной суммы. В случае обнаружения ненадлежащего качества продовольственного товара или нарушения целостности упаковки при получении продавец бесплатно заменяет позицию либо оформляет полный возврат денежных средств тем же способом оплаты. Срок зачисления возврата банком составляет от нескольких минут до 3 рабочих дней.
          </p>
        </section>

        {/* 5. Политика обработки персональных данных (152-ФЗ) */}
        <section className="space-y-1.5 text-xs text-zinc-600 leading-relaxed">
          <h4 className="font-bold text-zinc-900">
            4. Политика обработки персональных данных (152-ФЗ)
          </h4>
          <p>
            Оформляя заказ, покупатель даёт согласие продавцу на автоматизированную обработку своих персональных данных: имени, номера телефона, адреса или города доставки и идентификатора аккаунта в Telegram / MAX. Публикация имени, фотографий и никнейма в отзывах осуществляется только при самостоятельной отправке отзыва покупателем (показ никнейма — только по отдельной отметке согласия).
          </p>
          <p>
            <b>Цели и локализация:</b> сборка и доставка заказов, уведомления о статусах в мессенджере, формирование чека 54-ФЗ (через АО «ТБанк» и ОФД), передача посылки в службу доставки (при выборе Ozon Доставки — ООО «Интернет Решения») и учёт бонусных баллов. База данных хранится исключительно на территории РФ (г. Санкт-Петербург). Данные не передаются третьим лицам для рекламных рассылок. Покупатель вправе отозвать согласие и запросить удаление данных через {supportChatLabel}.
          </p>
        </section>

        <button
          type="button"
          onClick={onClose}
          className="w-full py-3 rounded-2xl bg-zinc-900 text-white text-xs font-semibold"
        >
          Понятно
        </button>
      </div>
    </div>,
    document.body,
  );
}
