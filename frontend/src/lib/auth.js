export function buildOidcRedirectUri({
  origin = typeof window !== 'undefined' ? window.location.origin : '',
  pathname = typeof window !== 'undefined' ? window.location.pathname : '/',
} = {}) {
  const cleanPath = `/${String(pathname || '/')
    .trim()
    .replace(/^\/+/, '')
    .replace(/[#?].*$/, '')}`
  if (origin && origin !== 'null') {
    return `${origin}${cleanPath === '//' ? '/' : cleanPath}`
  }
  return cleanPath === '//' ? '/' : cleanPath
}

export function parseOidcCallback(search = typeof window !== 'undefined' ? window.location.search : '') {
  const params = new URLSearchParams(String(search || '').replace(/^\?/, ''))
  return {
    code: String(params.get('code') || '').trim(),
    state: String(params.get('state') || '').trim(),
    error: String(params.get('error') || '').trim(),
    errorDescription: String(params.get('error_description') || '').trim(),
  }
}

export function stripOidcCallbackParams(url = typeof window !== 'undefined' ? window.location.href : '') {
  const parsed = new URL(String(url))
  parsed.searchParams.delete('code')
  parsed.searchParams.delete('state')
  parsed.searchParams.delete('error')
  parsed.searchParams.delete('error_description')
  return `${parsed.pathname}${parsed.search}${parsed.hash}`
}

export function buildOidcAuthorizationUrl({
  authorizationEndpoint,
  clientId,
  redirectUri,
  scopes = 'openid profile email',
  state,
  codeChallenge,
} = {}) {
  if (!authorizationEndpoint || !clientId || !redirectUri || !state) {
    throw new Error('OIDC authorization parameters are incomplete.')
  }
  const url = new URL(String(authorizationEndpoint))
  url.searchParams.set('response_type', 'code')
  url.searchParams.set('client_id', String(clientId))
  url.searchParams.set('redirect_uri', String(redirectUri))
  url.searchParams.set('scope', String(scopes || 'openid profile email'))
  url.searchParams.set('state', String(state))
  if (codeChallenge) {
    url.searchParams.set('code_challenge', String(codeChallenge))
    url.searchParams.set('code_challenge_method', 'S256')
  }
  return url.toString()
}

export function buildOidcLogoutUrl({
  endSessionEndpoint,
  postLogoutRedirectUri,
  clientId,
} = {}) {
  if (!endSessionEndpoint) return ''
  const url = new URL(String(endSessionEndpoint))
  if (postLogoutRedirectUri) {
    url.searchParams.set('post_logout_redirect_uri', String(postLogoutRedirectUri))
  }
  if (clientId) {
    url.searchParams.set('client_id', String(clientId))
  }
  return url.toString()
}
