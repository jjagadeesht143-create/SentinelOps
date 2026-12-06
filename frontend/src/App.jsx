import { useCallback, useEffect, useRef, useState } from 'react';
import { api, eventsSocketUrl } from './api.js';

const PAGES = [
  ['overview', 'Overview'],
  ['monitoring', 'Live Monitoring'],
  ['incidents', 'Incidents'],
  ['workflow', 'AI Agent Workflow'],
  ['patches', 'Patch Review'],
  ['analytics', 'Analytics'],
];

function Chip({ value }) {
  return <span className={`chip ${value || ''}`}>{value || '—'}</span>;
}
function fmt(ts) { return ts ? new Date(ts).toLocaleString() : '—'; }
function useHashPage() {
  const [page, setPage] = useState(() => (window.location.hash || '#overview').slice(1));
  useEffect(() => {
    const on = () => setPage((window.location.hash || '#overview').slice(1));
    window.addEventListener('hashchange', on);
    return () => window.removeEventListener('hashchange', on);
  }, []);
  return [PAGES.some(([k]) => k === page) ? page : 'overview', (p) => { window.location.hash = p; }];
}

export default function App() {
  const [page, setPage] = useHashPage();
  const [live, setLive] = useState(false);
  const [feed, setFeed] = useState([]);
  const retryRef = useRef(0);
  const pushFeed = useCallback((msg) => {
    setFeed((prev) => [{ at: new Date().toLocaleTimeString(), type: msg.type, data: msg.data || {} }, ...prev].slice(0, 50));
  }, []);

  useEffect(() => {
    let socket; let timer; let closed = false;
    const connect = () => {
      socket = new WebSocket(eventsSocketUrl());
      socket.onopen = () => { retryRef.current = 0; setLive(true); };
      socket.onmessage = (ev) => {
        try {
          const msg = JSON.parse(ev.data);
          if (msg.type === 'connection.established') {
            (msg.data?.recent || []).slice().reverse().forEach(pushFeed);
          } else if (msg.type !== 'ping' && msg.type !== 'pong') pushFeed(msg);
        } catch { /* ignore malformed frames */ }
      };
      socket.onclose = () => {
        setLive(false);
        if (!closed) {
          const delay = Math.min(15000, 1000 * 2 ** retryRef.current++);
          timer = setTimeout(connect, delay);
        }
      };
      socket.onerror = () => { try { socket.close(); } catch { /* noop */ } };
    };
    connect();
    return () => { closed = true; clearTimeout(timer); try { socket?.close(); } catch { /* noop */ } };
  }, [pushFeed]);

  return (
    <div className="layout">
      <aside className="sidebar">
        <div className="brand">SentinelOps</div>
        <div className="brand-sub">Incident Response Copilot</div>
        {PAGES.map(([key, label]) => (
          <button key={key} className={`nav-btn ${page === key ? 'active' : ''}`} onClick={() => setPage(key)}>{label}</button>
        ))}
        <div className="small muted" style={{ marginTop: 18 }}>
          <span className={`live-dot ${live ? 'on' : ''}`} />
          {live ? 'Live events connected' : 'Live events offline — reconnecting'}
        </div>
        <div className="small muted">Approval records a decision only. Nothing is auto-applied or deployed.</div>
      </aside>
      <main className="main">
        {page === 'overview' && <Overview feed={feed} go={setPage} />}
        {page === 'monitoring' && <Monitoring />}
        {page === 'incidents' && <Incidents go={setPage} />}
        {page === 'workflow' && <WorkflowPage />}
        {page === 'patches' && <PatchReview />}
        {page === 'analytics' && <Analytics />}
      </main>
    </div>
  );
}

function Overview({ feed, go }) {
  const [data, setData] = useState(null); const [err, setErr] = useState('');
  const load = useCallback(() => { api.overview().then(setData).catch((e) => setErr(e.message)); }, []);
  useEffect(() => { load(); const t = setInterval(load, 15000); return () => clearInterval(t); }, [load]);
  return (
    <section>
      <h1 className="page-title">Overview</h1>
      <p className="page-sub">Real counts from the SentinelOps database. No demo data.</p>
      {err && <div className="error-box">{err}</div>}
      {!data && !err && <div className="empty">Loading overview…</div>}
      {data && <>
        <div className="grid">
          <div className="card"><div className="num">{data.total_incidents}</div><div className="lbl">Total incidents</div></div>
          <div className="card"><div className="num">{data.open_incidents}</div><div className="lbl">Open incidents</div></div>
          <div className="card"><div className="num">{data.critical_high_incidents}</div><div className="lbl">High severity</div></div>
          <div className="card"><div className="num">{data.verified_fixes}</div><div className="lbl">Verified fixes</div></div>
          <div className="card"><div className="num">{data.pending_approvals}</div><div className="lbl">Pending approvals</div></div>
          <div className="card"><div className="num">{data.monitoring_running ? 'On' : 'Off'}</div><div className="lbl">Live monitoring</div></div>
        </div>
        <div className="panel"><h3>Recent incident activity</h3>
          {data.recent_incidents.length === 0 ? <div className="empty">No incidents yet. Upload a log or start monitoring.</div> : (
            <table><thead><tr><th>Error</th><th>Severity</th><th>Status</th><th>Created</th></tr></thead>
              <tbody>{data.recent_incidents.map((i) => <tr key={i.id} className="clickable" onClick={() => go('incidents')}><td>{i.error_type}<div className="small muted">{i.error_message}</div></td><td><Chip value={i.severity} /></td><td>{i.status}</td><td>{fmt(i.created_at)}</td></tr>)}</tbody></table>)}
        </div>
        <div className="panel"><h3>Live event feed</h3>
          {feed.length === 0 ? <div className="empty">Waiting for live events…</div> : <div className="feed">{feed.map((f, idx) => <div key={idx}><strong>{f.type}</strong> <span className="muted">{f.at}</span><div className="muted">{JSON.stringify(f.data)}</div></div>)}</div>}
        </div>
      </>}
    </section>
  );
}

function Monitoring() {
  const [status, setStatus] = useState(null); const [events, setEvents] = useState([]); const [err, setErr] = useState(''); const [busy, setBusy] = useState(false);
  const load = useCallback(async () => {
    try { const [s, e] = await Promise.all([api.monitoringStatus(), api.monitoringEvents(50)]); setStatus(s); setEvents(e); setErr(''); }
    catch (e) { setErr(e.message); }
  }, []);
  useEffect(() => { load(); const t = setInterval(load, 5000); return () => clearInterval(t); }, [load]);
  const act = async (fn) => { setBusy(true); try { await fn(); await load(); } catch (e) { setErr(e.message); } finally { setBusy(false); } };
  const errors = events.filter((e) => ['file_missing', 'read_error', 'rotation_detected', 'truncation_detected'].includes(e.event_type));
  return (
    <section>
      <h1 className="page-title">Live Monitoring</h1>
      <p className="page-sub">Only server-configured files are monitored. Paths cannot be supplied from this page.</p>
      {err && <div className="error-box">{err}</div>}
      <div className="toolbar">
        <button className="primary" disabled={busy || status?.running} onClick={() => act(api.monitoringStart)}>Start monitoring</button>
        <button disabled={busy || !status?.running} onClick={() => act(api.monitoringStop)}>Stop monitoring</button>
        <button disabled={busy} onClick={() => act(api.monitoringPoll)}>Poll once</button>
        <span className="muted small">Status: {status ? (status.running ? 'running' : 'stopped') : 'loading'} · Sources: {status?.source_count ?? '—'} · Last poll: {fmt(status?.last_poll_at)}</span>
      </div>
      {status?.last_error && <div className="error-box">{status.last_error}</div>}
      <div className="panel"><h3>Configured log sources</h3>
        {!status || status.sources.length === 0 ? <div className="empty">No sources configured. Set SENTINELOPS_MONITOR_LOG_PATHS on the server.</div> : (
          <table><thead><tr><th>Source</th><th>Status</th><th>Incidents</th><th>Duplicates skipped</th><th>Last error</th></tr></thead>
            <tbody>{status.sources.map((s) => <tr key={s.source_id}><td>{s.label}<div className="small muted">{s.path}</div></td><td>{s.status}</td><td>{s.incidents_created}</td><td>{s.duplicates_skipped}</td><td>{s.last_error || '—'}</td></tr>)}</tbody></table>)}
      </div>
      <div className="panel"><h3>Recent detected events</h3>
        {events.length === 0 ? <div className="empty">No monitoring events recorded yet.</div> : (
          <table><thead><tr><th>Type</th><th>Source</th><th>Error</th><th>Message</th><th>When</th></tr></thead>
            <tbody>{events.map((e) => <tr key={e.id}><td>{e.event_type}</td><td>{e.source_label}</td><td>{e.error_type || '—'}</td><td>{e.message}</td><td>{fmt(e.created_at)}</td></tr>)}</tbody></table>)}
      </div>
      <div className="panel"><h3>Monitoring errors</h3>
        {errors.length === 0 ? <div className="empty">No monitoring errors.</div> : <table><thead><tr><th>Type</th><th>Source</th><th>Detail</th><th>When</th></tr></thead><tbody>{errors.map((e) => <tr key={e.id}><td>{e.event_type}</td><td>{e.source_label}</td><td>{e.detail || e.message}</td><td>{fmt(e.created_at)}</td></tr>)}</tbody></table>}
      </div>
    </section>
  );
}

function Incidents({ go }) {
  const [items, setItems] = useState([]); const [err, setErr] = useState('');
  const [search, setSearch] = useState(''); const [severity, setSeverity] = useState(''); const [statusF, setStatusF] = useState('');
  const [selected, setSelected] = useState(null); const [diagnosis, setDiagnosis] = useState(null); const [busy, setBusy] = useState(false);
  const load = useCallback(async () => {
    try { setItems(await api.incidents({ search, severity, status: statusF })); setErr(''); } catch (e) { setErr(e.message); }
  }, [search, severity, statusF]);
  useEffect(() => { load(); }, [load]);
  const open = async (inc) => {
    setSelected(inc); setDiagnosis(null);
    try { setDiagnosis(await api.diagnosis(inc.id)); } catch { setDiagnosis(null); }
  };
  const act = async (fn) => { setBusy(true); try { await fn(); await load(); if (selected) await open(selected); } catch (e) { setErr(e.message); } finally { setBusy(false); } };
  return (
    <section>
      <h1 className="page-title">Incidents</h1>
      <p className="page-sub">Search and filter real incidents. Select a row for traceback and diagnosis.</p>
      {err && <div className="error-box">{err}</div>}
      <div className="toolbar">
        <input placeholder="Search error, message, file…" value={search} onChange={(e) => setSearch(e.target.value)} />
        <select value={severity} onChange={(e) => setSeverity(e.target.value)}><option value="">All severities</option><option>high</option><option>medium</option><option>low</option></select>
        <select value={statusF} onChange={(e) => setStatusF(e.target.value)}><option value="">All statuses</option><option>detected</option><option>diagnosed</option></select>
        <button onClick={load}>Refresh</button>
      </div>
      <div className="panel">
        {items.length === 0 ? <div className="empty">No incidents match these filters.</div> : (
          <table><thead><tr><th>Error</th><th>Severity</th><th>Status</th><th>File</th><th>Created</th></tr></thead>
            <tbody>{items.map((i) => <tr key={i.id} className="clickable" onClick={() => open(i)}><td>{i.error_type}<div className="small muted">{i.error_message}</div></td><td><Chip value={i.severity} /></td><td>{i.status}</td><td>{i.filename}</td><td>{fmt(i.created_at)}</td></tr>)}</tbody></table>)}
      </div>
      {selected && <div className="panel"><h3>Incident detail — {selected.error_type}</h3>
        <p className="small muted">{selected.id} · {selected.filename} · {fmt(selected.created_at)}</p>
        <p>{selected.error_message}</p>
        {selected.traceback && <><div className="lbl">Traceback</div><pre className="tb">{selected.traceback}</pre></>}
        {diagnosis ? <p className="small">Diagnosis: <strong>{diagnosis.category}</strong> — {diagnosis.root_cause} (confidence {diagnosis.confidence})</p> : <p className="small muted">No diagnosis yet.</p>}
        <div className="toolbar">
          <button disabled={busy} onClick={() => act(() => api.diagnose(selected.id))}>Run Diagnoser</button>
          <button className="primary" disabled={busy} onClick={() => act(async () => { await api.startWorkflow(selected.id); go('workflow'); })}>Start Supervisor workflow</button>
        </div>
      </div>}
    </section>
  );
}

function WorkflowPage() {
  const [items, setItems] = useState([]); const [err, setErr] = useState('');
  const [detail, setDetail] = useState(null); const [history, setHistory] = useState(null); const [busy, setBusy] = useState(false);
  const load = useCallback(async () => { try { setItems(await api.workflows()); setErr(''); } catch (e) { setErr(e.message); } }, []);
  useEffect(() => { load(); const t = setInterval(load, 10000); return () => clearInterval(t); }, [load]);
  const open = async (w) => { try { const [d, h] = await Promise.all([api.workflow(w.id), api.workflowHistory(w.id)]); setDetail(d); setHistory(h); } catch (e) { setErr(e.message); } };
  const agentStatus = (name) => {
    if (!detail) return '—';
    const rows = detail.executions.filter((x) => x.agent_name === name);
    return rows.length ? rows[rows.length - 1].status : 'not run';
  };
  return (
    <section>
      <h1 className="page-title">AI Agent Workflow</h1>
      <p className="page-sub">Diagnoser → Fixer → Verifier under the Supervisor. Failed and inconclusive states are shown explicitly.</p>
      {err && <div className="error-box">{err}</div>}
      <div className="panel">
        {items.length === 0 ? <div className="empty">No workflows yet. Start one from an incident.</div> : (
          <table><thead><tr><th>Workflow</th><th>Status</th><th>Stage</th><th>Retries</th><th>Created</th></tr></thead>
            <tbody>{items.map((w) => <tr key={w.id} className="clickable" onClick={() => open(w)}><td>{w.id.slice(0, 8)}…<div className="small muted">incident {w.incident_id.slice(0, 8)}…</div></td><td><Chip value={w.status} /></td><td>{w.stage}</td><td>{w.retry_count}</td><td>{fmt(w.created_at)}</td></tr>)}</tbody></table>)}
      </div>
      {detail && <div className="panel"><h3>Workflow detail</h3>
        <div className="grid">
          <div className="card"><div className="lbl">Diagnoser</div><div>{agentStatus('diagnoser')}</div></div>
          <div className="card"><div className="lbl">Fixer</div><div>{agentStatus('fixer')}</div></div>
          <div className="card"><div className="lbl">Verifier</div><div>{agentStatus('verifier')}</div></div>
          <div className="card"><div className="lbl">Supervisor</div><div>{detail.status} · {detail.stage}</div></div>
        </div>
        {detail.error && <div className="error-box">{detail.error}</div>}
        <table><thead><tr><th>Agent</th><th>Stage</th><th>Status</th><th>Attempt</th><th>Duration</th><th>Error</th></tr></thead>
          <tbody>{detail.executions.map((x) => <tr key={x.id}><td>{x.agent_name}</td><td>{x.stage}</td><td><Chip value={x.status} /></td><td>{x.attempt}</td><td>{x.duration_ms} ms</td><td>{x.error || '—'}</td></tr>)}</tbody></table>
        <div className="toolbar" style={{ marginTop: 12 }}>
          <button disabled={busy} onClick={async () => { setBusy(true); try { await api.retryWorkflow(detail.id); await load(); await open(detail); } catch (e) { setErr(e.message); } finally { setBusy(false); } }}>Retry workflow</button>
          <button className="danger" disabled={busy} onClick={async () => { setBusy(true); try { await api.cancelWorkflow(detail.id); await load(); await open(detail); } catch (e) { setErr(e.message); } finally { setBusy(false); } }}>Cancel workflow</button>
        </div>
        {detail.approval && <p className="small">Human decision: <strong>{detail.approval.decision}</strong> by {detail.approval.reviewer} at {fmt(detail.approval.created_at)}{detail.approval.comment ? ` — ${detail.approval.comment}` : ''}</p>}
      </div>}
      {history && <div className="panel"><h3>Workflow history</h3>
        <table><thead><tr><th>From</th><th>To</th><th>Stage</th><th>Actor</th><th>When</th></tr></thead>
          <tbody>{history.transitions.map((t) => <tr key={t.id}><td>{t.from_status || '—'}</td><td><Chip value={t.to_status} /></td><td>{t.stage}</td><td>{t.actor}</td><td>{fmt(t.created_at)}</td></tr>)}</tbody></table>
      </div>}
    </section>
  );
}

function DiffView({ diff }) {
  const cls = (line) => line.startsWith('+') && !line.startsWith('+++') ? 'diff-line diff-add'
    : line.startsWith('-') && !line.startsWith('---') ? 'diff-line diff-del'
    : line.startsWith('@@') ? 'diff-line diff-hunk'
    : line.startsWith('---') || line.startsWith('+++') || line.startsWith('diff ') || line.startsWith('index ') ? 'diff-line diff-meta'
    : 'diff-line';
  return <pre className="diff">{diff.split('\n').map((line, i) => <span key={i} className={cls(line)}>{line || ' '}</span>)}</pre>;
}

function PatchReview() {
  const [workflows, setWorkflows] = useState([]); const [err, setErr] = useState('');
  const [report, setReport] = useState(null); const [reviewer, setReviewer] = useState(''); const [comment, setComment] = useState(''); const [busy, setBusy] = useState(false);
  const load = useCallback(async () => { try { setWorkflows(await api.workflows()); } catch (e) { setErr(e.message); } }, []);
  useEffect(() => { load(); }, [load]);
  const open = async (w) => { try { setReport(await api.workflowReport(w.id)); setErr(''); } catch (e) { setErr(e.message); } };
  const decide = async (kind) => {
    if (!report || !reviewer.trim()) { setErr('Reviewer name is required.'); return; }
    setBusy(true);
    try { const fn = kind === 'approve' ? api.approve : api.reject; await fn(report.workflow.id, reviewer.trim(), comment); await open(report.workflow); await load(); }
    catch (e) { setErr(e.message); } finally { setBusy(false); }
  };
  const awaiting = workflows.filter((w) => w.status === 'awaiting_approval');
  return (
    <section>
      <h1 className="page-title">Patch Review</h1>
      <p className="page-sub">Proposed changes only. Approval records a decision — it never applies or deploys the patch.</p>
      {err && <div className="error-box">{err}</div>}
      <div className="panel"><h3>Workflows ({awaiting.length} awaiting approval)</h3>
        {workflows.length === 0 ? <div className="empty">No workflows yet.</div> : (
          <table><thead><tr><th>Workflow</th><th>Status</th><th>Patch</th><th>Verification</th></tr></thead>
            <tbody>{workflows.map((w) => <tr key={w.id} className="clickable" onClick={() => open(w)}><td>{w.id.slice(0, 8)}…</td><td><Chip value={w.status} /></td><td>{w.patch_id ? w.patch_id.slice(0, 8) + '…' : '—'}</td><td>{w.verification_id ? w.verification_id.slice(0, 8) + '…' : '—'}</td></tr>)}</tbody></table>)}
      </div>
      {report && <div className="panel"><h3>Review — workflow {report.workflow.id.slice(0, 8)}…</h3>
        <p className="small muted">{report.outcome}</p>
        {report.patch ? <>
          <p className="small">File: {report.patch.affected_file || '—'}{report.patch.affected_line ? `:${report.patch.affected_line}` : ''} · Status: {report.patch.status} · Diff available: {report.patch.diff_available ? 'yes' : 'no'}</p>
          <p>{report.patch.change_explanation}</p>
          <p className="small muted">{report.patch.suggested_fix}</p>
          {report.patch.proposed_diff ? <DiffView diff={report.patch.proposed_diff} /> : <div className="empty">No unified diff — suggestion only, nothing to apply.</div>}
        </> : <div className="empty">No patch proposal for this workflow yet.</div>}
        {report.verification && <p className="small">Verification: <Chip value={report.verification.status} /> {report.verification.summary}</p>}
        {report.approval ? <p className="small">Decision: <strong>{report.approval.decision}</strong> by {report.approval.reviewer} at {fmt(report.approval.created_at)}</p> : (
          <div className="toolbar">
            <input placeholder="Reviewer name (required)" value={reviewer} onChange={(e) => setReviewer(e.target.value)} />
            <input placeholder="Comment (optional)" value={comment} onChange={(e) => setComment(e.target.value)} style={{ flex: 1 }} />
            <button className="primary" disabled={busy || report.workflow.status !== 'awaiting_approval'} onClick={() => decide('approve')}>Approve</button>
            <button className="danger" disabled={busy || report.workflow.status !== 'awaiting_approval'} onClick={() => decide('reject')}>Reject</button>
          </div>)}
        {report.workflow.status !== 'awaiting_approval' && !report.approval && <p className="small muted">Approve/reject is enabled only when status is awaiting_approval with a passed verification.</p>}
      </div>}
    </section>
  );
}

function Bars({ data }) {
  const entries = Object.entries(data || {}).sort((a, b) => b[1] - a[1]);
  const max = Math.max(1, ...entries.map(([, v]) => v));
  if (!entries.length) return <div className="empty">No data yet.</div>;
  return <div>{entries.map(([k, v]) => <div className="bar-row" key={k}><span className="bar-label">{k}</span><span className="bar-track"><span className="bar-fill" style={{ width: `${(v / max) * 100}%`, display: 'block' }} /></span><strong>{v}</strong></div>)}</div>;
}

function Analytics() {
  const [data, setData] = useState(null); const [err, setErr] = useState('');
  useEffect(() => { api.analytics().then(setData).catch((e) => setErr(e.message)); }, []);
  const maxDay = data ? Math.max(1, ...data.incidents_by_day.map((d) => d.count)) : 1;
  return (
    <section>
      <h1 className="page-title">Analytics</h1>
      <p className="page-sub">Trends computed from stored incidents, diagnoses, verifications and approvals.</p>
      {err && <div className="error-box">{err}</div>}
      {!data && !err && <div className="empty">Loading analytics…</div>}
      {data && <>
        <div className="panel"><h3>Incident trends (last 14 days)</h3>
          <div className="day-chart">{data.incidents_by_day.map((d) => <div className="day-col" key={d.date}><div className="small">{d.count}</div><div className="day-bar" style={{ height: `${(d.count / maxDay) * 80 + 2}px` }} /><div className="small muted">{d.date.slice(5)}</div></div>)}</div>
        </div>
        <div className="panel"><h3>Severity distribution</h3><Bars data={data.severity_distribution} /></div>
        <div className="panel"><h3>Incident categories (diagnoses)</h3><Bars data={data.category_distribution} /></div>
        <div className="panel"><h3>Verification success / failure</h3><Bars data={data.verification_stats} /></div>
        <div className="panel"><h3>Workflow &amp; approval status</h3><Bars data={data.workflow_stats} /><Bars data={data.approval_stats} /></div>
      </>}
    </section>
  );
}
