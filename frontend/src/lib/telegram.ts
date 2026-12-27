interface MessengerUser {
  id: number;
  first_name?: string;
  last_name?: string;
  username?: string;
}

type TgUser = MessengerUser;

interface TgWebApp {
  initData?: string;
  initDataUnsafe?: {
    user?: TgUser;
    start_param?: string;
  };
  ready?: () => void;
  expand?: () => void;
  close?: () => void;
  openLink?: (url: string) => void;
  HapticFeedback?: {
    impactOccurred?: (style: 'light' | 'medium' | 'heavy') => void;
    notificationOccurred?: (type: 'error' | 'success' | 'warning') => void;
  };
}

// Мини-приложение MAX (MAX Bridge, st.max.ru/js/max-web-app.js, локальная копия /max-web-app.js)
interface MaxWebApp {
  initData?: string | null;
  initDataUnsafe?: {
    user?: MessengerUser;
    start_param?: string;
  };
  ready?: () => void;
  close?: () => void;
  openLink?: (url: string) => void;
  HapticFeedback?: {
    impactOccurred?: (style: string) => unknown;
    notificationOccurred?: (type: string) => unknown;
  };
}

declare global {
  interface Window {
    Telegram?: {
      WebApp?: TgWebApp;
    };
    WebApp?: MaxWebApp;
  }
}

export type MessengerPlatform = 'telegram' | 'max' | 'web';

export function getMaxInitData(): string {
  try {
    return window.WebApp?.initData ?? '';
  } catch {
    return '';
  }
}

export function getTelegramInitData(): string {
  return window.Telegram?.WebApp?.initData ?? '';
}

/** Где открыта витрина: внутри Telegram, внутри MAX или в обычном браузере. */
export function getPlatform(): MessengerPlatform {
  if (getTelegramInitData()) return 'telegram';
  if (getMaxInitData()) return 'max';
  return 'web';
}

export function isInsideMessenger(): boolean {
  return getPlatform() !== 'web';
}

export function initTelegramWebApp(): void {
  try {
    const platform = getPlatform();
    if (platform === 'max') {
      window.WebApp?.ready?.();
      return;
    }
    const tg = window.Telegram?.WebApp;
    if (!tg) return;
    tg.ready?.();
    tg.expand?.();
  } catch {
    // Игнорируем в обычном браузере вне мессенджера
  }
}

export function getTelegramUser(): TgUser | null {
  return (
    window.Telegram?.WebApp?.initDataUnsafe?.user ?? window.WebApp?.initDataUnsafe?.user ?? null
  );
}

function safeHaptic(call: () => unknown): void {
  try {
    const res = call();
    if (res && typeof (res as Promise<unknown>).catch === 'function') {
      (res as Promise<unknown>).catch(() => {});
    }
  } catch {
    // Без вибрации в обычном браузере
  }
}

export function hapticTap(): void {
  if (getPlatform() === 'max') {
    safeHaptic(() => window.WebApp?.HapticFeedback?.impactOccurred?.('light'));
    return;
  }
  safeHaptic(() => window.Telegram?.WebApp?.HapticFeedback?.impactOccurred?.('light'));
}

export function hapticSuccess(): void {
  if (getPlatform() === 'max') {
    safeHaptic(() => window.WebApp?.HapticFeedback?.notificationOccurred?.('success'));
    return;
  }
  safeHaptic(() => window.Telegram?.WebApp?.HapticFeedback?.notificationOccurred?.('success'));
}

export function closeMiniAppToChat(): boolean {
  try {
    const platform = getPlatform();
    if (platform === 'max' && typeof window.WebApp?.close === 'function') {
      window.WebApp.close();
      return true;
    }
    if (platform === 'telegram' && typeof window.Telegram?.WebApp?.close === 'function') {
      window.Telegram.WebApp.close();
      return true;
    }
  } catch {
    // ignore
  }
  return false;
}

export function openExternalUrl(url: string): void {
  const platform = getPlatform();
  if (platform === 'max' && window.WebApp?.openLink) {
    window.WebApp.openLink(url);
    return;
  }
  const tg = window.Telegram?.WebApp;
  if (platform === 'telegram' && tg?.openLink) {
    tg.openLink(url);
  } else {
    window.open(url, '_blank', 'noopener,noreferrer');
  }
}
