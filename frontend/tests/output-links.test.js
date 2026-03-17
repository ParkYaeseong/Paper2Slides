import test from 'node:test'
import assert from 'node:assert/strict'

import {
  deriveDownloadUrl,
  getOutputDownloadUrl,
  isLegacyHtmlOutputUrl,
  normalizeOutputUrls,
  normalizeStoredOutput,
} from '../src/lib/output-links.js'

test('normalizeOutputUrls prefers explicit download endpoints', () => {
  const urls = normalizeOutputUrls({
    ppt_url: '/api/outputs/session-1/demo/slides.pdf',
    ppt_download_url: '/api/download/session-1/demo/slides.pdf',
    poster_url: '/api/outputs/session-1/demo/poster.png',
    poster_download_url: '/api/download/session-1/demo/poster.png',
  })

  assert.deepEqual(urls, {
    pptUrl: '/api/outputs/session-1/demo/slides.pdf',
    posterUrl: '/api/outputs/session-1/demo/poster.png',
    pptDownloadUrl: '/api/download/session-1/demo/slides.pdf',
    posterDownloadUrl: '/api/download/session-1/demo/poster.png',
  })
})

test('normalizeOutputUrls falls back to preview endpoints when download URLs are absent', () => {
  const urls = normalizeOutputUrls({
    ppt_url: '/api/outputs/session-2/demo/slides.pdf',
    poster_url: '/api/outputs/session-2/demo/poster.png',
  })

  assert.deepEqual(urls, {
    pptUrl: '/api/outputs/session-2/demo/slides.pdf',
    posterUrl: '/api/outputs/session-2/demo/poster.png',
    pptDownloadUrl: '/api/outputs/session-2/demo/slides.pdf',
    posterDownloadUrl: '/api/outputs/session-2/demo/poster.png',
  })
})

test('getOutputDownloadUrl chooses the available download link', () => {
  assert.equal(
    getOutputDownloadUrl({
      pptUrl: '/api/outputs/session-3/demo/slides.pdf',
      pptDownloadUrl: '/api/download/session-3/demo/slides.pdf',
    }),
    '/api/download/session-3/demo/slides.pdf'
  )

  assert.equal(
    getOutputDownloadUrl({
      posterUrl: '/api/outputs/session-4/demo/poster.png',
    }),
    '/api/outputs/session-4/demo/poster.png'
  )
})

test('normalizeStoredOutput removes legacy html URLs and derives download paths', () => {
  assert.deepEqual(
    normalizeStoredOutput({
      outputType: 'poster',
      posterUrl: '/api/outputs/session-5/demo/poster.png',
    }),
    {
      outputType: 'poster',
      posterUrl: '/api/outputs/session-5/demo/poster.png',
      posterDownloadUrl: '/api/download/session-5/demo/poster.png',
      pptUrl: null,
      pptDownloadUrl: null,
      staleResult: false,
    }
  )

  assert.equal(isLegacyHtmlOutputUrl('/api/outputs/session-6/demo/poster.htm'), true)
  assert.equal(deriveDownloadUrl('/api/outputs/session-6/demo/poster.png'), '/api/download/session-6/demo/poster.png')

  const stale = normalizeStoredOutput({
    outputType: 'poster',
    posterUrl: '/api/outputs/session-6/demo/poster.htm',
  })
  assert.equal(stale.posterUrl, null)
  assert.equal(stale.posterDownloadUrl, null)
  assert.equal(stale.staleResult, true)
})
