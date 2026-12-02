import { t } from '../i18n';
import {
  Activity,
  AlertTriangle,
  ChartNoAxesCombined,
  ErrorBox,
  Gauge,
  Loading,
  PageHead,
  Panel,
  PanelHead,
  RefreshCw,
  Stat,
  Table,
  useData,
  useRefresh,
} from '../screen-kit';

function milliseconds(value: unknown) {
  const number = Number(value);
  return Number.isFinite(number) ? `${number.toFixed(1)} ms` : '—';
}

export default function Performance() {
  const query = useData<any>('http-performance', '/api/admin/system/http-performance', true);
  const refresh = useRefresh(['http-performance']);
  const data = query.data || {};
  const duration = data.duration_ms || {};
  const counts = data.status_counts || {};

  return <>
    <PageHead
      eyebrow="OBSERVABILITÉ & DIAGNOSTIC"
      title={t("Performances de l’API")}
      desc="Temps de réponse, distribution des statuts HTTP et routes lentes. Les mesures sont locales au processus API et conservées dans une fenêtre mémoire bornée."
      action={<button className="btn" onClick={refresh} disabled={query.isFetching}>
        <RefreshCw size={14} /> {t("Actualiser")}
      </button>}
    />

    {query.isLoading ? <Loading /> : null}
    <ErrorBox error={query.error} />

    <div className="stats-grid">
      <Stat label="Requêtes mesurées" value={data.sample_count ?? '—'} sub={`Échantillons conservés · capacité ${data.window_capacity ?? '—'}`} icon={Activity} />
      <Stat label="Temps moyen" value={milliseconds(duration.average)} sub="Dans la fenêtre actuelle" icon={Gauge} />
      <Stat label="Latence P95" value={milliseconds(duration.p95)} sub="95 % des réponses sous cette valeur" icon={ChartNoAxesCombined} tone="purple" />
      <Stat label="Requêtes lentes" value={data.slow_requests ?? '—'} sub={`Seuil : ${data.slow_threshold_ms ?? '—'} ms`} icon={AlertTriangle} tone="orange" />
    </div>

    <div className="grid-two">
      <Panel>
        <PanelHead title={t("Distribution des réponses")} eyebrow="STATUTS HTTP · ÉCHANTILLON ACTUEL" />
        <div className="health-row"><span>{t("2xx · Réussies")}</span><b>{counts['2xx'] ?? 0}</b></div>
        <div className="health-row"><span>{t("3xx · Redirections")}</span><b>{counts['3xx'] ?? 0}</b></div>
        <div className="health-row"><span>{t("4xx · Erreurs client")}</span><b>{counts['4xx'] ?? 0}</b></div>
        <div className="health-row"><span>{t("5xx · Erreurs serveur")}</span><b>{counts['5xx'] ?? 0}</b></div>
        <div className="health-row"><span>{t("Autres statuts")}</span><b>{counts.other ?? 0}</b></div>
      </Panel>
      <Panel>
        <PanelHead title={t("Latence globale")} eyebrow="DISTRIBUTION DES DURÉES" />
        <div className="health-row"><span>{t("Médiane · P50")}</span><b>{milliseconds(duration.p50)}</b></div>
        <div className="health-row"><span>{t("Percentile · P95")}</span><b>{milliseconds(duration.p95)}</b></div>
        <div className="health-row"><span>{t("Maximum observé")}</span><b>{milliseconds(duration.max)}</b></div>
        <div className="health-row"><span>{t("Total depuis le démarrage")}</span><b>{data.requests_total_since_start ?? '—'}</b></div>
        <div className="notice">{t("Les durées couvrent le traitement HTTP côté application. Elles ne représentent pas à elles seules le temps d’affichage du navigateur ou la latence réseau.")}</div>
      </Panel>
    </div>

    <Panel>
      <PanelHead title={t("Routes lentes")} eyebrow="ROUTES DÉPASSANT LE SEUIL CONFIGURÉ" />
      <Table rows={data.slow_routes || []} columns={[
        { key: 'method', label: 'Méthode' },
        { key: 'route', label: 'Route API' },
        { key: 'requests', label: 'Requêtes' },
        { key: 'slow_requests', label: 'Lentes', render: (v: number) => <span className="tag warning">{v}</span> },
        { key: 'average_ms', label: 'Moyenne', render: milliseconds },
        { key: 'max_ms', label: 'Maximum', render: milliseconds },
      ]} />
    </Panel>

    <Panel>
      <PanelHead title={t("Portée et confidentialité")} eyebrow="LIMITES DU DIAGNOSTIC" />
      <div className="notice success"><Activity size={17} />{t("Les indicateurs de performance restent en mémoire uniquement; les échantillons les plus anciens sont supprimés automatiquement lorsque la fenêtre est pleine.")}</div>
      <p className="muted note-text">{t("Le système ne conserve ni corps HTTP, ni en-têtes, ni adresse IP, ni chaîne de requête, ni identifiants extraits des URL. Les routes affichées utilisent les modèles FastAPI, par exemple /api/accounts/")}{t("{account_id}")}{t(", et non les identifiants réels.")}</p>
      <p className="muted note-text">{t("Les compteurs sont propres à ce processus. Avec plusieurs workers ou plusieurs machines, chaque processus possède ses propres mesures. Cette page est un outil de diagnostic, pas un système de supervision distribué.")}</p>
    </Panel>
  </>;
}
