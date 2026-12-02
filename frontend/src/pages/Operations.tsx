import { t } from '../i18n';
import {
  useState,
  useMutation,
  api,
  createIdempotencyKey,
  money,
  errorText,
  useData,
  RemoteSearchSelect,
  PageHead,
  Panel,
  PanelHead,
  ErrorBox,
  HealthRow,
  ArrowDownLeft,
  ArrowLeftRight,
  ArrowUpRight,
  CheckCircle2,
  Printer,
  Shield
} from '../screen-kit';


export default function Operations() {
  const [kind, setKind] = useState<'deposit' | 'withdraw' | 'transfer'>('deposit');
  const [sourceAccount, setSourceAccount] = useState<any | null>(null);
  const [destinationAccount, setDestinationAccount] = useState<any | null>(null);
  const [amount, setAmount] = useState(''); const [description, setDescription] = useState('');
  const [receipt, setReceipt] = useState<number | null>(null); const [receiptError, setReceiptError] = useState('');
  const run = useMutation({ mutationFn: async () => { const payload = { source_account_id: Number(sourceAccount?.id), destination_account_id: kind === 'transfer' ? Number(destinationAccount?.id) : null, amount, description, idempotency_key: createIdempotencyKey() }; return (await api.post(`/api/operations/${kind}`, payload)).data ;}, onSuccess: (r) => { setReceipt(r.id || null); setReceiptError(''); setAmount(''); setSourceAccount(null); setDestinationAccount(null); } });
  const printReceipt = async () => { if (!receipt) return; const popup = window.open('about:blank', '_blank'); if (!popup) { setReceiptError('Autorisez les fenêtres contextuelles pour ouvrir le reçu.'); return; } try { const res = await api.get(`/api/transactions/${receipt}/receipt`, { responseType: 'blob' }); const url = URL.createObjectURL(new Blob([res.data], { type: 'text/html' })); popup.location.href = url; window.setTimeout(() => URL.revokeObjectURL(url), 60000); } catch (error) { popup.close(); setReceiptError(errorText(error)); } };
  return <><PageHead eyebrow="MOUVEMENTS FINANCIERS" title={t("Nouvelle opération")} desc="Dépôt, retrait et virement avec devise du compte, contrôles de solde et idempotence." />
    <div className="operation-layout"><Panel><div className="tabs">{[['deposit', 'Dépôt', ArrowDownLeft], ['withdraw', 'Retrait', ArrowUpRight], ['transfer', 'Virement', ArrowLeftRight]].map(([v, l, I]: any) => <button type="button" className={kind === v ? t("active") : t("")} key={v} onClick={() => { setKind(v); setDestinationAccount(null); run.reset() ;}}><I size={16} />{l}</button>)}</div>
      <form className="stack-form" onSubmit={e => { e.preventDefault(); run.mutate() ;}}>
        <RemoteSearchSelect label={kind === 'deposit' ? t("Compte à créditer") : t("Compte source")} endpoint="/api/accounts" queryParams={{ status: 'ACTIVE' }} value={sourceAccount?.id ?? null} selectedOption={sourceAccount} onChange={option => { setSourceAccount(option); setDestinationAccount(null); run.reset(); }} getOptionLabel={option => `${option.account_number} · ${option.first_name || ''} ${option.last_name || ''}`.trim()} getOptionDescription={option => `${money(option.balance, option.currency)} · ${option.currency} · ${option.status}`} required />
        {kind === 'transfer' && <RemoteSearchSelect label={t("Compte destination")} endpoint="/api/accounts" queryParams={{ status: 'ACTIVE', currency: sourceAccount?.currency }} value={destinationAccount?.id ?? null} selectedOption={destinationAccount} onChange={setDestinationAccount} getOptionLabel={option => `${option.account_number} · ${option.first_name || ''} ${option.last_name || ''}`.trim()} getOptionDescription={option => `${money(option.balance, option.currency)} · ${option.currency}`} excludeIds={sourceAccount ? [sourceAccount.id] : []} required />}
        <label>{t("Montant")} {sourceAccount ? `(${sourceAccount.currency})` : t("")}<input type="number" min="0.01" step="0.01" required value={amount} onChange={e => setAmount(e.target.value)} placeholder={t("0.00")} /></label>
        <label>{t("Description")}<textarea value={description} onChange={e => setDescription(e.target.value)} maxLength={200} placeholder={t("Motif de l’opération…")} /></label>
        {kind === 'transfer' && <div className="notice"><Shield size={16} /> {t("Les virements sont autorisés uniquement entre comptes de même devise. La conversion entre devises nécessite un workflow de change séparé qui n’est pas activé.")}</div>}
        <ErrorBox error={run.error} /><button className="btn primary" disabled={run.isPending || !sourceAccount || (kind === 'transfer' && !destinationAccount)}>{run.isPending ? t("Traitement…") : kind === 'deposit' ? 'Enregistrer le dépôt' : kind === 'withdraw' ? 'Enregistrer le retrait' : 'Effectuer le virement'}</button>
      </form>
      {run.isSuccess && <div className="notice success"><CheckCircle2 size={17} /><div><b>{t("Opération enregistrée")}</b><small>{t("Référence :")} {run.data?.reference} {t("·")} {run.data?.message}</small>{receipt && <button className="link-button" onClick={() => void printReceipt()}><Printer size={14} /> {t("Imprimer le reçu")}</button>}{receiptError && <small className="error">{receiptError}</small>}</div></div>}
    </Panel><Panel><PanelHead title={t("Règles de traitement")} /><HealthRow label="Catalogue de devises" value="Catalogue administré" /><HealthRow label="Précision" value="Centimes (2 décimales)" /><HealthRow label="Idempotence" value="Clé unique par requête" /><HealthRow label="Comptabilité" value="Écritures équilibrées par devise" /><HealthRow label="Virements importants" value="Validation Maker–Checker" /><div className="notice"><Shield size={17} /> {t("Le serveur vérifie le rôle, l’agence, la devise, le statut du compte et le solde avant de valider l’écriture.")}</div></Panel></div>
  </>;
}
