'use client';

import {useEffect, useState} from 'react';

export default function EnvironmentProfile({base, admin, busy, call, run, onSaved}) {
  const [catalog, setCatalog] = useState(null);
  const [tools, setTools] = useState({});
  const [services, setServices] = useState([]);
  const [error, setError] = useState('');

  useEffect(() => {
    let current = true;
    Promise.all([call('environment-catalog'), call(base + '/environment-profile')])
      .then(([options, profile]) => {
        if (!current) return;
        setCatalog(options);
        setTools(profile?.tools || {});
        setServices(profile?.services || []);
        onSaved(Boolean(profile) && options.enabled);
      })
      .catch(failure => { if (current) setError(failure.message); });
    return () => { current = false; };
  }, [base, call, onSaved]);

  if (error) return <p role="alert">{error}</p>;
  if (!catalog) return null;
  const available = catalog.inventory.filter(tool => catalog.releases.some(release => release.name === tool.name));

  return <form aria-label="Environment profile" className="my-2 space-y-2" onSubmit={event => {
    event.preventDefault();
    run(async () => {
      const profile = await call(base + '/environment-profile', {tools, services});
      setTools(profile.tools);
      setServices(profile.services);
      onSaved(true);
    });
  }}>
    {!catalog.enabled && <p>The operator has not configured an environment catalog.</p>}
    {available.map(tool => <div key={tool.name}>
      <label htmlFor={'environment-tool-' + tool.name}>{tool.name}</label>{' '}
        <select id={'environment-tool-' + tool.name} className="rounded border"
          value={tools[tool.name] || ''} disabled={!admin || !catalog.enabled || busy}
          onChange={event => {
            const version = event.target.value;
            const selected = {...tools};
            if (version) selected[tool.name] = version;
            else delete selected[tool.name];
            setTools(selected);
            onSaved(false);
          }}>
          <option value="">Not required</option>
          {catalog.releases.filter(release => release.name === tool.name).map(release =>
            <option key={release.version} value={release.version}>{release.version}</option>
          )}
        </select>
      <p>{tool.version ? 'Host version: ' + tool.version : tool.available ? 'Host version unverified' : 'Not detected on host'}
        {tools[tool.name] && tool.compatible.includes(tools[tool.name]) && ' · compatible'}</p>
    </div>)}
    {catalog.services.map(service => <label className="block" key={service.id}>
      <input type="checkbox" checked={services.includes(service.id)} disabled={!admin || !catalog.enabled || busy}
        onChange={event => {
          setServices(event.target.checked ? [...services, service.id] : services.filter(id => id !== service.id));
          onSaved(false);
        }} /> {service.id} ({service.kind})
    </label>)}
    {admin && catalog.enabled && <button className="rounded border px-2" disabled={busy}>Save environment profile</button>}
  </form>;
}
