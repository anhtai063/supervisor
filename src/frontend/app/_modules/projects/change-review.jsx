'use client';

import {useCallback, useEffect, useState} from 'react';
import {AdminDialog, Badge} from '../shared/admin-ui';

export default function ChangeReview({call, project, workflow, onClose}) {
  const [items, setItems] = useState([]);
  const [context, setContext] = useState(null);
  const [grant, setGrant] = useState(null);
  const [identity, setIdentity] = useState(null);
  const [comment, setComment] = useState('');
  const [message, setMessage] = useState(null);
  const [busy, setBusy] = useState(true);
  const request = useCallback((action, data = {}) => call('change-review', {
    project_id: project.id, workflow_id: workflow, action, ...data,
  }), [call, project.id, workflow]);

  const run = useCallback(async operation => {
    setBusy(true);
    setMessage(null);
    try {
      await operation();
    } catch (error) {
      setMessage({error: true, text: error.message});
    } finally {
      setBusy(false);
    }
  }, []);

  useEffect(() => {
    run(async () => setItems(await request('list')));
  }, [request, run]);

  useEffect(() => {
    if (!grant || identity) return;
    let live = true;
    let timer;
    async function check() {
      try {
        const result = await request('identity', grant.binding);
        if (!live) return;
        if (result.user) setIdentity(result.user);
        else timer = setTimeout(check, 3000);
      } catch (error) {
        if (!live) return;
        setGrant(null);
        setMessage({error: true, text: error.message});
      }
    }
    timer = setTimeout(check, 2000);
    return () => { live = false; clearTimeout(timer); };
  }, [grant, identity, request]);

  function reset() {
    setGrant(null);
    setIdentity(null);
    setComment('');
    setContext(null);
  }

  function inspect(request_id) {
    reset();
    run(async () => setContext(await request('inspect', {request_id})));
  }

  function authorize() {
    const tab = window.open('about:blank', '_blank');
    if (tab) tab.opener = null;
    run(async () => {
      try {
        const binding = {request_id: context.request_id, marker: context.review_marker};
        const {url, state} = await request('authorize', binding);
        setGrant({binding: {...binding, state}, url});
        if (tab) tab.location.replace(url);
      } catch (error) {
        tab?.close();
        throw error;
      }
    });
  }

  function decide(event) {
    run(async () => {
      setIdentity(null);
      setGrant(null);
      setContext(null);
      const confirmed = await request('decide', {...grant.binding, event, comment});
      setContext(confirmed);
      setComment('');
      setMessage({text: 'Đã xác nhận quyết định trên GitHub.'});
    });
  }

  return <AdminDialog title={'Duyệt thay đổi · ' + project.name} busy={busy}
    onClose={onClose} message={message}>
    <div className="space-y-3">
      {busy && <p role="status">Đang đối chiếu với Supervisor…</p>}
      {!busy && !context && !items.length && !message && <p>Chưa có yêu cầu đã qua preflight.</p>}
      {!context && items.map(item =>
        <button type="button" className="admin-button block break-all" key={item.request_id}
          disabled={busy} onClick={() => inspect(item.request_id)}>
          #{item.pull_number} · {item.commit.slice(0, 10)} · {item.request_id}
        </button>)}
      {context && <>
        <div className="admin-inline">
          <a className="underline" href={context.pull_url} target="_blank" rel="noreferrer">
            PR #{context.pull_number}
          </a>
          <Badge tone="success">Preflight đạt</Badge>
          <Badge tone="info">{context.status}</Badge>
        </div>
        <p className="break-all">{context.branch} → {context.target_branch}</p>
        <p className="admin-mono break-all">Head {context.head_sha}<br />Base {context.base_sha}</p>
        <p className="break-all">{context.task_id} · Manifest {context.manifest_revision}</p>
        <p className="break-words">{context.criteria}</p>
        <a className="admin-button" href={context.diff_url} target="_blank" rel="noreferrer">
          Xem thay đổi theo SHA
        </a>
        {!grant && <button type="button" className="admin-button" disabled={busy} onClick={authorize}>
          Xác minh người duyệt qua GitHub
        </button>}
        {grant && !identity && <p role="status">Đang chờ xác minh. Nếu không thấy cửa sổ mới,{' '}
          <a className="underline" href={grant.url} target="_blank" rel="noreferrer">mở GitHub</a>.
        </p>}
        {identity && <div className="admin-form">
          <p>Gửi quyết định bằng tài khoản GitHub <strong>@{identity.login}</strong>.</p>
          <label>Nhận xét
            <textarea className="admin-input" value={comment} maxLength={3000}
              onChange={event => setComment(event.target.value)} />
          </label>
          <div className="admin-inline">
            <button className="admin-button danger" type="button" disabled={busy || !comment.trim()}
              onClick={() => decide('REQUEST_CHANGES')}>Yêu cầu sửa</button>
            <button className="admin-button primary" type="button" disabled={busy}
              onClick={() => decide('APPROVE')}>Phê duyệt</button>
          </div>
        </div>}
        <div className="admin-inline">
          <button type="button" className="admin-button compact" disabled={busy} onClick={reset}>Danh sách</button>
          <button type="button" className="admin-button compact" disabled={busy}
            onClick={() => inspect(context.request_id)}>Đọc lại trạng thái</button>
        </div>
      </>}
      <div className="admin-dialog-footer">
        <button type="button" className="admin-button" disabled={busy} onClick={onClose}>Đóng</button>
      </div>
    </div>
  </AdminDialog>;
}
