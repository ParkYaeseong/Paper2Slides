import React, { useCallback, useEffect, useMemo, useState } from 'react'
import ChatWindow from './components/ChatWindow'
import {
  buildOidcAuthorizationUrl,
  buildOidcLogoutUrl,
  buildOidcRedirectUri,
  parseOidcCallback,
  stripOidcCallbackParams,
} from './lib/auth'

const OIDC_STATE_KEY = 'paper2slides.oidc.state'
const OIDC_VERIFIER_KEY = 'paper2slides.oidc.verifier'

function base64UrlEncode(bytes) {
  let binary = ''
  bytes.forEach((value) => {
    binary += String.fromCharCode(value)
  })
  return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/g, '')
}

function randomUrlSafeToken(length = 32) {
  if (!window.crypto?.getRandomValues) {
    throw new Error('SSO is not available in this browser.')
  }
  const bytes = new Uint8Array(length)
  window.crypto.getRandomValues(bytes)
  return base64UrlEncode(bytes)
}

async function sha256Base64Url(value) {
  if (!window.crypto?.subtle) {
    throw new Error('SSO is not available in this browser.')
  }
  const encoded = new TextEncoder().encode(String(value || ''))
  const digest = await window.crypto.subtle.digest('SHA-256', encoded)
  return base64UrlEncode(new Uint8Array(digest))
}

function readOidcRequest() {
  try {
    return {
      state: String(sessionStorage.getItem(OIDC_STATE_KEY) || '').trim(),
      codeVerifier: String(sessionStorage.getItem(OIDC_VERIFIER_KEY) || '').trim(),
    }
  } catch (_err) {
    return { state: '', codeVerifier: '' }
  }
}

function saveOidcRequest({ stateToken, codeVerifier }) {
  try {
    sessionStorage.setItem(OIDC_STATE_KEY, String(stateToken || ''))
    sessionStorage.setItem(OIDC_VERIFIER_KEY, String(codeVerifier || ''))
  } catch (_err) {
    // Ignore transient storage failures.
  }
}

function clearOidcRequest() {
  try {
    sessionStorage.removeItem(OIDC_STATE_KEY)
    sessionStorage.removeItem(OIDC_VERIFIER_KEY)
  } catch (_err) {
    // Ignore transient storage failures.
  }
}

function AuthCard({ providerName, error, onLogin }) {
  return (
    <div className="min-h-screen w-full bg-[radial-gradient(circle_at_top_left,_rgba(29,78,216,0.18),_transparent_40%),linear-gradient(135deg,#f8fbff,#eff6ff_42%,#dbeafe)] px-4 py-8">
      <div className="mx-auto flex min-h-[80vh] max-w-6xl items-center justify-center">
        <div className="grid w-full max-w-5xl overflow-hidden rounded-[32px] border border-blue-100 bg-white/95 shadow-[0_40px_120px_rgba(30,64,175,0.18)] backdrop-blur lg:grid-cols-[1.15fr_0.85fr]">
          <section className="flex flex-col justify-between gap-8 bg-gradient-to-br from-sky-950 via-blue-900 to-sky-700 px-8 py-10 text-white sm:px-12">
            <div>
              <div className="inline-flex items-center gap-3 rounded-full border border-white/20 bg-white/10 px-4 py-2 text-sm font-medium tracking-[0.18em] text-blue-100">
                <span className="flex h-8 w-8 items-center justify-center rounded-full bg-white text-sm font-black text-sky-900">KBF</span>
                KOREA BIOFOUNDRY
              </div>
              <h1 className="mt-8 max-w-xl text-4xl font-semibold leading-tight sm:text-5xl">
                Paper2Slides workspace with one KBF identity.
              </h1>
              <p className="mt-5 max-w-xl text-base leading-7 text-blue-100/85">
                Research documents, generated posters, and slide assets stay partitioned by the same SSO account you use across the KBF portal.
              </p>
            </div>
            <div className="grid gap-4 sm:grid-cols-3">
              {[
                ['Unified Access', 'One sign-in across open-notebook, protein_pipeline, and Paper2Slides.'],
                ['Protected Assets', 'Uploaded PDFs and generated outputs are served only to the owning account.'],
                ['Account Control', 'Passwords and profile settings stay in the central KBF SSO account page.'],
              ].map(([title, copy]) => (
                <div key={title} className="rounded-2xl border border-white/10 bg-white/10 p-4 backdrop-blur">
                  <div className="text-sm font-semibold">{title}</div>
                  <div className="mt-2 text-sm leading-6 text-blue-100/80">{copy}</div>
                </div>
              ))}
            </div>
          </section>

          <section className="flex items-center justify-center px-6 py-10 sm:px-10">
            <div className="w-full max-w-md rounded-[28px] border border-blue-100 bg-white p-8 shadow-[0_24px_64px_rgba(15,23,42,0.08)]">
              <div className="text-sm font-semibold uppercase tracking-[0.28em] text-blue-600">KBF SSO</div>
              <h2 className="mt-4 text-3xl font-semibold text-slate-900">Enter Paper2Slides</h2>
              <p className="mt-3 text-sm leading-6 text-slate-500">
                Sign in with {providerName || 'KBF SSO'} to open your workspace and keep generated materials tied to your account.
              </p>
              <button
                type="button"
                onClick={onLogin}
                className="mt-8 inline-flex w-full items-center justify-center rounded-2xl bg-gradient-to-r from-blue-600 to-sky-500 px-5 py-4 text-sm font-semibold text-white shadow-lg shadow-blue-500/25 transition hover:from-blue-700 hover:to-sky-600"
              >
                Continue with KBF SSO
              </button>
              <div className="mt-4 rounded-2xl border border-blue-100 bg-blue-50 px-4 py-3 text-sm leading-6 text-slate-600">
                Initial passwords and changes are managed centrally in the KBF account console.
              </div>
              {error ? (
                <div className="mt-4 rounded-2xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">
                  {error}
                </div>
              ) : null}
            </div>
          </section>
        </div>
      </div>
    </div>
  )
}

function App() {
  const [authState, setAuthState] = useState({
    loading: true,
    config: null,
    user: null,
    error: '',
  })

  const authEnabled = Boolean(authState.config?.enabled)

  const apiFetch = useCallback((input, init = {}) => {
    return fetch(input, {
      credentials: 'include',
      ...init,
    })
  }, [])

  const loadCurrentUser = useCallback(async () => {
    const response = await apiFetch('/api/auth/me')
    if (response.status === 401) return null
    if (!response.ok) {
      throw new Error(`Failed to load session: HTTP ${response.status}`)
    }
    const payload = await response.json()
    return payload?.user || null
  }, [apiFetch])

  useEffect(() => {
    let cancelled = false

    const bootstrap = async () => {
      try {
        const configResponse = await apiFetch('/api/auth/oidc/config')
        const configPayload = configResponse.ok ? await configResponse.json() : { enabled: false }
        const config = {
          enabled: Boolean(configPayload?.enabled),
          providerName: String(configPayload?.provider_name || 'KBF SSO'),
          clientId: String(configPayload?.client_id || ''),
          scopes: String(configPayload?.scopes || 'openid profile email'),
          authorizationEndpoint: String(configPayload?.authorization_endpoint || ''),
          endSessionEndpoint: String(configPayload?.end_session_endpoint || ''),
          accountUrl: String(configPayload?.account_url || ''),
        }

        const callback = parseOidcCallback(window.location.search)

        if (callback.error) {
          clearOidcRequest()
          window.history.replaceState({}, document.title, stripOidcCallbackParams(window.location.href))
          if (!cancelled) {
            setAuthState({
              loading: false,
              config,
              user: null,
              error: callback.errorDescription || 'SSO sign-in was cancelled.',
            })
          }
          return
        }

        if (callback.code && config.enabled) {
          const oidcRequest = readOidcRequest()
          if (!oidcRequest.state || !oidcRequest.codeVerifier || callback.state !== oidcRequest.state) {
            clearOidcRequest()
            window.history.replaceState({}, document.title, stripOidcCallbackParams(window.location.href))
            if (!cancelled) {
              setAuthState({
                loading: false,
                config,
                user: null,
                error: 'SSO session did not match this browser tab.',
              })
            }
            return
          }

          const exchangeResponse = await apiFetch('/api/auth/oidc/exchange', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              code: callback.code,
              redirect_uri: buildOidcRedirectUri(),
              code_verifier: oidcRequest.codeVerifier,
            }),
          })
          const exchangePayload = await exchangeResponse.json().catch(() => null)
          clearOidcRequest()
          window.history.replaceState({}, document.title, stripOidcCallbackParams(window.location.href))
          if (!exchangeResponse.ok || !exchangePayload?.ok) {
            throw new Error(exchangePayload?.detail || exchangePayload?.error || `SSO exchange failed: HTTP ${exchangeResponse.status}`)
          }

          if (!cancelled) {
            setAuthState({
              loading: false,
              config,
              user: exchangePayload.user || null,
              error: '',
            })
          }
          return
        }

        const currentUser = config.enabled ? await loadCurrentUser() : null
        if (!cancelled) {
          setAuthState({
            loading: false,
            config,
            user: currentUser,
            error: '',
          })
        }
      } catch (error) {
        if (!cancelled) {
          setAuthState((prev) => ({
            loading: false,
            config: prev.config,
            user: null,
            error: error.message || 'Failed to initialize authentication.',
          }))
        }
      }
    }

    bootstrap()

    return () => {
      cancelled = true
    }
  }, [apiFetch, loadCurrentUser])

  const handleLogin = useCallback(async () => {
    if (!authState.config?.authorizationEndpoint || !authState.config?.clientId) {
      setAuthState((prev) => ({ ...prev, error: 'SSO configuration is incomplete.' }))
      return
    }
    try {
      const stateToken = randomUrlSafeToken(24)
      const codeVerifier = randomUrlSafeToken(48)
      const codeChallenge = await sha256Base64Url(codeVerifier)
      saveOidcRequest({ stateToken, codeVerifier })
      window.location.assign(
        buildOidcAuthorizationUrl({
          authorizationEndpoint: authState.config.authorizationEndpoint,
          clientId: authState.config.clientId,
          redirectUri: buildOidcRedirectUri(),
          scopes: authState.config.scopes,
          state: stateToken,
          codeChallenge,
        })
      )
    } catch (error) {
      setAuthState((prev) => ({ ...prev, error: error.message || 'Failed to start SSO sign-in.' }))
    }
  }, [authState.config])

  const handleLogout = useCallback(async () => {
    try {
      await apiFetch('/api/auth/logout', { method: 'POST' })
    } catch (_err) {
      // Ignore logout API failures and continue local cleanup.
    }

    const logoutUrl = buildOidcLogoutUrl({
      endSessionEndpoint: authState.config?.endSessionEndpoint,
      postLogoutRedirectUri: buildOidcRedirectUri(),
      clientId: authState.config?.clientId,
    })

    setAuthState((prev) => ({
      ...prev,
      user: null,
      error: '',
    }))

    if (logoutUrl) {
      window.location.assign(logoutUrl)
    }
  }, [apiFetch, authState.config])

  const handleOpenAccount = useCallback(() => {
    if (!authState.config?.accountUrl) return
    window.location.assign(authState.config.accountUrl)
  }, [authState.config])

  const storageKey = useMemo(() => {
    if (authEnabled && authState.user?.sub) {
      return `paper2slides_conversations:${authState.user.sub}`
    }
    return 'paper2slides_conversations'
  }, [authEnabled, authState.user])

  if (authState.loading) {
    return (
      <div className="flex min-h-screen w-full items-center justify-center bg-[radial-gradient(circle_at_top_left,_rgba(29,78,216,0.18),_transparent_40%),linear-gradient(135deg,#f8fbff,#eff6ff_42%,#dbeafe)]">
        <div className="rounded-3xl border border-blue-100 bg-white px-8 py-6 text-sm text-slate-600 shadow-xl">
          Preparing Paper2Slides workspace...
        </div>
      </div>
    )
  }

  if (authEnabled && !authState.user) {
    return (
      <AuthCard
        providerName={authState.config?.providerName}
        error={authState.error}
        onLogin={handleLogin}
      />
    )
  }

  return (
    <div className="h-screen w-screen bg-[#f4f8ff]">
      <ChatWindow
        apiFetch={apiFetch}
        user={authState.user}
        authEnabled={authEnabled}
        onOpenAccount={handleOpenAccount}
        onLogout={handleLogout}
        storageKey={storageKey}
      />
    </div>
  )
}

export default App
