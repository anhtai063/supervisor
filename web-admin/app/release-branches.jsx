'use client';

import {useEffect, useState} from 'react';

export default function ReleaseBranches({project, admin, call}) {
  const path = 'projects/' + project.id + '/release-branches';
  const [branches, setBranches] = useState(undefined);
  const [status, setStatus] = useState('');
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let active = true;
    call(path).then(result => {
      if (active) setBranches(result);
    }).catch(error => {
      if (active) setStatus(error.message);
    });
    return () => { active = false; };
  }, [path, call]);

  async function save(event) {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(event.currentTarget));
    setSaving(true);
    setStatus('');
    try {
      setBranches(await call(path, data));
      setStatus('Đã lưu cấu hình nhánh.');
    } catch (error) {
      setStatus(error.message);
    } finally {
      setSaving(false);
    }
  }

  return <section className="space-y-2 rounded bg-white p-4" aria-label="Cấu hình nhánh phát hành">
    <h3 className="font-semibold">Nhánh phát hành</h3>
    {branches === undefined ? <p>{status || 'Đang tải cấu hình…'}</p> : admin ?
      <form className="grid gap-3" onSubmit={save}>
        <label className="grid gap-1">Nhánh nhận PR/MR để review
          <input className="rounded border p-2" name="review_branch" required maxLength={200}
            defaultValue={branches?.review_branch ?? ''} disabled={saving} placeholder="release/review" />
        </label>
        <label className="grid gap-1">Nhánh chính
          <input className="rounded border p-2" name="main_branch" required maxLength={200}
            defaultValue={branches?.main_branch ?? ''} disabled={saving} placeholder="main" />
        </label>
        <button className="justify-self-start rounded bg-slate-900 px-4 py-2 text-white disabled:opacity-50"
          disabled={saving}>{saving ? 'Đang lưu…' : 'Lưu cấu hình'}</button>
        <p role="status">{status}</p>
      </form> : branches ?
        <dl>
          <dt>Nhánh nhận PR/MR để review</dt><dd>{branches.review_branch}</dd>
          <dt>Nhánh chính</dt><dd>{branches.main_branch}</dd>
        </dl> : <p>Chưa cấu hình nhánh phát hành.</p>}
  </section>;
}
