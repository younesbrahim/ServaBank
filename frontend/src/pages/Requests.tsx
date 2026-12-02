import { t } from '../i18n';
import {
  useState,
  useMutation,
  useQueryClient,
  api,
  money,
  useData,
  PageHead,
  Panel,
  PanelHead,
  Table,
  ErrorBox,
  RemoteSearchSelect,
} from '../screen-kit';

type RequestRow = {
  id: number;
  reference: string;
  customer_number?: string;
  request_type: string;
  subject: string;
  description: string;
  status: string;
  response?: string;
  created_at: string;
  updated_at?: string;
  account_number?: string;
  assigned_to?: number | null;
  assigned_username?: string | null;
  priority: 'LOW' | 'NORMAL' | 'HIGH' | 'URGENT';
  first_response_overdue?: boolean;
  resolution_overdue?: boolean;
  sla_label?: string;
};

type RequestMessage = {
  id: number;
  username: string;
  role: string;
  message: string;
  created_at: string;
};

const eventLabels: Record<string, string> = {
  CREATED: 'Demande créée', ASSIGNED: 'Demande attribuée', UNASSIGNED: 'Attribution retirée',
  PRIORITY_CHANGED: 'Priorité modifiée', STATUS_CHANGED: 'Statut modifié',
  MESSAGE_SENT: 'Message envoyé', FIRST_RESPONSE: 'Première réponse', RESOLVED: 'Demande résolue',
};

const nextStatuses: Record<string, string[]> = {
  OPEN: ['IN_REVIEW', 'APPROVED', 'REJECTED'],
  IN_REVIEW: ['APPROVED', 'REJECTED', 'COMPLETED'],
  APPROVED: ['COMPLETED'],
  REJECTED: [],
  COMPLETED: [],
};

export default function Requests({ user }: any) {
  const qc = useQueryClient();
  const isCustomer = user.role === 'CUSTOMER';
  const canManageQueue = user.role === 'ADMIN' || user.role === 'MANAGER';
  const isSupportStaff = ['ADMIN', 'MANAGER', 'TELLER'].includes(user.role);
  const [search, setSearch] = useState('');
  const [status, setStatus] = useState('ALL');
  const [type, setType] = useState('CARD');
  const [subject, setSubject] = useState('Demande de carte bancaire');
  const [description, setDescription] = useState('');
  const [closureAccount, setClosureAccount] = useState<any | null>(null);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [message, setMessage] = useState('');
  const [priorityFilter, setPriorityFilter] = useState('ALL');
  const [mineOnly, setMineOnly] = useState(false);
  const [performanceDays, setPerformanceDays] = useState(30);
  const [performanceBranch, setPerformanceBranch] = useState('');

  const q = useData<any>('service-requests', '/api/customer/requests', true, {
    q: search.trim() || undefined,
    status: status === 'ALL' ? undefined : status,
    priority: priorityFilter === 'ALL' ? undefined : priorityFilter,
    assigned_to_me: isSupportStaff && user.role !== 'ADMIN' && mineOnly ? true : undefined,
    limit: 100,
    offset: 0,
  });
  const summary = useData<any>('support-summary', '/api/customer/support/summary', isSupportStaff);
  const performanceParams = { days: performanceDays, ...(user.role === 'ADMIN' && performanceBranch ? { branch_id: Number(performanceBranch) } : {}) };
  const performance = useData<any>('support-performance', '/api/customer/support/performance', canManageQueue, performanceParams);
  const agents = useData<any>('support-agents', '/api/customer/support/agents', canManageQueue);
  const timeline = useData<any>(`service-request-timeline-${selectedId ?? 'none'}`,
    selectedId ? `/api/customer/requests/${selectedId}/timeline` : '/api/customer/requests/0/timeline', selectedId !== null);
  const messages = useData<any>(`service-request-messages-${selectedId ?? 'none'}`,
    selectedId ? `/api/customer/requests/${selectedId}/messages` : '/api/customer/requests', selectedId !== null);

  const create = useMutation({
    mutationFn: () => api.post('/api/customer/requests', {
      request_type: type,
      subject: subject.trim(),
      description: description.trim(),
      account_id: type === 'ACCOUNT_CLOSURE' ? Number(closureAccount?.id) : undefined,
    }),
    onSuccess: () => {
      setDescription('');
      setClosureAccount(null);
      qc.invalidateQueries({ queryKey: ['service-requests'] });
    },
  });
  const review = useMutation({
    mutationFn: ({ id, next }: { id: number; next: string }) => api.patch(`/api/customer/requests/${id}`, { status: next, response: '' }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['service-requests'] }),
  });
  const assignment = useMutation({
    mutationFn: ({ id, change }: { id: number; change: Record<string, unknown> }) =>
      api.patch(`/api/customer/requests/${id}/assignment`, change),
    onSuccess: (_data, variables) => {
      qc.invalidateQueries({ queryKey: ['service-requests'] });
      qc.invalidateQueries({ queryKey: ['support-summary'] });
      qc.invalidateQueries({ queryKey: ['support-performance'] });
      qc.invalidateQueries({ queryKey: [`service-request-timeline-${variables.id}`] });
    },
  });
  const autoAssign = useMutation({
    mutationFn: (id: number) => api.post(`/api/customer/requests/${id}/auto-assign`),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['service-requests'] });
      qc.invalidateQueries({ queryKey: ['support-summary'] });
      qc.invalidateQueries({ queryKey: ['support-performance'] });
    },
  });
  const reply = useMutation({
    mutationFn: () => api.post(`/api/customer/requests/${selectedId}/messages`, { message: message.trim() }),
    onSuccess: () => {
      setMessage('');
      qc.invalidateQueries({ queryKey: [`service-request-messages-${selectedId}`] });
      qc.invalidateQueries({ queryKey: ['service-requests'] });
    },
  });

  const rows: RequestRow[] = (q.data?.items || []).map((item: RequestRow) => ({
    ...item,
    sla_label: item.first_response_overdue ? 'Première réponse en retard' : item.resolution_overdue ? 'Délai de résolution dépassé' : 'Dans les délais',
  }));
  const selected = rows.find((row) => row.id === selectedId) || null;
  const columns = [
    { key: 'reference', label: 'Référence' },
    ...(!isCustomer ? [{ key: 'customer_number', label: 'N° client' }] : []),
    { key: 'request_type', label: 'Type' },
    { key: 'subject', label: 'Objet' },
    ...(!isCustomer ? [{ key: 'priority', label: 'Priorité' }, { key: 'assigned_username', label: 'Attribuée à' }, { key: 'sla_label', label: 'SLA' }] : []),
    { key: 'status', label: 'Statut' },
    { key: 'created_at', label: 'Créée le', date: true },
    { key: 'response', label: 'Dernière réponse' },
  ];

  const requestActions = (row: RequestRow) => <div className="inline-actions">
    {canManageQueue ? (nextStatuses[row.status] || []).map((next) => <button
      key={next}
      className={`btn tiny ${next === 'REJECTED' ? 'danger' : next === 'APPROVED' ? 'primary' : ''}`}
      disabled={review.isPending}
      onClick={() => review.mutate({ id: row.id, next })}
    >{t(({ IN_REVIEW: 'En cours', APPROVED: 'Approuver', REJECTED: 'Rejeter', COMPLETED: 'Terminer' } as Record<string, string>)[next])}</button>) : null}
  </div>;

  return <>
    <PageHead eyebrow="SERVICE CLIENT" title={t('Demandes & réclamations')} desc={t('Demandes de chéquier, carte, clôture de compte et suivi des réclamations.')} />
    {canManageQueue && <Panel className="support-performance-panel">
      <PanelHead title={t('Performance du support')} action={<div className="inline-actions">
        <label className="support-period-label">{t('Période')}
          <select value={performanceDays} onChange={(event) => setPerformanceDays(Number(event.target.value))}>
            <option value={7}>{t('7 derniers jours')}</option><option value={30}>{t('30 derniers jours')}</option><option value={90}>{t('90 derniers jours')}</option>
          </select>
        </label>
        {user.role === 'ADMIN' && <label className="support-period-label">{t('Agence')}
          <select value={performanceBranch} onChange={(event) => setPerformanceBranch(event.target.value)}>
            <option value="">{t('Toutes les agences')}</option>
            {(performance.data?.branches || []).map((branch: any) => <option key={branch.id} value={String(branch.id)}>{branch.code} · {branch.name}</option>)}
          </select>
        </label>}
      </div>} />
      <div className="support-performance-kpis">
        <div><small>{t('Demandes suivies')}</small><b>{performance.data?.totals?.total ?? '—'}</b></div>
        <div><small>{t('Demandes actives')}</small><b>{performance.data?.totals?.open ?? '—'}</b></div>
        <div><small>{t('Demandes non attribuées')}</small><b>{performance.data?.totals?.unassigned_open ?? '—'}</b></div>
        <div><small>{t('Respect SLA première réponse')}</small><b>{performance.data?.totals?.first_response_sla_percent == null ? '—' : `${performance.data.totals.first_response_sla_percent}%`}</b></div>
        <div className="warning"><small>{t('Réponses en retard')}</small><b>{performance.data?.totals?.first_response_overdue ?? '—'}</b></div>
        <div><small>{t('Respect SLA résolution')}</small><b>{performance.data?.totals?.resolution_sla_percent == null ? '—' : `${performance.data.totals.resolution_sla_percent}%`}</b></div>
        <div className="danger"><small>{t('Résolutions en retard')}</small><b>{performance.data?.totals?.resolution_overdue ?? '—'}</b></div>
      </div>
      {user.role === 'ADMIN' && <>
        <h4 className="support-subheading">{t('Performance par agence')}</h4>
        <Table rows={performance.data?.branch_summary || []} columns={[
          {key:'branch_code',label:'Code agence'}, {key:'branch_name',label:'Agence'},
          {key:'total',label:'Demandes'}, {key:'open',label:'Actives'},
          {key:'unassigned_open',label:'Non attribuées'},
          {key:'first_response_sla_percent',label:'SLA première réponse',render:(value:any)=>value == null ? '—' : `${value}%`},
          {key:'first_response_overdue',label:'Réponses en retard'},
          {key:'resolution_sla_percent',label:'SLA résolution',render:(value:any)=>value == null ? '—' : `${value}%`},
          {key:'resolution_overdue',label:'Résolutions en retard'},
        ]} label="Performance par agence" />
      </>}
      <h4 className="support-subheading">{t('Charge et performance des collaborateurs')}</h4>
      <Table rows={performance.data?.agents || []} columns={[
        {key:'username',label:'Collaborateur'}, {key:'role',label:'Rôle'},
        ...(user.role === 'ADMIN' ? [{key:'branch_code',label:'Agence'}] : []),
        {key:'active',label:'Compte actif',render:(value:boolean)=>value ? t('Oui') : t('Non')},
        {key:'open',label:'Demandes actives'}, {key:'completed',label:'Terminées'},
        {key:'first_response_overdue',label:'Premières réponses en retard'},
        {key:'resolution_overdue',label:'Résolutions en retard'},
        {key:'avg_first_response_minutes',label:'Temps moyen de réponse',render:(value:any)=>value == null ? '—' : `${Math.round(value)} min`},
        {key:'first_response_sla_percent',label:'SLA réponse',render:(value:any)=>value == null ? '—' : `${value}%`},
      ]} label="Charge et performance des collaborateurs" />
      <ErrorBox error={performance.error} />
      <p className="muted note-text">{t('Les indicateurs de performance sont des agrégats opérationnels. Les périodes et pourcentages ne remplacent pas les objectifs contractuels de service.')}</p>
    </Panel>}
    {isSupportStaff && <div className="support-metrics" aria-label={t('Indicateurs du support')}>
      <div><small>{t('Demandes ouvertes')}</small><b>{summary.data?.open ?? '—'}</b></div>
      <div><small>{t('Attribuées à moi')}</small><b>{summary.data?.assigned_to_me ?? '—'}</b></div>
      <div><small>{t('Non attribuées')}</small><b>{summary.data?.unassigned ?? '—'}</b></div>
      <div className="warning"><small>{t('Réponses en retard')}</small><b>{summary.data?.first_response_overdue ?? '—'}</b></div>
      <div className="danger"><small>{t('Résolutions en retard')}</small><b>{summary.data?.resolution_overdue ?? '—'}</b></div>
    </div>}
    {isCustomer && <Panel className="form-panel">
      <PanelHead title={t('Créer une demande')} />
      <form className="stack-form narrow" onSubmit={(event) => { event.preventDefault(); create.mutate(); }}>
        <label>{t('Type')}<select value={type} onChange={(event) => {
          const value = event.target.value;
          setType(value);
          setSubject(({ CARD: 'Demande de carte bancaire', CHEQUE_BOOK: 'Demande de chéquier', ACCOUNT_CLOSURE: 'Demande de clôture de compte', COMPLAINT: 'Réclamation', OTHER: 'Autre demande' } as Record<string, string>)[value]);
          setClosureAccount(null);
        }}>
          <option value="CARD">{t('Carte bancaire')}</option><option value="CHEQUE_BOOK">{t('Chéquier')}</option><option value="ACCOUNT_CLOSURE">{t('Clôture de compte')}</option><option value="COMPLAINT">{t('Réclamation')}</option><option value="OTHER">{t('Autre')}</option>
        </select></label>
        {type === 'ACCOUNT_CLOSURE' && <RemoteSearchSelect label={t('Compte à clôturer')} endpoint="/api/accounts" queryParams={{ status: 'ACTIVE' }} value={closureAccount?.id ?? null} selectedOption={closureAccount} onChange={setClosureAccount} getOptionLabel={option => `${option.account_number} · ${option.currency}`} getOptionDescription={option => `${money(option.balance, option.currency)} · ${option.first_name || ''} ${option.last_name || ''}`.trim()} placeholder={t('Rechercher un compte à clôturer…')} required />}
        <label>{t('Objet')}<input required minLength={3} maxLength={120} value={subject} onChange={(event) => setSubject(event.target.value)} /></label>
        <label>{t('Détails')}<textarea maxLength={1500} value={description} onChange={(event) => setDescription(event.target.value)} /></label>
        <ErrorBox error={create.error} />
        <button className="btn primary" disabled={create.isPending || subject.trim().length < 3 || (type === 'ACCOUNT_CLOSURE' && !closureAccount)}>{t('Envoyer la demande')}</button>
      </form>
    </Panel>}

    <Panel>
      <PanelHead title={isCustomer ? t('Mes demandes') : t('Demandes des clients')} action={<div className="inline-actions">
        <input aria-label={t('Rechercher une demande')} placeholder={t('Référence, client ou objet…')} value={search} onChange={(event) => setSearch(event.target.value)} />
        <select aria-label={t('Filtrer par statut')} value={status} onChange={(event) => setStatus(event.target.value)}>
          <option value="ALL">{t('Tous les statuts')}</option><option value="OPEN">OPEN</option><option value="IN_REVIEW">IN_REVIEW</option><option value="APPROVED">APPROVED</option><option value="REJECTED">REJECTED</option><option value="COMPLETED">COMPLETED</option>
        </select>
        {isSupportStaff && user.role !== 'ADMIN' && <button type="button" className={`btn tiny ${mineOnly ? 'primary' : ''}`} aria-pressed={mineOnly} onClick={() => setMineOnly((value) => !value)}>{t('Attribuées à moi')}</button>}
        <select aria-label={t('Filtrer par priorité')} value={priorityFilter} onChange={(event) => setPriorityFilter(event.target.value)}>
          <option value="ALL">{t('Toutes les priorités')}</option><option value="URGENT">{t('Urgente')}</option><option value="HIGH">{t('Haute')}</option><option value="NORMAL">{t('Normale')}</option><option value="LOW">{t('Basse')}</option>
        </select>
      </div>} />
      <Table rows={rows} columns={columns} actions={(row: RequestRow) => <div className="support-row-actions">
        {canManageQueue && <div className="support-selects">
          <label>{t('Priorité')}<select aria-label={`${t('Priorité')} ${row.reference}`} value={row.priority || 'NORMAL'} disabled={assignment.isPending || ['REJECTED','COMPLETED'].includes(row.status)} onChange={(event) => assignment.mutate({id: row.id, change: {priority: event.target.value}})}>
            <option value="URGENT">{t('Urgente')}</option><option value="HIGH">{t('Haute')}</option><option value="NORMAL">{t('Normale')}</option><option value="LOW">{t('Basse')}</option>
          </select></label>
          <label>{t('Attribuer à')}<select aria-label={`${t('Attribuer à')} ${row.reference}`} value={row.assigned_to ? String(row.assigned_to) : ''} disabled={assignment.isPending || ['REJECTED','COMPLETED'].includes(row.status)} onChange={(event) => assignment.mutate({id: row.id, change: event.target.value ? {assigned_to_id: Number(event.target.value)} : {clear_assignment: true}})}>
            <option value="">{t('Non attribuée')}</option>{(agents.data?.items || []).map((agent: any) => <option key={agent.id} value={String(agent.id)}>{agent.username} · {agent.role}</option>)}
          </select></label>
        </div>}
        <div>{canManageQueue && !row.assigned_to && !['REJECTED','COMPLETED'].includes(row.status) && <button className="btn tiny" disabled={autoAssign.isPending} onClick={() => autoAssign.mutate(row.id)}>{t('Attribuer automatiquement')}</button>}{selectedId === row.id ? <button className="btn tiny" onClick={() => setSelectedId(null)}>{t('Fermer la conversation')}</button> : <button className="btn tiny" onClick={() => { setSelectedId(row.id); setMessage(''); }}>{t('Conversation')}</button>}{requestActions(row)}</div>
      </div>} />
      <ErrorBox error={q.error || review.error || assignment.error || autoAssign.error || summary.error || agents.error || (selectedId !== null ? messages.error || timeline.error : null)} />
      <p className="muted note-text">{t('Les responsables consultent uniquement les demandes de leur agence. Les conversations et les changements de statut sont consignés dans le journal d’audit.')}</p>
    </Panel>

    {selected && <Panel className="form-panel">
      <PanelHead title={`${t('Conversation sécurisée')} · ${selected.reference}`} />
      {!isCustomer && <div className="support-ticket-meta">
        <span>{t('Priorité')}: <b>{t(({URGENT:'Urgente',HIGH:'Haute',NORMAL:'Normale',LOW:'Basse'} as Record<string,string>)[selected.priority] || selected.priority)}</b></span>
        <span>{t('Attribuée à')}: <b>{selected.assigned_username || t('Non attribuée')}</b></span>
        {selected.first_response_overdue && <b className="sla-overdue">{t('Première réponse en retard')}</b>}
        {selected.resolution_overdue && <b className="sla-overdue">{t('Délai de résolution dépassé')}</b>}
      </div>}
      <div className="request-thread">
        {(messages.data?.items?.length ?? 0) === 0 ? <div className="thread-message customer"><b>{t('Demande initiale')}</b><p>{selected.description || selected.subject}</p></div> : null}
        {(messages.data?.items || []).map((item: RequestMessage) => <div className={`thread-message ${item.role === 'CUSTOMER' ? 'customer' : 'staff'}`} key={item.id}>
          <b>{item.role === 'CUSTOMER' ? t('Client') : t('Équipe bancaire')} · {item.username}</b>
          <small>{item.created_at ? new Date(item.created_at).toLocaleString() : ''}</small>
          <p>{item.message}</p>
        </div>)}
      </div>
      <div className="support-timeline"><b>{t('Historique du dossier')}</b>{(timeline.data?.items || []).map((event: any) => <div key={event.id}><span>{t(eventLabels[event.event_type] || event.event_type)}</span><small>{event.username || t('Système')} · {event.created_at ? new Date(event.created_at).toLocaleString() : ''}</small></div>)}</div>
      {['REJECTED', 'COMPLETED'].includes(selected.status) ? <p className="muted">{t('Cette conversation est clôturée.')}</p> : <form className="stack-form" onSubmit={(event) => { event.preventDefault(); reply.mutate(); }}>
        <label>{t('Écrire une réponse sécurisée')}<textarea value={message} maxLength={2000} onChange={(event) => setMessage(event.target.value)} required /></label>
        <ErrorBox error={reply.error} />
        <button className="btn primary" disabled={reply.isPending || !message.trim()}>{t('Envoyer le message')}</button>
      </form>}
    </Panel>}
  </>;
}
