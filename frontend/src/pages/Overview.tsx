import { t } from '../i18n';
import { BrandSymbol } from '../components/BrandLogo';
import { Link } from 'react-router-dom';
import { Fragment, useState } from 'react';
import {
  Activity, ArrowDownLeft, ArrowLeftRight, ArrowUpRight, Banknote, Building2, ChartNoAxesCombined,
  CheckCircle2, CircleDollarSign, CreditCard, FileText, Gauge, LockKeyhole,
  Plus, Receipt, ShieldCheck, Users, Wallet, Eye, EyeOff,
} from 'lucide-react';
import {
  money, useData, PageHead, Stat, Panel, PanelHead, Table, ErrorBox,
  HealthRow, Loading, Empty,
} from '../screen-kit';

function QuickAction({ to, icon: Icon, title, text }: any) {
  return <Link className="dashboard-action" to={to}><span><Icon size={18} /></span><div><b>{t(title)}</b><small>{t(text)}</small></div><ArrowUpRight size={15} className="dashboard-action-arrow" /></Link>;
}


function FlowBreakdown({ stats }: any) {
  const currencyCatalog = useData<any[]>('currencies', '/api/currencies');
  const currencies = (currencyCatalog.data || []).map((item: any) => item.code).filter(Boolean);
  const currencyNames = Object.fromEntries((currencyCatalog.data || []).map((item: any) => [item.code, item.name]));
  const labels = [
    { key: 'deposits', label: 'Dépôts', tone: 'deposit' },
    { key: 'withdrawals', label: 'Retraits', tone: 'withdrawal' },
    { key: 'transfers', label: 'Virements', tone: 'transfer' },
  ];
  if (stats.isLoading) return <Panel className="flow-breakdown-panel"><Loading /></Panel>;
  if (stats.error) return <Panel className="flow-breakdown-panel"><PanelHead eyebrow="LECTURE DES FLUX" title="Mouvements par devise" /><ErrorBox error={stats.error} /></Panel>;
  if (!stats.data?.by_currency) return <Panel className="flow-breakdown-panel"><PanelHead eyebrow="LECTURE DES FLUX" title="Mouvements par devise" /><Empty text="Aucun agrégat de flux disponible." /></Panel>;
  return <Panel className="flow-breakdown-panel">
    <PanelHead eyebrow="LECTURE DES FLUX" title="Mouvements par devise" />
    <div className="flow-breakdown-grid">
      {(currencies.length ? currencies : Object.keys(stats.data?.by_currency || {})).map(currency => {
        const values = stats.data?.by_currency?.[currency] || {};
        const amounts = labels.map(item => { const value = Number(values[item.key] || 0); return Number.isFinite(value) ? Math.max(0, value) : 0; });
        const max = Math.max(...amounts, 1);
        const netValue = Number(values.net_flow || 0);
        const net = Number.isFinite(netValue) ? netValue : 0;
        return <section className="flow-currency-card" key={currency} aria-label={`${t('Mouvements')} ${currency}`}>
          <header><span>{currency}</span><small>{currencyNames[currency] || currency}</small></header>
          <div className="flow-metrics">
            {labels.map((item, index) => {
              const amount = amounts[index];
              const width = amount > 0 ? Math.max(3, Math.round((amount / max) * 100)) : 0;
              return <div className="flow-metric" key={item.key}>
                <div className="flow-metric-heading"><span>{t(item.label)}</span><b>{money(amount, currency)}</b></div>
                <div className="flow-track" role="progressbar" aria-label={`${t(item.label)} ${currency}`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={width}>
                  <span className={`flow-fill ${item.tone}`} style={{ width: `${width}%` }} />
                </div>
              </div>;
            })}
          </div>
          <footer className={net >= 0 ? 'flow-net positive' : 'flow-net negative'}>
            <span>{t('Flux net')}</span><b>{net > 0 ? '+' : ''}{money(net, currency)}</b>
          </footer>
        </section>;
      })}
    </div>
    <p className="flow-footnote">{t('Volumes agrégés des opérations terminées. Les virements sont affichés séparément du flux net dépôts moins retraits.')}</p>
    <ErrorBox error={stats.error} />
  </Panel>;
}

function DashboardHealth({ health }: any) {
  return <Panel className="dashboard-health"><PanelHead eyebrow="ÉTAT DU SYSTÈME" title="Services opérationnels" /><div className="health-status-line"><span className="health-pulse" />{health.data?.status === 'UP' ? t('Tous les services sont disponibles') : t('Vérification de la disponibilité')}</div><HealthRow label="API FastAPI" value={health.data?.status || '—'} /><HealthRow label="Base de données" value={health.data?.database || '—'} /><HealthRow label="Version" value={health.data?.version || '—'} /></Panel>;
}

function AdminDashboard({ user, data, dash, health, stats, adminOps }: any) {
  const metrics = adminOps.data?.metrics || {};
  return <>
    <section className="role-hero admin-hero"><div className="role-hero-content"><span className="role-hero-kicker"><ShieldCheck size={15} /> {t('CENTRE DE CONTRÔLE ADMINISTRATEUR')}</span><h1>{t('Bonjour')}, {user.username}</h1><p>{t('Vue globale du système bancaire, des agences, des comptes et des contrôles de sécurité.')}</p><div className="role-hero-tags"><span><i /> {t('Supervision globale')}</span><span><LockKeyhole size={13} /> {t('Accès privilégié')}</span></div></div><div className="role-hero-orbit"><div className="admin-orbit-core"><LandmarkIcon /><small>{t('SYSTÈME')}</small><b>{t('ACTIF')}</b></div></div></section>
    <ErrorBox error={dash.error || health.error || adminOps.error} />
    <div className="dashboard-section-heading"><div><span className="eyebrow">{t('INDICATEURS GLOBAUX')}</span><h2>{t('Vue d’ensemble du réseau')}</h2></div><span className="dashboard-updated"><i /> {t('Données actualisées')}</span></div>
    <div className="stats-grid admin-stats"><Stat label="Comptes actifs" value={metrics.active_accounts ?? data.active_accounts ?? '—'} sub="Sur l’ensemble du réseau" icon={Wallet} /><Stat label="Utilisateurs actifs" value={metrics.active_users ?? '—'} sub="Personnel et clientèle" icon={Users} tone="purple" /><Stat label="Opérations aujourd’hui" value={metrics.transactions_today ?? '—'} sub="Toutes devises confondues" icon={ArrowLeftRight} tone="green" /><Stat label="Demandes en attente" value={metrics.pending_approvals ?? data.pending_approvals ?? '—'} sub="Nécessitent une décision" icon={FileText} tone="orange" /></div>
    <FlowBreakdown stats={stats} />
    <div className="grid-two admin-main-grid"><Panel><PanelHead eyebrow="FLUX FINANCIERS" title="Dernières opérations" action={<Link className="link" to="/transactions">{t('Tout afficher')}</Link>} /><Table rows={data.recent || []} columns={[{ key: 'reference', label: 'Référence' }, { key: 'transaction_type', label: 'Type' }, { key: 'amount_cents', label: 'Montant', render: (_: any, r: any) => money(Number(r.amount_cents || 0) / 100, r.currency || 'DZD') }, { key: 'created_at', label: 'Date', date: true }]} /></Panel><DashboardHealth health={health} /></div>
    <Panel className="dashboard-audit-summary"><PanelHead eyebrow="GOUVERNANCE" title="Supervision et sécurité" /><div className="admin-summary-grid"><div><span className="summary-icon purple"><ShieldCheck size={18} /></span><small>{t('Événements d’audit aujourd’hui')}</small><b>{metrics.audit_events_today ?? '—'}</b></div><div><span className="summary-icon"><Building2 size={18} /></span><small>{t('Agences actives')}</small><b>{data.branches ?? '—'}</b></div><div><span className="summary-icon green"><CheckCircle2 size={18} /></span><small>{t('État de la base')}</small><b>{adminOps.data?.status || '—'}</b></div></div><div className="dashboard-actions-grid"><QuickAction to="/branches" icon={Building2} title="Gérer les agences" text="Agences et personnel" /><QuickAction to="/security" icon={ShieldCheck} title="Centre de sécurité" text="Contrôles et événements" /><QuickAction to="/backups" icon={LockKeyhole} title="Sauvegardes" text="Protection et reprise" /><QuickAction to="/performance" icon={Gauge} title="Performances API" text="Santé et métriques techniques" /></div></Panel>
  </>;
}

function LandmarkIcon() { return <Building2 size={29} strokeWidth={1.7} />; }

function ManagerDashboard({ user, data, dash, stats, cash }: any) {
  return <>
    <section className="role-hero manager-hero"><div className="role-hero-content"><span className="role-hero-kicker"><Building2 size={15} /> {t('ESPACE DE GESTION')}</span><h1>{t('Bonjour')}, {user.username}</h1><p>{t('Suivez l’activité de votre agence, les validations et les opérations de votre équipe.')}</p><div className="role-hero-tags"><span><i /> {t('Vue limitée à votre agence')}</span><span><Users size={13} /> {t('Pilotage d’équipe')}</span></div></div><div className="manager-hero-card"><small>{t('VALIDATIONS EN ATTENTE')}</small><b>{data.pending_approvals ?? '—'}</b><Link to="/approvals">{t('Examiner les demandes')} <ArrowUpRight size={14} /></Link></div></section>
    <ErrorBox error={dash.error || cash.error} />
    <div className="dashboard-section-heading"><div><span className="eyebrow">{t('ACTIVITÉ DE VOTRE AGENCE')}</span><h2>{t('Indicateurs de gestion')}</h2></div><span className="dashboard-updated"><i /> {t('Données actualisées')}</span></div>
    <div className="stats-grid"><Stat label="Clients" value={data.customers ?? '—'} sub="Portefeuille de l’agence" icon={Users} tone="purple" /><Stat label="Comptes actifs" value={data.active_accounts ?? '—'} sub="Comptes dans votre périmètre" icon={Wallet} /><Stat label="Opérations" value={data.transactions ?? '—'} sub="Historique de l’agence" icon={ArrowLeftRight} tone="green" /><Stat label="Demandes en attente" value={data.pending_approvals ?? '—'} sub="À valider ou rejeter" icon={CheckCircle2} tone="orange" /></div>
    <div className="stats-grid compact manager-currency-stats">{Object.entries(stats.data?.by_currency || {}).map(([code, values]: [string, any]) => <Fragment key={code}><Stat label={`Dépôts ${code}`} value={money(values.deposits, code)} sub="Volume collecté" icon={ArrowDownLeft} tone="green" /><Stat label={`Retraits ${code}`} value={money(values.withdrawals, code)} sub="Volume décaissé" icon={ArrowUpRight} tone="orange" /></Fragment>)}</div>
    <FlowBreakdown stats={stats} />
    <div className="grid-two"><Panel><PanelHead eyebrow="SUIVI DES FLUX" title="Dernières opérations" action={<Link className="link" to="/transactions">{t('Historique')}</Link>} /><Table rows={data.recent || []} columns={[{ key: 'reference', label: 'Référence' }, { key: 'transaction_type', label: 'Type' }, { key: 'amount_cents', label: 'Montant', render: (_: any, r: any) => money(Number(r.amount_cents || 0) / 100, r.currency || 'DZD') }, { key: 'created_at', label: 'Date', date: true }]} /></Panel><Panel><PanelHead eyebrow="ORGANISATION" title="Raccourcis de gestion" /><div className="dashboard-actions-list"><QuickAction to="/approvals" icon={CheckCircle2} title="Traiter les validations" text="Virements et demandes en attente" /><QuickAction to="/clients" icon={Users} title="Portefeuille clients" text="Consulter les clients de l’agence" /><QuickAction to="/reports" icon={ChartNoAxesCombined} title="Rapports financiers" text="Consulter les indicateurs" /><QuickAction to="/cash" icon={Banknote} title="Suivi des caisses" text={cash.data?.session ? 'Consulter la session active' : 'Consulter les sessions de caisse'} /></div></Panel></div>
  </>;
}

function TellerDashboard({ user, data, dash, cash }: any) {
  const session = cash.data?.session;
  return <>
    <section className="role-hero teller-hero"><div className="role-hero-content"><span className="role-hero-kicker"><Banknote size={15} /> {t('ESPACE GUICHET')}</span><h1>{t('Bonjour')}, {user.username}</h1><p>{t('Votre poste de caisse : accès rapide aux opérations, au suivi des espèces et aux reçus.')}</p><div className="role-hero-tags"><span><i /> {t('Session de travail')}</span><span><LockKeyhole size={13} /> {t('Opérations contrôlées')}</span></div></div><div className={`cash-session-card ${session ? 'is-open' : 'is-closed'}`}><span className="cash-session-icon"><Banknote size={21} /></span><small>{t('SESSION DE CAISSE')}</small><b>{session ? t('Caisse ouverte') : t('Caisse fermée')}</b><strong>{session ? money(session.expected_amount, session.currency || 'DZD') : '—'}</strong><Link to="/cash">{session ? t('Voir ma session') : t('Ouvrir ma caisse')} <ArrowUpRight size={14} /></Link></div></section>
    <ErrorBox error={dash.error || cash.error} />
    <div className="dashboard-section-heading"><div><span className="eyebrow">{t('ACTIVITÉ DU GUICHET')}</span><h2>{t('Votre journée de travail')}</h2></div><span className="dashboard-updated"><i /> {t('Vue personnelle')}</span></div>
    <div className="stats-grid three teller-stats"><Stat label="Comptes accessibles" value={data.accounts ?? '—'} sub="Dans votre périmètre autorisé" icon={Wallet} /><Stat label="Opérations enregistrées" value={data.transactions ?? '—'} sub="Historique accessible" icon={ArrowLeftRight} tone="green" /><Stat label="Devise principale" value={(data.active_currencies || []).join(' · ') || '—'} sub="Catalogue de devises actives" icon={CircleDollarSign} tone="purple" /></div>
    <div className="teller-action-grid"><QuickAction to="/operations" icon={ArrowLeftRight} title="Nouvelle opération" text="Dépôt, retrait ou virement" /><QuickAction to="/cash" icon={Banknote} title="Ma caisse" text="Ouverture et rapprochement" /><QuickAction to="/accounts" icon={Wallet} title="Consulter les comptes" text="Rechercher un compte autorisé" /><QuickAction to="/transactions" icon={Receipt} title="Historique et reçus" text="Retrouver une opération" /></div>
    <Panel className="teller-recent"><PanelHead eyebrow="DERNIERS MOUVEMENTS" title="Activité récente" action={<Link className="link" to="/transactions">{t('Tout afficher')}</Link>} /><Table rows={data.recent || []} columns={[{ key: 'reference', label: 'Référence' }, { key: 'transaction_type', label: 'Type' }, { key: 'amount_cents', label: 'Montant', render: (_: any, r: any) => money(Number(r.amount_cents || 0) / 100, r.currency || 'DZD') }, { key: 'created_at', label: 'Date', date: true }]} /></Panel>
  </>;
}

function CustomerDashboard({ user, data, dash, accounts, cards }: any) {
  const [balancesVisible, setBalancesVisible] = useState(true);
  const maskedBalance = '••••••••';
  const primaryAccount = accounts.data?.find((account: any) => account.status === 'ACTIVE') || accounts.data?.[0];
  return <>
    <section className="customer-welcome-hero"><div className="customer-welcome-copy"><span className="customer-welcome-kicker"><SparkleIcon /> {t('VOTRE ESPACE PERSONNEL')}</span><h1>{t('Bonjour')}, {user.username}</h1><p>{t('Retrouvez vos comptes, vos mouvements et vos moyens de paiement au même endroit.')}</p><div className="customer-quick-links"><Link to="/accounts"><Wallet size={15} /> {t('Mes comptes')}</Link><Link to="/transactions"><Receipt size={15} /> {t('Mes transactions')}</Link><Link to="/transfers"><ArrowLeftRight size={15} /> {t('Virements')}</Link><Link to="/requests"><FileText size={15} /> {t('Mes demandes')}</Link></div></div><div className="customer-balance-card"><div className="customer-balance-heading"><div><small>{t('SOLDES PAR DEVISE')}</small><b className="customer-balance-count">{Object.keys(data.balances_by_currency || {}).length} {t('devises')}</b></div><button type="button" className="balance-visibility-btn" aria-label={t(balancesVisible ? 'Masquer mes soldes' : 'Afficher mes soldes')} aria-pressed={!balancesVisible} onClick={() => setBalancesVisible(value => !value)}>{balancesVisible ? <Eye size={17} /> : <EyeOff size={17} />}</button></div><div className="customer-balance-currency-grid">{Object.entries(data.balances_by_currency || (data.balance !== undefined && data.balance !== null ? { DZD: data.balance } : {})).map(([code, amount]: [string, any]) => <span key={code}><small>{code}</small><b>{balancesVisible ? money(amount, code) : maskedBalance}</b></span>)}<span><small>{t('Comptes actifs')}</small><b>{data.active_accounts ?? '—'}</b></span></div><div className="customer-balance-decoration" /></div></section>
    <ErrorBox error={dash.error || accounts.error || cards.error} />
    <div className="dashboard-section-heading"><div><span className="eyebrow">{t('VOTRE BANQUE AU QUOTIDIEN')}</span><h2>{t('Vue personnelle')}</h2></div><span className="dashboard-updated"><i /> {t('Données privées')}</span></div>
    <div className="stats-grid three customer-stats"><Stat label="Mes comptes" value={data.accounts ?? accounts.data?.length ?? '—'} sub="Comptes bancaires" icon={Wallet} /><Stat label="Mes opérations" value={data.transactions ?? '—'} sub="Mouvements enregistrés" icon={ArrowLeftRight} tone="green" /><Stat label="Mes cartes actives" value={(cards.data || []).filter((card: any) => card.status === 'ACTIVE').length} sub="Cartes virtuelles de test" icon={CreditCard} tone="purple" /></div>
    <div className="grid-two customer-main-grid"><Panel><PanelHead eyebrow="MES PRODUITS" title="Mes comptes bancaires" action={<Link className="link" to="/accounts">{t('Voir les comptes')}</Link>} />{accounts.isLoading ? <Loading /> : (accounts.data || []).length ? <div className="customer-account-list">{accounts.data.map((account: any) => <div className="customer-account-row" key={account.id}><span className="customer-account-icon"><Wallet size={17} /></span><span className="customer-account-meta"><b>{account.account_type === 'EPARGNE' ? t('Compte épargne') : t('Compte courant')}</b><small>{account.account_number}</small></span><span className="customer-account-balance"><b>{balancesVisible ? money(account.balance, account.currency || 'DZD') : maskedBalance}</b><small>{t(account.status === 'ACTIVE' ? 'Actif' : 'Inactif')}</small></span></div>)}</div> : <div className="empty">{t('Aucun compte n’est associé à votre espace.')}</div>}</Panel>
      <Panel><PanelHead eyebrow="MOYENS DE PAIEMENT" title="Mes cartes virtuelles" action={<Link className="link" to="/cards">{t('Gérer')}</Link>} />{cards.isLoading ? <Loading /> : (cards.data || []).length ? <div className="customer-card-list">{cards.data.slice(0, 3).map((card: any) => <div className="customer-card-row" key={card.id}><span className="customer-card-logo"><BrandSymbol size={30} /></span><span><b>{t('Carte virtuelle')}</b><small>•••• {card.last4} · {card.account_number}</small></span><span className={`tag ${card.status === 'ACTIVE' ? 'success' : 'high'}`}>{t(card.status === 'ACTIVE' ? 'Active' : 'Révoquée')}</span></div>)}</div> : <div className="customer-card-empty"><span><CreditCard size={21} /></span><b>{t('Aucune carte virtuelle')}</b><small>{t('Créez une carte de test depuis votre espace cartes.')}</small><Link to="/cards">{t('Découvrir mes cartes')} <ArrowUpRight size={14} /></Link></div>}</Panel></div>
    <Panel className="customer-transactions"><PanelHead eyebrow="VIE DU COMPTE" title="Mes dernières transactions" action={<Link className="link" to="/transactions">{t('Tout afficher')}</Link>} /><Table rows={data.recent || []} columns={[{ key: 'reference', label: 'Référence' }, { key: 'transaction_type', label: 'Type' }, { key: 'amount_cents', label: 'Montant', render: (_: any, r: any) => balancesVisible ? money(Number(r.amount_cents || 0) / 100, r.currency || 'DZD') : maskedBalance }, { key: 'created_at', label: 'Date', date: true }]} /></Panel>
    {primaryAccount && <div className="customer-security-note"><ShieldCheck size={16} /> {t('Vos informations sont limitées à vos propres comptes et transactions.')}</div>}
  </>;
}

function SparkleIcon() { return <Activity size={15} />; }

export default function Overview({ user }: any) {
  const dash = useData<any>('dashboard', '/api/dashboard');
  const data = dash.data && typeof dash.data === 'object' ? dash.data : {};
  const admin = user.role === 'ADMIN';
  const manager = user.role === 'MANAGER';
  const teller = user.role === 'TELLER';
  const customer = user.role === 'CUSTOMER';
  const health = useData<any>('health', '/api/health', admin);
  const stats = useData<any>('stats', '/api/stats', admin || manager);
  const cash = useData<any>('cash-current', '/api/cash/sessions/current', teller || manager, { currency: 'DZD' });
  const adminOps = useData<any>('admin-ops', '/api/admin/operations/overview', admin);
  const accounts = useData<any[]>('customer-dashboard-accounts', '/api/accounts', customer);
  const cards = useData<any[]>('customer-dashboard-cards', '/api/customer/cards', customer);
  if (dash.isLoading) return <div className="role-dashboard-loading"><span className="spinner" /> {t('Préparation de votre espace…')}</div>;
  if (admin) return <AdminDashboard user={user} data={data} dash={dash} health={health} stats={stats} adminOps={adminOps} />;
  if (manager) return <ManagerDashboard user={user} data={data} dash={dash} stats={stats} cash={cash} />;
  if (teller) return <TellerDashboard user={user} data={data} dash={dash} cash={cash} />;
  if (customer) return <CustomerDashboard user={user} data={data} dash={dash} accounts={accounts} cards={cards} />;
  return <PageHead eyebrow="SEREVA BANK" title="Espace bancaire" desc="Votre espace de travail." />;
}
