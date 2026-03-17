function parseContentDispositionFilename(contentDisposition) {
  const header = String(contentDisposition || '')
  const utf8Match = header.match(/filename\*=UTF-8''([^;]+)/i)
  if (utf8Match?.[1]) {
    try {
      return decodeURIComponent(utf8Match[1])
    } catch (_err) {
      return utf8Match[1]
    }
  }

  const basicMatch = header.match(/filename=\"?([^\";]+)\"?/i)
  if (basicMatch?.[1]) {
    return basicMatch[1]
  }

  return ''
}

export function guessFilenameFromUrl(url, fallback = 'download') {
  try {
    const parsed = new URL(String(url || ''), typeof window !== 'undefined' ? window.location.origin : 'http://localhost')
    const lastSegment = parsed.pathname.split('/').pop()
    return decodeURIComponent(lastSegment || fallback)
  } catch (_err) {
    return fallback
  }
}

export async function downloadProtectedAsset(url, request, fallbackName = 'download') {
  if (!url || typeof request !== 'function') {
    throw new Error('Download URL is unavailable.')
  }

  const response = await request(url)
  if (!response.ok) {
    throw new Error(`Download failed: HTTP ${response.status}`)
  }

  const blob = await response.blob()
  const filename = (
    parseContentDispositionFilename(response.headers.get('content-disposition')) ||
    fallbackName ||
    guessFilenameFromUrl(url, 'download')
  )

  const objectUrl = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = objectUrl
  anchor.download = filename
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  setTimeout(() => URL.revokeObjectURL(objectUrl), 0)

  return filename
}

export async function fetchProtectedAssetUrl(url, request) {
  if (!url || typeof request !== 'function') {
    throw new Error('Asset URL is unavailable.')
  }

  const response = await request(url)
  if (!response.ok) {
    throw new Error(`Asset fetch failed: HTTP ${response.status}`)
  }

  const blob = await response.blob()
  return URL.createObjectURL(blob)
}
