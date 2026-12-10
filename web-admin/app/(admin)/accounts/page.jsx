'use client';

import {AccountsPanel} from '../../accounts';
import {useAdmin} from '../admin-shell';

export default function AccountsPage() {
  const {session, call, run, pending, message, clearMessage} = useAdmin();
  return <AccountsPanel username={session.username} {...{call, run, pending, message, clearMessage}} />;
}
