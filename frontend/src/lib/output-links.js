export function normalizeOutputUrls(resultData = {}) {
  return {
    pptUrl: resultData.ppt_url || null,
    posterUrl: resultData.poster_url || null,
    pptDownloadUrl: resultData.ppt_download_url || resultData.ppt_url || null,
    posterDownloadUrl: resultData.poster_download_url || resultData.poster_url || null,
  }
}

export function getOutputDownloadUrl(output = {}) {
  return output.pptDownloadUrl || output.posterDownloadUrl || output.pptUrl || output.posterUrl || null
}

export function isLegacyHtmlOutputUrl(url) {
  return typeof url === 'string' && /\.html?(?:[?#].*)?$/i.test(url)
}

export function deriveDownloadUrl(previewUrl) {
  if (typeof previewUrl !== 'string' || !previewUrl) return null
  return previewUrl.replace('/api/outputs/', '/api/download/')
}

export function normalizeStoredOutput(output = {}) {
  const pptUrl = isLegacyHtmlOutputUrl(output.pptUrl) ? null : (output.pptUrl || null)
  const posterUrl = isLegacyHtmlOutputUrl(output.posterUrl) ? null : (output.posterUrl || null)
  const staleResult = Boolean(
    isLegacyHtmlOutputUrl(output.pptUrl) ||
    isLegacyHtmlOutputUrl(output.posterUrl)
  )

  return {
    ...output,
    pptUrl,
    posterUrl,
    pptDownloadUrl: pptUrl ? (output.pptDownloadUrl || deriveDownloadUrl(pptUrl) || pptUrl) : null,
    posterDownloadUrl: posterUrl ? (output.posterDownloadUrl || deriveDownloadUrl(posterUrl) || posterUrl) : null,
    staleResult,
  }
}
