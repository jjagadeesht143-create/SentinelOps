const API_BASE = import.meta.env.VITE_API_BASE_URL || '';

async function request(path, options = {}) {
  const res = await fetch(`${API_BASE}${path}`, {
    headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
    ...options,
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = body.detail || JSON.stringify(body);
    } catch { /* keep status text */ }
    throw new Error(`${res.status}: ${detail}`);
  }
  if (res.status === 204) return null;
  return res.json();
}

export const api = {
  overview: () => request('/api/v1/dashboard/overview'),
  analytics: () => request('/api/v1/dashboard/analytics'),
  incidents: (params = {}) => {
    const q = new URLSearchParams(Object.entries(params).filter(([, v]) => v));
    const suffix = q.toString() ? `?${q}` : '';
    return request(`/api/v1/incidents${suffix}`);
  },
  incident: (id) => request(`/api/v1/incidents/${id}`),
  diagnosis: (id) => request(`/api/v1/incidents/${id}/diagnosis`),
  patchForIncident: (id) => request(`/api/v1/incidents/${id}/patch`),
  diagnose: (id) => request(`/api/v1/incidents/${id}/diagnose`, { method: 'POST' }),
  startWorkflow: (id) => request(`/api/v1/incidents/${id}/workflows`, { method: 'POST' }),
  workflows: (params = {}) => {
    const q = new URLSearchParams(Object.entries(params).filter(([, v]) => v));
    const suffix = q.toString() ? `?${q}` : '';
    return request(`/api/v1/workflows${suffix}`);
  },
  workflow: (id) => request(`/api/v1/workflows/${id}`),
  workflowHistory: (id) => request(`/api/v1/workflows/${id}/history`),
  workflowReport: (id) => request(`/api/v1/workflows/${id}/report`),
  approve: (id, reviewer, comment) =>
    request(`/api/v1/workflows/${id}/approve`, { method: 'POST', body: JSON.stringify({ reviewer, comment: comment || null }) }),
  reject: (id, reviewer, comment) =>
    request(`/api/v1/workflows/${id}/reject`, { method: 'POST', body: JSON.stringify({ reviewer, comment: comment || null }) }),
  cancelWorkflow: (id) => request(`/api/v1/workflows/${id}/cancel`, { method: 'POST' }),
  retryWorkflow: (id) => request(`/api/v1/workflows/${id}/retry`, { method: 'POST' }),
  monitoringStatus: () => request('/api/v1/monitoring/status'),
  monitoringEvents: (limit = 50) => request(`/api/v1/monitoring/events?limit=${limit}`),
  monitoringStart: () => request('/api/v1/monitoring/start', { method: 'POST' }),
  monitoringStop: () => request('/api/v1/monitoring/stop', { method: 'POST' }),
  monitoringPoll: () => request('/api/v1/monitoring/poll', { method: 'POST' }),
  health: () => request('/health'),
};

export function eventsSocketUrl() {
  if (API_BASE) return `${API_BASE.replace(/^http/, 'ws')}/api/v1/ws/events`;
  const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${proto}//${window.location.host}/api/v1/ws/events`;
}
