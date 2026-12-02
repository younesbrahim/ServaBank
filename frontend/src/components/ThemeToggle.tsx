import { Moon, Sun } from 'lucide-react';
import { t } from '../i18n';

type ThemeToggleProps = {
  theme: 'light' | 'dark';
  onToggle: () => void;
  className?: string;
};

export default function ThemeToggle({ theme, onToggle, className = '' }: ThemeToggleProps) {
  const label = theme === 'dark' ? t('Activer le thème clair') : t('Activer le thème sombre');
  return (
    <button
      type="button"
      className={`icon-btn theme-toggle ${className}`.trim()}
      aria-label={label}
      title={label}
      aria-pressed={theme === 'dark'}
      onClick={onToggle}
    >
      {theme === 'dark'
        ? <Sun size={17} aria-hidden="true" />
        : <Moon size={17} aria-hidden="true" />}
    </button>
  );
}
