import { useLocation } from 'react-router-dom';
import { t } from '../i18n';
import {
  useState,
  useEffect,
  useMutation,
  api,
  money,
  errorText,
  useData,
  RemoteSearchSelect,
  useRefresh,
  PageHead,
  Stat,
  Panel,
  PanelHead,
  Loading,
  Table,
  ErrorBox,
  Download,
  FileText,
  Plus,
  Wallet,
  Receipt,
  CircleDollarSign,
  Search
} from '../screen-kit';
import type { Role } from '../types';

export default function Accounts({ user }: any) {
  const location = useLocation();
  const [search, setSearch] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  useEffect(() => { const timer = window.setTimeout(() => setDebouncedSearch(search.trim()), 250); return () => window.clearTimeout(timer); }, [search]);
  useEffect(() => { const term = (location.state as any)?.globalSearchQuery; if (typeof term === 'string' && term.trim()) setSearch(term.trim()); }, [location.key]);
  const [statusFilter, setStatusFilter] = useState('ALL');
  const [currencyFilter, setCurrencyFilter] = useState('ALL');
  const [typeFilter, setTypeFilter] = useState('ALL');
  const q = useData<any[]>('accounts', '/api/accounts', true, { q: debouncedSearch || undefined, status: statusFilter, currency: currencyFilter, account_type: typeFilter, limit: 100 });
  const currencies = useData<any[]>('currencies', '/api/currencies');
  const [form, setForm] = useState(false);
  const [selectedClient, setSelectedClient] = useState<any | null>(null);
  const [type, setType] = useState('COURANT');
  const [currency, setCurrency] = useState<string>('DZD');
  const [selected, setSelected] = useState<number | null>(null);
  const [statementOffset, setStatementOffset] = useState(0);
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState('');
  const statementParams = { limit: 200, offset: statementOffset, ...(dateFrom ? { date_from: dateFrom } : {}), ...(dateTo ? { date_to: dateTo } : {}) };
  const statement = useData<any>(`account-statement-${selected}`, selected ? `/api/accounts/${selected}/statement` : '/api/accounts', !!selected, statementParams);
  const refresh = useRefresh(['accounts', 'clients', 'dashboard']);
  const create = useMutation({ mutationFn: () => api.post('/api/accounts', { client_id: Number(selectedClient?.id), account_type: type, currency }), onSuccess: () => { setForm(false); setSelectedClient(null); setCurrency('DZD'); refresh() ;} });
  const openStatement = (id: number) => { setSelected(id); setStatementOffset(0); setDateFrom(''); setDateTo(''); setExportError('') ;};
  const downloadStatement = async () => {
    if (!selected) return;
    setExporting(true); setExportError('');
    try {
      const response = await api.get(`/api/accounts/${selected}/statement/export.csv`, { params: { ...(dateFrom ? { date_from: dateFrom } : {}), ...(dateTo ? { date_to: dateTo } : {}) }, responseType: 'blob' });
      const url = URL.createObjectURL(response.data); const link = document.createElement('a'); link.href = url; link.download = `bankservices-statement-${selected}.csv`;
      document.body.appendChild(link); link.click(); link.remove(); window.setTimeout(() => URL.revokeObjectURL(url), 60000);
    } catch (error: any) { let message = errorText(error); const body = error?.response?.data; if (body instanceof Blob) { try { const payload = JSON.parse(await body.text()); if (payload?.detail) message = errorText({ response: { data: payload } }) ;} catch {/* Keep the HTTP client fallback message. */ } } setExportError(message) ;} finally { setExporting(false) ;}
  };
  const selectedCurrency = statement.data?.currency || 'DZD';
  return <>
    <PageHead eyebrow="GESTION DES COMPTES" title={t("Comptes bancaires")} desc="Comptes courants et épargne, avec choix parmi les devises actives du catalogue." action={(['ADMIN', 'MANAGER'] as Role[]).includes(user.role) ? <button className="btn primary" onClick={() => setForm(!form)}><Plus size={16} /> {t("Ouvrir un compte")}</button> : null} />
    {form && <Panel className="form-panel"><PanelHead title={t("Ouvrir un nouveau compte")} /><form className="form-grid" onSubmit={e => { e.preventDefault(); create.mutate() ;}}>
      <RemoteSearchSelect label={t("Client")} endpoint="/api/clients" queryParams={{ status: 'ACTIVE' }} value={selectedClient?.id ?? null} selectedOption={selectedClient} onChange={setSelectedClient} getOptionLabel={option => `${option.customer_number} · ${option.first_name} ${option.last_name}`} getOptionDescription={option => `${option.email || ''} · ${option.phone || ''}`.replace(/^ · | · $/g, '')} placeholder={t('Rechercher par numéro, nom, e-mail ou téléphone…')} required />
      <label>{t("Type de compte")}<select value={type} onChange={e => setType(e.target.value)}><option value="COURANT">{t("Compte courant")}</option><option value="EPARGNE">{t("Compte épargne")}</option></select></label>
      <label>{t("Devise du compte")}<select value={currency} onChange={e => setCurrency(e.target.value)}>{(currencies.data || []).filter((item: any) => item.active !== 0).map((item: any) => <option key={item.code} value={item.code}>{item.name} · {item.code} · {item.symbol}</option>)}</select></label>
      <div className="form-actions"><button className="btn primary" disabled={create.isPending || !selectedClient}>{create.isPending ? t("Création…") : t("Créer le compte")}</button><button type="button" className="btn" onClick={() => { setForm(false); setSelectedClient(null); }}>{t("Annuler")}</button></div>
    </form><ErrorBox error={create.error} /><p className="muted note-text">{t("La devise est fixée à l’ouverture. Les virements directs ne convertissent pas les devises : les deux comptes doivent utiliser la même monnaie.")}</p></Panel>}
    <Panel><PanelHead title={t("Comptes accessibles")} action={<div className="inline-actions account-filters"><div className="search-box"><Search size={14}/><input placeholder={t('Compte, client, e-mail, téléphone…')} value={search} onChange={e=>setSearch(e.target.value)}/></div><select value={statusFilter} onChange={e=>setStatusFilter(e.target.value)}><option value="ALL">{t('Tous les statuts')}</option><option value="ACTIVE">{t('Actifs')}</option><option value="FROZEN">{t('Gelés')}</option><option value="CLOSED">{t('Clôturés')}</option></select><select value={currencyFilter} onChange={e=>setCurrencyFilter(e.target.value)}><option value="ALL">{t('Toutes les devises')}</option>{(currencies.data || []).map((item: any) => <option key={item.code} value={item.code}>{item.code} · {item.symbol} · {item.name}</option>)}</select><select value={typeFilter} onChange={e=>setTypeFilter(e.target.value)}><option value="ALL">{t('Tous les types')}</option><option value="COURANT">{t('Compte courant')}</option><option value="EPARGNE">{t('Compte épargne')}</option></select><span className="soft-chip">{q.data?.length ?? 0} {t("comptes")}</span></div>} />{q.isLoading ? <Loading /> : <Table rows={q.data || []} columns={[{ key: 'account_number', label: 'N° de compte' }, { key: 'customer_number', label: 'Client' }, { key: 'first_name', label: 'Prénom' }, { key: 'last_name', label: 'Nom' }, { key: 'account_type', label: 'Type', render: (v: string) => v === 'COURANT' ? 'Courant' : 'Épargne' }, { key: 'balance', label: 'Solde', money: true }, { key: 'currency', label: 'Devise' }, { key: 'status', label: 'Statut' }, { key: 'created_at', label: 'Ouverture', date: true }]} actions={(r: any) => <button className="btn tiny" onClick={() => openStatement(r.id)}><FileText size={13} /> {t("Relevé")}</button>} />}{q.data?.length === 100 && <small className="muted">{t('Les 100 premiers comptes sont affichés. Affinez la recherche.')}</small>}<ErrorBox error={q.error} /></Panel>
    {selected && <Panel><PanelHead title={`Relevé · ${statement.data?.account_number || ''}`} action={<button className="btn" onClick={() => setSelected(null)}>{t("Fermer")}</button>} />
      <div className="statement-controls"><label>{t("Du")} <input type="date" value={dateFrom} max={dateTo || undefined} onChange={e => { setDateFrom(e.target.value); setStatementOffset(0) ;}} /></label><label>{t("Au")} <input type="date" value={dateTo} min={dateFrom || undefined} onChange={e => { setDateTo(e.target.value); setStatementOffset(0) ;}} /></label><button className="btn" onClick={downloadStatement} disabled={exporting || statement.isLoading}>{exporting ? t("Préparation…") : t("Exporter le relevé CSV")} <Download size={15} /></button></div>
      {statement.isLoading ? <Loading /> : <><div className="stats-grid compact"><Stat label="Solde d’ouverture" value={money(statement.data?.opening_balance, selectedCurrency)} sub={selectedCurrency} icon={Wallet} /><Stat label="Solde de clôture" value={money(statement.data?.closing_balance, selectedCurrency)} sub={selectedCurrency} icon={CircleDollarSign} /><Stat label="Mouvements filtrés" value={statement.data?.total ?? 0} sub="Écritures" icon={Receipt} /></div><Table rows={statement.data?.entries || []} columns={[{ key: 'date', label: 'Date', date: true }, { key: 'reference', label: 'Référence' }, { key: 'type', label: 'Type' }, { key: 'description', label: 'Description' }, { key: 'debit', label: 'Débit', money: true, currency: selectedCurrency }, { key: 'credit', label: 'Crédit', money: true, currency: selectedCurrency }, { key: 'balance', label: 'Solde', money: true, currency: selectedCurrency }]} /><div className="statement-pager"><span>{t("Page")} {Math.floor(statementOffset / 200) + 1} {t("·")} {statement.data?.total ?? 0} {t("mouvements")}</span><div><button className="btn tiny" disabled={statementOffset === 0 || statement.isFetching} onClick={() => setStatementOffset(Math.max(0, statementOffset - 200))}>{t("Précédent")}</button><button className="btn tiny" disabled={!statement.data?.has_more || statement.isFetching} onClick={() => setStatementOffset(statementOffset + 200)}>{t("Suivant")}</button></div></div></>}
      <ErrorBox error={statement.error} /><ErrorBox error={exportError} />
    </Panel>}
  </>;
}
