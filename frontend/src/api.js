// Thin fetch wrappers for every backend endpoint (engine/api.py). Centralized
// here so components never construct request bodies/URLs by hand.

async function get(path) {
  const res = await fetch(path);
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || res.statusText);
  return res.json();
}

async function post(path, body) {
  const res = await fetch(path, {
    method: 'POST',
    headers: body ? { 'Content-Type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || res.statusText);
  return res.json();
}

export const api = {
  // Chat
  chat: (message) => post('/chat', { message }),

  // State
  state: () => get('/state'),
  cost: () => get('/cost'),
  sessionInfo: () => get('/session-info'),
  history: () => get('/history'),
  startText: () => get('/start-text'),
  sessionReset: () => post('/session/reset'),
  fullReset: () => post('/session/full-reset'),
  startSession: (payload) => post('/session/start', payload),

  // Projects
  listProjects: () => get('/projects'),
  projectRoster: (name) => get(`/projects/${encodeURIComponent(name)}/roster`),
  switchProject: (name) => post('/projects/switch', { name }),
};
