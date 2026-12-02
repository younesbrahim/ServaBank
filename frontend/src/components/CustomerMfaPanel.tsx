import { useState, useMutation, useQueryClient, api, useData, Panel, PanelHead, ErrorBox, Loading } from '../screen-kit';

type MfaSetup = { secret: string; otpauth_uri: string; qr_data_url: string };

export default function CustomerMfaPanel() {
  const qc = useQueryClient();
  const status = useData<{ enabled: boolean; recovery_codes_remaining: number }>('customer-mfa-status', '/api/auth/mfa/status');
  const [setupData, setSetupData] = useState<MfaSetup | null>(null);
  const [code, setCode] = useState('');
  const [recoveryCodes, setRecoveryCodes] = useState<string[]>([]);
  const setup = useMutation({ mutationFn: async () => (await api.post<MfaSetup>('/api/auth/mfa/setup')).data, onSuccess: setSetupData });
  const enable = useMutation({
    mutationFn: async () => (await api.post<{ recovery_codes: string[] }>('/api/auth/mfa/enable', { code: code.trim() })).data,
    onSuccess: async (result) => { setRecoveryCodes(result.recovery_codes); setSetupData(null); setCode(''); await qc.invalidateQueries({ queryKey: ['customer-mfa-status'] }); },
  });
  return <Panel>
    <PanelHead eyebrow="TRANSACTION SECURITY" title="Authenticator confirmation" />
    <p className="muted">A fresh authenticator code is required for every customer transfer request. Use an authenticator app; never share a code with bank staff or support.</p>
    {status.isLoading ? <Loading /> : null}
    <ErrorBox error={status.error || setup.error || enable.error} />
    {status.data?.enabled ? <div className="notice"><b>Authenticator enabled</b><p>{status.data.recovery_codes_remaining} unused recovery codes remain. Transfer confirmations require a new six-digit code every time.</p></div> : null}
    {!status.isLoading && status.data && !status.data.enabled && !setupData ? <button className="btn primary" disabled={setup.isPending} onClick={() => setup.mutate()}>{setup.isPending ? 'Preparing…' : 'Set up authenticator'}</button> : null}
    {setupData ? <div className="stack-form">
      <p>Scan this QR code in your authenticator app, or enter the setup key manually. Keep this key private.</p>
      <img src={setupData.qr_data_url} alt="SEREVA BANK authenticator QR code" width="190" height="190" style={{ alignSelf: 'center', background: '#fff', padding: 8, borderRadius: 12 }} />
      <code className="selectable">{setupData.secret}</code>
      <label>Enter the current six-digit code<input inputMode="numeric" autoComplete="one-time-code" value={code} onChange={e => setCode(e.target.value.replace(/\D/g, '').slice(0, 6))} maxLength={6} /></label>
      <div className="inline-actions"><button className="btn primary" disabled={enable.isPending || !/^[0-9]{6}$/.test(code)} onClick={() => enable.mutate()}>{enable.isPending ? 'Verifying…' : 'Verify and enable'}</button><button className="btn" onClick={() => { setSetupData(null); setCode(''); }}>Cancel</button></div>
    </div> : null}
    {recoveryCodes.length ? <div className="notice warning"><b>Save your recovery codes now</b><p>Each code can be used once. They will not be shown again. Keep them offline.</p><div className="recovery-codes">{recoveryCodes.map(value => <code key={value}>{value}</code>)}</div><button className="btn" onClick={() => setRecoveryCodes([])}>I have saved these codes</button></div> : null}
  </Panel>;
}
