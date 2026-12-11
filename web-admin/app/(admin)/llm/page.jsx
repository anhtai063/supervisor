'use client';

import {useEffect, useState} from 'react';
import {PageHeader} from '../../admin-ui';
import {useAdmin} from '../admin-shell';

const endpoint = 'reviewer-provider';

export default function LlmSettingsPage() {
  const {call, run, pending} = useAdmin();
  const [saved, setSaved] = useState(null);
  const [loadError, setLoadError] = useState('');
  const busy = pending.llm;

  useEffect(() => {
    let active = true;
    call(endpoint).then(
      value => { if (active) setSaved(value); },
      error => { if (active) setLoadError(error.message); },
    );
    return () => { active = false; };
  }, [call]);

  function submit(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    run(async () => {
      const value = await call(endpoint, {
        base_url: fields.get('base_url').trim(),
        api_key: fields.get('api_key'),
        strong_model: fields.get('strong_model').trim(),
        cheap_model: fields.get('cheap_model').trim(),
      });
      form.elements.api_key.value = '';
      setSaved(value);
      return 'Đã thử kết nối và lưu cấu hình cho cả hai model.';
    }, 'llm');
  }

  return <section className="admin-section" aria-labelledby="llm-title">
    <PageHeader id="llm-title" title="Cấu hình LLM"
      description="Kết nối Reviewer với endpoint tương thích OpenAI Responses." />
    {loadError && <p role="alert">{loadError}</p>}
    {!saved && !loadError && <p role="status">Đang tải cấu hình…</p>}
    {saved && <form className="admin-form admin-card admin-padded admin-security" onSubmit={submit}>
      {!saved.enabled && <p role="status">Môi trường này chưa bật kho lưu trữ khóa.</p>}
      <div>
        <label htmlFor="llm-url">URL API</label>
        <input className="admin-input" id="llm-url" name="base_url" type="url" autoComplete="off"
          spellCheck={false} required maxLength={1024} placeholder="https://api.example.com/v1"
          defaultValue={saved.base_url} disabled={busy || !saved.enabled} />
      </div>
      <div>
        <label htmlFor="llm-key">API key</label>
        <input className="admin-input" id="llm-key" name="api_key" type="password"
          placeholder={saved.has_api_key ? 'Đã lưu' : undefined} aria-describedby="llm-key-note"
          autoComplete="new-password" maxLength={2048} disabled={busy || !saved.enabled} />
        <small className="admin-form-note" id="llm-key-note">
          {saved.has_api_key ? 'Để trống để dùng khóa đã lưu cho URL hiện tại.' : 'Có thể để trống nếu endpoint không yêu cầu khóa.'}
        </small>
      </div>
      <div>
        <label htmlFor="llm-strong">Model strong</label>
        <input className="admin-input" id="llm-strong" name="strong_model" autoComplete="off"
          aria-describedby="llm-strong-note" spellCheck={false} required maxLength={200}
          defaultValue={saved.strong_model} disabled={busy || !saved.enabled} />
        <small className="admin-form-note" id="llm-strong-note">Dùng cho phân tích và review cần suy luận sâu.</small>
      </div>
      <div>
        <label htmlFor="llm-cheap">Model cheap</label>
        <input className="admin-input" id="llm-cheap" name="cheap_model" autoComplete="off"
          aria-describedby="llm-cheap-note" spellCheck={false} required maxLength={200}
          defaultValue={saved.cheap_model} disabled={busy || !saved.enabled} />
        <small className="admin-form-note" id="llm-cheap-note">Dùng cho bước kiểm tra Reviewer khi kích hoạt dự án.</small>
      </div>
      <div>
        <button className="admin-button primary" disabled={busy || !saved.enabled}>
          {busy ? 'Đang thử kết nối…' : 'Thử kết nối và lưu'}
        </button>
      </div>
    </form>}
  </section>;
}
