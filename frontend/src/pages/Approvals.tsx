import { t } from '../i18n';
import {
  useMutation,
  api,
  money,
  useData,
  useRefresh,
  PageHead,
  Panel,
  PanelHead,
  Table,
  ErrorBox
} from '../screen-kit';


export default function Approvals() { const q = useData<any>('approvals', '/api/approvals'); const refresh = useRefresh(['approvals']); const action = useMutation({ mutationFn: ({ id, kind }: { id: number; kind: string ;}) => api.post(`/api/approvals/${id}/${kind}`), onSuccess: refresh }); return <><PageHead eyebrow="MAKER–CHECKER" title={t("Validations")} desc="Les virements en attente restent sans effet sur les soldes jusqu’à leur approbation." /><Panel><PanelHead title={t("Demandes en attente")} /><Table rows={q.data || []} columns={[{ key: 'reference', label: 'Référence' }, { key: 'requester', label: 'Demandeur' }, { key: 'source_number', label: 'Compte source' }, { key: 'destination_number', label: 'Compte destination' }, { key: 'amount', label: 'Montant', money: true }, { key: 'created_at', label: 'Date', date: true }, { key: 'status', label: 'Statut' }]} actions={(r: any) => <div className="inline-actions"><button className="btn small primary" onClick={() => action.mutate({ id: r.id, kind: 'approve' })}>{t("Approuver")}</button><button className="btn small danger" onClick={() => action.mutate({ id: r.id, kind: 'reject' })}>{t("Rejeter")}</button></div>} /><ErrorBox error={action.error || q.error} /></Panel></> ;}
