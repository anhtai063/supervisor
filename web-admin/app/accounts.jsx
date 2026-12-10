'use client';

import {useEffect, useId, useState} from 'react';
import {AdminDialog, Badge, PageHeader} from './admin-ui';

const MIN_PASSWORD = 12;

export function SignInForm({onSecret, onAccount, busy, signingIn}) {
  const [useSecret, setUseSecret] = useState(false);

  return <form className="admin-form" onSubmit={event => {
    event.preventDefault();
    const form = event.currentTarget;
    const data = Object.fromEntries(new FormData(form));
    form.reset();
    if (useSecret) onSecret(data.secret);
    else onAccount(data.username, data.password);
  }}>
    {useSecret ? (
      <div>
        <label htmlFor="login-secret">Khóa quản trị</label>
        <input className="admin-input" id="login-secret" name="secret" type="password" required autoComplete="off" />
      </div>
    ) : <>
      <div>
        <label htmlFor="login-username">Tên đăng nhập</label>
        <input className="admin-input" id="login-username" name="username" required autoComplete="username" />
      </div>
      <div>
        <label htmlFor="login-password">Mật khẩu</label>
        <input className="admin-input" id="login-password" name="password" type="password" required autoComplete="current-password" />
      </div>
    </>}
    <button className="admin-button primary" disabled={busy}>{signingIn ? 'Đang đăng nhập…' : 'Đăng nhập'}</button>
    <button type="button" className="admin-button" disabled={busy} onClick={() => setUseSecret(value => !value)}>
      {useSecret ? 'Đăng nhập bằng tài khoản' : 'Dùng khóa quản trị (thiết lập lần đầu)'}
    </button>
  </form>;
}

function PasswordField({label, name, autoComplete, minLength, note}) {
  const id = useId();
  const [visible, setVisible] = useState(false);

  return <div>
    <label htmlFor={id}>{label}</label>
    <div className="admin-password">
      <input className="admin-input" id={id} name={name} type={visible ? 'text' : 'password'}
        autoComplete={autoComplete} minLength={minLength} required aria-describedby={note ? id + '-note' : undefined} />
      <button className="admin-button" type="button" aria-controls={id}
        aria-label={(visible ? 'Hide ' : 'Show ') + label.toLowerCase()} onClick={() => setVisible(value => !value)}>
        {visible ? 'Hide' : 'Show'}
      </button>
    </div>
    {note && <small id={id + '-note'} className="admin-form-note">{note}</small>}
  </div>;
}

export function PasswordForm({call, run, onChanged, busy}) {
  return <section className="admin-section" id="security" aria-labelledby="security-title">
    <header className="admin-section-header">
      <div>
        <h2 id="security-title">Security</h2>
        <p className="admin-muted">Manage the password for your account.</p>
      </div>
    </header>
    <form className="admin-form admin-card admin-padded admin-security" onSubmit={event => {
      event.preventDefault();
      const form = event.currentTarget;
      const data = Object.fromEntries(new FormData(form));
      run(async () => {
        if (data.new !== data.confirm) throw Error('The new passwords do not match.');
        await call('password', {current: data.current, new: data.new});
        form.reset();
        return onChanged();
      }, 'password');
    }}>
      <PasswordField label="Current password" name="current" autoComplete="current-password" />
      <PasswordField label="New password" name="new" autoComplete="new-password" minLength={MIN_PASSWORD}
        note="At least 12 characters." />
      <PasswordField label="Repeat new password" name="confirm" autoComplete="new-password" minLength={MIN_PASSWORD} />
      <div>
        <button className="admin-button primary" disabled={busy}>{busy ? 'Changing password…' : 'Change password'}</button>
        <small className="admin-form-note">You will be signed out and must sign in again.</small>
      </div>
    </form>
  </section>;
}

export function AccountsPanel({call, run, username, pending, message, clearMessage}) {
  const [accounts, setAccounts] = useState(null);
  const [dialog, setDialog] = useState(null);
  const bootstrap = !username;

  async function load() {
    setAccounts(await call('accounts'));
  }

  // Load on mount and after account changes. The request helpers belong to the parent page.
  useEffect(() => { run(load, 'accounts'); }, []); // eslint-disable-line react-hooks/exhaustive-deps

  function openDialog(type, account) {
    clearMessage();
    setDialog({type, account});
  }

  function closeDialog() {
    clearMessage();
    setDialog(null);
  }

  function manage(account, body, success, close = false) {
    return run(async () => {
      await call('accounts/' + account.id + '/manage', body);
      if (close) setDialog(null);
      await load();
      return success;
    }, close ? 'accountDialog' : 'account-' + account.id);
  }

  const activeAdminCount = accounts?.filter(account => account.role === 'admin' && !account.disabled).length;
  const createTitle = bootstrap ? 'Tạo quản trị viên đầu tiên' : 'Tạo tài khoản';
  const dialogMessage = message?.scope === 'accountDialog' ? message : null;
  const dialogBusy = pending.accountDialog;

  return <section className="admin-section" id="accounts" aria-labelledby="accounts-title">
    <PageHeader id="accounts-title" title="Tài khoản" description="Ai có thể đăng nhập và quyền hạn của họ."
      action={(!bootstrap || accounts?.length === 0) && <button className="admin-button primary" type="button"
        disabled={pending.accounts} onClick={() => openDialog('create')}>+ {createTitle}</button>} />
    {pending.accounts && !accounts && <p className="admin-muted" role="status">Đang tải tài khoản…</p>}
    {!accounts && message?.scope === 'accounts' && message.error && <button className="admin-button" type="button"
      onClick={() => run(load, 'accounts')}>Tải lại tài khoản</button>}
    {bootstrap && accounts?.length > 0 && (
      <p className="admin-card admin-padded">Đã có tài khoản. Hãy đăng xuất rồi đăng nhập bằng tài khoản quản trị để quản lý.</p>
    )}
    {!bootstrap && accounts && <div className="admin-card admin-table-scroll" tabIndex={0} role="region" aria-label="Bảng tài khoản">
      <table className="admin-table">
        <thead><tr>
          <th scope="col">Tên đăng nhập</th>
          <th scope="col">Vai trò</th>
          <th scope="col">Trạng thái</th>
          <th scope="col" className="admin-actions">Thao tác</th>
        </tr></thead>
        <tbody>
          {accounts.length === 0 && <tr><td colSpan={4}>Chưa có tài khoản.</td></tr>}
          {accounts.map(account => {
            const currentUser = account.username === username;
            const lastAdmin = currentUser && account.role === 'admin' && !account.disabled && activeAdminCount === 1;
            const nextRole = account.role === 'admin' ? 'viewer' : 'admin';
            const busy = pending['account-' + account.id];
            return <tr key={account.id}>
              <td><div className="admin-inline">
                <strong>{account.username}</strong>
                {currentUser && <Badge>Bạn</Badge>}
              </div></td>
              <td><Badge tone={account.role === 'admin' ? 'info' : 'neutral'}>{account.role}</Badge></td>
              <td><Badge tone={account.disabled ? 'neutral' : 'success'}>{account.disabled ? 'Đã vô hiệu hóa' : 'Đang hoạt động'}</Badge></td>
              <td>
                <div className="admin-row-actions" aria-busy={busy}>
                  <button className="admin-button compact" type="button" disabled={busy}
                    onClick={() => openDialog('reset', account)}>Đặt lại mật khẩu</button>
                  <button className="admin-button compact" type="button" disabled={busy}
                    onClick={() => manage(account, {action: 'role', role: nextRole}, 'Đã cập nhật vai trò.')}>
                    {busy ? 'Đang cập nhật…' : 'Chuyển thành ' + nextRole}
                  </button>
                  {account.disabled ? <button className="admin-button compact" type="button" disabled={busy}
                    onClick={() => manage(account, {action: 'enable'}, 'Đã kích hoạt tài khoản.')}>
                    {busy ? 'Đang cập nhật…' : 'Kích hoạt'}
                  </button> : <button className="admin-button compact danger" type="button" disabled={busy || lastAdmin}
                    title={lastAdmin ? 'Quản trị viên đang hoạt động cuối cùng không thể bị vô hiệu hóa.' : undefined}
                    onClick={() => openDialog('disable', account)}>Vô hiệu hóa</button>}
                </div>
              </td>
            </tr>;
          })}
        </tbody>
      </table>
    </div>}

    {dialog?.type === 'create' && <AdminDialog title={createTitle} busy={dialogBusy} message={dialogMessage} onClose={closeDialog}>
      <form className="admin-form" onSubmit={event => {
        event.preventDefault();
        const data = Object.fromEntries(new FormData(event.currentTarget));
        run(async () => {
          await call('accounts', {username: data.username, password: data.password, role: bootstrap ? 'admin' : data.role});
          setDialog(null);
          await load();
          return 'Đã tạo tài khoản.';
        }, 'accountDialog');
      }}>
        <div>
          <label htmlFor="create-username">Tên đăng nhập</label>
          <input className="admin-input" id="create-username" name="username" required autoComplete="off" aria-describedby="create-username-note" />
          <small className="admin-form-note" id="create-username-note">3–64 ký tự. Dùng a–z, 0–9, dấu chấm, gạch dưới hoặc gạch nối.</small>
        </div>
        <div>
          <label htmlFor="create-password">Mật khẩu</label>
          <input className="admin-input" id="create-password" name="password" type="password" required
            minLength={MIN_PASSWORD} autoComplete="new-password" aria-describedby="create-password-note" />
          <small className="admin-form-note" id="create-password-note">Tối thiểu 12 ký tự.</small>
        </div>
        {!bootstrap && <div>
          <label htmlFor="create-role">Vai trò</label>
          <select className="admin-input" id="create-role" name="role" defaultValue="viewer">
            <option value="viewer">viewer</option>
            <option value="admin">admin</option>
          </select>
        </div>}
        <div className="admin-dialog-footer">
          <button className="admin-button" type="button" disabled={dialogBusy} onClick={closeDialog}>Hủy</button>
          <button className="admin-button primary" disabled={dialogBusy}>{dialogBusy ? 'Đang tạo…' : 'Tạo tài khoản'}</button>
        </div>
      </form>
    </AdminDialog>}

    {dialog?.type === 'reset' && <AdminDialog title="Đặt lại mật khẩu" busy={dialogBusy} message={dialogMessage} onClose={closeDialog}>
      <form className="admin-form" onSubmit={event => {
        event.preventDefault();
        const password = new FormData(event.currentTarget).get('password');
        manage(dialog.account, {action: 'reset_password', password}, 'Đã đặt lại mật khẩu.', true);
      }}>
        <p>Đặt mật khẩu mới cho <strong>{dialog.account.username}</strong>.</p>
        <div>
          <label htmlFor="reset-password">Mật khẩu mới</label>
          <input className="admin-input" id="reset-password" name="password" type="password" required
            minLength={MIN_PASSWORD} autoComplete="new-password" aria-describedby="reset-password-note" />
          <small className="admin-form-note" id="reset-password-note">Tối thiểu 12 ký tự.</small>
        </div>
        <div className="admin-dialog-footer">
          <button className="admin-button" type="button" disabled={dialogBusy} onClick={closeDialog}>Hủy</button>
          <button className="admin-button primary" disabled={dialogBusy}>{dialogBusy ? 'Đang đặt lại…' : 'Xác nhận đặt lại'}</button>
        </div>
      </form>
    </AdminDialog>}

    {dialog?.type === 'disable' && <AdminDialog title="Vô hiệu hóa" busy={dialogBusy} message={dialogMessage} onClose={closeDialog}>
      <div className="admin-form">
        <p><strong>{dialog.account.username}</strong> sẽ mất quyền truy cập cho đến khi tài khoản được kích hoạt lại.</p>
        <div className="admin-dialog-footer">
          <button className="admin-button" type="button" disabled={dialogBusy} onClick={closeDialog}>Hủy</button>
          <button className="admin-button danger" type="button" disabled={dialogBusy}
            onClick={() => manage(dialog.account, {action: 'disable'}, 'Đã vô hiệu hóa tài khoản.', true)}>
            {dialogBusy ? 'Đang vô hiệu hóa…' : 'Vô hiệu hóa'}
          </button>
        </div>
      </div>
    </AdminDialog>}
  </section>;
}
