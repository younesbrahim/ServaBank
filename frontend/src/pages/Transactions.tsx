import { useLocation } from 'react-router-dom';
import { t } from '../i18n';
import {
  useState,
  useEffect,
  api,
  money,
  useData,
  PageHead,
  Panel,
  PanelHead,
  Loading,
  Table,
  Empty,
  ErrorBox,
  Download,
  Printer,
  Search
} from '../screen-kit';
import { ChevronLeft, ChevronRight } from 'lucide-react';

const PAGE_SIZE = 25;

export default function Transactions() {
  const location = useLocation();
  const [q, setQ] = useState('');
  useEffect(() => { const term = (location.state as any)?.globalSearchQuery; if (typeof term === 'string' && term.trim()) { setQ(term.trim()); setOffset(0); } }, [location.key]);
  const [debouncedQ, setDebouncedQ] = useState('');
  const [kind, setKind] = useState('');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [offset, setOffset] = useState(0);
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState<unknown>(null);
  const [printError, setPrintError] = useState<unknown>(null);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedQ(q.trim()), 280);
    return () => window.clearTimeout(timer);
  }, [q]);

  const validDateRange = !dateFrom || !dateTo || dateFrom <= dateTo;
  const params = {
    limit: PAGE_SIZE,
    offset,
    q: debouncedQ || undefined,
    transaction_type: kind || undefined,
    date_from: dateFrom || undefined,
    date_to: dateTo || undefined,
  };
  const query = useData<any>('transaction-history', '/api/transactions', validDateRange, params);

  const changeFilter = (setter: (value: string) => void) => (value: string) => {
    setter(value);
    setOffset(0);
    setExportError(null);
    setPrintError(null);
  };

  const download = async () => {
    if (!validDateRange || exporting) return;
    setExporting(true);
    setExportError(null);
    try {
      const res = await api.get('/api/transactions/export.csv', {
        params: {
          q: debouncedQ || undefined,
          transaction_type: kind || undefined,
          date_from: dateFrom || undefined,
          date_to: dateTo || undefined,
        },
        responseType: 'blob',
      });
      const url = URL.createObjectURL(res.data);
      const a = document.createElement('a');
      a.href = url;
      a.download = 'sereva_transactions.csv';
      document.body.appendChild(a);
      a.click();
      a.remove();
      // Keep the object URL alive briefly so the browser can start the download.
      window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
    } catch (error) {
      setExportError(error);
    } finally {
      setExporting(false);
    }
  };

  const print = async (id: number) => {
    setPrintError(null);
    // Open synchronously from the click handler to avoid popup blockers.
    const popup = window.open('about:blank', '_blank');
    if (!popup) {
      setPrintError(new Error(t('Autorisez les fenêtres contextuelles pour ouvrir le reçu.')));
      return;
    }
    // Prevent the receipt tab from retaining access to the authenticated app.
    popup.opener = null;
    try {
      const res = await api.get(`/api/transactions/${id}/receipt`, { responseType: 'blob' });
      const url = URL.createObjectURL(new Blob([res.data], { type: 'text/html' }));
      popup.location.href = url;
      window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
    } catch (error) {
      popup.close();
      setPrintError(error);
    }
  };

  const total = Number(query.data?.total || 0);
  const items = Array.isArray(query.data?.items) ? query.data.items : [];
  const page = Math.floor(offset / PAGE_SIZE) + 1;
  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const hasPrevious = offset > 0;
  const hasNext = Boolean(query.data?.has_more);

  return <>
    <PageHead
      eyebrow="TRAÇABILITÉ FINANCIÈRE"
      title={t('Historique & reçus')}
      desc="Recherchez les opérations, parcourez l’historique par pages et exportez les résultats filtrés."
      action={<button className="btn" onClick={download} disabled={exporting || !validDateRange} aria-busy={exporting}>
        <Download size={15} /> {exporting ? t('Préparation…') : t('Exporter CSV')}
      </button>}
    />
    <Panel className="report-filter transaction-filters">
      <div className="search-box"><Search size={15} aria-hidden="true" /><input aria-label={t('Rechercher une opération')} placeholder={t('Référence, compte, description…')} value={q} onChange={e => changeFilter(setQ)(e.target.value)} /></div>
      <label>{t('Type')}<select aria-label={t('Type')} value={kind} onChange={e => changeFilter(setKind)(e.target.value)}>
        <option value="">{t('Tous les types')}</option>
        <option value="DEPOSIT">{t('Dépôt')}</option>
        <option value="WITHDRAWAL">{t('Retrait')}</option>
        <option value="TRANSFER">{t('Virement')}</option>
        <option value="INTEREST">{t('Intérêt')}</option>
        <option value="FEE">{t('Frais')}</option>
      </select></label>
      <label>{t('Du')}<input aria-label={t('Date de début')} type="date" value={dateFrom} max={dateTo || undefined} onChange={e => changeFilter(setDateFrom)(e.target.value)} /></label>
      <label>{t('Au')}<input aria-label={t('Date de fin')} type="date" value={dateTo} min={dateFrom || undefined} onChange={e => changeFilter(setDateTo)(e.target.value)} /></label>
    </Panel>
    {!validDateRange ? <div className="error" role="alert">{t('La date de début doit précéder ou égaler la date de fin.')}</div> : null}
    <ErrorBox error={exportError} />
    <ErrorBox error={printError} />
    <Panel className="transaction-history-panel">
      <PanelHead title={t('Opérations')} action={<span className="soft-chip" aria-live="polite">{total.toLocaleString()} {t('résultats')}</span>} />
      {query.isLoading ? <Loading /> : null}
      <ErrorBox error={query.error} />
      {!query.isLoading && !query.error && validDateRange ? <>
        {items.length ? <Table rows={items} columns={[
          { key: 'reference', label: 'Référence' },
          { key: 'transaction_type', label: 'Type' },
          { key: 'source_number', label: 'Compte source' },
          { key: 'destination_number', label: 'Destination' },
          { key: 'amount', label: 'Montant', render: (_: any, row: any) => money(row.amount, row.currency || 'DZD') },
          { key: 'status', label: 'Statut' },
          { key: 'created_at', label: 'Date', date: true }
        ]} actions={(row: any) => <button className="btn tiny" type="button" onClick={() => void print(row.id)}><Printer size={13} /> {t('Reçu')}</button>} /> : <Empty text="Aucune opération ne correspond à ces filtres." />}
        <div className="transaction-pagination">
          <span className="transaction-page-status" role="status" aria-live="polite">{t('Page')} {page} / {pageCount} · {t('Résultats')} {total ? `${Math.min(offset + 1, total)}–${Math.min(offset + items.length, total)}` : '0'}</span>
          <div className="inline-actions">
            <button className="btn tiny" type="button" onClick={() => setOffset(value => Math.max(0, value - PAGE_SIZE))} disabled={!hasPrevious || query.isFetching}><ChevronLeft size={14} /> {t('Précédent')}</button>
            <button className="btn tiny" type="button" onClick={() => setOffset(value => value + PAGE_SIZE)} disabled={!hasNext || query.isFetching}>{t('Suivant')} <ChevronRight size={14} /></button>
          </div>
        </div>
      </> : null}
    </Panel>
  </>;
}
