'use client';

import {useEffect, useState} from 'react';
import AuditLog from '../../audit-log';
import {useAdmin} from '../admin-shell';

export default function AuditPage() {
  const [events, setEvents] = useState([]);
  const {call, run, pending} = useAdmin();
  useEffect(() => { run(async () => setEvents(await call('audit')), 'audit'); }, [call, run]);

  return <AuditLog events={events} busy={pending.audit} onRefresh={() => run(async () => {
    setEvents(await call('audit'));
    return 'Đã làm mới nhật ký hoạt động.';
  }, 'audit')} />;
}
