import React from 'react';
import ReactDOM from 'react-dom/client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { BrowserRouter } from 'react-router-dom';
import App from './App';
import AppErrorBoundary from './components/AppErrorBoundary';
import './style.css';
import { readPreference, removePreference, claimSessionFlag, removeSession } from './browser-storage';

// Apply the saved user choice before React paints. New installations use the light blue theme.
try {
  const savedTheme = readPreference('bs_theme');
  const theme = savedTheme === 'dark' ? 'dark' : 'light';
  document.documentElement.dataset.theme = theme;
  document.documentElement.style.colorScheme = theme;
} catch {
  document.documentElement.dataset.theme = 'light';
}

// Remove credentials persisted by older releases before initializing the SPA.
removePreference('bs_token'); removePreference('bs_user');

const queryClient = new QueryClient({
  defaultOptions: { queries: { staleTime: 12000, retry: 1, refetchOnWindowFocus: false } },
});

// Surface uncaught browser errors as a visible local diagnostic rather than a blank page.
function showRuntimeFailure(title: string, detail: string) {
  if (document.getElementById('bs-runtime-failure')) return;
  const overlay = document.createElement('section');
  overlay.id = 'bs-runtime-failure';
  overlay.setAttribute('role', 'alert');
  overlay.setAttribute('aria-live', 'assertive');
  Object.assign(overlay.style, {
    position: 'fixed', inset: '0', zIndex: '2147483647', overflow: 'auto',
    display: 'grid', placeItems: 'center', padding: '24px', background: '#eef2f8',
    color: '#17233a', fontFamily: 'Segoe UI, Arial, sans-serif',
  });
  const card = document.createElement('div');
  Object.assign(card.style, {
    width: 'min(760px, 100%)', padding: '28px', borderRadius: '18px',
    background: '#fff', border: '1px solid #dce4f0', boxShadow: '0 20px 70px #12284b20',
  });
  const brand = document.createElement('b');
  brand.textContent = `SEREVA BANK · ${__BANKSERVICES_VERSION__}`;
  brand.style.color = '#315fae';
  const heading = document.createElement('h1');
  heading.textContent = title;
  heading.style.fontSize = '24px';
  const message = document.createElement('p');
  message.textContent = detail.slice(0, 1500);
  message.style.cssText = 'white-space:pre-wrap;overflow-wrap:anywhere;background:#f7f9fc;border:1px solid #e4eaf3;border-radius:10px;padding:14px;font:12px Consolas,monospace';
  const actions = document.createElement('div');
  actions.style.cssText = 'display:flex;gap:10px;flex-wrap:wrap;margin-top:18px';
  const reload = document.createElement('button');
  reload.textContent = 'Reload page';
  reload.onclick = () => window.location.reload();
  const copy = document.createElement('button');
  copy.textContent = 'Copy diagnostic';
  copy.onclick = async () => {
    const diagnostic = `SEREVA BANK frontend diagnostic\nVersion: ${__BANKSERVICES_VERSION__}\nPath: ${window.location.pathname}\n${title}\n${detail}`;
    try {
      await navigator.clipboard.writeText(diagnostic);
    } catch {
      const field = document.createElement('textarea');
      field.value = diagnostic;
      field.setAttribute('readonly', '');
      field.style.position = 'fixed';
      field.style.opacity = '0';
      document.body.appendChild(field);
      field.select();
      document.execCommand('copy');
      field.remove();
    }
  };
  const login = document.createElement('button');
  login.textContent = 'Return to login';
  login.onclick = () => {
    removeSession('bs_token'); removeSession('bs_user'); removePreference('bs_token'); removePreference('bs_user');
    window.location.assign('/');
  };
  for (const button of [reload, copy, login]) {
    button.style.cssText = 'border:1px solid #d7e0ed;border-radius:9px;padding:10px 14px;background:#fff;color:#263750;font-weight:600;cursor:pointer';
  }
  reload.style.background = '#3269dc';
  reload.style.color = '#fff';
  actions.append(reload, copy, login);
  const note = document.createElement('small');
  note.textContent = 'This diagnostic does not reset or modify PostgreSQL data.';
  note.style.cssText = 'display:block;margin-top:18px;color:#77859a';
  card.append(brand, heading, message, actions, note);
  overlay.append(card);
  document.body.append(overlay);
}

window.addEventListener('error', (event) => {
  if (!(event instanceof ErrorEvent) || !event.message) return;
  console.error('[SEREVA uncaught browser error]', event.error || event.message);
  showRuntimeFailure('A browser script failed', event.error?.stack || event.message);
});

window.addEventListener('unhandledrejection', (event) => {
  const reason = event.reason;
  const detail = reason instanceof Error ? `${reason.name}: ${reason.message}\n${reason.stack || ''}` : String(reason);
  console.error('[SEREVA unhandled promise rejection]', reason);
  showRuntimeFailure('An unexpected frontend operation failed', detail);
});

// Vite emits this when a lazy-loaded chunk is missing (for example, a stale browser cache).
window.addEventListener('vite:preloadError', (event) => {
  event.preventDefault();
  const key = `bs_vite_chunk_reload_${__BANKSERVICES_VERSION__}`;
  if (claimSessionFlag(key)) {
    window.location.reload();
    return;
  }
  showRuntimeFailure('A page module could not be loaded', 'A frontend asset is missing or the browser cache is stale. Reload the page after confirming the application container is healthy.');
});

const rootElement = document.getElementById('root');
if (!rootElement) {
  showRuntimeFailure('The application root is missing', 'The HTML document does not contain the #root element.');
} else {
  ReactDOM.createRoot(rootElement).render(
    <React.StrictMode>
      <AppErrorBoundary>
        <QueryClientProvider client={queryClient}>
          <BrowserRouter>
            <App />
          </BrowserRouter>
        </QueryClientProvider>
      </AppErrorBoundary>
    </React.StrictMode>,
  );
}
