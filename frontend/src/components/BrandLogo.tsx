import type { CSSProperties } from 'react';

type BrandLogoProps = {
  size?: number;
  tone?: 'light' | 'dark';
  subtitle?: string;
  className?: string;
  showWordmark?: boolean;
};

export function BrandSymbol({ size = 42, className = '' }: { size?: number; className?: string }) {
  return (
    <span className={`sereva-symbol ${className}`.trim()} style={{ '--sereva-size': `${size}px` } as CSSProperties} aria-hidden="true">
      <img
        src="/sereva-bank-logo.png"
        width={size}
        height={size}
        alt=""
        draggable={false}
        decoding="async"
        onError={(event) => event.currentTarget.parentElement?.classList.add('sereva-symbol-fallback')}
      />
    </span>
  );
}

export default function BrandLogo({ size = 42, tone = 'dark', subtitle = 'MULTI-CURRENCY BANKING', className = '', showWordmark = true }: BrandLogoProps) {
  return (
    <span className={`sereva-lockup ${tone} ${className}`.trim()}>
      <BrandSymbol size={size} />
      {showWordmark && <span className="sereva-wordmark"><b>SEREVA <i>BANK</i></b>{subtitle && <small>{subtitle}</small>}</span>}
    </span>
  );
}
