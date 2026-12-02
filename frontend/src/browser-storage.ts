/**
 * Safe browser storage access for local/offline banking workspaces.
 * Preferences fall back to memory when browser storage is disabled. Session
 * credentials also use a memory-only fallback (never localStorage), so an
 * operator can continue in the current tab without weakening token lifetime.
 */
const preferenceFallback = new Map<string, string>();
const sessionFallback = new Map<string, string>();

function localStore(): Storage | null {
  try { return typeof window === 'undefined' ? null : window.localStorage; }
  catch { return null; }
}

function sessionStore(): Storage | null {
  try { return typeof window === 'undefined' ? null : window.sessionStorage; }
  catch { return null; }
}

export function readPreference(key: string, fallback: string | null = null): string | null {
  const store = localStore();
  if (store) {
    try {
      const value = store.getItem(key);
      if (value !== null) { preferenceFallback.set(key, value); return value; }
    } catch { /* use the in-memory preference below */ }
  }
  return preferenceFallback.get(key) ?? fallback;
}

export function writePreference(key: string, value: string): void {
  preferenceFallback.set(key, value);
  const store = localStore();
  if (store) { try { store.setItem(key, value); } catch { /* preference remains available in this tab */ } }
}

export function removePreference(key: string): void {
  preferenceFallback.delete(key);
  const store = localStore();
  if (store) { try { store.removeItem(key); } catch { /* best effort cleanup */ } }
}

export function readSession(key: string): string | null {
  const store = sessionStore();
  if (store) {
    try {
      const value = store.getItem(key);
      if (value !== null) { sessionFallback.set(key, value); return value; }
    } catch { /* use the memory-only session below */ }
  }
  return sessionFallback.get(key) ?? null;
}

export function writeSession(key: string, value: string): void {
  sessionFallback.set(key, value);
  const store = sessionStore();
  if (store) { try { store.setItem(key, value); } catch { /* token stays memory-only for this tab */ } }
}

export function removeSession(key: string): void {
  sessionFallback.delete(key);
  const store = sessionStore();
  if (store) { try { store.removeItem(key); } catch { /* best effort cleanup */ } }
}

/** Claim a one-time reload guard only when it can survive a page reload. */
export function claimSessionFlag(key: string): boolean {
  const store = sessionStore();
  if (!store) return false;
  try {
    if (store.getItem(key)) return false;
    store.setItem(key, '1');
    return true;
  } catch {
    return false;
  }
}
