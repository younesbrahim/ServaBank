import { t } from '../i18n';
import {
  useMutation,
  useQueryClient,
  api,
  stamp,
  useData,
  PageHead,
  Panel,
  Empty,
  Bell,
  Check
} from '../screen-kit';


export default function Notifications() { const q = useData<any>('notifications', '/api/notifications', true, undefined, 5000); const qc = useQueryClient(); const read = useMutation({ mutationFn: (id: number) => api.patch(`/api/notifications/${id}/read`), onSuccess: () => qc.invalidateQueries({ queryKey: ['notifications'] }) }); const readAll = useMutation({ mutationFn: () => api.post('/api/notifications/read-all'), onSuccess: () => qc.invalidateQueries({ queryKey: ['notifications'] }) }); return <><PageHead eyebrow="CENTRE DE MESSAGES" title={t("Notifications")} desc="Alertes détaillées liées à vos opérations, demandes et événements de sécurité." action={<button className="btn" onClick={() => readAll.mutate()}><Check size={15} /> {t("Tout marquer lu")}</button>} /><Panel>{(q.data?.items || []).length ? (q.data.items.map((n: any) => <div className={`notification-row ${n.read_at ? 'read' : ''}`} key={n.id}><span className="notif-icon"><Bell size={17} /></span><div className="notif-body"><b>{n.title}</b><p>{n.message}</p><small>{n.category} {t("·")} {stamp(n.created_at)}</small></div>{!n.read_at && <button className="btn tiny" onClick={() => read.mutate(n.id)}>{t("Marquer lu")}</button>}</div>)) : <Empty text="Aucune notification." />}</Panel></> ;}
