'use client';

import Link from 'next/link';
import {useRouter, useSelectedLayoutSegment} from 'next/navigation';
import {createContext, useCallback, useContext, useEffect, useRef, useState} from 'react';
import {SignInForm} from '../accounts';
import {Badge, Brand, Feedback} from '../admin-ui';

const AdminContext = createContext(null);
const sessionHint = 'supervisor-admin-resume';

export function useAdmin() {
  return useContext(AdminContext);
}

async function call(path, data, {quiet = false} = {}) {
  const response = await fetch('/api/admin/' + path, {
    method: data === undefined ? 'GET' : 'POST',
    headers: data === undefined ? {} : {'Content-Type': 'application/json'},
    body: data === undefined ? undefined : JSON.stringify(data),
    cache: 'no-store',
  });
  if (response.ok) return response.json();
  if (response.status === 401 && quiet) return null;
  if (response.status === 429) {
    const retry = response.headers.get('Retry-After');
    throw Error(retry ? 'Quá nhiều lần đăng nhập. Thử lại sau ' + retry + ' giây.' : 'Vui lòng thử đăng nhập lại sau.');
  }
  if (response.status === 401) throw Error(path === 'login' ? 'Đăng nhập thất bại.' : 'Phiên đã hết hạn. Vui lòng đăng nhập lại.');
  const failure = await response.json().catch(() => null);
  throw Error(failure?.error || 'Yêu cầu thất bại (' + response.status + ').');
}

function Sidebar({sections, active}) {
  return <aside className="admin-sidebar">
    <Brand />
    <nav className="admin-nav" aria-label="Quản trị">
      {sections.map(([id, label]) => <Link prefetch={false} href={'/' + id + '/'} key={id}
        aria-current={id === active ? 'page' : undefined}>{label}</Link>)}
    </nav>
  </aside>;
}

function Topbar({session, busy, onSignOut}) {
  const username = session.username || 'Khóa quản trị dùng chung';
  return <header className="admin-topbar">
    <div className="admin-user">
      <span className="admin-avatar" aria-hidden="true">{username.charAt(0).toUpperCase()}</span>
      <div className="admin-user-name">{username}</div>
      <Badge tone={session.role === 'admin' ? 'info' : 'neutral'}>{session.role}</Badge>
      <button className="admin-button" type="button" disabled={busy} onClick={onSignOut}>
        {busy ? 'Đang đăng xuất…' : 'Đăng xuất'}
      </button>
    </div>
  </header>;
}

export default function AdminShell({children}) {
  const router = useRouter();
  const legacySection = useRef(null);
  const section = useSelectedLayoutSegment();
  const [session, setSession] = useState(null);
  const [message, setMessage] = useState(null);
  const [pending, setPending] = useState({});
  const [restoring, setRestoring] = useState(false);

  const run = useCallback(async (action, scope = 'management') => {
    setPending(current => ({...current, [scope]: true}));
    setMessage(null);
    try {
      const note = await action();
      if (typeof note === 'string') setMessage({text: note, scope});
    } catch (error) {
      setMessage({text: error.message, error: true, scope});
    } finally {
      setPending(current => ({...current, [scope]: false}));
    }
  }, []);

  const refresh = useCallback(async (quiet = false) => {
    const identity = await call('session', undefined, {quiet});
    if (identity) sessionStorage.setItem(sessionHint, '1');
    else sessionStorage.removeItem(sessionHint);
    setSession(identity);
  }, []);

  useEffect(() => {
    legacySection.current = window.location.hash.slice(1);
    if (!sessionStorage.getItem(sessionHint)) return;
    let active = true;
    setRestoring(true);
    refresh(true).catch(() => null).finally(() => { if (active) setRestoring(false); });
    return () => { active = false; };
  }, [refresh]);

  const admin = session?.role === 'admin';
  const sections = [
    ...(admin ? [['accounts', 'Tài khoản']] : []),
    ['projects', 'Dự án'],
    ...(admin ? [['llm', 'Cấu hình LLM']] : []),
    ['audit', 'Nhật ký hoạt động'],
    ...(session?.username ? [['security', 'Bảo mật']] : []),
  ];
  const canViewSection = sections.some(([id]) => id === section);

  useEffect(() => {
    if (!session || canViewSection) return;
    const legacy = section === null ? legacySection.current : null;
    const allowed = legacy === 'projects' || legacy === 'audit' ||
      (legacy === 'accounts' && admin) || (legacy === 'security' && session.username);
    router.replace('/' + (allowed ? legacy : admin ? 'accounts' : 'projects') + '/');
  }, [session, section, canViewSection, admin, router]);

  async function signIn(credentials) {
    await call('login', credentials);
    await refresh();
  }

  function clearSession() {
    sessionStorage.removeItem(sessionHint);
    setSession(null);
  }

  if (!session) return <main className="admin-login">
    <Feedback message={message} />
    <div className="admin-card admin-login-card">
      <Brand />
      <div>
        <h1>Supervisor Administration</h1>
        <p className="admin-muted">Đăng nhập để quản lý Supervisor.</p>
      </div>
      <SignInForm busy={restoring || pending.signIn || pending.resume} signingIn={pending.signIn}
        onSecret={secret => run(() => signIn({secret}), 'signIn')}
        onAccount={(username, password) => run(() => signIn({username, password}), 'signIn')} />
      <button className="admin-button" type="button" disabled={restoring || pending.signIn || pending.resume}
        onClick={() => run(() => refresh(), 'resume')}>
        {restoring || pending.resume ? 'Đang khôi phục phiên…' : 'Tiếp tục phiên đăng nhập'}
      </button>
    </div>
  </main>;

  return <AdminContext.Provider value={{session, admin, call, run, pending, message, clearSession, clearMessage: () => setMessage(null)}}>
    <div className="admin-shell">
      <Sidebar sections={sections} active={section} />
      <div className="admin-main">
        <Topbar session={session} busy={pending.signOut} onSignOut={() => run(async () => {
          await call('logout', {});
          clearSession();
          return 'Đã đăng xuất.';
        }, 'signOut')} />
        <Feedback message={message} />
        <main className="admin-content">{canViewSection ? children : null}</main>
      </div>
    </div>
  </AdminContext.Provider>;
}
