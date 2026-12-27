import type { PackagingType, PublicSettings, UnitType } from '../types';

export function formatRub(amount: number): string {
  return `${Math.trunc(amount).toLocaleString('ru-RU')} ₽`;
}

export function formatQuantity(unitType: UnitType | string, quantity: number): string {
  if (unitType === 'weight') {
    if (quantity >= 1000 && quantity % 1000 === 0) {
      return `${quantity / 1000} кг`;
    }
    if (quantity > 1000) {
      const kg = (quantity / 1000).toFixed(1).replace('.0', '');
      return `${kg} кг (${quantity} г)`;
    }
    return `${quantity} г`;
  }
  return `${quantity} шт.`;
}

export function calcItemBaseCostRub(unitType: UnitType, pricePerUnitRub: number, quantity: number): number {
  if (unitType === 'weight') {
    return Math.trunc((pricePerUnitRub * quantity) / 100);
  }
  return pricePerUnitRub * quantity;
}

export function formatPhoneInput(raw: string): string {
  const digits = raw.replace(/\D+/g, '');
  if (!digits) return '';
  let normalized = digits;
  if (normalized.startsWith('8')) {
    normalized = '7' + normalized.slice(1);
  } else if (normalized.startsWith('9')) {
    normalized = '7' + normalized;
  }
  normalized = normalized.slice(0, 11);

  if (normalized.length <= 1) return '+7';
  const p1 = normalized.slice(1, 4);
  const p2 = normalized.slice(4, 7);
  const p3 = normalized.slice(7, 9);
  const p4 = normalized.slice(9, 11);

  let out = `+7 (${p1}`;
  if (normalized.length >= 4) out += `) ${p2}`;
  if (normalized.length >= 7) out += `-${p3}`;
  if (normalized.length >= 9) out += `-${p4}`;
  return out;
}

export function calcPackagingCost(
  unitType: UnitType,
  quantity: number,
  packagingType: PackagingType,
  settings: PublicSettings | null,
): { units: number; priceRub: number; label: string } {
  const jar500 = settings?.jar_500g_price_rub ?? 40;
  const jar1000 = settings?.jar_1kg_price_rub ?? 50;

  if (packagingType === 'bag') {
    return { units: 1, priceRub: 0, label: 'Крафт-пакет' };
  }
  if (packagingType === 'jar_500g') {
    const units = unitType === 'weight' ? Math.max(1, Math.floor((quantity + 499) / 500)) : quantity;
    return {
      units,
      priceRub: units * jar500,
      label: units > 1 ? `${units}× Банка 500 г` : 'Банка 500 г',
    };
  }
  const units = unitType === 'weight' ? Math.max(1, Math.floor((quantity + 999) / 1000)) : quantity;
  return {
    units,
    priceRub: units * jar1000,
    label: units > 1 ? `${units}× Банка 1 кг` : 'Банка 1 кг',
  };
}

export function isVideoMediaUrl(url: string | null | undefined): boolean {
  if (!url) return false;
  return /\.(mp4|webm|mov|m4v)(\?|$)/i.test(url.trim());
}
