import test from 'node:test'
import assert from 'node:assert/strict'

import {
  buildOidcAuthorizationUrl,
  buildOidcLogoutUrl,
  buildOidcRedirectUri,
  parseOidcCallback,
  stripOidcCallbackParams,
} from '../src/lib/auth.js'

test('buildOidcRedirectUri strips callback params', () => {
  assert.equal(
    buildOidcRedirectUri({
      origin: 'https://paper2slides.k-biofoundrycopilot.duckdns.org',
      pathname: '/index.html?code=abc',
    }),
    'https://paper2slides.k-biofoundrycopilot.duckdns.org/index.html'
  )
})

test('parseOidcCallback extracts provider response', () => {
  assert.deepEqual(parseOidcCallback('?code=abc&state=xyz'), {
    code: 'abc',
    state: 'xyz',
    error: '',
    errorDescription: '',
  })
})

test('stripOidcCallbackParams removes temporary query params', () => {
  assert.equal(
    stripOidcCallbackParams('https://paper2slides.k-biofoundrycopilot.duckdns.org/?code=abc&state=xyz#hash'),
    '/#hash'
  )
})

test('buildOidcAuthorizationUrl includes PKCE fields', () => {
  const url = new URL(
    buildOidcAuthorizationUrl({
      authorizationEndpoint: 'https://sso.k-biofoundrycopilot.duckdns.org/realms/kbf/protocol/openid-connect/auth',
      clientId: 'paper2slides',
      redirectUri: 'https://paper2slides.k-biofoundrycopilot.duckdns.org/',
      state: 'state-123',
      codeChallenge: 'challenge-456',
    })
  )

  assert.equal(url.searchParams.get('client_id'), 'paper2slides')
  assert.equal(url.searchParams.get('state'), 'state-123')
  assert.equal(url.searchParams.get('code_challenge'), 'challenge-456')
})

test('buildOidcLogoutUrl includes redirect and client id', () => {
  const url = new URL(
    buildOidcLogoutUrl({
      endSessionEndpoint: 'https://sso.k-biofoundrycopilot.duckdns.org/realms/kbf/protocol/openid-connect/logout',
      postLogoutRedirectUri: 'https://paper2slides.k-biofoundrycopilot.duckdns.org/',
      clientId: 'paper2slides',
    })
  )

  assert.equal(url.searchParams.get('post_logout_redirect_uri'), 'https://paper2slides.k-biofoundrycopilot.duckdns.org/')
  assert.equal(url.searchParams.get('client_id'), 'paper2slides')
})
