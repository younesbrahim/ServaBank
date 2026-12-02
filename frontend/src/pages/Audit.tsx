import { t } from '../i18n';
import {
  useData,
  PageHead,
  Panel,
  PanelHead,
  Table,
  ErrorBox
} from '../screen-kit';


export default function Audit() { const q = useData<any>('audit', '/api/audit'); return <><PageHead eyebrow="TRAÇABILITÉ" title={t("Journal d’audit")} desc="Historique des actions métier et administratives avec filtrage serveur." /><Panel><PanelHead title={t("Événements enregistrés")} /><Table rows={q.data?.items || []} columns={[{ key: 'action', label: 'Action' }, { key: 'entity_type', label: 'Entité' }, { key: 'entity_id', label: 'ID' }, { key: 'username', label: 'Utilisateur' }, { key: 'details', label: 'Détails' }, { key: 'created_at', label: 'Date', date: true }]} /><ErrorBox error={q.error} /></Panel></> ;}
