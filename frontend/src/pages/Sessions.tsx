import { useMutation, useQueryClient } from '@tanstack/react-query';
import { api, useData, PageHead, Panel, PanelHead, ErrorBox, Loading } from '../screen-kit';
import { t } from '../i18n';
import { Monitor, Smartphone, ShieldCheck, LogOut, RefreshCw } from '../components/icons';

function deviceLabel(agent: string) {
  const value = String(agent || '').toLowerCase();
  const platform = value.includes('android') ? 'Android' : value.includes('iphone') || value.includes('ipad') ? 'iOS' : value.includes('windows') ? 'Windows' : value.includes('mac os') ? 'macOS' : value.includes('linux') ? 'Linux' : t('Appareil inconnu');
  const browser = value.includes('edg/') ? 'Edge' : value.includes('firefox/') ? 'Firefox' : value.includes('chrome/') ? 'Chrome' : value.includes('safari/') ? 'Safari' : t('Navigateur');
  return `${platform} · ${browser}`;
}

export default function Sessions() {
  const qc = useQueryClient();
  const sessions = useData<any>('auth-sessions', '/api/auth/sessions');
  const revoke = useMutation({ mutationFn: (id: number) => api.delete(`/api/auth/sessions/${id}`), onSuccess: () => qc.invalidateQueries({ queryKey: ['auth-sessions'] }) });
  const revokeOthers = useMutation({ mutationFn: () => api.delete('/api/auth/sessions'), onSuccess: () => qc.invalidateQueries({ queryKey: ['auth-sessions'] }) });
  const items = sessions.data?.items || [];
  return <>
    <PageHead eyebrow={t("SÉCURITÉ DU COMPTE")} title={t("Sessions & appareils")} desc={t("Consultez les connexions actives et révoquez immédiatement les sessions que vous ne reconnaissez pas.")} action={<button className="btn" onClick={() => sessions.refetch()}><RefreshCw size={14}/> {t("Actualiser")}</button>} />
    <div className="session-security-banner"><ShieldCheck size={22}/><div><b>{t("Contrôle de vos sessions")}</b><span>{t("Cette liste concerne uniquement votre compte. La révocation invalide la session côté serveur.")}</span></div></div>
    <Panel><PanelHead eyebrow={t("SESSIONS ACTIVES")} title={`${items.length} ${t("Sessions actives")}`} action={<button className="btn danger" disabled={!items.some((s:any)=>!s.current)} onClick={()=>revokeOthers.mutate()}><LogOut size={14}/> {t("Fermer les autres sessions")}</button>} />
      {sessions.isLoading ? <Loading/> : items.length ? <div className="session-list">{items.map((s:any)=><article className="session-row" key={s.id}><span className="session-device-icon">{/Android|iPhone|iPad/i.test(s.user_agent||'')?<Smartphone size={20}/>:<Monitor size={20}/>}</span><div className="session-device-copy"><b>{deviceLabel(s.user_agent)}</b><span>{t('IP')}: {s.client_ip || t('Non disponible')}</span><small>{t('Créée')}: {s.created_at} · {t('Dernière activité')}: {s.last_seen_at}</small></div><div className="session-row-actions">{s.current && <span className="session-current">{t("Session actuelle")}</span>}{!s.current && <button className="btn tiny danger" onClick={()=>revoke.mutate(s.id)} disabled={revoke.isPending}>{t("Révoquer la session")}</button>}</div></article>)}</div> : <div className="empty">{t("Aucune session active supplémentaire.")}</div>}
      <ErrorBox error={sessions.error}/><ErrorBox error={revoke.error}/><ErrorBox error={revokeOthers.error}/>
      <p className="muted session-note">{t("L’adresse IP et le User-Agent sont des métadonnées de connexion et peuvent être approximatifs selon votre réseau ou proxy.")}</p>
    </Panel>
  </>;
}
