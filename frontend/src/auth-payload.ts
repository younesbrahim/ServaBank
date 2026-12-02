/** Build optional MFA fields without sending an empty string to Pydantic.
 * The API accepts null/omitted MFA when MFA is not enabled; an empty string is
 * invalid because the server correctly enforces a minimum of six characters.
 */
export function optionalTotpField(value: unknown): { totp_code?: string } {
  const code = typeof value === 'string' ? value.trim() : '';
  return code ? { totp_code: code } : {};
}
