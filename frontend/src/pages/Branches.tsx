import { useLocation } from 'react-router-dom';
import { useEffect, useMemo, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { t } from '../i18n';
import {
  api, useData, PageHead, Panel, PanelHead, Table, ErrorBox, Plus, Search, UserPlus, RemoteSearchSelect,
} from '../screen-kit';

type Branch = { id: number; code: string; name: string; address?: string; active: number | boolean; active_staff_count?: number };
type Staff = { id: number; username: string; role: 'ADMIN' | 'MANAGER' | 'TELLER'; active: number | boolean; branch_id: number | null; branch_name?: string; branch_code?: string };

export default function Branches() {
  const location = useLocation();
  const [branchSearch, setBranchSearch] = useState('');
  const [staffSearch, setStaffSearch] = useState('');
  const [debouncedBranchSearch, setDebouncedBranchSearch] = useState('');
  const [debouncedStaffSearch, setDebouncedStaffSearch] = useState('');
  const [staffRole, setStaffRole] = useState('ALL');
  const [staffStatus, setStaffStatus] = useState('ALL');
  const [branchStatus, setBranchStatus] = useState('ALL');
  const [staffBranch, setStaffBranch] = useState<any | null>(null);
  useEffect(() => { const state = location.state as any; const term = state?.globalSearchQuery; if (typeof term === 'string' && term.trim()) { if (state?.globalSearchKind === 'staff') setStaffSearch(term.trim()); else setBranchSearch(term.trim()); } }, [location.key]);
  const branches = useData<Branch[]>('branches', '/api/branches', true, { q: debouncedBranchSearch, status: branchStatus, limit: 100 });
  const users = useData<Staff[]>('users', '/api/users', true, { q: debouncedStaffSearch, role: staffRole, status: staffStatus, branch_id: staffBranch?.id ? Number(staffBranch.id) : undefined, limit: 100 });
  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedBranchSearch(branchSearch.trim()), 250);
    return () => window.clearTimeout(timer);
  }, [branchSearch]);
  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedStaffSearch(staffSearch.trim()), 250);
    return () => window.clearTimeout(timer);
  }, [staffSearch]);
  const [showBranch, setShowBranch] = useState(false);
  const [showUser, setShowUser] = useState(false);
  const [branch, setBranch] = useState({ code: '', name: '', address: '' });
  const [person, setPerson] = useState({ username: '', password: '', role: 'TELLER' });
  const [personBranch, setPersonBranch] = useState<any | null>(null);
  const [reassignTarget, setReassignTarget] = useState<Staff | null>(null);
  const [reassignBranch, setReassignBranch] = useState<any | null>(null);
  const qc = useQueryClient();
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ['branches'] });
    qc.invalidateQueries({ queryKey: ['users'] });
  };

  const visibleBranches = useMemo(() => [...(branches.data || [])]
    .sort((a, b) => a.name.localeCompare(b.name)), [branches.data]);
  const visibleStaff = useMemo(() => [...(users.data || [])]
    .sort((a, b) => (a.branch_name || '').localeCompare(b.branch_name || '') || a.role.localeCompare(b.role) || a.username.localeCompare(b.username)),
  [users.data]);

  const createBranch = useMutation({
    mutationFn: () => api.post('/api/branches', { code: branch.code.trim().toUpperCase(), name: branch.name.trim(), address: branch.address.trim() }),
    onSuccess: () => { setShowBranch(false); setBranch({ code: '', name: '', address: '' }); refresh(); },
  });
  const createUser = useMutation({
    mutationFn: () => api.post('/api/users', { ...person, username: person.username.trim(), branch_id: Number(personBranch?.id) }),
    onSuccess: () => { setShowUser(false); setPerson({ username: '', password: '', role: 'TELLER' }); setPersonBranch(null); refresh(); },
  });
  const branchStatusMutation = useMutation({
    mutationFn: (row: Branch) => api.patch(`/api/branches/${row.id}/status`, null, { params: { active: !Boolean(row.active) } }),
    onSuccess: refresh,
  });
  const userStatus = useMutation({
    mutationFn: (row: Staff) => api.patch(`/api/users/${row.id}/status`, null, { params: { active: !Boolean(row.active) } }),
    onSuccess: refresh,
  });
  const reassign = useMutation({
    mutationFn: (value: { id: number; branch_id: number }) => api.patch(`/api/users/${value.id}/branch`, null, { params: { branch_id: value.branch_id } }),
    onSuccess: () => { setReassignTarget(null); setReassignBranch(null); refresh(); },
  });

  const columns = [
    { key: 'code', label: 'Code' },
    { key: 'name', label: 'Nom' },
    { key: 'address', label: 'Adresse', render: (value: string) => value || '—' },
    { key: 'staff_count', label: 'Personnel actif', render: (_: unknown, row: Branch) => row.active_staff_count ?? 0 },
    { key: 'active', label: 'Statut', render: (value: number | boolean) => <span className={`tag ${value ? 'success' : 'high'}`}>{value ? t('Active') : t('Inactive')}</span> },
  ];

  return <>
    <PageHead eyebrow="ADMINISTRATION" title={t('Agences & personnel')} desc={t('Organisez les agences, affectez les employés et suivez les statuts depuis un espace centralisé.')} />
    <div className="branch-workspace-grid">
      <Panel className="branch-workspace-panel">
        <PanelHead title={t('Agences')} action={<button className="btn primary" type="button" onClick={() => setShowBranch(value => !value)}><Plus size={15}/>{t('Nouvelle agence')}</button>} />
        <div className="branch-toolbar">
          <div className="search-box"><Search size={15}/><input aria-label={t('Rechercher une agence')} placeholder={t('Code, nom ou adresse…')} value={branchSearch} onChange={event => setBranchSearch(event.target.value)}/></div>
          <select aria-label={t('Statut des agences')} value={branchStatus} onChange={event => setBranchStatus(event.target.value)}><option value="ALL">{t('Tous les statuts')}</option><option value="ACTIVE">{t('Actives')}</option><option value="INACTIVE">{t('Inactives')}</option></select>
          <span className="soft-chip">{visibleBranches.length} {t('Agences')}</span>
        </div>
        {showBranch && <form className="branch-create-form" onSubmit={event => { event.preventDefault(); createBranch.mutate(); }}>
          <div className="form-grid"><label>{t('Code agence')}<input required maxLength={12} value={branch.code} onChange={event => setBranch(value => ({ ...value, code: event.target.value.toUpperCase().replace(/[^A-Z0-9_-]/g, '') }))}/></label><label>{t('Nom de l’agence')}<input required maxLength={100} value={branch.name} onChange={event => setBranch(value => ({ ...value, name: event.target.value }))}/></label><label>{t('Adresse')}<input maxLength={200} value={branch.address} onChange={event => setBranch(value => ({ ...value, address: event.target.value }))}/></label></div>
          <div className="form-actions"><button className="btn primary" disabled={createBranch.isPending || !branch.code.trim() || !branch.name.trim()}>{t('Créer l’agence')}</button><button type="button" className="btn" onClick={() => setShowBranch(false)}>{t('Annuler')}</button></div>
          <ErrorBox error={createBranch.error}/>
        </form>}
        {branches.isLoading ? <div className="loading">{t('Chargement des agences…')}</div> : <Table rows={visibleBranches} columns={columns} label="Liste des agences" actions={(row: Branch) => <button className={`btn tiny ${row.active ? 'danger' : ''}`} disabled={branchStatusMutation.isPending} onClick={() => branchStatusMutation.mutate(row)}>{row.active ? t('Désactiver') : t('Activer')}</button>}/>}
        <ErrorBox error={branches.error}/><ErrorBox error={branchStatusMutation.error}/>{branches.data?.length === 100 && <small className="muted">{t('Les 100 premières agences sont affichées. Affinez la recherche.')}</small>}
      </Panel>

      <Panel className="branch-workspace-panel">
        <PanelHead title={t('Personnel')} action={<button className="btn primary" type="button" onClick={() => setShowUser(value => !value)}><UserPlus size={15}/>{t('Nouvel employé')}</button>} />
        <div className="branch-toolbar staff-toolbar">
          <div className="search-box"><Search size={15}/><input aria-label={t('Rechercher un employé')} placeholder={t('Identifiant ou agence…')} value={staffSearch} onChange={event => setStaffSearch(event.target.value)}/></div>
          <select aria-label={t('Filtrer par rôle')} value={staffRole} onChange={event => setStaffRole(event.target.value)}><option value="ALL">{t('Tous les rôles')}</option><option value="MANAGER">Manager</option><option value="TELLER">Teller</option><option value="ADMIN">Admin</option></select>
          <select aria-label={t('Filtrer le personnel par statut')} value={staffStatus} onChange={event => setStaffStatus(event.target.value)}><option value="ALL">{t('Tous les statuts')}</option><option value="ACTIVE">{t('Actifs')}</option><option value="INACTIVE">{t('Inactifs')}</option></select><RemoteSearchSelect label={t('Filtrer par agence')} endpoint="/api/branches" value={staffBranch?.id ?? null} selectedOption={staffBranch} onChange={setStaffBranch} getOptionLabel={option => `${option.code} · ${option.name}`} placeholder={t('Toutes les agences')} />
        </div>
        {showUser && <form className="branch-create-form" onSubmit={event => { event.preventDefault(); createUser.mutate(); }}>
          <div className="form-grid"><label>{t('Identifiant')}<input required minLength={3} maxLength={80} autoComplete="off" value={person.username} onChange={event => setPerson(value => ({ ...value, username: event.target.value }))}/></label><label>{t('Mot de passe initial')}<input type="password" minLength={12} autoComplete="new-password" required value={person.password} onChange={event => setPerson(value => ({ ...value, password: event.target.value }))}/></label><label>{t('Rôle')}<select value={person.role} onChange={event => setPerson(value => ({ ...value, role: event.target.value }))}><option value="MANAGER">Manager</option><option value="TELLER">Teller</option></select></label><RemoteSearchSelect label={t('Agence')} endpoint="/api/branches" queryParams={{ status: 'ACTIVE' }} value={personBranch?.id ?? null} selectedOption={personBranch} onChange={setPersonBranch} getOptionLabel={option => `${option.code} · ${option.name}`} getOptionDescription={option => option.address || `${option.active_staff_count ?? 0} ${t('Personnel actif')}`} placeholder={t('Rechercher une agence…')} required /></div>
          <div className="form-actions"><button className="btn primary" disabled={createUser.isPending || !personBranch}>{t('Créer l’employé')}</button><button className="btn" type="button" onClick={() => { setShowUser(false); setPersonBranch(null); }}>{t('Annuler')}</button></div>
          <ErrorBox error={createUser.error}/>
        </form>}
        {users.isLoading ? <div className="loading">{t('Chargement du personnel…')}</div> : <Table rows={visibleStaff} label="Liste du personnel" columns={[{ key: 'username', label: 'Identifiant' }, { key: 'role', label: 'Rôle', render: (value: string) => value === 'MANAGER' ? t('Manager') : value === 'TELLER' ? t('Teller') : 'Admin' }, { key: 'branch_name', label: 'Agence', render: (value: string) => value || '—' }, { key: 'active', label: 'Statut', render: (value: number | boolean) => <span className={`tag ${value ? 'success' : 'high'}`}>{value ? t('Actif') : t('Inactif')}</span> }]} actions={(row: Staff) => <div className="inline-actions staff-actions"><button className={`btn tiny ${row.active ? 'danger' : ''}`} disabled={userStatus.isPending} onClick={() => userStatus.mutate(row)}>{row.active ? t('Désactiver') : t('Activer')}</button><button type="button" className="btn tiny" onClick={() => { setReassignTarget(row); setReassignBranch(row.branch_id ? { id: row.branch_id, code: row.branch_code || '', name: row.branch_name || '' } : null); }}>{t('Réaffecter…')}</button></div>}/>}
        <ErrorBox error={users.error}/><ErrorBox error={userStatus.error || reassign.error}/>{users.data?.length === 100 && <small className="muted">{t('Les 100 premiers employés sont affichés. Affinez la recherche pour trouver un autre employé.')}</small>}
      </Panel>
    </div>
    {reassignTarget && <Panel className="branch-reassign-panel"><PanelHead title={t('Réaffecter un employé')} action={<button type="button" className="btn tiny" onClick={() => { setReassignTarget(null); setReassignBranch(null); }}>{t('Annuler')}</button>} /><p className="muted">{reassignTarget.username} · {reassignTarget.role}</p><RemoteSearchSelect label={t('Nouvelle agence')} endpoint="/api/branches" queryParams={{ status: 'ACTIVE' }} value={reassignBranch?.id ?? null} selectedOption={reassignBranch} onChange={setReassignBranch} getOptionLabel={option => `${option.code} · ${option.name}`} getOptionDescription={option => option.address || `${option.active_staff_count ?? 0} ${t('Personnel actif')}`} placeholder={t('Rechercher une agence…')} required /><div className="form-actions"><button type="button" className="btn primary" disabled={!reassignBranch || Number(reassignBranch.id) === reassignTarget.branch_id || reassign.isPending} onClick={() => reassign.mutate({ id: reassignTarget.id, branch_id: Number(reassignBranch.id) })}>{reassign.isPending ? t('Enregistrement…') : t('Confirmer la réaffectation')}</button><button type="button" className="btn" onClick={() => { setReassignTarget(null); setReassignBranch(null); }}>{t('Annuler')}</button></div><ErrorBox error={reassign.error}/></Panel>}
  </>;
}
