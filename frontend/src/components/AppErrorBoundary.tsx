import React, { Component, type ErrorInfo, type ReactNode } from 'react';
import { t } from '../i18n';
import BrandLogo from './BrandLogo';
import { removeSession, removePreference } from '../browser-storage';

type Props = {
  children: ReactNode;
  resetKey?: string;
  title?: string;
};

type State = {
  error: Error | null;
  componentStack: string;
};

/** Prevent a failed lazy page or render from turning the entire banking UI white. */
export default class AppErrorBoundary extends Component<Props, State> {
  state: State = { error: null, componentStack: '' };

  static getDerivedStateFromError(error: Error): Partial<State> {
    return { error, componentStack: '' };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    const componentStack = String(info.componentStack || '').slice(0, 5000);
    this.setState({ error, componentStack });
    // Never log tokens, passwords, request bodies, or localStorage values.
    console.error('[SEREVA UI render error]', {
      name: error?.name || 'Error',
      message: error?.message || String(error),
      componentStack,
      path: window.location.pathname,
      version: __BANKSERVICES_VERSION__,
    });
  }

  componentDidUpdate(previous: Props) {
    if (previous.resetKey !== this.props.resetKey && this.state.error) {
      this.setState({ error: null, componentStack: '' });
    }
  }

  private reload = () => window.location.reload();

  private returnToLogin = () => {
    removeSession('bs_token');
    removeSession('bs_user');
    removePreference('bs_token');
    removePreference('bs_user');
    window.location.assign('/');
  };

  private copyDiagnostic = async () => {
    const error = this.state.error;
    const text = [
      'SEREVA BANK frontend diagnostic',
      `Version: ${__BANKSERVICES_VERSION__}`,
      `Path: ${window.location.pathname}`,
      `Error: ${error?.name || 'Error'}: ${error?.message || 'Unknown rendering error'}`,
      this.state.componentStack,
    ].filter(Boolean).join('\n');
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      const field = document.createElement('textarea');
      field.value = text;
      field.setAttribute('readonly', '');
      field.style.position = 'fixed';
      field.style.opacity = '0';
      document.body.appendChild(field);
      field.select();
      document.execCommand('copy');
      field.remove();
    }
  };

  render() {
    if (!this.state.error) return this.props.children;
    return (
      <main className="bs-ui-error" role="alert" aria-live="assertive">
        <section className="bs-ui-error-card">
          <div className="bs-ui-error-brand"><BrandLogo size={38} tone="dark" subtitle="LOCAL BANKING" /><span>{__BANKSERVICES_VERSION__}</span></div>
          <div className="bs-ui-error-mark" aria-hidden="true">!</div>
          <h1>{t(this.props.title || 'La page n’a pas pu être affichée')}</h1>
          <p>{t('L’application a détecté une erreur d’affichage au lieu de laisser une page blanche. Vos données et transactions ne sont pas modifiées par cette erreur.')}</p>
          <div className="bs-ui-error-detail">
            <b>{this.state.error.name || 'Error'}</b>
            <code>{String(this.state.error.message || 'Unknown rendering error').slice(0, 1000)}</code>
          </div>
          {this.state.componentStack && (
            <details className="bs-ui-error-stack">
              <summary>{t("Détails techniques")}</summary>
              <pre>{this.state.componentStack}</pre>
            </details>
          )}
          <div className="bs-ui-error-actions">
            <button type="button" className="bs-ui-primary" onClick={this.reload}>{t("Recharger la page")}</button>
            <button type="button" onClick={this.copyDiagnostic}>{t("Copier le diagnostic")}</button>
            <button type="button" onClick={this.returnToLogin}>{t("Retour à la connexion")}</button>
          </div>
          <small>{t('Ne supprimez pas le volume Docker et ne réinitialisez pas PostgreSQL pour corriger une erreur d’affichage.')}</small>
        </section>
      </main>
    );
  }
}
