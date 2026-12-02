import { t } from '../i18n';
import {
  useState,
  useMutation,
  useQueryClient,
  api,
  money,
  stamp,
  useData,
  PageHead,
  Stat,
  Panel,
  PanelHead,
  Loading,
  Table,
  ErrorBox,
  ArrowLeftRight,
  Banknote,
  Wallet
} from '../screen-kit';


export default function Cash({ user }: any) {
  const qc = useQueryClient(); const [currency, setCurrency] = useState<string>('DZD');
  const currencies = useData<any[]>('currencies', '/api/currencies');
  const current = useData<any>('cash-current', '/api/cash/sessions/current', true, { currency });
  const sessions = useData<any>('cash-list', '/api/cash/sessions', user.role === 'ADMIN' || user.role === 'MANAGER', { limit: 100 });
  const [opening, setOpening] = useState(''); const [actual, setActual] = useState(''); const [note, setNote] = useState('');
  const refresh = () => { qc.invalidateQueries({ queryKey: ['cash-current'] }); qc.invalidateQueries({ queryKey: ['cash-list'] }) ;};
  const open = useMutation({ mutationFn: () => api.post('/api/cash/sessions/open', { opening_amount: opening, currency }), onSuccess: () => { setOpening(''); refresh() ;} });
  const close = useMutation({ mutationFn: () => api.post(`/api/cash/sessions/${current.data?.session?.id}/close`, { actual_amount: actual, note }), onSuccess: () => { setActual(''); refresh() ;} });
  const session = current.data?.session;
  return <><PageHead eyebrow="CONTRÔLE DE CAISSE" title={t("Caisse quotidienne")} desc="Ouverture, suivi et rapprochement séparés par devise." action={<span className={`status ${session ? '' : 'status-off'}`}><i /> {session ? `Caisse ${currency} ouverte` : `Caisse ${currency} fermée`}</span>} />
    <Panel className="currency-toolbar"><div><span className="eyebrow">{t("DEVISE DE CAISSE")}</span><h3>{t("Choisissez le tiroir à consulter")}</h3></div><select aria-label={t("Devise de caisse")} value={currency} onChange={e => { setCurrency(e.target.value); setActual(''); setOpening(''); }} disabled={currencies.isLoading || !(currencies.data || []).length}>{(currencies.data || []).map((item: any) => <option key={item.code} value={item.code}>{item.code} · {item.symbol} · {item.name}</option>)}</select></Panel>
    {current.isLoading ? <Loading /> : !session ? (user.role === 'ADMIN' ? <Panel className="cash-open"><div className="big-icon"><Banknote size={28} /></div><h3>{t("Aucune caisse personnelle")}</h3><p className="muted">{t("L’administrateur consulte les sessions des agences. L’ouverture d’un tiroir est réservée aux employés habilités.")}</p></Panel> : <Panel className="cash-open"><div className="big-icon"><Banknote size={28} /></div><h3>{t("Ouvrir une session")} {currency}</h3><p className="muted">{t("Déclarez les espèces réelles dans votre tiroir au début de la journée.")}</p><form className="stack-form narrow" onSubmit={e => { e.preventDefault(); open.mutate() ;}}><label>{t("Fonds d’ouverture (")}{currency}{t(")")}<input type="number" min="0" step="0.01" required value={opening} onChange={e => setOpening(e.target.value)} /></label><ErrorBox error={open.error} /><button className="btn primary" disabled={open.isPending}>{open.isPending ? t("Ouverture…") : `Ouvrir la caisse ${currency}`}</button></form></Panel>) : <>
      <div className="stats-grid three"><Stat label="Fonds d’ouverture" value={money(session.opening_amount, currency)} sub={stamp(session.opened_at)} icon={Wallet} /><Stat label="Solde théorique" value={money(session.expected_amount, currency)} sub="Espèces attendues" icon={Banknote} tone="green" /><Stat label="Mouvements espèces" value={current.data?.movements?.length || 0} sub={`Dépôts / retraits · ${currency}`} icon={ArrowLeftRight} tone="purple" /></div>
      <div className="grid-two"><Panel><PanelHead title={t("Journal des mouvements")} /><Table rows={current.data?.movements || []} columns={[{ key: 'reference', label: 'Référence' }, { key: 'movement_type', label: 'Type' }, { key: 'direction', label: 'Sens' }, { key: 'amount', label: 'Montant', money: true }, { key: 'created_at', label: 'Date', date: true }]} /></Panel>
        <Panel><PanelHead title={t("Clôture de fin de journée")} /><p className="muted">{t("Comptez les espèces physiques en")} {currency}{t(", puis saisissez le montant réel. Tout écart sera enregistré dans le journal d’audit.")}</p><form className="stack-form" onSubmit={e => { e.preventDefault(); close.mutate() ;}}><label>{t("Montant réellement compté (")}{currency}{t(")")}<input type="number" min="0" step="0.01" required value={actual} onChange={e => setActual(e.target.value)} /></label><label>{t("Commentaire")}<textarea value={note} onChange={e => setNote(e.target.value)} placeholder={t("Explication éventuelle de l’écart…")} /></label><ErrorBox error={close.error} /><button className="btn primary" disabled={close.isPending}>{close.isPending ? t("Clôture…") : t("Clôturer et rapprocher")}</button></form></Panel>
      </div>
    </>}
    {(sessions.data?.items?.length > 0) && <Panel className="history-panel"><PanelHead title={t("Historique des sessions de l’agence")} /><Table rows={sessions.data.items} columns={[{ key: 'session_date', label: 'Date' }, { key: 'username', label: 'Employé' }, { key: 'branch_name', label: 'Agence' }, { key: 'currency', label: 'Devise' }, { key: 'opening_amount', label: 'Ouverture', money: true }, { key: 'expected_amount', label: 'Théorique', money: true }, { key: 'actual_amount', label: 'Compté', money: true }, { key: 'variance_amount', label: 'Écart', money: true }, { key: 'status', label: 'Statut' }]} /></Panel>}
  </>;
}
