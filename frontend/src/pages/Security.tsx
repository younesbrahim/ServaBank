import { t } from '../i18n';
import { useState } from 'react';
import {
  Activity,
  AlertTriangle,
  Empty,
  ErrorBox,
  LockKeyhole,
  PageHead,
  Panel,
  PanelHead,
  RefreshCw,
  Shield,
  Stat,
  Table,
  useData,
  useRefresh,
} from '../screen-kit';

export default function Security() {
  const [severity, setSeverity] = useState('');
  const overview = useData<any>('security-overview', '/api/admin/security/overview', true, { hours: 24 });
  const events = useData<any>('security-events', '/api/security/events', true, {
    limit: 100,
    offset: 0,
    severity: severity || undefined,
  });
  const refresh = useRefresh(['security-overview', 'security-events']);
  const metrics = overview.data?.metrics || {};

  return <>
    <PageHead
      eyebrow="GOUVERNANCE & RISQUES"
      title={t("Centre de sécurité")}
      desc="Surveillance des authentifications, des verrouillages temporaires et des événements sensibles. Les alertes sont indicatives et ne bloquent pas automatiquement les adresses IP."
      action={<button className="btn" onClick={refresh} disabled={overview.isFetching || events.isFetching}>
        <RefreshCw size={14} /> {t("Actualiser")}
      </button>}
    />

    <div className="stats-grid">
      <Stat label="Échecs de connexion" value={metrics.failed_logins ?? '—'} sub="Dernières 24 heures" icon={AlertTriangle} tone="orange" />
      <Stat label="Connexions réussies" value={metrics.successful_logins ?? '—'} sub="Dernières 24 heures" icon={Activity} tone="green" />
      <Stat label="Verrouillages actifs" value={metrics.active_lockouts ?? '—'} sub="Paires identifiant / IP" icon={LockKeyhole} tone="purple" />
      <Stat label="Événements critiques" value={metrics.critical_events ?? '—'} sub="Dernières 24 heures" icon={Shield} tone="orange" />
    </div>

    <div className="grid-two">
      <Panel>
        <PanelHead title={t("Alertes à examiner")} eyebrow="ANALYSE INDICATIVE" />
        {overview.data?.alerts?.length ? overview.data.alerts.map((alert: any, index: number) => (
          <div className="notification-row" key={`${alert.code}-${alert.source_ip || index}`}>
            <span className="notif-icon"><AlertTriangle size={17} /></span>
            <div className="notif-body">
              <b>{alert.code}</b>
              <p>{alert.message}</p>
              <small>{alert.source_ip ? `${alert.source_ip} · ` : t("")}{alert.count} {t("·")} {alert.severity}</small>
            </div>
            <span className={`tag ${String(alert.severity).toLowerCase()}`}>{alert.severity}</span>
          </div>
        )) : <Empty text="Aucune alerte correspondant aux seuils actuels." />}
        <ErrorBox error={overview.error} />
        <p className="muted note-text">{t("Les alertes de volume sont des heuristiques basées sur les journaux applicatifs. Elles ne remplacent pas un pare-feu, un IDS ou une analyse réseau.")}</p>
      </Panel>

      <Panel>
        <PanelHead title={t("Sources avec échecs répétés")} eyebrow="SEUIL : 5 ÉCHECS OU PLUS" />
        <Table rows={overview.data?.top_failure_sources || []} columns={[
          { key: 'source_ip', label: 'Adresse IP' },
          { key: 'failed_count', label: 'Échecs' },
          { key: 'distinct_username_count', label: 'Identifiants distincts' },
          { key: 'risk_level', label: 'Niveau', render: (v: string) => <span className={`tag ${v.toLowerCase()}`}>{v}</span> },
        ]} />
        <ErrorBox error={overview.error} />
      </Panel>
    </div>

    <Panel>
      <PanelHead
        title={t("Événements de sécurité")}
        eyebrow="JOURNAL RÉCENT"
        action={<label className="security-filter">{t("Gravité")}
          <select value={severity} onChange={e => setSeverity(e.target.value)} aria-label={t("Filtrer par gravité")}>
            <option value="">{t("Toutes")}</option>
            <option value="INFO">{t("INFO")}</option>
            <option value="WARNING">{t("WARNING")}</option>
            <option value="HIGH">{t("HIGH")}</option>
            <option value="CRITICAL">{t("CRITICAL")}</option>
          </select>
        </label>}
      />
      <Table rows={events.data?.items || []} columns={[
        { key: 'event_type', label: 'Événement' },
        { key: 'severity', label: 'Gravité', render: (v: string) => <span className={`tag ${v.toLowerCase()}`}>{v}</span> },
        { key: 'username', label: 'Utilisateur' },
        { key: 'source_ip', label: 'Adresse IP' },
        { key: 'details', label: 'Détails' },
        { key: 'created_at', label: 'Date', date: true },
      ]} />
      <ErrorBox error={events.error} />
      <p className="muted note-text">{events.data?.total ?? 0} {t("événement(s) correspondant au filtre · affichage limité aux 100 plus récents.")}</p>
    </Panel>
  </>;
}
