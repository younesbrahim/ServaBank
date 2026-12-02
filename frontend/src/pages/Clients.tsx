import { useLocation } from 'react-router-dom';
import { t } from '../i18n';
import {
  useState,
  useEffect,
  useMutation,
  api,
  money,
  useData,
  useRefresh,
  PageHead,
  Panel,
  PanelHead,
  Loading,
  Table,
  ErrorBox,
  Plus,
  Search
} from '../screen-kit';


export default function Clients() { const location = useLocation(); const [search, setSearch] = useState(''); const [debouncedSearch, setDebouncedSearch] = useState(''); useEffect(() => { const timer = window.setTimeout(() => setDebouncedSearch(search.trim()), 250); return () => window.clearTimeout(timer); }, [search]); useEffect(() => { const term = (location.state as any)?.globalSearchQuery; if (typeof term === 'string' && term.trim()) setSearch(term.trim()); }, [location.key]); const [status, setStatus] = useState('ALL'); const q = useData<any[]>('clients', '/api/clients', true, { q: debouncedSearch || undefined, status, limit: 100 }); const [form, setForm] = useState(false); const [values, setValues] = useState({ first_name: '', last_name: '', email: '', phone: '' }); const refresh = useRefresh(['clients']); const create = useMutation({ mutationFn: () => api.post('/api/clients', values), onSuccess: () => { setForm(false); setValues({ first_name: '', last_name: '', email: '', phone: '' }); refresh() ;} }); const rows = q.data || []; return <><PageHead eyebrow="RELATION CLIENT" title={t("Clients")} desc="Consultez et gérez les clients de votre périmètre." action={<button className="btn primary" onClick={() => setForm(!form)}><Plus size={16} /> {t("Nouveau client")}</button>} />{form && <Panel className="form-panel"><PanelHead title={t("Créer un client")} /><form className="form-grid" onSubmit={e => { e.preventDefault(); create.mutate() ;}}>{(['first_name', 'last_name', 'email', 'phone'] as const).map(k => <label key={k}>{({ first_name: 'Prénom', last_name: 'Nom', email: 'E-mail', phone: 'Téléphone' } as any)[k]}<input required value={values[k]} onChange={e => setValues({ ...values, [k]: e.target.value })} /></label>)}<div className="form-actions"><button className="btn primary" disabled={create.isPending}>{t("Enregistrer")}</button><button type="button" className="btn" onClick={() => setForm(false)}>{t("Annuler")}</button></div></form><ErrorBox error={create.error} /></Panel>}<Panel><PanelHead title={t("Portefeuille clients")} action={<div className="inline-actions"><div className="search-box"><Search size={15} /><input placeholder={t("Nom, numéro, e-mail, téléphone…")} value={search} onChange={e => setSearch(e.target.value)} /></div><select aria-label={t('Filtrer par statut')} value={status} onChange={e=>setStatus(e.target.value)}><option value="ALL">{t('Tous les statuts')}</option><option value="ACTIVE">{t('Actifs')}</option><option value="INACTIVE">{t('Inactifs')}</option><option value="SUSPENDED">{t('Suspendus')}</option></select></div>} />{q.isLoading ? <Loading /> : <Table rows={rows} columns={[{ key: 'customer_number', label: 'N° client' }, { key: 'first_name', label: 'Prénom' }, { key: 'last_name', label: 'Nom' }, { key: 'email', label: 'E-mail' }, { key: 'phone', label: 'Téléphone' }, { key: 'account_count', label: 'Comptes' }, { key: 'balances', label: 'Soldes par devise', render: (v: any) => <div className="client-currency-balances">{Object.entries(v || {}).map(([code, amount]: [string, any]) => <span key={code}>{money(amount, code)}</span>)}</div> }, { key: 'has_login', label: 'Accès client', render: (v: boolean) => v ? 'Activé' : 'Non activé' }]} />}{q.data?.length === 100 && <small className="muted">{t('Les 100 premiers clients sont affichés. Affinez la recherche.')}</small>}<ErrorBox error={q.error} /></Panel></> ;}
