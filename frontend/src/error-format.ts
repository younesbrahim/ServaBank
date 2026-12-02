type ErrorRecord = Record<string, unknown>;

const isRecord = (value: unknown): value is ErrorRecord =>
  typeof value === 'object' && value !== null && !Array.isArray(value);

function formatValidationIssue(issue: ErrorRecord): string {
  const message = typeof issue.msg === 'string'
    ? issue.msg
    : typeof issue.message === 'string'
      ? issue.message
      : '';
  if (!message) return '';

  const location = Array.isArray(issue.loc)
    ? issue.loc.filter((part) => typeof part === 'string' || typeof part === 'number').join(' → ')
    : '';
  return location ? `${location}: ${message}` : message;
}

/** Convert API-provided values to plain text safe for a React text child.
 * Pydantic validation details are arrays of objects; rendering them directly
 * causes React error #31. Never include `input`, `ctx`, tokens, or passwords.
 */
export function displayValue(value: unknown, fallback = '—'): string {
  if (value === null || value === undefined || value === '') return fallback;
  if (typeof value === 'string') return value;
  if (typeof value === 'number' || typeof value === 'boolean' || typeof value === 'bigint') return String(value);

  if (Array.isArray(value)) {
    const parts = value.map((item) => displayValue(item, '')).filter(Boolean);
    return parts.length ? parts.join(' · ') : fallback;
  }

  if (isRecord(value)) {
    const validationMessage = formatValidationIssue(value);
    if (validationMessage) return validationMessage;
    if ('detail' in value) return displayValue(value.detail, fallback);
    if (typeof value.message === 'string') return value.message;
    if (typeof value.msg === 'string') return value.msg;
    // Do not stringify arbitrary response objects: they may contain submitted
    // credentials or internal context. A stable message is safer and clearer.
    return 'Le serveur a renvoyé un détail structuré qui ne peut pas être affiché.';
  }

  return fallback;
}

/** Extract an Axios/FastAPI error as safe, human-readable text. */
export function errorText(error: unknown): string {
  if (typeof error === 'string') return error;
  if (!isRecord(error)) return displayValue(error, 'Une erreur est survenue');

  const response = isRecord(error.response) ? error.response : undefined;
  const data = response && isRecord(response.data) ? response.data : undefined;
  if (data) {
    if ('detail' in data) return displayValue(data.detail, 'Une erreur est survenue');
    if ('message' in data) return displayValue(data.message, 'Une erreur est survenue');
    if ('error' in data) return displayValue(data.error, 'Une erreur est survenue');
    const validationMessage = formatValidationIssue(data);
    if (validationMessage) return validationMessage;
  }

  if (typeof error.message === 'string' && error.message) return error.message;
  return 'Une erreur est survenue';
}
