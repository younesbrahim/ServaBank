import { motion } from 'motion/react';
import {
  Activity, ArrowRight, ArrowUpRight, BadgeCheck, Building2, ChartNoAxesCombined,
  ChevronDown, CreditCard, Globe2, Landmark, LockKeyhole, Network, ShieldCheck,
  Sparkles, Wallet,
} from 'lucide-react';
import { t } from '../i18n';
import BrandLogo from '../components/BrandLogo';
import ThemeToggle from '../components/ThemeToggle';

const features = [
  { icon: Wallet, title: 'Comptes et devises', text: 'Une vue claire des comptes, des soldes multidevises et de leur activité.' },
  { icon: ArrowRight, title: 'Opérations contrôlées', text: 'Dépôts, retraits et virements avec validation et historique traçable.' },
  { icon: ShieldCheck, title: 'Sécurité intégrée', text: 'Rôles, authentification renforcée, journal d’audit et contrôles serveur.' },
  { icon: ChartNoAxesCombined, title: 'Pilotage intelligent', text: 'Des tableaux de bord adaptés à chaque espace et à chaque responsabilité.' },
];

const workspaces = [
  { icon: Landmark, title: 'Administration', text: 'Supervision du système, agences, personnel, sécurité et sauvegardes.', tone: 'blue' },
  { icon: Building2, title: 'Gestion et caisse', text: 'Suivi des agences, opérations quotidiennes, validations et rapports.', tone: 'violet' },
  { icon: CreditCard, title: 'Espace client', text: 'Consultation personnelle des comptes, cartes simulées et transactions.', tone: 'mint' },
];

export default function Welcome({ onSignIn, lang, setLang, theme, onToggleTheme }: any) {
  return <main className="welcome-page" dir={lang === 'ar' ? 'rtl' : 'ltr'}>
    <div className="welcome-noise" aria-hidden="true" />
    <header className="welcome-nav">
      <a className="welcome-brand" href="#top" aria-label="SEREVA Bank home"><BrandLogo size={43} tone="dark" subtitle="MULTI-CURRENCY BANKING" /></a>
      <nav className="welcome-nav-links" aria-label={t('Navigation du site')}>
        <a href="#features">{t('Fonctionnalités')}</a>
        <a href="#workspaces">{t('Espaces de travail')}</a>
        <a href="#security">{t('Sécurité')}</a>
      </nav>
      <div className="welcome-nav-actions">
        <ThemeToggle theme={theme} onToggle={onToggleTheme} />
        <label className="welcome-language"><Globe2 size={15} /><select aria-label="Language" value={lang} onChange={e => setLang(e.target.value)}><option value="en">English</option><option value="fr">Français</option><option value="ar">العربية</option></select><ChevronDown size={13} /></label>
        <button className="welcome-signin" onClick={onSignIn}>{t('Se connecter')} <ArrowUpRight size={16} /></button>
      </div>
    </header>

    <section className="welcome-hero" id="top">
      <div className="welcome-hero-copy">
        <motion.div className="welcome-kicker" initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: .45 }}>
          {t('PLATEFORME BANCAIRE LOCALE')}
        </motion.div>
        <motion.h1 initial={{ opacity: 0, y: 18 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: .55, delay: .06 }}>
          {t('La gestion bancaire,')} <em>{t('en toute clarté.')}</em>
        </motion.h1>
        <motion.p className="welcome-lead" initial={{ opacity: 0, y: 16 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: .55, delay: .13 }}>
          {t('Une expérience unifiée pour gérer les comptes, suivre les opérations et accompagner les clients — dans un environnement local, maîtrisé et sécurisé.')}
        </motion.p>
        <motion.div className="welcome-hero-actions" initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: .5, delay: .2 }}>
          <button className="welcome-primary" onClick={onSignIn}>{t('Accéder à mon espace')} <ArrowUpRight size={17} /></button>
          <a className="welcome-secondary" href="#features">{t('Découvrir la plateforme')} <ArrowRight size={16} /></a>
        </motion.div>
        <motion.div className="welcome-proof" initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ delay: .35 }}>
          <span><LockKeyhole size={15} /> {t('Hébergement local')}</span>
          <span><Activity size={15} /> {t('Activité traçable')}</span>
          <span><BadgeCheck size={15} /> {t('Accès par rôle')}</span>
        </motion.div>
      </div>

      <motion.div className="welcome-visual" initial={{ opacity: 0, scale: .94, y: 24 }} animate={{ opacity: 1, scale: 1, y: 0 }} transition={{ duration: .75, delay: .16, ease: [.2, .75, .2, 1] }}>
        <div className="welcome-orbit orbit-one" /><div className="welcome-orbit orbit-two" />
        <div className="preview-window">
          <div className="preview-top"><span>{t('APERÇU DU TABLEAU DE BORD')}</span><div className="preview-live">{t('APERÇU LOCAL')}</div></div>
          <div className="preview-content">
            <div className="preview-greeting"><div><small>{t('BON RETOUR')}</small><b>{t('Votre espace bancaire')}</b></div><span className="preview-avatar">S</span></div>
            <div className="preview-balance"><div><small>{t('SOLDE TOTAL')}</small><strong>2 485 600 <small>DZD</small></strong><span>+8,4% {t('ce mois')}</span></div><div className="preview-spark"><svg viewBox="0 0 190 68" role="img" aria-label={t('Évolution du solde')}><path d="M2 58 C18 48 20 54 34 42 S53 44 65 31 S81 38 96 25 S118 35 129 20 S148 24 161 9 S178 15 188 3" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round"/><path d="M2 58 C18 48 20 54 34 42 S53 44 65 31 S81 38 96 25 S118 35 129 20 S148 24 161 9 S178 15 188 3 L188 68 L2 68Z" fill="currentColor" opacity=".09" /></svg></div></div>
            <div className="preview-metrics"><div><span className="metric-icon"><Wallet size={15} /></span><small>{t('Comptes')}</small><b>04</b></div><div><span className="metric-icon green"><ArrowRight size={15} /></span><small>{t('Opérations')}</small><b>128</b></div><div><span className="metric-icon violet"><ShieldCheck size={15} /></span><small>{t('Sécurité')}</small><b>{t('Active')}</b></div></div>
            <div className="preview-activity"><div className="preview-activity-heading"><b>{t('Activité récente')}</b><small>{t('Exemple visuel')}</small></div><div className="preview-activity-row"><span className="activity-symbol in"><ArrowRight size={14} /></span><span><b>{t('Versement')}</b><small>{t('Aujourd’hui · 09:42')}</small></span><strong>+ 45 000 DZD</strong></div><div className="preview-activity-row"><span className="activity-symbol out"><ArrowUpRight size={14} /></span><span><b>{t('Paiement')}</b><small>{t('Hier · 16:18')}</small></span><strong>− 8 500 DZD</strong></div></div>
          </div>
        </div>
        <motion.div className="welcome-floating-card" animate={{ y: [0, -9, 0], rotate: [-2, -1, -2] }} transition={{ duration: 5.5, repeat: Infinity, ease: 'easeInOut' }}>
          <div className="floating-card-top"><b>SEREVA BANK</b></div><div className="floating-chip"><i /><i /><i /><i /></div><strong>•••• &nbsp;•••• &nbsp;•••• &nbsp;4821</strong><div className="floating-card-bottom"><small>{t('CARTE VIRTUELLE DE TEST')}</small><b>VIRTUAL <i>TEST</i></b></div>
        </motion.div>
        <div className="welcome-floating-badge"><span><Network size={16} /></span><div><b>{t('Réseau privé')}</b><small>{t('Données hébergées localement')}</small></div></div>
      </motion.div>
    </section>

    <section className="welcome-feature-strip" id="security">
      <div><span><ShieldCheck size={19} /></span><b>{t('Conçu autour de la sécurité')}</b><small>{t('Permissions appliquées côté serveur')}</small></div>
      <div><span><Network size={19} /></span><b>{t('Local-first')}</b><small>{t('Disponible sur le réseau privé')}</small></div>
      <div><span><Sparkles size={19} /></span><b>{t('Une interface adaptée')}</b><small>{t('Chaque utilisateur dispose de son espace')}</small></div>
    </section>

    <section className="welcome-section" id="features">
      <div className="welcome-section-heading"><span className="eyebrow">{t('TOUT AU MÊME ENDROIT')}</span><h2>{t('Une plateforme. Des opérations mieux maîtrisées.')}</h2><p>{t('Les outils essentiels sont réunis dans une interface claire, responsive et pensée pour le travail quotidien.')}</p></div>
      <div className="welcome-feature-grid">{features.map((feature, index) => <motion.article className="welcome-feature-card" key={feature.title} initial={{ opacity: 0, y: 18 }} whileInView={{ opacity: 1, y: 0 }} viewport={{ once: true, amount: .2 }} transition={{ duration: .42, delay: index * .07 }}><span className="feature-icon"><feature.icon size={20} /></span><h3>{t(feature.title)}</h3><p>{t(feature.text)}</p><span className="feature-arrow"><ArrowUpRight size={16} /></span></motion.article>)}</div>
    </section>

    <section className="welcome-section workspace-section" id="workspaces">
      <div className="welcome-section-heading"><span className="eyebrow">{t('UN ACCÈS, LE BON ESPACE')}</span><h2>{t('Chaque rôle voit ce qui compte pour lui.')}</h2><p>{t('Des espaces adaptés aux missions de l’administration, des équipes en agence et des clients.')}</p></div>
      <div className="workspace-grid">{workspaces.map((workspace, index) => <motion.article className={`workspace-card ${workspace.tone}`} key={workspace.title} initial={{ opacity: 0, y: 16 }} whileInView={{ opacity: 1, y: 0 }} viewport={{ once: true, amount: .25 }} transition={{ duration: .4, delay: index * .08 }}><span className="workspace-icon"><workspace.icon size={21} /></span><h3>{t(workspace.title)}</h3><p>{t(workspace.text)}</p><div className="workspace-card-foot"><span>{t('Tableau de bord dédié')}</span><BadgeCheck size={16} /></div></motion.article>)}</div>
    </section>

    <section className="welcome-cta">
      <div><span className="eyebrow">{t('PRÊT À COMMENCER ?')}</span><h2>{t('Votre espace bancaire vous attend.')}</h2><p>{t('Accédez à votre espace bancaire en toute sécurité.')}</p></div>
      <button className="welcome-primary" onClick={onSignIn}>{t('Se connecter')} <ArrowUpRight size={17} /></button>
    </section>

    <footer className="welcome-footer"><div className="welcome-brand"><BrandLogo size={38} tone="dark" subtitle="MULTI-CURRENCY BANKING" /></div><div>{t('Application locale de démonstration · Les cartes et paiements sont simulés.')}</div><small>© {new Date().getFullYear()} SEREVA BANK</small></footer>
  </main>;
}
