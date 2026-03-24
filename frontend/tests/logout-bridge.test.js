import test from 'node:test'
import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'

test('Paper2Slides logout bridge exists and clears the app session', () => {
  const absolutePath = resolve(process.cwd(), 'public', 'logout-bridge.html')

  assert.equal(existsSync(absolutePath), true)

  const source = readFileSync(absolutePath, 'utf-8')
  assert.equal(source.includes('/api/auth/logout'), true)
  assert.equal(source.includes('paper2slides.oidc.state'), true)
  assert.equal(source.includes('postMessage'), true)
})
