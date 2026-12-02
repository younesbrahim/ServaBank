import { t } from '../i18n';
import { readPreference } from '../browser-storage';
import {
  AlertTriangle,
  CheckCircle2,
  Database,
  ErrorBox,
  HardDrive,
  HealthRow,
  Loading,
  PageHead,
  Panel,
  PanelHead,
  RefreshCw,
  ShieldCheck,
  Stat,
  Table,
  useData,
  useRefresh,
} from '../screen-kit';

function formatBytes(value: unknown) {
  const bytes = Number(value);
  if (!Number.isFinite(bytes) || bytes < 0) return '—';
  if (bytes < 1024) return `${bytes} B`;
  const units = ['KB', 'MB', 'GB', 'TB'];
  let amount = bytes / 1024;
  let unit = units[0];
  for (let index = 1; amount >= 1024 && index < units.length; index += 1) {
    amount /= 1024;
    unit = units[index];
  }
  return `${amount.toFixed(1)} ${unit}`;
}

function statusTag(value: string) {
  const kind = ['OK', 'PASSED', 'PASSED_AT_CREATION', 'RESTORE_DRILL_PASSED'].includes(value)
    ? 'success'
    : ['FAILED', 'CRITICAL'].includes(value)
      ? 'danger'
      : ['NOT_RECHECKED', 'RECORDED_NOT_RECHECKED', 'MISSING'].includes(value)
        ? 'info'
        : 'warning';
  return <span className={`tag ${kind}`}>{value || 'UNKNOWN'}</span>;
}

export default function Backups() {
  const query = useData<any>('backup-overview', '/api/admin/backups/overview', true);
  const refresh = useRefresh(['backup-overview']);
  const data = query.data || {};
  const metrics = data.metrics || {};
  const disk = data.disk || {};

  return <>
    <PageHead
      eyebrow="CONTINUITÉ & RÉCUPÉRATION"
      title={t("Sauvegardes et reprise")}
      desc="Inventaire en lecture seule des archives, intégrité, chiffrement, fraîcheur, espace disque et traces de tests de restauration."
      action={<button className="btn" onClick={refresh} disabled={query.isFetching}>
        <RefreshCw size={14} /> {t("Actualiser")}
      </button>}
    />

    {query.isLoading ? <Loading /> : null}
    <ErrorBox error={query.error} />

    <div className="stats-grid">
      <Stat label="Archives détectées" value={metrics.backup_count ?? '—'} sub="SQLite et PostgreSQL" icon={Database} />
      <Stat label="Intégrité vérifiée" value={metrics.verified_count ?? '—'} sub="Vérifications recalculées sur les plus récentes" icon={ShieldCheck} tone="green" />
      <Stat label="Archives en anomalie" value={metrics.failed_count ?? '—'} sub="Sommes de contrôle ou métadonnées incohérentes" icon={AlertTriangle} tone="orange" />
      <Stat label="Tests de restauration réussis" value={metrics.restore_drill_passed_count ?? '—'} sub="Résultat enregistré dans le manifeste" icon={CheckCircle2} tone="purple" />
    </div>

    <div className="grid-two">
      <Panel>
        <PanelHead title={t("État du stockage")} eyebrow="VOLUME DES SAUVEGARDES" />
        <HealthRow label="Espace libre" value={disk.free_bytes == null ? t("—") : formatBytes(disk.free_bytes)} />
        <HealthRow label="Capacité du volume" value={disk.total_bytes == null ? t("—") : formatBytes(disk.total_bytes)} />
        <HealthRow label="Espace libre (%)" value={disk.free_percent == null ? t("—") : `${disk.free_percent}%`} />
        <HealthRow label="Réserve minimale" value={disk.minimum_free_mb == null ? t("—") : `${disk.minimum_free_mb} MB`} />
        <HealthRow label="Dossier configuré" value={data.directory_label || '—'} />
        <div className={`notice ${disk.below_reserve ? 'warning' : 'success'}`}>
          <HardDrive size={17} /> {disk.below_reserve ? t("L’espace libre est inférieur à la réserve configurée.") : t("L’espace disque respecte la réserve configurée.")}
        </div>
      </Panel>

      <Panel>
        <PanelHead title={t("Dernière archive")} eyebrow="SAUVEGARDE LA PLUS RÉCENTE" />
        {data.latest ? <>
          <HealthRow label="Fichier" value={data.latest.filename} />
          <HealthRow label="Moteur" value={String(data.latest.backend || '').toUpperCase()} />
          <HealthRow label="Créée le" value={data.latest.created_at ? new Date(data.latest.created_at).toLocaleString(readPreference('bs_lang', 'fr') === 'en' ? 'en-US' : readPreference('bs_lang', 'fr') === 'ar' ? 'ar-DZ' : 'fr-FR') : t("—")} />
          <HealthRow label="Taille" value={formatBytes(data.latest.size_bytes)} />
          <HealthRow label="Fraîcheur" value={data.latest.age_hours == null ? t("—") : `${data.latest.age_hours} h`} />
          <HealthRow label="Intégrité" value={data.latest.integrity_status || '—'} />
          <HealthRow label="Somme de contrôle" value={data.latest.checksum_status || '—'} />
          <HealthRow label="Chiffrement au repos" value={data.latest.encryption_status || 'NOT_ENCRYPTED'} />
          <HealthRow label="Test de restauration" value={data.latest.restore_drill_status || '—'} />
          {data.latest.restore_drill_reason ? <HealthRow label="Détail du test" value={data.latest.restore_drill_reason} /> : null}
        </> : <div className="empty">{t("Aucune archive connue. Vérifiez le dossier et la tâche de sauvegarde.")}</div>}
      </Panel>
    </div>

    <Panel>
      <PanelHead title={t("Alertes de continuité")} eyebrow="CONTRÔLES AUTOMATIQUES" />
      {data.alerts?.length ? data.alerts.map((alert: any) => (
        <div className="notification-row" key={alert.code}>
          <span className="notif-icon"><AlertTriangle size={17} /></span>
          <div className="notif-body"><b>{alert.code}</b><p>{alert.message}</p></div>
          {statusTag(alert.severity)}
        </div>
      )) : <div className="notice success"><CheckCircle2 size={17} /> {t("Aucune alerte détectée par les contrôles actuels.")}</div>}
    </Panel>

    <Panel>
      <PanelHead title={t("Inventaire des archives")} eyebrow="50 PLUS RÉCENTES AU MAXIMUM" />
      <Table rows={data.backups || []} columns={[
        { key: 'filename', label: 'Archive' },
        { key: 'backend', label: 'Moteur', render: (v: string) => String(v || '—').toUpperCase() },
        { key: 'created_at', label: 'Date', date: true },
        { key: 'size_bytes', label: 'Taille', render: formatBytes },
        { key: 'integrity_status', label: 'Intégrité', render: statusTag },
        { key: 'checksum_status', label: 'SHA-256', render: statusTag },
        { key: 'encryption_status', label: 'Chiffrement', render: statusTag },
        { key: 'restore_drill_status', label: 'Restauration', render: statusTag },
        { key: 'restore_drill_reason', label: 'Détail restauration' },
        { key: 'status', label: 'État', render: statusTag },
      ]} />
      <p className="muted note-text">{t("Les trois archives les plus récentes sont revérifiées à chaque lecture. Les archives plus anciennes affichent l’état enregistré à leur création et leurs métadonnées; elles ne sont pas toutes re-hachées à chaque rafraîchissement.")}</p>
      <p className="muted note-text">{t("Cette page n’exécute aucune sauvegarde, suppression ou restauration. Elle ne modifie ni les archives ni les bases de données.")}</p>
    </Panel>
  </>;
}
