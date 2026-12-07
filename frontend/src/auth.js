import { API_URL } from './config'

const TOKEN_STORAGE_KEY = 'filo_saas_access_token'
const REFRESH_TOKEN_STORAGE_KEY = 'filo_saas_refresh_token'

let unauthorizedListener = null
let tokenRefreshedListener = null
let refreshInFlight = null

export const getStoredToken = () => {
  try {
    return localStorage.getItem(TOKEN_STORAGE_KEY) || ''
  } catch {
    return ''
  }
}

export const setStoredToken = (token) => {
  try {
    if (token) {
      localStorage.setItem(TOKEN_STORAGE_KEY, token)
    } else {
      localStorage.removeItem(TOKEN_STORAGE_KEY)
    }
  } catch {
    // Ignore storage quota errors
  }
}

export const getStoredRefreshToken = () => {
  try {
    return localStorage.getItem(REFRESH_TOKEN_STORAGE_KEY) || ''
  } catch {
    return ''
  }
}

export const setStoredRefreshToken = (token) => {
  try {
    if (token) {
      localStorage.setItem(REFRESH_TOKEN_STORAGE_KEY, token)
    } else {
      localStorage.removeItem(REFRESH_TOKEN_STORAGE_KEY)
    }
  } catch {
    // Ignore storage quota errors
  }
}

export const setStoredAuthTokens = (accessToken, refreshToken) => {
  setStoredToken(accessToken)
  if (refreshToken !== undefined) {
    setStoredRefreshToken(refreshToken)
  }
}

export const clearStoredToken = () => {
  setStoredToken('')
  setStoredRefreshToken('')
}

export const setUnauthorizedHandler = (handler) => {
  unauthorizedListener = handler
}

export const setTokenRefreshedHandler = (handler) => {
  tokenRefreshedListener = handler
}

/**
 * Single-flight refresh token exchange.
 * Concurrent 401 responses share one POST /api/auth/refresh call and retry cleanly.
 */
export const refreshAccessToken = async () => {
  if (refreshInFlight) {
    return refreshInFlight
  }

  const refreshToken = getStoredRefreshToken()
  if (!refreshToken) {
    return null
  }

  refreshInFlight = (async () => {
    try {
      const res = await fetch(`${API_URL}/api/auth/refresh`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ refresh_token: refreshToken }),
      })
      if (!res.ok) {
        clearStoredToken()
        return null
      }
      const data = await res.json().catch(() => null)
      if (!data?.access_token) {
        clearStoredToken()
        return null
      }
      setStoredToken(data.access_token)
      if (data.refresh_token) {
        setStoredRefreshToken(data.refresh_token)
      }
      tokenRefreshedListener?.(data.access_token, data.user || null)
      return data.access_token
    } catch {
      return null
    } finally {
      refreshInFlight = null
    }
  })()

  return refreshInFlight
}

/**
 * Revokes tokens server-side (increments token_version) and clears local storage.
 */
export const logoutSession = async () => {
  const token = getStoredToken()
  if (token) {
    try {
      await fetch(`${API_URL}/api/auth/logout`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}` },
      })
    } catch {
      // Best-effort network revoke; always clear local tokens below
    }
  }
  clearStoredToken()
}

export const authFetch = async (url, options = {}) => {
  const { _skipAuthRetry = false, ...fetchOptions } = options

  const execute = (token) => {
    const headers = new Headers(fetchOptions.headers || {})
    if (token && !headers.has('Authorization')) {
      headers.set('Authorization', `Bearer ${token}`)
    }
    return fetch(url, {
      ...fetchOptions,
      headers,
    })
  }

  let response = await execute(getStoredToken())

  if (response.status === 401 && !_skipAuthRetry && getStoredRefreshToken()) {
    const newToken = await refreshAccessToken()
    if (newToken) {
      const retryHeaders = new Headers(fetchOptions.headers || {})
      retryHeaders.set('Authorization', `Bearer ${newToken}`)
      response = await fetch(url, {
        ...fetchOptions,
        headers: retryHeaders,
      })
    }
  }

  if (response.status === 401 && unauthorizedListener) {
    unauthorizedListener()
  }

  return response
}
