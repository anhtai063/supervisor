'use client';

import {useEffect, useId, useRef} from 'react';

export function Brand() {
  return <div className="admin-brand">
    <span className="admin-brand-mark" aria-hidden="true" />
    Supervisor
  </div>;
}

export function Badge({tone = 'neutral', children}) {
  return <span className={'admin-badge ' + tone}>{children}</span>;
}

export function Feedback({message}) {
  return <div className={'admin-feedback' + (message?.error ? ' error' : '')} role="status">
    {message?.text}
  </div>;
}

export function AdminDialog({title, children, busy, message, onClose}) {
  const ref = useRef(null);
  const titleId = useId();

  useEffect(() => {
    const dialog = ref.current;
    const opener = document.activeElement;
    dialog.showModal();
    return () => {
      dialog.close();
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus();
    };
  }, []);

  return <dialog className="admin-dialog" ref={ref} aria-labelledby={titleId} aria-busy={busy}
    onCancel={event => {
      event.preventDefault();
      if (!busy) onClose();
    }}>
    <h2 id={titleId}>{title}</h2>
    <Feedback message={message} />
    {children}
  </dialog>;
}

export function PageHeader({id, title, description, action}) {
  return <header className="admin-section-header">
    <div>
      <h1 className="text-2xl font-bold tracking-tight" id={id}>{title}</h1>
      {description && <p className="admin-muted">{description}</p>}
    </div>
    {action}
  </header>;
}
