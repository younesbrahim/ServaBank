import { t } from './i18n';
import { readPreference, writePreference, removePreference, readSession, writeSession, removeSession } from './browser-storage';
import AppErrorBoundary from './components/AppErrorBoundary';
import BrandLogo from './components/BrandLogo';
import ThemeToggle from './components/ThemeToggle';
import { lazy, Suspense, useEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from 'react';
import { Routes, Route, Navigate, useLocation, useNavigate } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Activity, ArrowLeftRight, Banknote, Bell, Building2, ChartNoAxesCombined, Gift, Coins,
  ChevronDown, ClipboardList, CreditCard, FileText, HardDrive, Search, ShieldCheck,
  LayoutDashboard, ListChecks, LogOut, Menu, PanelLeftClose, PanelLeftOpen,
  Receipt, Shield, Users, UserRound, Wallet, X, CalendarDays, AlertTriangle,
} from './components/icons';
import { api, registerCurrencyCatalog } from './api';
import type { Role, AuthenticatedUser } from './types';

const Welcome = lazy(() => import('./pages/Welcome'));
const Login = lazy(() => import('./pages/Login'));
const Overview = lazy(() => import('./pages/Overview'));
const Clients = lazy(() => import('./pages/Clients'));
const Accounts = lazy(() => import('./pages/Accounts'));
const Operations = lazy(() => import('./pages/Operations'));
const Transactions = lazy(() => import('./pages/Transactions'));
const Approvals = lazy(() => import('./pages/Approvals'));
const Cash = lazy(() => import('./pages/Cash'));
const Reports = lazy(() => import('./pages/Reports'));
const Requests = lazy(() => import('./pages/Requests'));
const Notifications = lazy(() => import('./pages/Notifications'));
const Audit = lazy(() => import('./pages/Audit'));
const Security = lazy(() => import('./pages/Security'));
const Branches = lazy(() => import('./pages/Branches'));
const Currencies = lazy(() => import('./pages/Currencies'));
const Profile = lazy(() => import('./pages/Profile'));
const Cards = lazy(() => import('./pages/Cards'));
const Transfers = lazy(() => import('./pages/Transfers'));
const Beneficiaries = lazy(() => import('./pages/Beneficiaries'));
const RiskWorkbench = lazy(() => import('./pages/RiskWorkbench'));
const Backups = lazy(() => import('./pages/Backups'));
const Performance = lazy(() => import('./pages/Performance'));
const Sessions = lazy(() => import('./pages/Sessions'));
const Advantage = lazy(() => import('./pages/Advantage'));

type User = AuthenticatedUser;
type NavGroup = 'PRINCIPAL' | 'ACTIVITÉ' | 'CLIENT' | 'PILOTAGE' | 'ADMINISTRATION';
type Nav = { id: string; label: string; icon: any; roles: Role[]; group: NavGroup };
const staff: Role[] = ['ADMIN', 'MANAGER', 'TELLER'];
const navItems: Nav[] = [
  { id: 'overview', label: 'Vue générale', icon: LayoutDashboard, group: 'PRINCIPAL', roles: ['ADMIN', 'MANAGER', 'TELLER', 'CUSTOMER'] },
  { id: 'clients', label: 'Clients', icon: Users, group: 'ACTIVITÉ', roles: staff },
  { id: 'accounts', label: 'Comptes', icon: Wallet, group: 'ACTIVITÉ', roles: ['ADMIN', 'MANAGER', 'TELLER', 'CUSTOMER'] },
  { id: 'operations', label: 'Nouvelle opération', icon: ArrowLeftRight, group: 'ACTIVITÉ', roles: staff },
  { id: 'transactions', label: 'Historique & reçus', icon: Receipt, group: 'ACTIVITÉ', roles: ['ADMIN', 'MANAGER', 'TELLER', 'CUSTOMER'] },
  { id: 'approvals', label: 'Validations', icon: ListChecks, group: 'PILOTAGE', roles: ['ADMIN', 'MANAGER'] },
  { id: 'cash', label: 'Caisse quotidienne', icon: Banknote, group: 'ACTIVITÉ', roles: ['ADMIN', 'MANAGER', 'TELLER'] },
  { id: 'reports', label: 'Rapports financiers', icon: ChartNoAxesCombined, group: 'PILOTAGE', roles: ['ADMIN', 'MANAGER'] },
  { id: 'requests', label: 'Demandes & réclamations', icon: ClipboardList, group: 'CLIENT', roles: ['ADMIN', 'MANAGER', 'TELLER', 'CUSTOMER'] },
  { id: 'branches', label: 'Agences & personnel', icon: Building2, group: 'ADMINISTRATION', roles: ['ADMIN'] },
  { id: 'currencies', label: 'Devises & monnaies', icon: Coins, group: 'ADMINISTRATION', roles: ['ADMIN'] },
  { id: 'notifications', label: 'Notifications', icon: Bell, group: 'CLIENT', roles: ['ADMIN', 'MANAGER', 'TELLER', 'CUSTOMER'] },
  { id: 'audit', label: 'Journal d’audit', icon: FileText, group: 'ADMINISTRATION', roles: ['ADMIN', 'MANAGER'] },
  { id: 'security', label: 'Sécurité système', icon: Shield, group: 'ADMINISTRATION', roles: ['ADMIN'] },
  { id: 'backups', label: 'Sauvegardes & reprise', icon: HardDrive, group: 'ADMINISTRATION', roles: ['ADMIN'] },
  { id: 'performance', label: 'Performances API', icon: Activity, group: 'ADMINISTRATION', roles: ['ADMIN'] },
  { id: 'profile', label: 'Mon profil', icon: UserRound, group: 'CLIENT', roles: ['CUSTOMER'] },
  { id: 'sessions', label: 'Sessions & appareils', icon: ShieldCheck, group: 'ADMINISTRATION', roles: ['ADMIN', 'MANAGER', 'TELLER', 'CUSTOMER'] },
  { id: 'cards', label: 'Mes cartes', icon: CreditCard, group: 'CLIENT', roles: ['CUSTOMER'] },
  { id: 'transfers', label: 'Virements', icon: ArrowLeftRight, group: 'CLIENT', roles: ['CUSTOMER'] },
  { id: 'beneficiaries', label: 'Bénéficiaires & échéances', icon: CalendarDays, group: 'CLIENT', roles: ['CUSTOMER'] },
  { id: 'risk-workbench', label: 'Risque', icon: AlertTriangle, group: 'PILOTAGE', roles: ['ADMIN', 'MANAGER'] },
  { id: 'advantage', label: 'SEREVA Advantage', icon: Gift, group: 'CLIENT', roles: ['ADMIN', 'MANAGER', 'CUSTOMER'] },
];

const isNavItemActive = (pathname: string, itemId: string) => pathname === `/${itemId}` || pathname.startsWith(`/${itemId}/`);

const roleLabel: Record<Role, string> = {
  ADMIN: 'Administrateur', MANAGER: 'Manager', TELLER: 'Guichetier', CUSTOMER: 'Client',
};

function App() {
  const [user, setUser] = useState<User | null>(null);
  const [token, setToken] = useState(() => readSession('bs_token'));
  const [authChecked, setAuthChecked] = useState(false);
  const [authRetry, setAuthRetry] = useState(0);
  const [authError, setAuthError] = useState<string | null>(null);
  const [lang, setLang] = useState<'fr' | 'en' | 'ar'>(() => { const saved = readPreference('bs_lang', 'fr'); return saved === 'en' || saved === 'ar' ? saved : 'fr'; });
  const [theme, setTheme] = useState<'light' | 'dark'>(() => document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light');
  const [compactNavOpen, setCompactNavOpen] = useState(false);
  const [isCompactViewport, setIsCompactViewport] = useState(() => typeof window !== 'undefined' && window.matchMedia('(max-width: 720px)').matches);
  const [globalSearch, setGlobalSearch] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [searchOpen, setSearchOpen] = useState(false);
  const [activeSearchIndex, setActiveSearchIndex] = useState(0);
  const [userMenuOpen, setUserMenuOpen] = useState(false);
  const searchWrapRef = useRef<HTMLDivElement | null>(null);
  const searchInputRef = useRef<HTMLInputElement | null>(null);
  const menuToggleButtonRef = useRef<HTMLButtonElement | null>(null);
  const compactNavCloseButtonRef = useRef<HTMLButtonElement | null>(null);
  const mainContentRef = useRef<HTMLElement | null>(null);
  const userMenuRef = useRef<HTMLDivElement | null>(null);
  const userMenuButtonRef = useRef<HTMLButtonElement | null>(null);
  const userMenuPanelRef = useRef<HTMLDivElement | null>(null);
  const globalSearchQuery = useQuery({ queryKey: ['global-search', debouncedSearch], queryFn: async () => (await api.get('/api/search', { params: { q: debouncedSearch } })).data, enabled: !!token && !!user && debouncedSearch.length >= 2, staleTime: 15000 });
  const [sidebarCollapsed, setSidebarCollapsed] = useState(() => readPreference('bs_sidebar_collapsed') === '1');
  const nav = useNavigate();
  const location = useLocation();
  const qc = useQueryClient();
  const unreadNotifications = useQuery({ queryKey: ['notification-unread-count'], queryFn: async () => (await api.get('/api/notifications', { params: { unread_only: true, limit: 1 } })).data, enabled: !!token && !!user, refetchInterval: 10000, staleTime: 5000 });
  const currencyCatalogQuery = useQuery({ queryKey: ['currencies', undefined], queryFn: async () => { const catalog = (await api.get('/api/currencies')).data; registerCurrencyCatalog(catalog); return catalog; }, enabled: !!token && !!user, staleTime: 300000 });

  const changeTheme = () => setTheme(current => {
    const next = current === 'dark' ? 'light' : 'dark';
    writePreference('bs_theme', next);
    return next;
  });
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    document.documentElement.style.colorScheme = theme;
  }, [theme]);

  const changeLang = (next: 'fr' | 'en' | 'ar') => {
    writePreference('bs_lang', next);
    setLang(next);
    document.documentElement.lang = next;
    document.documentElement.dir = next === 'ar' ? 'rtl' : 'ltr';
  };
  useEffect(() => {
    const media = window.matchMedia('(max-width: 720px)');
    const syncViewport = () => {
      setIsCompactViewport(media.matches);
      if (!media.matches) setCompactNavOpen(false);
    };
    syncViewport();
    if (typeof media.addEventListener === 'function') media.addEventListener('change', syncViewport);
    else media.addListener(syncViewport);
    return () => {
      if (typeof media.removeEventListener === 'function') media.removeEventListener('change', syncViewport);
      else media.removeListener(syncViewport);
    };
  }, []);

  const toggleSidebar = () => {
    if (isCompactViewport) {
      setCompactNavOpen(value => !value);
      return;
    }
    setSidebarCollapsed(value => {
      const next = !value;
      writePreference('bs_sidebar_collapsed', next ? '1' : '0');
      return next;
    });
  };
  const closeCompactNavigation = () => {
    const wasOpen = compactNavOpen;
    setCompactNavOpen(false);
    if (wasOpen) requestAnimationFrame(() => menuToggleButtonRef.current?.focus({ preventScroll: true }));
  };
  const acceptAuth = (r: any) => {
    writeSession('bs_token', r.access_token);
    writeSession('bs_user', JSON.stringify(r.user));
    setToken(r.access_token); setUser(r.user); setAuthError(null); setAuthChecked(true);
    nav('/overview');
  };
  const login = useMutation({ mutationFn: async (v: any) => (await api.post('/api/auth/login', v)).data, onSuccess: acceptAuth });
  const logout = () => {
    api.post('/api/auth/logout').catch(() => { });
    removeSession('bs_token');
    removeSession('bs_user');
    removePreference('bs_token');
    removePreference('bs_user');
    setToken(null); setUser(null); setAuthError(null); setAuthChecked(true); setCompactNavOpen(false); qc.clear();
    nav('/');
  };

  useEffect(() => {
    const timeout = window.setTimeout(() => setDebouncedSearch(globalSearch.trim()), 240);
    return () => window.clearTimeout(timeout);
  }, [globalSearch]);
  useEffect(() => { document.documentElement.lang = lang; document.documentElement.dir = lang === 'ar' ? 'rtl' : 'ltr'; }, [lang]);
  useEffect(() => {
    const onPointerDown = (event: PointerEvent) => {
      const target = event.target as Node | null;
      if (target && searchWrapRef.current && !searchWrapRef.current.contains(target)) setSearchOpen(false);
      if (target && userMenuRef.current && !userMenuRef.current.contains(target)) setUserMenuOpen(false);
    };
    document.addEventListener('pointerdown', onPointerDown);
    return () => document.removeEventListener('pointerdown', onPointerDown);
  }, []);
  useEffect(() => {
    const onGlobalShortcut = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k' && user) {
        event.preventDefault();
        setSearchOpen(true);
        requestAnimationFrame(() => searchInputRef.current?.focus());
      }
      if (event.key === 'Escape') {
        setSearchOpen(false);
        if (userMenuOpen) userMenuButtonRef.current?.focus({ preventScroll: true });
        setUserMenuOpen(false);
        if (compactNavOpen) closeCompactNavigation();
      }
    };
    window.addEventListener('keydown', onGlobalShortcut);
    return () => window.removeEventListener('keydown', onGlobalShortcut);
  }, [user, userMenuOpen, compactNavOpen]);
  useEffect(() => {
    if (!userMenuOpen) return;
    requestAnimationFrame(() => userMenuPanelRef.current?.querySelector<HTMLElement>('[role=\"menuitem\"]')?.focus());
  }, [userMenuOpen]);
  useEffect(() => {
    if (!compactNavOpen) {
      mainContentRef.current?.removeAttribute('inert');
      return;
    }
    mainContentRef.current?.setAttribute('inert', '');
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    requestAnimationFrame(() => compactNavCloseButtonRef.current?.focus());
    return () => {
      mainContentRef.current?.removeAttribute('inert');
      document.body.style.overflow = previousOverflow;
    };
  }, [compactNavOpen]);
  useEffect(() => {
    setActiveSearchIndex(0);
  }, [globalSearchQuery.data]);
  useEffect(() => {
    setSearchOpen(false);
    setUserMenuOpen(false);
    if (compactNavOpen) closeCompactNavigation();
    // Each destination starts at a stable position; avoid inheriting the previous
    // page's scroll offset when the content heights differ.
    window.scrollTo({ top: 0, left: 0, behavior: 'auto' });
    requestAnimationFrame(() => mainContentRef.current?.focus({ preventScroll: true }));
  }, [location.pathname]);
  useEffect(() => {
    if (!token) {
      setUser(null); setAuthError(null); removeSession('bs_user'); removePreference('bs_user'); setAuthChecked(true);
      return;
    }
    let active = true;
    setAuthChecked(false); setAuthError(null);
    api.get('/api/auth/me')
      .then(r => { if (!active) return; setUser(r.data); writeSession('bs_user', JSON.stringify(r.data)); })
      .catch(error => {
        if (!active) return;
        const status = error?.response?.status;
        if (status === 401 || status === 403) {
          removeSession('bs_token');
          removeSession('bs_user');
          removePreference('bs_token');
          removePreference('bs_user');
          setToken(null); setUser(null);
        } else {
          setAuthError(t('Le serveur ne permet pas de vérifier votre session. Vérifiez la connexion puis réessayez.'));
        }
      })
      .finally(() => { if (active) setAuthChecked(true); });
    return () => { active = false; };
  }, [token, authRetry]);

  const loading = <div className="loading full-screen-loading"><span className="spinner" /> {t('Chargement…')}</div>;
  if (!authChecked) return <div className="loading full-screen-loading"><span className="spinner" /> {t('Vérification de session…')}</div>;
  if (authError) return <div className="loading full-screen-loading" role="alert"><p>{authError}</p><div className="inline-actions"><button type="button" className="btn primary" onClick={() => setAuthRetry(value => value + 1)}>{t('Réessayer')}</button><button type="button" className="btn" onClick={logout}>{t('Déconnexion')}</button></div></div>;

  if (!token || !user) {
    return <Suspense fallback={loading}><Routes>
      <Route path="/login" element={<Login onSubmit={login.mutate} busy={login.isPending} error={login.error} lang={lang} setLang={changeLang} theme={theme} onToggleTheme={changeTheme} onEmailAuth={acceptAuth} />} />
      <Route path="*" element={<Welcome onSignIn={() => nav('/login')} lang={lang} setLang={changeLang} theme={theme} onToggleTheme={changeTheme} />} />
    </Routes></Suspense>;
  }

  const handleCompactDrawerKeyDown = (event: ReactKeyboardEvent<HTMLElement>) => {
    if (event.key !== 'Tab') return;
    const focusable = Array.from(event.currentTarget.querySelectorAll<HTMLElement>(
      'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
    )).filter(element => element.getAttribute('aria-hidden') !== 'true');
    if (!focusable.length) { event.preventDefault(); return; }
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (event.shiftKey && (document.activeElement === first || !event.currentTarget.contains(document.activeElement))) {
      event.preventDefault(); last.focus();
    } else if (!event.shiftKey && (document.activeElement === last || !event.currentTarget.contains(document.activeElement))) {
      event.preventDefault(); first.focus();
    }
  };

  const allowed = navItems.filter(n => n.roles.includes(user.role));
  const current = allowed.find(n => isNavItemActive(location.pathname, n.id));
  const pageForRole = (id: string, page: any) => allowed.some(item => item.id === id) ? page : <Navigate to="/overview" replace />;
  const shellClass = `shell ${lang === 'ar' ? 'rtl' : ''} ${sidebarCollapsed ? 'sidebar-collapsed' : ''}`;

  const searchItems = Array.isArray(globalSearchQuery.data?.items) ? globalSearchQuery.data.items : [];
  const searchReady = globalSearch.trim() === debouncedSearch && !globalSearchQuery.isFetching && !globalSearchQuery.error;
  const chooseSearchItem = (item: any) => { if (!item?.path || !searchReady) return; nav(item.path, { state: { globalSearchQuery: item.search_term || item.title, globalSearchKind: item.kind } }); setGlobalSearch(''); setDebouncedSearch(''); setSearchOpen(false); };

  return <div className={shellClass} dir={lang === 'ar' ? 'rtl' : 'ltr'}>
    <a className="skip-link" href="#main-content">{t('Aller au contenu principal')}</a>
    {compactNavOpen && <button type="button" className="sidebar-backdrop" aria-hidden="true" tabIndex={-1} onClick={closeCompactNavigation} />}
    <aside id="primary-navigation" aria-label={t('Navigation principale')} role={compactNavOpen ? 'dialog' : undefined} aria-modal={compactNavOpen ? true : undefined} className={`sidebar ${compactNavOpen ? 'show' : ''}`} onKeyDown={compactNavOpen ? handleCompactDrawerKeyDown : undefined}>
      <div className="brand"><BrandLogo size={42} tone="light" subtitle="PRIVATE BANKING" /><button ref={compactNavCloseButtonRef} type="button" className="icon-btn compact-nav-close" aria-label={t('Fermer le menu')} onClick={closeCompactNavigation}><X /></button></div>
      <div className="workspace-tag">{t(roleLabel[user.role])} · {t('ESPACE DE TRAVAIL')}</div>
      <nav className="side-nav">{(['PRINCIPAL', 'ACTIVITÉ', 'CLIENT', 'PILOTAGE', 'ADMINISTRATION'] as NavGroup[]).map(group => { const items = allowed.filter(item => item.group === group); if (!items.length) return null; return <section className="nav-group" key={group} aria-label={t(group)}><div className="nav-group-label">{t(group)}</div>{items.map(item => <button key={item.id} title={sidebarCollapsed ? t(item.label) : undefined} aria-label={t(item.label)} aria-current={isNavItemActive(location.pathname, item.id) ? 'page' : undefined} className={`nav-item ${isNavItemActive(location.pathname, item.id) ? 'active' : ''}`} onClick={() => { nav('/' + item.id); closeCompactNavigation(); }}><item.icon size={18} /><span>{t(item.label)}</span>{item.id === 'notifications' && Number(unreadNotifications.data?.unread_count || 0) > 0 && <span className="nav-unread-count" aria-label={`${unreadNotifications.data.unread_count} unread notifications`}>{unreadNotifications.data.unread_count > 99 ? '99+' : unreadNotifications.data.unread_count}</span>}</button>)}</section>; })}</nav>
      <div className="side-bottom">{user.role === 'ADMIN' && <div className="local-status"><div className="local-status-copy"><b>{t('Serveur local')}</b><small>{t('Réseau privé · Multidevise')}</small></div></div>}<button type="button" className="nav-item logout-nav" title={sidebarCollapsed ? t('Déconnexion') : undefined} onClick={logout}><LogOut size={18} /><span>{t('Déconnexion')}</span></button></div>
    </aside>

    <main ref={mainContentRef} className="main" id="main-content" tabIndex={-1}>
      <header className="topbar">
        <div className="top-left"><button ref={menuToggleButtonRef} type="button" className="icon-btn menu-btn" aria-label={compactNavOpen ? t('Fermer le menu') : (isCompactViewport ? t('Ouvrir le menu') : (sidebarCollapsed ? t('Afficher la barre latérale') : t('Masquer la barre latérale')))} aria-controls="primary-navigation" aria-expanded={isCompactViewport ? compactNavOpen : !sidebarCollapsed} onClick={toggleSidebar}>{compactNavOpen ? <X size={19} /> : sidebarCollapsed ? <PanelLeftOpen size={19} /> : <PanelLeftClose size={19} />}</button><div><small>{t('ESPACE BANCAIRE /')} {t(roleLabel[user.role])}</small><h2>{t(current?.label || 'SEREVA BANK')}</h2></div></div>
        <div className="top-right">
          <div className="global-search-wrap" ref={searchWrapRef}>
            <Search size={16} aria-hidden="true" />
            <input
              ref={searchInputRef}
              id="global-search-input"
              role="combobox"
              aria-label={t('Recherche globale')}
              aria-autocomplete="list"
              aria-expanded={searchOpen && globalSearch.trim().length >= 2}
              aria-controls={searchOpen && globalSearch.trim().length >= 2 ? "global-search-listbox" : undefined}
              aria-activedescendant={searchOpen && searchReady && searchItems[activeSearchIndex] ? `global-search-option-${activeSearchIndex}` : undefined}
              placeholder={t('Rechercher clients, comptes, opérations…')}
              value={globalSearch}
              onFocus={() => setSearchOpen(true)}
              onChange={e => { setGlobalSearch(e.target.value); setActiveSearchIndex(0); }}
              onKeyDown={e => {
                if (e.key === 'ArrowDown' && searchReady && searchItems.length) { e.preventDefault(); setActiveSearchIndex(index => Math.min(index + 1, searchItems.length - 1)); }
                if (e.key === 'ArrowUp' && searchReady && searchItems.length) { e.preventDefault(); setActiveSearchIndex(index => Math.max(index - 1, 0)); }
                if (e.key === 'Enter' && searchReady && searchItems[activeSearchIndex]) { e.preventDefault(); chooseSearchItem(searchItems[activeSearchIndex]); }
                if (e.key === 'Escape') { setSearchOpen(false); setGlobalSearch(''); }
              }}
            />
            {!globalSearch && <kbd className="search-shortcut" aria-hidden="true">Ctrl / ⌘ K</kbd>}
            {globalSearch && <button type="button" className="search-clear" aria-label={t('Effacer la recherche')} onClick={() => { setGlobalSearch(''); setActiveSearchIndex(0); searchInputRef.current?.focus(); }}><X size={14} /></button>}
            {searchOpen && globalSearch.trim().length >= 2 && <div className="global-search-results" id="global-search-listbox" role="listbox" aria-label={t('Résultats de recherche')} aria-live="polite">
              {(globalSearch.trim() !== debouncedSearch || globalSearchQuery.isFetching) && <div className="global-search-empty" role="status"><span className="spinner" /> {t('Recherche…')}</div>}
              {globalSearch.trim() === debouncedSearch && !globalSearchQuery.isFetching && globalSearchQuery.error && <div className="global-search-empty" role="status">{t('La recherche est momentanément indisponible.')}</div>}
              {globalSearch.trim() === debouncedSearch && !globalSearchQuery.isFetching && !globalSearchQuery.error && searchItems.length === 0 && <div className="global-search-empty">{t('Aucun résultat')}</div>}
              {globalSearch.trim() === debouncedSearch && !globalSearchQuery.isFetching && !globalSearchQuery.error && searchItems.map((item: any, index: number) => <button type="button" role="option" aria-selected={index === activeSearchIndex} id={`global-search-option-${index}`} key={`${item.kind}-${item.id}`} onMouseEnter={() => setActiveSearchIndex(index)} onClick={() => chooseSearchItem(item)}><span className="global-search-kind">{t(item.kind)}</span><span><b>{item.title}</b><small>{item.subtitle}</small></span></button>)}
            </div>}
          </div>
          <ThemeToggle theme={theme} onToggle={changeTheme} />
          <select className="language" aria-label={t('Langue de l’interface')} value={lang} onChange={e => changeLang(e.target.value as 'fr' | 'en' | 'ar')}><option value="en">English</option><option value="fr">Français</option><option value="ar">العربية (RTL)</option></select>
          <div className="user-menu-wrap" ref={userMenuRef}>
            <button ref={userMenuButtonRef} type="button" className="user-pill" aria-label={t('Menu du compte')} aria-haspopup="menu" aria-expanded={userMenuOpen} aria-controls="user-menu-popover" onClick={() => setUserMenuOpen(value => !value)}><span className="avatar">{user.username.slice(0, 1).toUpperCase()}</span><span className="user-pill-copy"><b>{user.username}</b><small>{t(roleLabel[user.role])}</small></span><ChevronDown size={14} /></button>
            <div ref={userMenuPanelRef} id="user-menu-popover" hidden={!userMenuOpen} className="user-menu-popover" role="menu" aria-label={t('Menu du compte')} onKeyDown={event => { const items = Array.from(userMenuPanelRef.current?.querySelectorAll<HTMLElement>('[role=\"menuitem\"]') || []); const active = items.indexOf(document.activeElement as HTMLElement); if (event.key === 'ArrowDown' || event.key === 'ArrowUp' || event.key === 'Home' || event.key === 'End') { event.preventDefault(); const next = event.key === 'Home' ? 0 : event.key === 'End' ? items.length - 1 : event.key === 'ArrowDown' ? Math.min(active + 1, items.length - 1) : Math.max(active - 1, 0); items[next]?.focus(); } if (event.key === 'Escape') { event.preventDefault(); setUserMenuOpen(false); userMenuButtonRef.current?.focus(); } }}>
              <div className="user-menu-heading" role="presentation"><b>{user.username}</b><small>{t(roleLabel[user.role])}</small></div>
              <button type="button" role="menuitem" onClick={() => { nav('/sessions'); setUserMenuOpen(false); }}><ShieldCheck size={16} /><span>{t('Sessions & appareils')}</span></button>
              {user.role === 'CUSTOMER' && <button type="button" role="menuitem" onClick={() => { nav('/profile'); setUserMenuOpen(false); }}><UserRound size={16} /><span>{t('Mon profil')}</span></button>}
              <div className="user-menu-divider" role="separator" />
              <button type="button" role="menuitem" className="user-menu-signout" onClick={logout}><LogOut size={16} /><span>{t('Déconnexion')}</span></button>
            </div>
          </div>
        </div>
      </header>

      <section className="page">
        <AppErrorBoundary resetKey={location.pathname} title={t('La page n’a pas pu être affichée')}>
          <Suspense fallback={<div className="loading page-loading"><span className="spinner" /> {t('Chargement de la page…')}</div>}><Routes>
            <Route path="/" element={<Navigate to="/overview" replace />} />
            <Route path="/login" element={<Navigate to="/overview" replace />} />
            <Route path="/overview" element={pageForRole('overview', <Overview user={user} />)} />
            <Route path="/clients" element={pageForRole('clients', <Clients />)} />
            <Route path="/accounts" element={pageForRole('accounts', <Accounts user={user} />)} />
            <Route path="/operations" element={pageForRole('operations', <Operations />)} />
            <Route path="/transactions" element={pageForRole('transactions', <Transactions />)} />
            <Route path="/approvals" element={pageForRole('approvals', <Approvals />)} />
            <Route path="/cash" element={pageForRole('cash', <Cash user={user} />)} />
            <Route path="/reports" element={pageForRole('reports', <Reports />)} />
            <Route path="/requests" element={pageForRole('requests', <Requests user={user} />)} />
            <Route path="/branches" element={pageForRole('branches', <Branches />)} />
            <Route path="/currencies" element={pageForRole('currencies', <Currencies />)} />
            <Route path="/notifications" element={pageForRole('notifications', <Notifications />)} />
            <Route path="/audit" element={pageForRole('audit', <Audit />)} />
            <Route path="/security" element={pageForRole('security', <Security />)} />
            <Route path="/backups" element={pageForRole('backups', <Backups />)} />
            <Route path="/performance" element={pageForRole('performance', <Performance />)} />
            <Route path="/profile" element={pageForRole('profile', <Profile />)} />
            <Route path="/sessions" element={pageForRole('sessions', <Sessions />)} />
            <Route path="/cards" element={pageForRole('cards', <Cards />)} />
            <Route path="/transfers" element={pageForRole('transfers', <Transfers />)} />
            <Route path="/beneficiaries" element={pageForRole('beneficiaries', <Beneficiaries />)} />
            <Route path="/risk-workbench" element={pageForRole('risk-workbench', <RiskWorkbench user={user} />)} />
            <Route path="/advantage" element={pageForRole('advantage', <Advantage user={user} />)} />
            <Route path="*" element={<Navigate to="/overview" replace />} />
          </Routes></Suspense>
        </AppErrorBoundary>
      </section>
      <footer>{t('SEREVA BANK v')}{__BANKSERVICES_VERSION__} {t('· Mode local · Gestion multidevise · Les contrôles d’accès sont appliqués par le serveur')}</footer>
    </main>
  </div>;
}

export default App;
