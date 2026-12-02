import { useState } from 'react';
import { t } from '../i18n';
import {
  api,
  useData,
  useMutation,
  useQueryClient,
  PageHead,
  Panel,
  PanelHead,
  Stat,
  Table,
  ErrorBox,
  Empty,
  Coins,
  Plus,
  RefreshCw,
} from '../screen-kit';

type CurrencyRow = {
  code: string;
  name: string;
  symbol: string;
  minor_units: number;
  active: number | boolean;
  account_count: number;
  transaction_count: number;
  usage_count: number;
  created_at?: string;
};

export default function Currencies() {
  const queryClient = useQueryClient();
  const catalog = useData<CurrencyRow[]>('admin-currencies', '/api/admin/currencies');
  const [showForm, setShowForm] = useState(false);
  const [code, setCode] = useState('');
  const [name, setName] = useState('');
  const [symbol, setSymbol] = useState('');
  const [formError, setFormError] = useState('');
  const [successMessage, setSuccessMessage] = useState('');
  const activeCurrencies = (catalog.data || []).filter(item => Boolean(item.active));
  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ['admin-currencies'] });
    queryClient.invalidateQueries({ queryKey: ['currencies'] });
    queryClient.invalidateQueries({ queryKey: ['accounts'] });
    queryClient.invalidateQueries({ queryKey: ['dashboard'] });
  };
  const create = useMutation({
    mutationFn: () => api.post('/api/admin/currencies', {
      code: code.trim().toUpperCase(),
      name: name.trim(),
      symbol: symbol.trim(),
      minor_units: 2,
    }),
    onSuccess: () => {
      setCode(''); setName(''); setSymbol(''); setShowForm(false); setFormError(''); setSuccessMessage(t('La devise a été ajoutée au catalogue.')); refresh();
    },
    onError: (error: any) => setFormError(error?.response?.data?.detail || error?.message || 'Unable to create currency.'),
  });
  const setStatus = useMutation({
    mutationFn: (row: CurrencyRow) => api.patch(`/api/admin/currencies/${row.code}/status`, { active: !Boolean(row.active) }),
    onSuccess: refresh,
  });

  const rows = catalog.data || [];
  return <>
    <PageHead
      eyebrow="ADMINISTRATION · FINANCE SETUP"
      title={t('Gestion des devises')}
      desc={t('Créez et gérez les devises utilisées par les nouveaux comptes et les opérations. Les historiques sont conservés.')}
      action={<button type="button" className="btn primary" onClick={() => { setShowForm(value => !value); setFormError(''); setSuccessMessage(''); }}><Plus size={16} /> {t('Ajouter une devise')}</button>}
    />
    {successMessage && <div className="notice success currency-success-note" role="status">{successMessage}</div>}
    <div className="stats-grid three currency-summary-grid">
      <Stat label="Devises actives" value={activeCurrencies.length} sub="Disponibles à l’ouverture des comptes" icon={Coins} />
      <Stat label="Devises au catalogue" value={rows.length} sub="Entrées conservées dans le référentiel" icon={Coins} />
      <Stat label="Précision comptable" value="2 décimales" sub="Écritures en unités mineures" icon={RefreshCw} />
    </div>

    {showForm && <Panel className="form-panel currency-create-panel">
      <PanelHead title={t('Créer une devise')} />
      <form className="form-grid" onSubmit={event => { event.preventDefault(); setFormError(''); create.mutate(); }}>
        <label>{t('Code devise (3 lettres)')}
          <input required minLength={3} maxLength={3} pattern="[A-Za-z]{3}" autoCapitalize="characters" autoComplete="off" placeholder="USD" value={code} onChange={event => setCode(event.target.value.toUpperCase().replace(/[^A-Z]/g, '').slice(0, 3))} />
        </label>
        <label>{t('Nom de la devise')}
          <input required minLength={2} maxLength={80} autoComplete="off" placeholder="US Dollar" value={name} onChange={event => setName(event.target.value)} />
        </label>
        <label>{t('Symbole')}
          <input required minLength={1} maxLength={8} autoComplete="off" placeholder="$" value={symbol} onChange={event => setSymbol(event.target.value)} />
        </label>
        <div className="currency-precision-note"><span>{t('Précision utilisée')}</span><b>2 {t('décimales')}</b><small>{t('Le moteur comptable stocke les montants en centimes. Les autres précisions ne sont pas activées.')}</small></div>
        <div className="form-actions">
          <button type="submit" className="btn primary" disabled={create.isPending || code.length !== 3 || name.trim().length < 2 || !symbol.trim()}>{create.isPending ? t('Création…') : t('Créer la devise')}</button>
          <button type="button" className="btn" onClick={() => { setShowForm(false); setFormError(''); }}>{t('Annuler')}</button>
        </div>
      </form>
      <ErrorBox error={formError || create.error} />
    </Panel>}

    <Panel className="currency-catalog-panel">
      <PanelHead title={t('Catalogue des devises')} action={<button type="button" className="btn" onClick={() => catalog.refetch()} disabled={catalog.isFetching}><RefreshCw size={14} /> {t('Actualiser')}</button>} />
      {catalog.isLoading ? <div className="loading">{t('Chargement des données…')}</div> : rows.length ? <Table
        rows={rows}
        columns={[
          { key: 'code', label: 'Code' },
          { key: 'name', label: 'Nom' },
          { key: 'symbol', label: 'Symbole' },
          { key: 'minor_units', label: 'Décimales' },
          { key: 'account_count', label: 'Comptes' },
          { key: 'transaction_count', label: 'Transactions' },
          { key: 'usage_count', label: 'Utilisations' },
          { key: 'active', label: 'Statut', render: (value: any) => <span className={`tag ${Boolean(value) ? 'success' : 'muted'}`}>{Boolean(value) ? t('Active') : t('Inactive')}</span> },
        ]}
        actions={(row: CurrencyRow) => {
          const protectedCurrency = row.code === 'DZD' || row.code === 'EUR';
          const inUse = Number(row.usage_count || 0) > 0;
          return <button type="button" className={`btn tiny ${row.active ? 'danger' : ''}`} disabled={setStatus.isPending || (Boolean(row.active) && (protectedCurrency || inUse))} title={protectedCurrency ? t('Devise de base protégée') : inUse ? t('Devise utilisée par des données financières') : undefined} onClick={() => setStatus.mutate(row)}>{row.active ? t('Désactiver') : t('Activer')}</button>;
        }}
      /> : <Empty text="Aucune devise au catalogue." />}
      <ErrorBox error={catalog.error} />
      <ErrorBox error={setStatus.error} />
    </Panel>

    <div className="notice info currency-policy-note">
      <Coins size={17} />
      <div>
        <b>{t('Règles importantes')}</b>
        <p>{t('La création ajoute une devise au catalogue et la rend disponible pour les nouveaux comptes. Les virements restent limités à la même devise; aucune conversion ni aucun taux de change n’est créé.')}</p>
        <p>{t('Les devises utilisées dans des comptes ou historiques ne peuvent pas être désactivées. Les offres Advantage et les traitements périodiques gardent leurs règles de configuration propres.')}</p>
      </div>
    </div>
  </>;
}
