'use client';

import {AccountsPanel} from '../../_modules/accounts/accounts';
import {useAdmin} from '../../_modules/session/admin-context';

export default function AccountsPage() {
  const {session, call, run, pending, message, clearMessage} = useAdmin();
  return <AccountsPanel username={session.username} {...{call, run, pending, message, clearMessage}} />;
}
