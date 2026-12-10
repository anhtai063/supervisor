'use client';

import {PasswordForm} from '../../accounts';
import {useAdmin} from '../admin-shell';

export default function SecurityPage() {
  const {call, run, pending, clearSession} = useAdmin();
  return <PasswordForm call={call} run={run} busy={pending.password} onChanged={() => {
    clearSession();
    return 'Password changed. Sign in again.';
  }} />;
}
