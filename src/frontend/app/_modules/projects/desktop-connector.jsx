'use client';

import {useCallback, useEffect, useState} from 'react';
import {AdminDialog, Badge} from '../shared/admin-ui';
import {formValues} from '../shared/form-values';

export default function DesktopConnector({project, call, onClose}) {
  const base = 'projects/' + project.id;
  const endpoint = base + '/connectors';
  const [devices, setDevices] = useState(null);
  const [workflows, setWorkflows] = useState([]);
  const [code, setCode] = useState('');
  const [pairing, setPairing] = useState(null);
  const [message, setMessage] = useState(null);
  const [busy, setBusy] = useState(true);

  const refresh = useCallback(async () => {
    setBusy(true);
    setMessage(null);
    setPairing(null);
    try {
      const [items, flows] = await Promise.all([call(endpoint), call(base + '/workflows')]);
      setDevices(items);
      setWorkflows(flows.filter(flow => !flow.stop_active));
    } catch (error) {
      setDevices(null);
      setMessage({error: true, text: error.message});
    } finally {
      setBusy(false);
    }
  }, [base, call, endpoint]);

  useEffect(() => { refresh(); }, [refresh]);
  useEffect(() => {
    if (!pairing) return;
    const timer = setTimeout(() => {
      setPairing(null);
      setMessage({text: 'Mã đã hết hạn. Làm mới để kiểm tra thiết bị đã kết nối.'});
    }, Date.parse(pairing.expires_at) - Date.now());
    return () => clearTimeout(timer);
  }, [pairing]);

  async function submit(data) {
    if (data.action === 'revoke' && !window.confirm('Thu hồi quyền truy cập của thiết bị này ngay?')) return;
    setBusy(true);
    setMessage(null);
    try {
      const result = await call(endpoint, data);
      if (data.action === 'revoke') {
        setDevices(items => items.map(item => item.id === data.id ? {...item, revoked: true} : item));
        setMessage({text: 'Đã thu hồi quyền truy cập.'});
      } else if (data.action === 'rotate') {
        const target = devices.find(item => item.id === data.id);
        setPairing({...result, name: target.name, workflow: target.workflow_id});
      } else {
        setCode('');
        setMessage({text: 'Đã duyệt thiết bị. CMD sẽ tự hoàn tất kết nối. Sau đó chọn Làm mới để xem thiết bị.'});
      }
    } catch (error) {
      setMessage({error: true, text: error.message});
    } finally {
      setBusy(false);
    }
  }

  return <AdminDialog title="Kết nối Codex Desktop" busy={busy} message={message} onClose={onClose}>
    <div className="space-y-4">
      <p className="break-words">{project.name} · <code>{project.key}</code></p>
      {pairing ? <section className="space-y-3">
        <h3 className="font-semibold break-all">Đổi khóa cho {pairing.name}</h3>
        <p className="admin-mono break-all">{pairing.workflow}</p>
        <p>Trên máy đã cài Supervisor Connector, mở terminal tại thư mục gốc của kho mã dự án và chạy lệnh sau.</p>
        {window.location.protocol !== 'https:' && <p>Thay SERVER bằng tên miền HTTPS của Supervisor, kèm cổng nếu cần.</p>}
        <code className="block break-all select-all">supervisor-connector link --server {window.location.protocol === 'https:' ? window.location.origin : 'https://SERVER'}</code>
        <p>Nhập mã dùng một lần khi được hỏi. Không gửi mã vào cuộc trò chuyện hoặc lưu trong kho mã.</p>
        <code className="admin-input block break-all select-all" translate="no">{pairing.code}</code>
        <p className="admin-muted">Mã hết hạn lúc {new Date(pairing.expires_at).toLocaleTimeString('vi-VN')}.
          Sau khi ghép nối, mở lại dự án trong Codex Desktop và chọn “Ẩn mã và làm mới” ở đây để xem thiết bị.</p>
      </section> : devices && <>
        {workflows.length ? <form className="admin-form" onSubmit={event => {
          event.preventDefault();
          const data = formValues(event.currentTarget);
          submit({action: 'approve', code: data.code, workflow_id: data.workflow_id});
        }}>
          <p>Chạy <code>supervisor init</code> tại thư mục dự án. Nhập mã từ CMD của thiết bị cần cấp quyền và chọn workflow.</p>
          <label>Mã thiết bị (6 ký tự)
            <input className="admin-input admin-mono" name="code" required minLength={6} maxLength={6}
              pattern="[A-Z0-9]{6}" autoComplete="off" spellCheck={false} value={code} disabled={busy}
              onChange={event => setCode(event.target.value.toUpperCase())} />
          </label>
          <label>Workflow
            <select className="admin-input" name="workflow_id" required>
              {workflows.map(flow => <option key={flow.id} value={flow.id}>{flow.id}</option>)}
            </select>
          </label>
          <button className="admin-button primary" disabled={busy}>Duyệt thiết bị</button>
        </form> : <p>Cần có workflow chưa bị dừng để ghép nối thiết bị.</p>}
        <section className="space-y-3">
          <h3 className="font-semibold">Thiết bị</h3>
          {!devices.length && <p className="admin-muted">Chưa có thiết bị nào.</p>}
          {devices.some(item => !item.revoked) && <p className="admin-muted">
            Khi đổi khóa, khóa cũ vẫn dùng được đến khi thiết bị nhập mã mới thành công.
          </p>}
          {devices.map(device => <div key={device.id} className="space-y-1">
            <div className="admin-inline">
              <strong className="break-all">{device.name}</strong>
              <Badge tone={device.revoked ? 'neutral' : 'success'}>{device.revoked ? 'Đã thu hồi' : 'Đã cấp quyền'}</Badge>
            </div>
            <p className="admin-mono break-all">{device.workflow_id}</p>
            <p className="admin-form-note break-all">Cấp lúc {new Date(device.issued_at).toLocaleString('vi-VN')} · {device.id}</p>
            {!device.revoked && <div className="admin-inline">
              <button type="button" className="admin-button compact"
                disabled={busy || !workflows.some(flow => flow.id === device.workflow_id)}
                onClick={() => submit({action: 'rotate', id: device.id})}>Đổi khóa</button>
              <button type="button" className="admin-button compact danger" disabled={busy}
                onClick={() => submit({action: 'revoke', id: device.id})}>Thu hồi</button>
            </div>}
          </div>)}
        </section>
      </>}
      <div className="admin-dialog-footer">
        <button type="button" className="admin-button" disabled={busy} onClick={refresh}>
          {busy ? 'Đang xử lý…' : pairing ? 'Ẩn mã và làm mới' : 'Làm mới'}
        </button>
        <button type="button" className="admin-button" disabled={busy} onClick={onClose}>Đóng</button>
      </div>
    </div>
  </AdminDialog>;
}
