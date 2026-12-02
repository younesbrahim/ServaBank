import { t } from '../i18n';
import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { api, errorText } from '../screen-kit';
import { Activity, ArrowLeft, ArrowUpRight, Building2, Eye, EyeOff, LockKeyhole, ShieldCheck } from 'lucide-react';
import { optionalTotpField } from '../auth-payload';
import BrandLogo from '../components/BrandLogo';
import ThemeToggle from '../components/ThemeToggle';

type LoginProps = {
  onSubmit: (payload: { username: string; password: string; totp_code?: string }) => void;
  busy: boolean;
  error?: unknown;
  lang: 'en' | 'fr' | 'ar';
  setLang: (lang: 'en' | 'fr' | 'ar') => void;
  onEmailAuth: (result: any) => void;
  theme: 'light' | 'dark';
  onToggleTheme: () => void;
};

export default function Login({ onSubmit, busy, error, lang, setLang, onEmailAuth, theme, onToggleTheme }: LoginProps) {
  const [capabilities, setCapabilities] = useState<{ email_otp_enabled?: boolean }>({});
  const [capabilitiesError, setCapabilitiesError] = useState(false);
  const [capabilitiesRetry, setCapabilitiesRetry] = useState(0);
  const [email, setEmail] = useState('');
  const [pin, setPin] = useState('');
  const [totpCode, setTotpCode] = useState('');
  const [pinStage, setPinStage] = useState(false);
  const [pinBusy, setPinBusy] = useState(false);
  const [pinMessage, setPinMessage] = useState('');
  const [pinError, setPinError] = useState('');
  const [showMfa, setShowMfa] = useState(false);
  const [showPassword, setShowPassword] = useState(false);

  useEffect(() => {
    let active = true;
    setCapabilitiesError(false);
    api.get('/api/auth/capabilities')
      .then(response => { if (active) setCapabilities(response.data || {}); })
      .catch(() => { if (active) { setCapabilities({}); setCapabilitiesError(true); } });
    return () => { active = false; };
  }, [capabilitiesRetry]);

  const requestPin = async (event: any) => {
    event.preventDefault(); setPinBusy(true); setPinError(''); setPinMessage('');
    try {
      const result = await api.post('/api/auth/email-pin/request', { email, language: lang });
      setPinStage(true);
      setPinMessage(result.data.message || t('Si le compte existe, un code de vérification a été envoyé.'));
    } catch (e) { setPinError(errorText(e)); }
    finally { setPinBusy(false); }
  };
  const verifyPin = async (event: any) => {
    event.preventDefault(); setPinBusy(true); setPinError('');
    try {
      const result = await api.post('/api/auth/email-pin/verify', { email, code: pin, ...optionalTotpField(totpCode) });
      onEmailAuth(result.data);
    } catch (e) { setPinError(errorText(e)); }
    finally { setPinBusy(false); }
  };

  return <main className="auth-page" dir={lang === 'ar' ? 'rtl' : 'ltr'}>
    <div className="auth-side-panel">
      <Link to="/" className="auth-brand"><BrandLogo size={48} tone="light" subtitle="MULTI-CURRENCY BANKING" /></Link>
      <div className="auth-side-copy"><span className="welcome-kicker">{t('ACCÈS PROTÉGÉ')}</span><h1>{t('Un accès simple.')}<br /><em>{t('Un espace qui vous ressemble.')}</em></h1><p>{t('Accédez à vos services avec vos identifiants habituels, dans un espace conçu pour la clarté et la sécurité.')}</p>
        <div className="auth-side-points"><span><ShieldCheck size={17} /> {t('Permissions contrôlées côté serveur')}</span><span><Activity size={17} /> {t('Opérations enregistrées et traçables')}</span><span><Building2 size={17} /> {t('Administration, équipe et clients')}</span></div>
      </div>
      <div className="auth-side-bottom"><LockKeyhole size={15} /> {t('Connexion locale sécurisée')}</div>
      <div className="auth-decor auth-decor-one" /><div className="auth-decor auth-decor-two" />
    </div>

    <section className="auth-main">
      <div className="auth-main-top"><Link to="/" className="auth-back"><ArrowLeft size={15} /> {t('Retour à l’accueil')}</Link><div className="auth-top-actions"><ThemeToggle theme={theme} onToggle={onToggleTheme} /><label className="welcome-language"><select aria-label={t('Langue de l’interface')} value={lang} onChange={e => setLang(e.target.value as 'en' | 'fr' | 'ar')}><option value="en">English</option><option value="fr">Français</option><option value="ar">العربية</option></select></label></div></div>
      <div className="auth-card-wrap">
        <form className="auth-card" onSubmit={e => { e.preventDefault(); const f = new FormData(e.currentTarget); onSubmit({ username: String(f.get('username') || '').trim(), password: String(f.get('password') || ''), ...optionalTotpField(f.get('totp_code')) }); }}>
          <div className="auth-compact-brand"><BrandLogo size={42} tone="dark" subtitle="MULTI-CURRENCY BANKING" /></div>
          <span className="eyebrow">{t('ACCÈS SÉCURISÉ')}</span>
          <h2>{t('Heureux de vous revoir.')}</h2>
          <p className="auth-subtitle">{t('Connectez-vous pour accéder à votre espace bancaire.')}</p>
          <label className="auth-field">{t('Nom d’utilisateur')}<input name="username" autoComplete="username" placeholder={t('Saisissez votre nom d’utilisateur')} required autoFocus /></label>
          <label className="auth-field">{t('Mot de passe')}<span className="auth-password-wrap"><input name="password" type={showPassword ? 'text' : 'password'} autoComplete="current-password" placeholder="••••••••••••" required /><button type="button" className="password-toggle" aria-label={showPassword ? t('Masquer le mot de passe') : t('Afficher le mot de passe')} onClick={() => setShowPassword(value => !value)}>{showPassword ? <EyeOff size={17} /> : <Eye size={17} />}</button></span></label>
          <button type="button" className="auth-mfa-toggle" aria-expanded={showMfa} onClick={() => setShowMfa(value => !value)}>{showMfa ? <EyeOff size={14} /> : <ShieldCheck size={14} />}{t('J’utilise un code de vérification (MFA)')}</button>
          {showMfa && <label className="auth-field auth-mfa-field">{t('Code de vérification')}<input name="totp_code" inputMode="numeric" autoComplete="one-time-code" placeholder={t('Code à 6 chiffres ou code de secours')} /></label>}
          {Boolean(error) && <div className="error auth-error" role="alert">{errorText(error)}</div>}
          <button className="auth-submit" disabled={busy}>{busy ? t('Connexion en cours…') : t('Se connecter')} <ArrowUpRight size={17} /></button>
          <div className="auth-card-foot"><span><LockKeyhole size={13} /> {t('Vos identifiants restent privés.')}</span><span>{t('Réseau local')}</span></div>
        </form>

        {(capabilitiesError || capabilities.email_otp_enabled) && <div className="auth-alternatives">
          <div className="auth-divider"><span>{t('Autres options de connexion')}</span></div>
          {capabilitiesError && <div className="auth-capabilities-error" role="alert"><b>{t('Impossible de vérifier les méthodes de connexion.')}</b><small>{t('Vérifiez que SEREVA est démarré, puis réessayez.')}</small><button type="button" className="link-button" onClick={() => setCapabilitiesRetry(value => value + 1)}>{t('Réessayer')}</button></div>}
          {capabilities.email_otp_enabled && <div className="email-pin-box">
            {!pinStage ? <form onSubmit={requestPin}><label>{t('Adresse e-mail')}<input type="email" required value={email} onChange={e => setEmail(e.target.value)} placeholder="client@example.com" autoComplete="email" /></label><button className="btn wide" disabled={pinBusy}>{pinBusy ? t('Envoi…') : t('Recevoir un code PIN')}</button></form>
              : <form onSubmit={verifyPin}><label>{t('Code PIN à 6 chiffres')}<input inputMode="numeric" pattern="[0-9]{6}" maxLength={6} required value={pin} onChange={e => setPin(e.target.value.replace(/\D/g, '').slice(0, 6))} placeholder="000000" autoComplete="one-time-code" /></label>{showMfa && <label>{t('Code de vérification')}<input inputMode="numeric" autoComplete="one-time-code" value={totpCode} onChange={e => setTotpCode(e.target.value)} placeholder={t('Code à 6 chiffres ou code de secours')} /></label>}<button className="btn primary wide" disabled={pinBusy || pin.length !== 6}>{pinBusy ? t('Vérification…') : t('Vérifier et se connecter')}</button><button type="button" className="link-button" onClick={() => { setPinStage(false); setPin(''); setTotpCode(''); }}>{t('Modifier l’adresse e-mail')}</button></form>}
            {pinMessage && <div className="notice success">{pinMessage}</div>}{pinError && <div className="error">{pinError}</div>}
          </div>}
        </div>}
      </div>
      <footer className="auth-footer"><Link to="/">SEREVA BANK</Link><span>{t('Application locale de démonstration · MULTI-CURRENCY')}</span></footer>
    </section>
  </main>;
}
