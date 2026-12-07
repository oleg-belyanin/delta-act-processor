const API_BASE = '/api'

export class AuthError extends Error {
  constructor(message = 'unauthorized') {
    super(message)
    this.name = 'AuthError'
    this.status = 401
  }
}

let onUnauthorized = null
export function setUnauthorizedHandler(fn) {
  onUnauthorized = fn
}

function token() {
  return localStorage.getItem('act_token')
}

async function request(path, options = {}) {
  const headers = { 'Content-Type': 'application/json', ...options.headers }
  const t = token()
  if (t) headers['Authorization'] = `Bearer ${t}`

  // таймаут по умолчанию, если вызывающий код не передал свой signal
  const signal = options.signal || AbortSignal.timeout(30000)
  const resp = await fetch(`${API_BASE}${path}`, { ...options, headers, signal })

  if (resp.status === 401) {
    // на странице логина 401 = неверный пароль — не разлогиниваем и не редиректим
    if (!path.startsWith('/auth/login')) {
      localStorage.removeItem('act_token')
      localStorage.removeItem('act_user')
      onUnauthorized?.()
    }
    throw new AuthError()
  }
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: resp.statusText }))
    throw new Error(err.detail || err.message || resp.statusText)
  }
  return resp
}

export const api = {
  login: (username, password) =>
    request('/auth/login', { method: 'POST', body: JSON.stringify({ username, password }) }).then(r => r.json()),

  getActs: (params = {}, options = {}) => {
    const q = new URLSearchParams(params).toString()
    return request(`/acts?${q}`, options).then(r => r.json())
  },

  getAudit: (params = {}, options = {}) => {
    const clean = Object.fromEntries(Object.entries(params).filter(([, v]) => v !== '' && v != null))
    return request(`/audit?${new URLSearchParams(clean).toString()}`, options).then(r => r.json())
  },

  getActDetail: (id, options = {}) =>
    request(`/acts/${id}`, options).then(r => r.json()),

  getProtectedBlob: (path, options = {}) =>
    request(path, options).then(r => r.blob()),

  correctAct: (id, corrections, action) =>
    request(`/acts/${id}/correct`, { method: 'POST', body: JSON.stringify({ corrections, action }) }).then(r => r.json()),

  getAnalytics: (options = {}) =>
    request('/analytics/summary', options).then(r => r.json()),

  getEngineerAnalytics: (id, options = {}) =>
    request(`/analytics/engineers/${id}`, options).then(r => r.json()),

  getDataset: (options = {}) =>
    request('/finetuning/dataset?limit=50', options).then(r => r.json()),

  triggerTraining: () =>
    request('/finetuning/trigger', { method: 'POST' }).then(r => r.json()),

  startTraining: () =>
    request('/finetuning/train', { method: 'POST' }).then(r => r.json()),

  getTrainStatus: (options = {}) =>
    request('/finetuning/train/status', options).then(r => r.json()),

  getTrainingHistory: (options = {}) =>
    request('/finetuning/history', options).then(r => r.json()),

  applyModel: (model) =>
    request('/finetuning/apply-model', { method: 'POST', body: JSON.stringify({ model }) }).then(r => r.json()),

  getCurrentModel: (options = {}) =>
    request('/finetuning/current-model', options).then(r => r.json()),

  getLabels: (options = {}) =>
    request('/labels', options).then(r => r.json()),

  getLabel: (name, options = {}) =>
    request(`/labels/${encodeURIComponent(name)}`, options).then(r => r.json()),

  saveLabel: (name, payload) =>
    request(`/labels/${encodeURIComponent(name)}`, { method: 'PUT', body: JSON.stringify(payload) }).then(r => r.json()),

  getLabelImage: (filename, options = {}) =>
    request(`/labels/images/${encodeURIComponent(filename)}`, options).then(r => r.blob()),

  prefillLabels: () =>
    request('/labels/prefill', { method: 'POST' }).then(r => r.json()),

  getPrefillJob: (id, options = {}) =>
    request(`/labels/prefill/${encodeURIComponent(id)}`, options).then(r => r.json()),

  getSettings: (options = {}) =>
    request('/settings', options).then(r => r.json()),

  updateNeuralSettings: (payload) =>
    request('/settings/neural', { method: 'PUT', body: JSON.stringify(payload) }).then(r => r.json()),

  updateIntegrationSettings: (payload) =>
    request('/settings/integration', { method: 'PUT', body: JSON.stringify(payload) }).then(r => r.json()),

  testNeural: () =>
    request('/settings/test/neural', { method: 'POST' }).then(r => r.json()),

  updateTrainingSettings: (payload) =>
    request('/settings/training', { method: 'PUT', body: JSON.stringify(payload) }).then(r => r.json()),

  getUsers: (options = {}) =>
    request('/users', options).then(r => r.json()),

  createUser: (payload) =>
    request('/users', { method: 'POST', body: JSON.stringify(payload) }).then(r => r.json()),

  changeUserPassword: (username, password) =>
    request(`/users/${encodeURIComponent(username)}/password`, { method: 'PUT', body: JSON.stringify({ password }) }).then(r => r.json()),

  deleteUser: (username) =>
    request(`/users/${encodeURIComponent(username)}`, { method: 'DELETE' }).then(r => r.json()),
}
