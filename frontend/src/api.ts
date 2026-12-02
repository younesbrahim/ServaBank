import axios from 'axios';
import { shouldInvalidateSession } from './auth-session';
import { readSession, removeSession, removePreference, readPreference } from './browser-storage';
export { displayValue, errorText } from './error-format';
export const api = axios.create({ baseURL: '', timeout: 20000, headers: { 'Content-Type': 'application/json' } });
api.interceptors.request.use((config) => {
  const token = readSession('bs_token');
  if (token) config.headers.Authorization = `Bearer ${token}`;
  return config;
});
api.interceptors.response.use((response) => response, (error) => {
  const headers = error.config?.headers;
  const hasAuthorization = Boolean(
    headers?.Authorization || headers?.authorization || headers?.get?.('Authorization'),
  );
  if (shouldInvalidateSession(
    error.response?.status,
    String(error.config?.url || ''),
    hasAuthorization,
    Boolean(readSession('bs_token')),
  )) {
    removeSession('bs_token'); removeSession('bs_user');
    removePreference('bs_token'); removePreference('bs_user');
    if (window.location.pathname !== '/') window.location.assign('/');
  }
  return Promise.reject(error);
});

export type Currency = string;

type CurrencyCatalogEntry = { code?: unknown; symbol?: unknown; active?: unknown };
const currencySymbols = new Map<string, string>();

/** Keep administrator-defined currency symbols in memory only. The server catalogue is the source of truth. */
export const registerCurrencyCatalog = (entries: unknown) => {
  if (!Array.isArray(entries)) return;
  for (const entry of entries as CurrencyCatalogEntry[]) {
    const code = String(entry?.code ?? '').trim().toUpperCase();
    const symbol = String(entry?.symbol ?? '').trim();
    if (/^[A-Z]{3}$/.test(code) && symbol && symbol.length <= 8) currencySymbols.set(code, symbol);
  }
};

// crypto.randomUUID() may be unavailable on non-secure LAN HTTP origins.
// Idempotency keys are uniqueness tokens (not authentication secrets), so use
// Web Crypto bytes when available and a collision-resistant fallback otherwise.
export const createIdempotencyKey = () => {
  const cryptoApi = typeof globalThis !== 'undefined' ? globalThis.crypto : undefined;
  if (cryptoApi && typeof cryptoApi.randomUUID === 'function') return cryptoApi.randomUUID();
  const bytes = new Uint8Array(16);
  if (cryptoApi?.getRandomValues) cryptoApi.getRandomValues(bytes);
  else for (let i = 0; i < bytes.length; i += 1) bytes[i] = Math.floor(Math.random() * 256);
  const hex = Array.from(bytes, (value) => value.toString(16).padStart(2, '0'));
  return `${Date.now().toString(16)}-${hex.slice(0, 4).join('')}-${hex.slice(4, 6).join('')}-${hex.slice(6, 8).join('')}-${hex.slice(8).join('')}`;
};
const activeLocale = () => ({ en: 'en-US', ar: 'ar-DZ', fr: 'fr-DZ' }[readPreference('bs_lang', 'fr') || 'fr'] || 'fr-DZ');
export const money = (value: unknown, currency: Currency = 'DZD') => {
  const amount = Number(value ?? 0);
  const safeAmount = Number.isFinite(amount) ? amount : 0;
  const code = String(currency || 'DZD').trim().toUpperCase();
  try {
    const formatter = new Intl.NumberFormat(activeLocale(), { style: 'currency', currency: code, maximumFractionDigits: 2 });
    const customSymbol = currencySymbols.get(code);
    if (customSymbol && typeof formatter.formatToParts === 'function') {
      return formatter.formatToParts(safeAmount).map(part => part.type === 'currency' ? customSymbol : part.value).join('');
    }
    return formatter.format(safeAmount);
  } catch {
    return `${safeAmount.toFixed(2)} ${currencySymbols.get(code) || code}`;
  }
};
export const stamp = (value: unknown) => value ? new Date(String(value)).toLocaleString(activeLocale()) : '—';
