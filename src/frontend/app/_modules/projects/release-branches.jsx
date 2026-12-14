'use client';

import {useEffect, useState} from 'react';
import {Feedback} from '../shared/admin-ui';
import {formValues} from '../shared/form-values';

const modes = {manual: 'Thủ công', integration: 'Qua nhánh tích hợp', direct: 'Trực tiếp vào nhánh chính'};

export default function ReleaseBranches({project, admin, call}) {
  const path = 'projects/' + project.id + '/release-branches';
  const [branches, setBranches] = useState(undefined);
  const [status, setStatus] = useState(null);
  const [saving, setSaving] = useState(false);
  const [mode, setMode] = useState('manual');
  const [automatic, setAutomatic] = useState(false);

  useEffect(() => {
    let active = true;
    call(path).then(result => {
      if (active) {
        setBranches(result);
        setMode(result?.mode ?? 'manual');
        setAutomatic(result?.auto_merge === true);
      }
    }).catch(error => {
      if (active) setStatus({text: error.message, error: true});
    });
    return () => { active = false; };
  }, [path, call]);

  async function save(event) {
    event.preventDefault();
    const data = formValues(event.currentTarget);
    if (mode === 'direct') data.review_branch = data.main_branch;
    data.auto_merge = automatic;
    setSaving(true);
    setStatus(null);
    try {
      setBranches(await call(path, data));
      setStatus({text: 'Đã lưu cấu hình nhánh.'});
    } catch (error) {
      setStatus({text: error.message, error: true});
    } finally {
      setSaving(false);
    }
  }

  return <section className="admin-section space-y-2" aria-label="Cấu hình nhánh phát hành">
    <h4 className="font-semibold">Nhánh phát hành</h4>
    <dl className="admin-inline">
      <dt>Nhánh xác minh</dt>
      <dd><code className="break-all">{project.git_branch}</code></dd>
    </dl>
    {branches === undefined ? <p>{status?.text || 'Đang tải cấu hình…'}</p> : admin ?
      <form className="admin-form" onSubmit={save}>
        <label className="grid gap-1">Quy trình hợp nhất
          <select className="admin-input" name="mode" value={mode} disabled={saving}
            onChange={event => { setMode(event.target.value); setAutomatic(false); }}>
            {Object.entries(modes).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select>
        </label>
        {mode !== 'direct' && <label className="grid gap-1">Nhánh đích để review
          <input className="admin-input" name="review_branch" required maxLength={200}
            defaultValue={branches?.mode === 'direct' ? '' : branches?.review_branch ?? ''}
            onChange={() => setAutomatic(false)} disabled={saving} placeholder="release/review" />
        </label>}
        <label className="grid gap-1">Nhánh chính
          <input className="admin-input" name="main_branch" required maxLength={200}
            defaultValue={branches?.main_branch ?? ''} onChange={() => setAutomatic(false)}
            disabled={saving} placeholder="main" />
        </label>
        {mode !== 'manual' && <label>
          <input type="checkbox" checked={automatic} disabled={saving}
            onChange={event => setAutomatic(event.target.checked)} /> Cho phép tự động hợp nhất khi đã duyệt và đủ điều kiện
        </label>}
        <button className="admin-button primary justify-self-start"
          disabled={saving}>{saving ? 'Đang lưu…' : 'Lưu cấu hình'}</button>
        <Feedback message={status} />
      </form> : branches ?
        <dl>
          <dt>Quy trình hợp nhất</dt><dd>{modes[branches.mode ?? 'manual']}</dd>
          <dt>Tự động hợp nhất</dt><dd>{branches.auto_merge ? 'Cho phép' : 'Tắt'}</dd>
          <dt>Nhánh đích để review</dt><dd>{branches.review_branch}</dd>
          <dt>Nhánh chính</dt><dd>{branches.main_branch}</dd>
        </dl> : <p>Chưa cấu hình nhánh phát hành.</p>}
  </section>;
}
