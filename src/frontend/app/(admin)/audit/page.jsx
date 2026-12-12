'use client';

import {useEffect, useState} from 'react';
import AuditLog from '../../_modules/audit/audit-log';
import {useAdmin} from '../../_modules/session/admin-context';

export default function AuditPage() {
  const [events, setEvents] = useState([]);
  const {call, run, pending} = useAdmin();
  useEffect(() => { run(async () => setEvents(await call('audit')), 'audit'); }, [call, run]);

  return <AuditLog events={events} busy={pending.audit} onRefresh={() => run(async () => {
    setEvents(await call('audit'));
    return 'Đã làm mới nhật ký hoạt động.';
  }, 'audit')} />;
}
