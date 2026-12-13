'use client';

import {useEffect, useState} from 'react';
import {PageHeader} from '../../_modules/shared/admin-ui';
import {useAdmin} from '../../_modules/session/admin-context';

const endpoint = 'reviewer-provider';

function savedFields({base_url, strong_model, cheap_model}) {
  return {base_url, strong_model, cheap_model};
}

function normalizeApiUrl(value) {
  return value.trim().replace(/\/+$/, '').replace(/^https?:\/\/[^/]+/i, origin => origin.toLowerCase());
}

export default function LlmSettingsPage() {
  const {call, run, pending} = useAdmin();
  const [saved, setSaved] = useState(null);
  const [draft, setDraft] = useState(null);
  const [loadError, setLoadError] = useState('');
  const [loadAttempt, setLoadAttempt] = useState(0);
  const busy = pending.llm;
  const hasKeyForUrl = saved?.has_api_key && normalizeApiUrl(draft?.base_url ?? '') === saved.base_url;

  useEffect(() => {
    let active = true;
    call(endpoint).then(
      value => {
        if (!active) return;
        setSaved(value);
        setDraft(savedFields(value));
      },
      error => { if (active) setLoadError(error.message); },
    );
    return () => { active = false; };
  }, [call, loadAttempt]);

  function edit(event) {
    const {form, name, value} = event.target;
    if (name === 'base_url' && draft.base_url && normalizeApiUrl(value) !== normalizeApiUrl(draft.base_url)) {
      form.elements.namedItem('api_key').value = '';
    }
    setDraft(current => ({...current, [name]: value}));
  }

  function submit(event) {
    event.preventDefault();
    const keyInput = event.currentTarget.elements.namedItem('api_key');
    run(async () => {
      const value = await call(endpoint, {
        base_url: draft.base_url.trim(),
        api_key: keyInput.value,
        strong_model: draft.strong_model.trim(),
        cheap_model: draft.cheap_model.trim(),
      });
      keyInput.value = '';
      setSaved(value);
      setDraft(savedFields(value));
      return 'Cả hai model đã qua thử kết nối. Đã lưu cấu hình.';
    }, 'llm');
  }

  return <section className="admin-section" aria-labelledby="llm-title">
    <PageHeader id="llm-title" title="Cấu hình LLM"
      description="Dùng chung một endpoint OpenAI Responses cho hai model của Reviewer." />
    {loadError && <div>
      <p role="alert">{loadError}</p>
      <button type="button" className="admin-button" onClick={() => {
        setLoadError('');
        setLoadAttempt(attempt => attempt + 1);
      }}>Tải lại cấu hình</button>
    </div>}
    {!saved && !loadError && <p role="status">Đang tải cấu hình…</p>}
    {saved && draft && <form className="admin-form admin-card admin-padded admin-security" onSubmit={submit}>
      {!saved.enabled && <p role="status">Môi trường này chưa bật kho lưu trữ khóa.</p>}
      <div>
        <label htmlFor="llm-url">URL API</label>
        <input className="admin-input" id="llm-url" name="base_url" type="url" autoComplete="off"
          aria-describedby="llm-url-note" spellCheck={false} required maxLength={1024}
          placeholder="https://api.example.com/v1" value={draft.base_url} onChange={edit}
          disabled={busy || !saved.enabled} />
        <small className="admin-form-note" id="llm-url-note">Nhập URL gốc của API đã được cho phép trên môi trường này.</small>
      </div>
      <div>
        <label htmlFor="llm-key">API key</label>
        <input className="admin-input" id="llm-key" name="api_key" type="password"
          placeholder={hasKeyForUrl ? 'Đã lưu' : undefined} aria-describedby="llm-key-note"
          autoComplete="new-password" maxLength={2048} disabled={busy || !saved.enabled} />
        <small className="admin-form-note" id="llm-key-note">
          {hasKeyForUrl ? 'Để trống để giữ API key đã lưu cho URL này.' : 'Nhập API key nếu URL đang nhập yêu cầu khóa.'}
        </small>
      </div>
      <div>
        <label htmlFor="llm-strong">Model strong</label>
        <input className="admin-input" id="llm-strong" name="strong_model" autoComplete="off"
          aria-describedby="llm-strong-note" spellCheck={false} required maxLength={200}
          value={draft.strong_model} onChange={edit} disabled={busy || !saved.enabled} />
        <small className="admin-form-note" id="llm-strong-note">Chọn model có khả năng suy luận sâu cho các ca review phức tạp.</small>
      </div>
      <div>
        <label htmlFor="llm-cheap">Model cheap</label>
        <input className="admin-input" id="llm-cheap" name="cheap_model" autoComplete="off"
          aria-describedby="llm-cheap-note" spellCheck={false} required maxLength={200}
          value={draft.cheap_model} onChange={edit} disabled={busy || !saved.enabled} />
        <small className="admin-form-note" id="llm-cheap-note">Dùng cho bước kiểm tra Reviewer khi kích hoạt dự án.</small>
      </div>
      <div>
        <button className="admin-button primary" disabled={busy || !saved.enabled}>
          {busy ? 'Đang thử kết nối…' : 'Thử kết nối và lưu'}
        </button>
        <small className="admin-form-note">Cấu hình được lưu sau khi cả hai model vượt qua thử kết nối.</small>
      </div>
    </form>}
  </section>;
}
