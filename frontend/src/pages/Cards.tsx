import { useRef } from 'react';
import { Search } from 'lucide-react';
import { t } from '../i18n';
import { BrandSymbol } from '../components/BrandLogo';
import { useEffect, useState, useMutation, api, useData, useRefresh, PageHead, Panel, PanelHead, Loading, ErrorBox, CreditCard, Plus, LockKeyhole, Shield, Wifi, Sparkles, RemoteSearchSelect } from '../screen-kit';

function PremiumVirtualCard({ card, issued = false }: { card: any; issued?: boolean }) {
  const number = issued && card?.card_number
    ? String(card.card_number).replace(/(.{4})/g, '$1 ').trim()
    : `••••  ••••  ••••  ${card?.last4 || '••••'}`;
  const month = String(card?.expiry_month || '••').padStart(2, '0');
  const year = card?.expiry_year ? String(card.expiry_year).slice(-2) : '••';
  return <div className="premium-card-wrap">
    <article className={`premium-card ${issued ? 'premium-card-issued' : ''}`} aria-label={t('SEREVA virtual test card')}>
      <div className="premium-card-grain" />
      <div className="premium-card-orbit premium-orbit-a" /><div className="premium-card-orbit premium-orbit-b" />
      <header className="premium-card-header">
        <div className="premium-card-brand"><BrandSymbol size={32} /><span><b>SEREVA BANK</b><small>PRIVATE BANKING</small></span></div>
        <div className="premium-card-network"><b>VIRTUAL</b><small>DEMO</small></div>
      </header>
      <div className="premium-card-chip-row"><div className="premium-card-chip"><i /><i /><i /><i /><i /><i /></div><Wifi className="premium-card-contactless" size={25} strokeWidth={1.6} /></div>
      <div className="premium-card-number">{number}</div>
      <div className="premium-card-footer">
        <div className="premium-card-holder"><small>{t('CARDHOLDER')}</small><b>{card?.cardholder || 'SEREVA CUSTOMER'}</b></div>
        <div className="premium-card-expiry"><small>{t('VALID THRU')}</small><b>{month}/{year}</b></div>
        {issued && <div className="premium-card-cvv"><small>CVV</small><b>{card?.cvv || '•••'}</b></div>}
        <div className="premium-card-mark"><span className="premium-mark-red" /><span className="premium-mark-white" /></div>
      </div>
      <div className="premium-card-test-stamp"><Sparkles size={10} /> {t('TEST CARD · NO REAL PAYMENTS')}</div>
    </article>
    <div className="premium-card-caption"><span><i /> {t('Carte virtuelle de démonstration')}</span><small>{issued ? t('Données affichées après confirmation') : t('Numéro masqué pour votre sécurité')}</small></div>
  </div>;
}

export default function Cards() {
  const cards = useData<any[]>('virtual-cards', '/api/customer/cards');
  const [selectedAccount, setSelectedAccount] = useState<any | null>(null);
  const [issued, setIssued] = useState<any>(null);
  const [revealFor, setRevealFor] = useState<number | null>(null);
  const [revealPassword, setRevealPassword] = useState('');
  const [revealTotp, setRevealTotp] = useState('');
  const [revealed, setRevealed] = useState<Record<number, any>>({});
  const [confirmRevoke, setConfirmRevoke] = useState<number | null>(null);
  const revealTargetRef = useRef<number | null>(null);
  const savedCardsSectionRef = useRef<HTMLElement | null>(null);
  // Revealed PAN/CVV responses are short-lived in the browser and are cleared
  // when the tab is backgrounded, as well as after the visibility window.
  useEffect(() => {
    if (!issued && Object.keys(revealed).length === 0) return;
    const hideSensitive = () => { revealTargetRef.current = null; setIssued(null); setRevealed({}); setRevealFor(null); setRevealPassword(''); setRevealTotp(''); };
    const timer = window.setTimeout(hideSensitive, 30_000);
    const onVisibilityChange = () => { if (document.visibilityState !== 'visible') hideSensitive(); };
    document.addEventListener('visibilitychange', onVisibilityChange);
    return () => { window.clearTimeout(timer); document.removeEventListener('visibilitychange', onVisibilityChange); };
  }, [issued, revealed]);
  const reveal = useMutation({
    mutationFn: async (input: { id: number; password: string; totp_code?: string }) => ({ id: input.id, data: (await api.post(`/api/customer/cards/${input.id}/reveal`, { password: input.password, ...(input.totp_code ? { totp_code: input.totp_code } : {}) })).data }),
    onSuccess: result => { if (revealTargetRef.current !== result.id) return; setRevealed(v => ({ ...v, [result.id]: result.data })); setRevealPassword(''); setRevealTotp(''); setRevealFor(null); }
  });
  const refresh = useRefresh(['virtual-cards']);
  const create = useMutation({ mutationFn: () => api.post('/api/customer/cards', { account_id: Number(selectedAccount?.id) }), onSuccess: r => { revealTargetRef.current = null; setRevealed({}); setRevealFor(null); setIssued(r.data); setSelectedAccount(null); refresh(); } });
  const revoke = useMutation({ mutationFn: (id: number) => api.delete(`/api/customer/cards/${id}`), onSuccess: (_result, id) => { if (revealTargetRef.current === id) { revealTargetRef.current = null; setRevealFor(null); setRevealPassword(''); setRevealTotp(''); } setConfirmRevoke(null); setRevealed(v => { const next = { ...v }; delete next[id]; return next; }); refresh(); } });
  const uniqueCards = Array.from(new Map((cards.data || []).map((card: any) => [Number(card.id), card])).values());
  const savedCards = uniqueCards.filter((card: any) => !issued || Number(card.id) !== Number(issued.id));
  const activeCardAccountIds = new Set(uniqueCards.filter((card: any) => card.status === 'ACTIVE').map((card: any) => Number(card.account_id)));
  return <>
    <PageHead eyebrow={t('PAYMENT TOOLS')} title={t('Cartes virtuelles')} desc={t('Gérez vos cartes de démonstration avec une apparence premium. Elles ne permettent aucun paiement réel.')} />
    <section className="cards-intro-panel">
      <div className="cards-intro-copy"><span className="cards-intro-kicker"><Shield size={14} /> {t('CARTE VIRTUELLE SÉCURISÉE')}</span><h2>{t('Votre carte. Votre espace. Votre contrôle.')}</h2><p>{t('Une présentation réaliste inspirée des cartes de paiement premium, avec des numéros simulés et une révélation protégée par réauthentification.')}</p><div className="cards-intro-points"><span><LockKeyhole size={14} /> {t('CVV visible à la création uniquement')}</span><span><Shield size={14} /> {t('Aucune transaction réelle')}</span></div></div>
      <div className="cards-intro-art"><div className="cards-art-ring" /><CreditCard size={62} strokeWidth={1.1} /></div>
    </section>
    <Panel className="card-create-panel"><PanelHead title={t('Créer une carte de test')} /><div className="card-create-row"><RemoteSearchSelect label={t('Compte bancaire')} endpoint="/api/customer/cards/eligible-accounts" value={selectedAccount?.id ?? null} selectedOption={selectedAccount} onChange={setSelectedAccount} excludeIds={[...activeCardAccountIds]} getOptionLabel={option => `${option.account_number} · ${option.currency}`} getOptionDescription={option => `${option.first_name || ''} ${option.last_name || ''}`.trim()} placeholder={t('Rechercher un compte actif…')} emptyText={t('Aucun compte actif disponible pour une nouvelle carte.')} minChars={2} /><button className="btn primary" disabled={!selectedAccount || create.isPending} onClick={() => create.mutate()}><Plus size={15} /> {create.isPending ? t('Création…') : t('Générer une carte de test')}</button></div><ErrorBox error={create.error} /></Panel>
    {issued && <Panel className="issued-card-panel"><PanelHead title={t('Carte générée — CVV visible une seule fois')} action={<button className="btn tiny" onClick={() => setIssued(null)}>{t('Masquer')}</button>} />
      <PremiumVirtualCard card={issued} issued />
      <div className="notice warning card-warning"><Shield size={16} /> {issued.warning}{t('. Le PAN est conservé chiffré en base de données. Le CVV n’est jamais enregistré.')} {t('Ces informations seront masquées automatiquement après 30 secondes ou lorsque vous quittez cet onglet.')}</div>
    </Panel>}
    <Panel className="saved-cards-panel"><div ref={savedCardsSectionRef as any}><PanelHead title={t('Mes cartes')} action={<div className="saved-cards-head-actions"><button type="button" className="btn tiny" onClick={() => { cards.refetch(); savedCardsSectionRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' }); }} disabled={cards.isFetching}><Search size={14}/>{cards.isFetching ? t('Recherche…') : t('Rechercher mes cartes')}</button><span className="soft-chip">{uniqueCards.length} {t('cartes')}</span></div>} />{cards.isLoading ? <Loading /> : savedCards.length === 0 ? <div className="empty">{t('Aucune carte virtuelle pour le moment.')}</div> : <div className="saved-card-grid">{savedCards.map((card: any) => <article className="saved-card-item" key={card.id}><PremiumVirtualCard card={revealed[card.id] ? { ...card, card_number: revealed[card.id].card_number } : card} issued={!!revealed[card.id]} /><div className="saved-card-meta"><div><b>{card.account_number}</b><small>{card.currency} · {t('Expire')} {String(card.expiry_month).padStart(2, '0')}/{String(card.expiry_year).slice(-2)}</small></div><span className={`tag ${card.status === 'ACTIVE' ? 'info' : 'high'}`}>{t(card.status === 'ACTIVE' ? 'Active' : 'Révoquée')}</span></div><div className="saved-card-actions">{card.status === 'ACTIVE' && <>{card.pan_available ? <button className="btn tiny" onClick={() => { if (revealed[card.id]) { revealTargetRef.current = null; setRevealed(v => { const next={...v}; delete next[card.id]; return next; }); setRevealFor(null); } else { const nextTarget = revealFor === card.id ? null : card.id; revealTargetRef.current = nextTarget; setIssued(null); setRevealed({}); setRevealFor(nextTarget); setRevealPassword(''); setRevealTotp(''); reveal.reset(); } }} disabled={reveal.isPending}>{revealed[card.id] ? t('Masquer le numéro') : t('Afficher le numéro')}</button> : <span className="muted">{t('Ancienne carte : numéro non conservé')}</span>}{confirmRevoke === card.id ? <><button className="btn tiny danger" disabled={revoke.isPending} onClick={() => revoke.mutate(card.id)}>{revoke.isPending ? t('Révocation…') : t('Confirmer la révocation')}</button><button className="btn tiny" type="button" onClick={() => setConfirmRevoke(null)} disabled={revoke.isPending}>{t('Annuler')}</button></> : <button className="btn tiny danger" type="button" disabled={revoke.isPending} onClick={() => setConfirmRevoke(card.id)}>{t('Révoquer')}</button>}</>}</div>{revealFor === card.id && card.pan_available && <div className="inline-actions"><input type="password" autoComplete="current-password" placeholder={t('Confirmez votre mot de passe')} value={revealPassword} onChange={e=>setRevealPassword(e.target.value)}/><input inputMode="numeric" autoComplete="one-time-code" maxLength={32} placeholder={t('Code MFA si activé')} value={revealTotp} onChange={e=>setRevealTotp(e.target.value)}/><button className="btn primary tiny" disabled={!revealPassword||reveal.isPending} onClick={()=>reveal.mutate({ id: card.id, password: revealPassword, totp_code: revealTotp || undefined })}>{t('Déverrouiller')}</button><ErrorBox error={reveal.error}/></div>}</article>)}</div>}<ErrorBox error={cards.error} /><ErrorBox error={revoke.error} /></div></Panel>
    <div className="notice warning"><LockKeyhole size={16} /> {t('Cartes de démonstration uniquement. Le PAN est chiffré en base et n’est révélé qu’après confirmation du mot de passe; le CVV n’est jamais conservé. Aucun paiement, retrait ou débit réel n’est possible.')}</div>
  </>;
}
