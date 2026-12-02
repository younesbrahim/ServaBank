import { useEffect, useMemo, useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { api, money, useData, useRefresh, PageHead, Panel, PanelHead, Table, ErrorBox, Loading, Search, AlertTriangle, RefreshCw, ShieldCheck } from '../screen-kit';
import { t } from '../i18n';

type LimitRow = { client_id: number; customer_number: string; first_name: string; last_name: string; email?: string; daily_limit: number; monthly_limit: number };

export default function RiskWorkbench({ user }: { user: any }) {
  const isAdmin = user?.role === 'ADMIN';
  const [status, setStatus] = useState('OPEN');
  const [riskQuery, setRiskQuery] = useState('');
  const [limitQuery, setLimitQuery] = useState('');
  const [debouncedRiskQuery, setDebouncedRiskQuery] = useState('');
  const [debouncedLimitQuery, setDebouncedLimitQuery] = useState('');
  const [currency, setCurrency] = useState('DZD');
  const [editingLimit, setEditingLimit] = useState<LimitRow | null>(null);
  const [limitForm, setLimitForm] = useState({ daily: '', monthly: '' });
  const currencies = useData<any[]>('currencies', '/api/currencies');
  const alerts = useData<any[]>('fraud-alerts', '/api/admin/fraud-alerts', true, { status, q: debouncedRiskQuery });
  const limits = useData<LimitRow[]>('transfer-limits', '/api/admin/transfer-limits', true, { q: debouncedLimitQuery, currency, limit: 50 });
  const outbox = useData<any[]>('iso-outbox', '/api/admin/iso20022/outbox');
  const approvals = useData<any[]>('iso-approved-requests', '/api/approvals?status=APPROVED');
  const refresh = useRefresh(['fraud-alerts', 'transfer-limits', 'iso-outbox']);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedRiskQuery(riskQuery.trim()), 250);
    return () => window.clearTimeout(timer);
  }, [riskQuery]);
  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedLimitQuery(limitQuery.trim()), 250);
    return () => window.clearTimeout(timer);
  }, [limitQuery]);

  const review = useMutation({
    mutationFn: ({ id, decision }: { id: number; decision: string }) => api.post(`/api/admin/fraud-alerts/${id}/review`, { decision, note: decision === 'BLOCKED' ? 'Blocked after risk review' : 'Reviewed and cleared in risk workspace' }),
    onSuccess: refresh,
  });
  const setLimit = useMutation({
    mutationFn: () => {
      if (!editingLimit) throw new Error('Select a customer first');
      const daily = Number(limitForm.daily);
      const monthly = Number(limitForm.monthly);
      if (!Number.isFinite(daily) || !Number.isFinite(monthly) || daily <= 0 || monthly < daily) throw new Error('Monthly limit must be greater than or equal to the daily limit.');
      return api.put(`/api/admin/transfer-limits/${editingLimit.client_id}`, { daily_limit: daily, monthly_limit: monthly, currency });
    },
    onSuccess: () => { setEditingLimit(null); setLimitForm({ daily: '', monthly: '' }); refresh(); },
  });
  const build = useMutation({ mutationFn: (id: number) => api.post(`/api/admin/iso20022/approval-requests/${id}/pain001`, {}), onSuccess: refresh });
  const process = useMutation({ mutationFn: () => api.post('/api/admin/scheduled-transfers/process-due'), onSuccess: refresh });
  const exportXml = useMutation({
    mutationFn: async (messageId: string) => {
      const response = await api.get(`/api/admin/iso20022/outbox/${messageId}/xml`);
      const blob = new Blob([response.data.payload_xml], { type: 'application/xml;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a'); anchor.href = url; anchor.download = `${messageId}.xml`;
      document.body.appendChild(anchor); anchor.click(); anchor.remove(); window.setTimeout(() => URL.revokeObjectURL(url), 30_000);
      await api.post(`/api/admin/iso20022/outbox/${messageId}/mark-exported`);
      return response.data;
    },
    onSuccess: refresh,
  });

  const approvedRows = useMemo(() => (approvals.data || []).filter((row: any) => row.request_type === 'TRANSFER' && row.status === 'APPROVED'), [approvals.data]);
  const existingApprovalIds = useMemo(() => new Set((outbox.data || []).map((row: any) => Number(row.approval_id))), [outbox.data]);
  const openAlerts = (alerts.data || []).filter((row: any) => row.status === 'OPEN').length;
  const limitRows = limits.data || [];

  const startEdit = (row: LimitRow) => {
    setEditingLimit(row);
    setLimitForm({ daily: String(row.daily_limit), monthly: String(row.monthly_limit) });
  };

  return <>
    <PageHead eyebrow={t('SURVEILLANCE')} title={t('Risque')} desc={t('Surveillez les alertes, gérez les plafonds de virement et suivez les fichiers ISO 20022 locaux.')} action={<button className="btn" type="button" onClick={() => process.mutate()} disabled={process.isPending}><RefreshCw size={14}/>{process.isPending ? t('Traitement…') : t('Traiter les virements programmés')}</button>}/>
    <div className="risk-summary-grid">
      <div className="metric-card"><span>{t('Alertes ouvertes')}</span><b>{openAlerts}</b><small>{t('Alertes nécessitant une revue')}</small></div>
      <div className="metric-card"><span>{t('Messages ISO préparés')}</span><b>{outbox.data?.length ?? '—'}</b><small>{t('Brouillons locaux uniquement')}</small></div>
      <div className="metric-card"><span>{t('Virements approuvés')}</span><b>{approvedRows.length}</b><small>{t('Disponibles pour générer un fichier pain.001')}</small></div>
    </div>

    <Panel>
      <PanelHead eyebrow={t('SURVEILLANCE DES OPÉRATIONS')} title={t('Alertes de risque')} action={<div className="risk-toolbar"><div className="search-box"><Search size={14}/><input aria-label={t('Rechercher des alertes')} placeholder={t('Référence, utilisateur ou client…')} value={riskQuery} onChange={event => setRiskQuery(event.target.value)}/></div><select aria-label={t('État de l’alerte')} value={status} onChange={event => setStatus(event.target.value)}><option value="OPEN">{t('Ouvertes')}</option><option value="CLEARED">{t('Examinées')}</option><option value="BLOCKED">{t('Bloquées')}</option><option value="ALL">{t('Toutes')}</option></select></div>}/>
      {alerts.isLoading ? <Loading/> : <Table label="تنبيهات المخاطر" rows={alerts.data || []} columns={[
        { key: 'reference', label: 'Référence' },
        { key: 'username', label: 'Utilisateur' },
        { key: 'customer_number', label: 'N° client', render: (value: string) => value || '—' },
        { key: 'approval_reference', label: 'Demande de virement', render: (value: string) => value || '—' },
        { key: 'score', label: 'Score' },
        { key: 'risk_level', label: 'Niveau de risque', render: (value: string) => <span className={`tag ${value === 'HIGH' ? 'high' : value === 'MEDIUM' ? 'warning' : 'success'}`}>{t(value || 'غير محدد')}</span> },
        { key: 'reasons', label: 'Motifs', render: (value: any) => { try { const parsed = typeof value === 'string' ? JSON.parse(value) : value; return Array.isArray(parsed) ? parsed.join(' · ') : String(value || '—'); } catch { return String(value || '—'); } } },
        { key: 'status', label: 'Statut', render: (value: string) => <span className={`tag ${value === 'OPEN' ? 'warning' : value === 'BLOCKED' ? 'high' : 'success'}`}>{t(value)}</span> },
      ]} actions={(row: any) => row.status === 'OPEN' ? <div className="inline-actions"><button className="btn tiny" disabled={review.isPending} onClick={() => review.mutate({ id: row.id, decision: 'CLEARED' })}>{t('Examiner')}</button><button className="btn tiny danger" disabled={review.isPending} onClick={() => review.mutate({ id: row.id, decision: 'BLOCKED' })}>{t('Bloquer')}</button></div> : null}/>}
      <ErrorBox error={alerts.error}/><ErrorBox error={review.error}/>
    </Panel>

    <Panel>
      <PanelHead eyebrow={t('LIMITES CLIENTS')} title={t('Plafonds de virement journaliers et mensuels')} action={<div className="risk-toolbar"><select aria-label={t('Devise des plafonds')} value={currency} onChange={event => setCurrency(event.target.value)}>{(currencies.data || []).filter((item: any) => item.active !== 0).map((item: any) => <option key={item.code} value={item.code}>{item.code} · {item.symbol}</option>)}</select><div className="search-box"><Search size={14}/><input aria-label={t('Rechercher un client')} placeholder={t('Numéro, nom ou e-mail du client…')} value={limitQuery} onChange={event => setLimitQuery(event.target.value)}/></div></div>}/>
      {editingLimit && <div className="risk-limit-editor"><div><b>{t('Modifier les plafonds du client')}</b><small>{editingLimit.customer_number} · {editingLimit.first_name} {editingLimit.last_name} · {currency}</small></div><div className="form-grid"><label>{t('Plafond journalier')}<input type="number" min="0.01" step="0.01" value={limitForm.daily} onChange={event => setLimitForm(value => ({ ...value, daily: event.target.value }))}/></label><label>{t('Plafond mensuel')}<input type="number" min="0.01" step="0.01" value={limitForm.monthly} onChange={event => setLimitForm(value => ({ ...value, monthly: event.target.value }))}/></label></div><div className="form-actions"><button className="btn primary" disabled={!isAdmin || setLimit.isPending || Number(limitForm.daily) <= 0 || Number(limitForm.monthly) < Number(limitForm.daily)} onClick={() => setLimit.mutate()}>{setLimit.isPending ? t('Enregistrement…') : t('Enregistrer les plafonds')}</button><button className="btn" type="button" onClick={() => setEditingLimit(null)}>{t('Annuler')}</button></div></div>}
      {limits.isLoading ? <Loading/> : <Table label="حدود التحويل" rows={limitRows} columns={[
        { key: 'customer_number', label: 'N° client' },
        { key: 'first_name', label: 'الاسم', render: (value: string, row: LimitRow) => `${value} ${row.last_name}` },
        { key: 'daily_limit', label: 'الحد اليومي', render: (value: number) => money(value, currency) },
        { key: 'monthly_limit', label: 'الحد الشهري', render: (value: number) => money(value, currency) },
      ]} actions={(row: LimitRow) => isAdmin ? <button className="btn tiny" onClick={() => startEdit(row)}>{t('Modifier')}</button> : <span className="muted">{t('Lecture seule')}</span>}/>}
      <ErrorBox error={limits.error}/><ErrorBox error={setLimit.error}/>
      {limits.data && limitRows.length === 50 && <small className="muted">{t('Les 50 premiers résultats sont affichés. Utilisez la recherche pour affiner la liste.')}</small>}
    </Panel>

    <Panel>
      <PanelHead eyebrow="ISO 20022 · pain.001.001.09" title={t('Fichiers de paiement locaux')}/>
      <p className="muted">{t('La création d’un fichier XML à partir d’un virement approuvé ne transfère pas les fonds et ne contacte aucun réseau bancaire ni prestataire de paiement.')}</p>
      <div className="risk-approved-list">{approvedRows.filter((row: any) => !existingApprovalIds.has(Number(row.id))).slice(0, 12).map((row: any) => <div className="risk-approved-row" key={row.id}><span><b>{row.reference}</b><small>{money(row.amount, row.currency || 'DZD')} · {row.currency || 'DZD'}</small></span><button className="btn tiny" disabled={build.isPending} onClick={() => build.mutate(row.id)}>{t('Générer XML')}</button></div>)}</div>
      {approvedRows.length === 0 && <div className="empty">{t('Aucun virement approuvé n’est disponible actuellement.')}</div>}
      <Table label="قائمة ملفات ISO" rows={outbox.data || []} columns={[{key:'message_id',label:'Identifiant du message'},{key:'reference',label:'Référence de la demande'},{key:'message_type',label:'Type'},{key:'amount',label:'Montant',render:(value:number,row:any)=>money(value,row.currency || 'DZD')},{key:'status',label:'الحالة'},{key:'created_at',label:'Créé le',date:true}]} actions={(row:any) => <button className="btn tiny" disabled={exportXml.isPending} onClick={() => exportXml.mutate(row.message_id)}>{t('Télécharger XML')}</button>}/>
      <ErrorBox error={build.error}/><ErrorBox error={outbox.error}/><ErrorBox error={exportXml.error}/>
    </Panel>
    <div className="notice warning"><AlertTriangle size={16}/><div><b>{t('Limites de ce module')}</b><p>{t('Les alertes reposent sur des règles indicatives et ne constituent pas un dispositif AML certifié. Les fichiers ISO 20022 restent des brouillons locaux, sans transmission à une banque ou à un prestataire.')}</p></div></div>
    <div className="notice"><ShieldCheck size={16}/>{t('Les alertes et les demandes sont limitées au périmètre de l’agence. Seul ADMIN peut modifier les plafonds financiers.')}</div>
    <ErrorBox error={process.error}/>
  </>;
}
