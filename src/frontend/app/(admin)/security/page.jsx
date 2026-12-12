'use client';

import {PasswordForm} from '../../_modules/accounts/accounts';
import {useAdmin} from '../../_modules/session/admin-context';

export default function SecurityPage() {
  const {call, run, pending, clearSession} = useAdmin();
  return <PasswordForm call={call} run={run} busy={pending.password} onChanged={() => {
    clearSession();
    return 'Đã đổi mật khẩu. Vui lòng đăng nhập lại.';
  }} />;
}
