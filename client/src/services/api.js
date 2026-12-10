// Thin wrapper around fetch for talking to the Express API.
// - Prefixes the base URL from VITE_API_URL
// - Attaches the JWT when the user is logged in
// - Turns error responses into ApiError objects with status + field details

const API_URL = (import.meta.env.VITE_API_URL || 'http://localhost:4000').replace(/\/$/, '');
const TOKEN_KEY = 'ato_token';

export class ApiError extends Error {
  constructor(status, message, details) {
    super(message);
    this.status = status;
    this.details = details || {};
  }
}

export const tokenStore = {
  get: () => {
    try {
      return localStorage.getItem(TOKEN_KEY);
    } catch {
      return null;
    }
  },
  set: (token) => {
    try {
      localStorage.setItem(TOKEN_KEY, token);
    } catch {
      /* storage unavailable (private mode) — session lasts until refresh */
    }
  },
  clear: () => {
    try {
      localStorage.removeItem(TOKEN_KEY);
    } catch {
      /* ignore */
    }
  },
};

// Lets AuthContext react when any request comes back 401 (expired token).
let onUnauthorized = () => {};
export function setUnauthorizedHandler(handler) {
  onUnauthorized = handler;
}

export async function request(path, { method = 'GET', body, signal } = {}) {
  const token = tokenStore.get();
  let response;
  try {
    response = await fetch(`${API_URL}/api${path}`, {
      method,
      signal,
      headers: {
        ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch (error) {
    if (error.name === 'AbortError') throw error;
    throw new ApiError(0, 'Cannot reach the server. It may be waking up — please try again in a moment.');
  }

  if (response.status === 204) return { data: null };

  let payload = null;
  try {
    payload = await response.json();
  } catch {
    /* non-JSON response */
  }

  if (!response.ok) {
    if (response.status === 401 && token) onUnauthorized();
    throw new ApiError(
      response.status,
      payload?.error?.message || `Request failed (${response.status})`,
      payload?.error?.details,
    );
  }
  return payload; // { data, meta? }
}

export const api = {
  // Auth
  register: (body) => request('/auth/register', { method: 'POST', body }),
  login: (body) => request('/auth/login', { method: 'POST', body }),
  logout: () => request('/auth/logout', { method: 'POST' }),
  me: () => request('/auth/me'),

  // Football data
  getProvider: () => request('/provider'),
  getMatches: (params = {}, signal) => {
    const query = new URLSearchParams(Object.entries(params).filter(([, v]) => v)).toString();
    return request(`/matches${query ? `?${query}` : ''}`, { signal });
  },
  getMatch: (id, signal) => request(`/matches/${id}`, { signal }),
  getAnalysis: (id, signal) => request(`/matches/${id}/analysis`, { signal }),

  // Predictions (CRUD)
  getPredictions: (signal) => request('/predictions', { signal }),
  getPredictionForMatch: (matchId, signal) => request(`/predictions?matchId=${matchId}`, { signal }),
  createPrediction: (body) => request('/predictions', { method: 'POST', body }),
  updatePrediction: (id, body) => request(`/predictions/${id}`, { method: 'PUT', body }),
  deletePrediction: (id) => request(`/predictions/${id}`, { method: 'DELETE' }),
};
