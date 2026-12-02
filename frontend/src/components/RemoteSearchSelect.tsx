import { useEffect, useId, useRef, useState } from 'react';
import type { KeyboardEvent as ReactKeyboardEvent } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Search, X, ChevronDown, Check } from 'lucide-react';
import { api } from '../api';
import { t } from '../i18n';

type SearchRow = Record<string, any> & { id: number | string };

type Props = {
  label: string;
  endpoint: string;
  value: number | string | null;
  selectedOption: SearchRow | null;
  onChange: (option: SearchRow | null) => void;
  getOptionLabel: (option: SearchRow) => string;
  getOptionDescription?: (option: SearchRow) => string;
  queryParams?: Record<string, string | number | boolean | undefined>;
  placeholder?: string;
  emptyText?: string;
  disabled?: boolean;
  required?: boolean;
  minChars?: number;
  excludeIds?: Array<number | string>;
};

/** Server-filtered entity picker. It never downloads the full account/client catalogue. */
export default function RemoteSearchSelect({
  label, endpoint, value, selectedOption, onChange, getOptionLabel,
  getOptionDescription, queryParams = {}, placeholder, emptyText, disabled = false,
  required = false, minChars = 2, excludeIds = [],
}: Props) {
  const inputId = useId();
  const listId = `${inputId}-results`;
  const rootRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [query, setQuery] = useState('');
  const [debouncedQuery, setDebouncedQuery] = useState('');
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState(false);
  const [activeIndex, setActiveIndex] = useState(-1);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedQuery(query.trim()), 250);
    return () => window.clearTimeout(timer);
  }, [query]);

  useEffect(() => {
    const onPointerDown = (event: PointerEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) {
        setOpen(false);
        setEditing(false);
        setQuery('');
      }
    };
    document.addEventListener('pointerdown', onPointerDown);
    return () => document.removeEventListener('pointerdown', onPointerDown);
  }, []);

  const search = useQuery<SearchRow[]>({
    queryKey: ['remote-entity-search', endpoint, debouncedQuery, queryParams],
    queryFn: async () => {
      const response = await api.get(endpoint, { params: { ...queryParams, q: debouncedQuery, limit: 20 } });
      const payload = response.data;
      const rows = Array.isArray(payload) ? payload : Array.isArray(payload?.items) ? payload.items : [];
      return rows.filter((row: any) => row && row.id !== undefined && row.id !== null) as SearchRow[];
    },
    enabled: open && debouncedQuery.length >= minChars,
    staleTime: 10_000,
  });

  const rows = (search.data || []).filter(option => !excludeIds.some(id => String(id) === String(option.id)));
  const selectedLabel = selectedOption ? getOptionLabel(selectedOption) : '';
  const inputValue = editing ? query : selectedLabel;

  const choose = (option: SearchRow) => {
    onChange(option);
    setQuery('');
    setOpen(false);
    setEditing(false);
    setActiveIndex(-1);
  };

  const clear = () => {
    onChange(null);
    setQuery('');
    setDebouncedQuery('');
    setActiveIndex(-1);
    setEditing(true);
    setOpen(true);
    inputRef.current?.focus();
  };

  const onKeyDown = (event: ReactKeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'ArrowDown' && rows.length) {
      event.preventDefault(); setOpen(true); setActiveIndex(index => Math.min(index + 1, rows.length - 1));
    } else if (event.key === 'ArrowUp' && rows.length) {
      event.preventDefault(); setActiveIndex(index => index <= 0 ? 0 : index - 1);
    } else if (event.key === 'Enter' && open && rows[activeIndex]) {
      event.preventDefault(); choose(rows[activeIndex]);
    } else if (event.key === 'Escape') {
      event.preventDefault(); setOpen(false); setEditing(false); setQuery('');
    }
  };

  return <div className="remote-select-field" ref={rootRef}>
    <label htmlFor={inputId}>{t(label)}</label>
    <div className={`remote-select ${open ? 'is-open' : ''} ${selectedOption ? 'has-value' : ''}`}>
      <Search size={16} aria-hidden="true" className="remote-select-icon" />
      <input
        ref={inputRef}
        id={inputId}
        type="text"
        role="combobox"
        aria-autocomplete="list"
        aria-expanded={open && debouncedQuery.length >= minChars}
        aria-controls={open && debouncedQuery.length >= minChars ? listId : undefined}
        aria-activedescendant={open && activeIndex >= 0 && rows[activeIndex] ? `${listId}-${activeIndex}` : undefined}
        aria-required={required}
        autoComplete="off"
        disabled={disabled}
        placeholder={placeholder || t('اكتب رقم الحساب أو اسم العميل للبحث…')}
        value={inputValue}
        onFocus={() => { setOpen(true); setEditing(true); setActiveIndex(-1); setQuery(selectedOption ? selectedLabel : query); }}
        onChange={event => { const next = event.target.value; if (value !== null) onChange(null); setQuery(next); setEditing(true); setOpen(true); setActiveIndex(-1); }}
        onKeyDown={onKeyDown}
      />
      {selectedOption ? <button type="button" className="remote-select-clear" aria-label={t('إزالة الاختيار')} onClick={clear} disabled={disabled}><X size={14}/></button> : <ChevronDown size={15} aria-hidden="true" className="remote-select-chevron"/>}
      {open && editing && <div className="remote-select-menu" id={listId} role="listbox" aria-label={t(label)}>
        {debouncedQuery.length < minChars ? <div className="remote-select-message">{t(`اكتب ${minChars} أحرف على الأقل للبحث`)}</div> : search.isFetching ? <div className="remote-select-message" role="status">{t('جاري البحث…')}</div> : search.error ? <div className="remote-select-message error" role="status">{t('تعذر إكمال البحث. حاول مرة أخرى.')}</div> : rows.length === 0 ? <div className="remote-select-message">{t(emptyText || 'لا توجد نتائج مطابقة.')}</div> : rows.map((option, index) => <button
          type="button"
          role="option"
          aria-selected={String(option.id) === String(value)}
          id={`${listId}-${index}`}
          key={option.id}
          className={`remote-select-option ${index === activeIndex ? 'is-active' : ''}`}
          onMouseEnter={() => setActiveIndex(index)}
          onClick={() => choose(option)}
        ><span className="remote-select-option-copy"><b>{getOptionLabel(option)}</b>{getOptionDescription && <small>{getOptionDescription(option)}</small>}</span>{String(option.id) === String(value) && <Check size={16}/>}</button>)}
      </div>}
    </div>
    {selectedOption && !editing && <div className="remote-select-selected"><Check size={13}/><span>{selectedLabel}</span></div>}
  </div>;
}
