import { useState, useMutation, useQueryClient, api, createIdempotencyKey, money, useData, RemoteSearchSelect, PageHead, Panel, PanelHead, Table, ErrorBox, Loading } from '../screen-kit';
import { t } from '../i18n';
import { ArrowLeftRight, ShieldCheck, CircleCheck, ArrowUpRight } from 'lucide-react';

export default function Transfers() {
  const qc = useQueryClient();
  const requests = useData<any[]>('customer-transfer-requests', '/api/customer/transfer-requests', true, undefined, 8000);
  const beneficiaries = useData<any[]>('beneficiaries', '/api/customer/beneficiaries');
  const [verifiedHolder, setVerifiedHolder] = useState('');
  const verify = useMutation({ mutationFn: async () => (await api.post('/api/customer/beneficiaries/verify', { account_number: destination.trim(), nickname: 'Vérification avant virement' })).data, onSuccess: r => { if (r.account_number === destination.trim()) setVerifiedHolder(r.holder_name); } });
  const [sourceAccount, setSourceAccount] = useState<any | null>(null);
  const [destination, setDestination] = useState('');
  const [amount, setAmount] = useState('');
  const [reason, setReason] = useState('');
  const [review, setReview] = useState(false);
  const [totpCode, setTotpCode] = useState('');
  const [requestKey, setRequestKey] = useState('');
  const selected = sourceAccount;
  const limits = useData<any>('customer-transfer-limits', '/api/customer/transfer-limits', true, { currency: selected?.currency || 'DZD' });
  const submit = useMutation({
    mutationFn: async () => (await api.post('/api/customer/transfer-requests', {
      source_account_id: Number(sourceAccount?.id), destination_account_number: destination.trim(), amount,
      description: reason.trim(), idempotency_key: requestKey || createIdempotencyKey(), totp_code: totpCode.trim(),
    })).data,
    onSuccess: () => { setReview(false); setSourceAccount(null); setAmount(''); setDestination(''); setVerifiedHolder(''); setReason(''); setTotpCode(''); setRequestKey(''); qc.invalidateQueries({ queryKey: ['customer-transfer-requests'] }); qc.invalidateQueries({ queryKey: ['notifications'] }); },
  });
  return <>
    <PageHead eyebrow="SEREVA DIGITAL BANKING" title="Virements & bénéficiaires" desc="Préparez un virement, vérifiez les informations puis envoyez-le pour validation sécurisée." />
    <div className="transfer-limit-strip"><div><small>{t('Disponible aujourd’hui')}</small><b>{limits.data ? money(limits.data.daily_remaining, limits.data.currency) : '—'}</b><small>{limits.data ? `${t('sur')} ${money(limits.data.daily_limit, limits.data.currency)}` : ''}</small></div><div><small>{t('Disponible ce mois')}</small><b>{limits.data ? money(limits.data.monthly_remaining, limits.data.currency) : '—'}</b><small>{limits.data ? `${t('sur')} ${money(limits.data.monthly_limit, limits.data.currency)}` : ''}</small></div><div><small>{t('Devise des plafonds')}</small><b>{limits.data?.currency || selected?.currency || 'DZD'}</b></div></div><ErrorBox error={limits.error}/>
    <div className="digital-transfer-layout">
      <Panel className="digital-transfer-form">
        <PanelHead eyebrow="NOUVEAU VIREMENT" title="Préparer un transfert" />
        {!review ? <form className="stack-form" onSubmit={e => { e.preventDefault(); setRequestKey(createIdempotencyKey()); setReview(true); }}>
          <RemoteSearchSelect label={t("Compte à débiter")} endpoint="/api/accounts" queryParams={{ status: 'ACTIVE' }} value={sourceAccount?.id ?? null} selectedOption={sourceAccount} onChange={option => setSourceAccount(option)} getOptionLabel={option => `${option.account_number} · ${option.currency}`} getOptionDescription={option => `${money(option.balance, option.currency)} · ${option.first_name || ''} ${option.last_name || ''}`.trim()} required />
          <label>{t("Bénéficiaire enregistré")}<select value={destination} onChange={e=>{setDestination(e.target.value);setVerifiedHolder(e.target.selectedOptions[0]?.dataset.holder||'');}}><option value="">{t("Saisir un compte à vérifier…")}</option>{(beneficiaries.data||[]).filter((b:any)=>b.status==='VERIFIED').map((b:any)=><option key={b.id} value={b.account_number} data-holder={b.holder_name_snapshot}>{b.nickname} · {b.account_number}</option>)}</select></label><label>{t("Ou numéro de compte destinataire")}<input required minLength={5} maxLength={40} value={destination} onChange={e=>{setDestination(e.target.value.toUpperCase());setVerifiedHolder('');}} placeholder={t("Numéro du compte bénéficiaire")} /></label><div className="inline-actions"><button type="button" className="btn" onClick={()=>verify.mutate()} disabled={!destination.trim()||verify.isPending}>{t("Vérifier le compte")}</button>{verifiedHolder&&<span className="soft-chip">{t("Vérifié")} · {verifiedHolder}</span>}</div><ErrorBox error={verify.error}/>
          <p className="muted"><a href="/beneficiaries">{t("Gérer mes bénéficiaires enregistrés")}</a></p>
          <label>{t("Montant")} ({selected?.currency || 'Devise du compte'})<input required type="number" min="0.01" step="0.01" max={selected ? selected.balance : undefined} value={amount} onChange={e=>setAmount(e.target.value)} /></label>
          <label>{t("Motif du virement")}<input maxLength={180} value={reason} onChange={e=>setReason(e.target.value)} placeholder={t("Ex. règlement, aide familiale…")} /></label>
          <div className="notice"><ShieldCheck size={16}/> {t("Les virements sont soumis aux règles d’autorisation du système. Aucun solde ne change avant approbation.")}</div>
          <button className="btn primary" type="submit" disabled={!sourceAccount || !destination.trim() || !verifiedHolder || !amount || Number(amount)<=0}>{t("Vérifier le virement")} <ArrowUpRight size={15}/></button>
        </form> : <div className="transfer-review">
          <span className="transfer-review-icon"><ArrowLeftRight size={22}/></span><h3>{t("Confirmer les détails")}</h3>
          <div className="transfer-review-amount">{money(amount, selected?.currency || 'DZD')}</div>
          <div className="transfer-review-row"><span>{t("Depuis")}</span><b>{selected?.account_number}</b></div>
          <div className="transfer-review-row"><span>{t("Vers")}</span><b>{destination} · {verifiedHolder}</b></div>
          <div className="transfer-review-row"><span>{t("Motif")}</span><b>{reason || '—'}</b></div>
          <div className="notice warning">{t("Cette action crée une demande de virement. Le débit n’est effectué qu’après validation selon les contrôles du personnel autorisé.")}</div>
          <label>{t("Code de confirmation de votre application d’authentification")}<input inputMode="numeric" autoComplete="one-time-code" value={totpCode} onChange={e=>setTotpCode(e.target.value.replace(/\D/g,'').slice(0,6))} maxLength={6} required /></label>
          <ErrorBox error={submit.error}/>
          <div className="inline-actions"><button className="btn" onClick={()=>setReview(false)}>{t("Modifier")}</button><button className="btn primary" disabled={submit.isPending || !/^[0-9]{6}$/.test(totpCode)} onClick={()=>submit.mutate()}>{submit.isPending?t('Envoi…'):t('Envoyer la demande')}</button></div>
        </div>}
      </Panel>
      <Panel className="transfer-security-panel"><span className="transfer-security-icon"><ShieldCheck size={24}/></span><span className="eyebrow">{t("PROTECTION SEREVA")}</span><h3>{t("Chaque mouvement est traçable.")}</h3><p>{t("Les demandes utilisent une clé d’idempotence pour éviter les doublons lors d’une répétition réseau. Les décisions sont journalisées et les notifications sont privées.")}</p><div className="transfer-security-points"><span><CircleCheck size={15}/> {t("Vérification du propriétaire du compte")}</span><span><CircleCheck size={15}/> {t("Contrôle de devise et de solde")}</span><span><CircleCheck size={15}/> {t("Validation et audit")}</span><span><CircleCheck size={15}/> {t("Historique consultable")}</span></div></Panel>
    </div>
    <Panel className="transfer-history-panel"><PanelHead eyebrow={t("SUIVI DES DEMANDES")} title="Mes virements" action={<span className="soft-chip">{t("Actualisation automatique")}</span>}/>{requests.isLoading?<Loading/>:<Table rows={requests.data||[]} columns={[{key:'reference',label:'Référence'},{key:'source_number',label:'Compte source'},{key:'destination_number',label:'Bénéficiaire'},{key:'amount',label:'Montant',money:true},{key:'currency',label:'Devise'},{key:'status',label:'Statut'},{key:'created_at',label:'Créé le',date:true},{key:'reviewed_at',label:'Décision',date:true}]}/>}<ErrorBox error={requests.error}/></Panel>
  </>;
}
