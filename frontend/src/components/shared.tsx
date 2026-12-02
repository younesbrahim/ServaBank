import { useQuery, useQueryClient } from '@tanstack/react-query';
import { api, displayValue, errorText, money, stamp, registerCurrencyCatalog } from '../api';
import { t } from '../i18n';

// Shared query hooks and presentational building blocks used by all role portals.
export function useData<T = any>(key: string, url: string, enabled = true, params?: any, refetchInterval?: number) { return useQuery<T>({ queryKey: [key, params], queryFn: async () => { const data = (await api.get(url, { params })).data; if (key === 'currencies') registerCurrencyCatalog(data); return data; }, enabled, refetchInterval }); }

export function PageHead({ eyebrow, title, desc, action }: any) { return <div className="page-head"><div><span className="eyebrow">{t(eyebrow)}</span><h1>{t(title)}</h1><p>{t(desc)}</p></div>{action}</div> ;}

export function Stat({ label, value, sub, icon: Icon, tone = 'blue' }: any) { return <article className="stat-card"><div className={`stat-icon ${tone}`}><Icon size={18} /></div><span>{t(label)}</span><strong>{displayValue(value)}</strong><small>{t(sub)}</small></article> ;}

export function Panel({ children, className = '' }: any) { return <div className={`panel ${className}`}>{children}</div> ;}

export function PanelHead({ title, eyebrow, action }: any) { return <div className="panel-head"><div>{eyebrow && <span className="eyebrow">{t(eyebrow)}</span>}<h3>{t(title)}</h3></div>{action}</div> ;}

export function Loading() { return <div className="loading" role="status" aria-live="polite" aria-busy="true"><span className="spinner" aria-hidden="true" /> {t("Chargement des données…")}</div> ;}

export function Empty({ text = 'Aucune donnée à afficher.' }: any) { return <div className="empty" role="status" aria-live="polite"><span className="empty-mark" aria-hidden="true">—</span><span>{t(text)}</span></div> ;}

export function Table({ rows = [], columns = [], actions, label = 'Tableau de données' }: any) {
  const safeRows = Array.isArray(rows) ? rows : [];
  const safeColumns = Array.isArray(columns) ? columns : [];
  if (!safeRows.length) return <Empty text={Array.isArray(rows) ? 'Aucune donnée à afficher.' : 'Le serveur a renvoyé un format de données inattendu.'} />;
  return <div className="table-wrap responsive-table" role="region" aria-label={t(label)} tabIndex={0}>
    <table>
      <caption className="sr-only">{t(label)}</caption>
      <thead><tr>{safeColumns.map((c: any) => <th scope="col" key={c.key}>{t(c.label)}</th>)}{actions && <th scope="col">{t("Actions")}</th>}</tr></thead>
      <tbody>{safeRows.map((r: any, i: number) => <tr key={r?.id ?? r?.reference ?? i}>
        {safeColumns.map((c: any) => <td key={c.key} data-label={t(c.label)}>{c.render ? c.render(r?.[c.key], r) : c.money ? money(r?.[c.key], c.currency || r?.currency || 'DZD') : c.date ? stamp(r?.[c.key]) : String(r?.[c.key] ?? '—')}</td>)}
        {actions && <td data-label={t('Actions')}>{actions(r)}</td>}
      </tr>)}</tbody>
    </table>
  </div> ;
}

export function ErrorBox({ error }: any) { return error ? <div className="error">{errorText(error)}</div> : null ;}

export function useRefresh(keys: string[]) { const qc = useQueryClient(); return () => keys.forEach(k => qc.invalidateQueries({ queryKey: [k] })) ;}

export function HealthRow({ label, value }: any) { return <div className="health-row"><span>{t(label)}</span><b>{displayValue(value)}</b></div> ;}
