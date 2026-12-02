const PUBLIC_AUTH_ENDPOINTS = [
  /\/api\/auth\/login(?:[?#]|$)/,
  /\/api\/auth\/email-pin\/(?:request|verify)(?:[?#]|$)/,
  /\/api\/auth\/capabilities(?:[?#]|$)/,
];

/** Only an expired authenticated session should clear locally stored auth state. */
export function shouldInvalidateSession(
  status: number | undefined,
  requestUrl: string,
  hasAuthorizationHeader: boolean,
  hasStoredToken: boolean,
): boolean {
  if (status !== 401 || PUBLIC_AUTH_ENDPOINTS.some((pattern) => pattern.test(requestUrl))) return false;
  return hasAuthorizationHeader || hasStoredToken;
}
