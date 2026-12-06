const TOKEN_STORAGE_KEY = 'filo_saas_access_token'
let unauthorizedListener = null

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

export const clearStoredToken = () => {
  setStoredToken('')
}

export const setUnauthorizedHandler = (handler) => {
  unauthorizedListener = handler
}

export const authFetch = async (url, options = {}) => {
  const token = getStoredToken()
  const headers = new Headers(options.headers || {})
  if (token && !headers.has('Authorization')) {
    headers.set('Authorization', `Bearer ${token}`)
  }

  const response = await fetch(url, {
    ...options,
    headers,
  })

  if (response.status === 401 && unauthorizedListener) {
    unauthorizedListener()
  }

  return response
}
