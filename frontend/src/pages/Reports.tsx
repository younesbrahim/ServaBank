import { t } from '../i18n';
import {
  useState,
  useMutation,
  useQueryClient,
  api,
  money,
  errorText,
  useData,
  PageHead,
  Stat,
  Panel,
  PanelHead,
  Loading,
  Table,
  ErrorBox,
  HealthRow,
  ArrowDownLeft,
  ArrowUpRight,
  Download,
  RefreshCw,
  Receipt,
  CircleDollarSign
} from '../screen-kit';


type PeriodicOperationResult = {
  period: string;
  processed_accounts: number;
  processed_by_currency: Record<string, number>;
  skipped_accounts: number;
  totals_by_currency: Record<string, number>;
  total_interest?: number;
  total_fees?: number;
};

const localDate = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`; };
const localMonth = () => localDate().slice(0, 7);

export default function Reports() {
  const [period, setPeriod] = useState<'daily' | 'monthly'>('daily'); const [on, setOn] = useState(localDate()); const [currency, setCurrency] = useState<string>('DZD');
  const currencies = useData<any[]>('currencies', '/api/currencies');
  const q = useData<any>('financial-report', '/api/reports/financial', true, { period, on, currency });
  const qc = useQueryClient(); const [runPeriod, setRunPeriod] = useState(localMonth()); const [exporting, setExporting] = useState(false); const [exportError, setExportError] = useState('');
  const exportReport = async () => { setExporting(true); setExportError(''); try { const response = await api.get('/api/reports/financial/export.csv', { params: { period, on, currency }, responseType: 'blob' }); const url = URL.createObjectURL(response.data); const link = document.createElement('a'); link.href = url; link.download = `bankservices-financial-${currency}-${period}-${on}.csv`; document.body.appendChild(link); link.click(); link.remove(); window.setTimeout(() => URL.revokeObjectURL(url), 60000); } catch (error: any) { let message = errorText(error); const body = error?.response?.data; if (body instanceof Blob) { try { const payload = JSON.parse(await body.text()); if (payload?.detail) message = errorText({ response: { data: payload } }) ;} catch {/* Keep fallback message. */ } } setExportError(message) ;} finally { setExporting(false) ;} };
  const exportExcel = async () => { setExporting(true); setExportError(''); try { const response = await api.get('/api/reports/financial/export.xlsx', { params: { period, on, currency }, responseType: 'blob' }); const url = URL.createObjectURL(response.data); const link = document.createElement('a'); link.href = url; link.download = `bankservices-financial-${currency}-${period}-${on}.xlsx`; document.body.appendChild(link); link.click(); link.remove(); window.setTimeout(() => URL.revokeObjectURL(url), 60000); } catch (error: any) { let message = errorText(error); const body = error?.response?.data; if (body instanceof Blob) { try { const payload = JSON.parse(await body.text()); if (payload?.detail) message = errorText({ response: { data: payload } }); } catch {/* Keep fallback message. */} } setExportError(message); } finally { setExporting(false); } };
  const interest = useMutation<PeriodicOperationResult>({
    mutationFn: async () => {
      const response = await api.post<PeriodicOperationResult>('/api/interest/accrue', null, { params: { period: runPeriod } });
      return response.data;
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ['financial-report'] })
  });
  const fees = useMutation<PeriodicOperationResult>({
    mutationFn: async () => {
      const response = await api.post<PeriodicOperationResult>('/api/fees/collect', null, { params: { period: runPeriod } });
      return response.data;
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ['financial-report'] })
  });
  const data = q.data;
  return <><PageHead eyebrow="PILOTAGE FINANCIER" title={t("Rapports financiers")} desc="Analyse quotidienne et mensuelle. Chaque devise est calculée et présentée séparément." action={<div className="row-actions"><button className="btn" onClick={exportReport} disabled={exporting}><Download size={15} /> {t("Exporter CSV")}</button><button className="btn primary" onClick={exportExcel} disabled={exporting}><Download size={15} /> {exporting ? t("Préparation…") : t("Exporter Excel")}</button></div>} />
    <ErrorBox error={exportError} /><Panel className="report-filter currency-toolbar"><div className="segmented"><button className={period === 'daily' ? t("active") : t("")} onClick={() => { setPeriod('daily'); setOn(localDate()) ;}}>{t("Journalier")}</button><button className={period === 'monthly' ? t("active") : t("")} onClick={() => { setPeriod('monthly'); setOn(localMonth()) ;}}>{t("Mensuel")}</button></div><input type={period === 'daily' ? t("date") : t("month")} value={on} onChange={e => setOn(e.target.value)} /><select aria-label={t("Devise du rapport")} value={currency} onChange={e => setCurrency(e.target.value)}>{(currencies.data || []).map((item: any) => <option key={item.code} value={item.code}>{item.code} · {item.symbol} · {item.name}</option>)}</select><button className="btn" onClick={() => q.refetch()}><RefreshCw size={15} /> {t("Actualiser")}</button></Panel>
    {q.isLoading ? <Loading /> : data && <><div className="stats-grid"><Stat label="Dépôts" value={money(data.cash_flow?.deposits, currency)} sub={`${data.summary?.DEPOSIT?.count || 0} opérations · ${currency}`} icon={ArrowDownLeft} tone="green" /><Stat label="Retraits" value={money(data.cash_flow?.withdrawals, currency)} sub={`${data.summary?.WITHDRAWAL?.count || 0} opérations · ${currency}`} icon={ArrowUpRight} tone="orange" /><Stat label="Frais collectés" value={money(data.profit_components?.fees, currency)} sub="Revenus de frais" icon={Receipt} tone="purple" /><Stat label="Intérêts crédités" value={money(data.profit_components?.interest_expense, currency)} sub="Charge d’intérêts" icon={CircleDollarSign} /></div>
      <div className="grid-two"><Panel><PanelHead title={t("Performance par agence")} /><Table rows={(data.by_branch || []).map((r: any) => ({ ...r, currency }))} columns={[{ key: 'name', label: 'Agence' }, { key: 'deposits', label: 'Dépôts', money: true }, { key: 'withdrawals', label: 'Retraits', money: true }, { key: 'fees', label: 'Frais', money: true }, { key: 'interest', label: 'Intérêts', money: true }, { key: 'operations', label: 'Opérations' }]} /></Panel><Panel><PanelHead title={t("Activité par employé")} /><Table rows={(data.by_employee || []).map((r: any) => ({ ...r, currency }))} columns={[{ key: 'username', label: 'Employé' }, { key: 'deposits', label: 'Dépôts', money: true }, { key: 'withdrawals', label: 'Retraits', money: true }, { key: 'fees', label: 'Frais', money: true }, { key: 'interest', label: 'Intérêts', money: true }, { key: 'operations', label: 'Opérations' }]} /></Panel></div>
      <Panel><PanelHead title={`Composantes du résultat · ${currency}`} /><HealthRow label="Frais collectés" value={money(data.profit_components?.fees, currency)} /><HealthRow label="Intérêts crédités aux comptes épargne" value={money(data.profit_components?.interest_expense, currency)} /><HealthRow label="Contribution simplifiée (frais − intérêts)" value={money(data.profit_components?.fee_less_interest, currency)} /><p className="muted note-text">{data.profit_note}</p></Panel>
    </>}
    <Panel className="process-panel"><PanelHead title={t("Traitements périodiques")} /><div className="process-row"><label>{t("Période")}<input type="month" value={runPeriod} onChange={e => setRunPeriod(e.target.value)} /></label><button className="btn" onClick={() => fees.mutate()} disabled={fees.isPending}>{t("Collecter les frais mensuels")}</button><button className="btn primary" onClick={() => interest.mutate()} disabled={interest.isPending}>{t("Calculer les intérêts")}</button></div><ErrorBox error={fees.error || interest.error} />{fees.isSuccess && <div className="notice success">{t("Frais traités :")} {Object.entries(fees.data?.totals_by_currency || {}).map(([code, amount]) => <span key={code}>{money(amount, code)} · </span>)}</div>}{interest.isSuccess && <div className="notice success">{t("Intérêts traités :")} {Object.entries(interest.data?.totals_by_currency || {}).map(([code, amount]) => <span key={code}>{money(amount, code)} · </span>)}</div>}<p className="muted note-text">{t("Les devises personnalisées restent exclues des traitements périodiques tant qu’un taux ou un tarif spécifique n’est pas configuré dans .env.")}</p></Panel>
  </>;
}
