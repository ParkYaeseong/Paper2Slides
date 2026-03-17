import React, { useCallback, useEffect, useRef, useState } from 'react'
import SlidePreview from './SlidePreview'
import { Download, AlertCircle, CheckCircle2, Circle, Loader2, Eye, FileText, X, StopCircle } from 'lucide-react'
import { fetchProtectedAssetUrl } from '../lib/protected-assets'

const MessageList = ({
  messages,
  uploadedFiles,
  currentWorkflow,
  isLoading,
  onCancelGeneration,
  conversationId,
  apiFetch,
  onDownloadAsset,
}) => {
  const [previewFile, setPreviewFile] = useState(null)
  const [showCancelConfirm, setShowCancelConfirm] = useState(false)
  const [protectedPreviewUrls, setProtectedPreviewUrls] = useState({})
  const protectedPreviewUrlsRef = useRef({})
  const loadingPreviewUrlsRef = useRef(new Set())
  
  const openPreview = (file) => {
    setPreviewFile(file)
  }

  const closePreview = () => {
    setPreviewFile(null)
  }

  useEffect(() => {
    return () => {
      Object.values(protectedPreviewUrlsRef.current).forEach((url) => {
        URL.revokeObjectURL(url)
      })
      protectedPreviewUrlsRef.current = {}
    }
  }, [])

  const ensureProtectedPreviewUrl = useCallback(async (url) => {
    if (!url || typeof apiFetch !== 'function') return
    if (protectedPreviewUrlsRef.current[url] || loadingPreviewUrlsRef.current.has(url)) return

    loadingPreviewUrlsRef.current.add(url)
    try {
      const objectUrl = await fetchProtectedAssetUrl(url, apiFetch)
      setProtectedPreviewUrls((prev) => {
        if (prev[url]) {
          URL.revokeObjectURL(objectUrl)
          return prev
        }
        const next = { ...prev, [url]: objectUrl }
        protectedPreviewUrlsRef.current = next
        return next
      })
    } catch (error) {
      console.error('Failed to load protected preview asset:', error)
    } finally {
      loadingPreviewUrlsRef.current.delete(url)
    }
  }, [apiFetch])

  useEffect(() => {
    const posterUrls = messages
      .filter((message) => message?.role === 'assistant' && message?.posterUrl)
      .map((message) => message.posterUrl)

    posterUrls.forEach((url) => {
      if (!protectedPreviewUrlsRef.current[url]) {
        ensureProtectedPreviewUrl(url)
      }
    })
  }, [ensureProtectedPreviewUrl, messages])

  const formatFileSize = (bytes) => {
    if (!bytes) return 'Unknown size'
    if (bytes < 1024) return `${bytes} B`
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
  }

  const getFileIcon = (file) => {
    const ext = file.name?.split('.').pop()?.toLowerCase()
    if (ext === 'pdf') return '📄'
    if (ext === 'md' || ext === 'markdown') return '📝'
    if (['doc', 'docx'].includes(ext)) return '📃'
    return '📎'
  }

  const getFileTypeName = (file) => {
    const ext = file.name?.split('.').pop()?.toLowerCase()
    if (ext === 'pdf') return 'PDF Document'
    if (ext === 'md' || ext === 'markdown') return 'Markdown'
    if (ext === 'doc') return 'Word Document'
    if (ext === 'docx') return 'Word Document'
    if (ext === 'ppt' || ext === 'pptx') return 'PowerPoint'
    return file.type || 'Document'
  }
  
  const getStageIcon = (status) => {
    switch (status) {
      case 'completed':
        return <CheckCircle2 className="w-5 h-5 text-green-600 dark:text-green-400" />
      case 'active':
        return <Loader2 className="w-5 h-5 text-blue-600 dark:text-blue-400 animate-spin" />
      default:
        return <Circle className="w-5 h-5 text-gray-300 dark:text-gray-600" />
    }
  }

  const getStageStatus = (stage) => {
    if (!currentWorkflow) return stage.status
    const stages = currentWorkflow.stages
    const currentIndex = stages.findIndex(s => s.status === 'active')
    const stageIndex = stages.findIndex(s => s.id === stage.id)
    
    if (stageIndex < currentIndex) return 'completed'
    if (stageIndex === currentIndex) return 'active'
    return 'pending'
  }

  // Group messages into conversation rounds (user message + assistant response)
  const groupMessagesIntoRounds = () => {
    const rounds = []
    let currentRound = null

    for (let i = 0; i < messages.length; i++) {
      const message = messages[i]
      
      if (message.role === 'user') {
        // Start a new round
        if (currentRound) {
          rounds.push(currentRound)
        }
        currentRound = {
          userMessage: message,
          assistantMessage: null,
          config: message.config
        }
      } else if (message.role === 'assistant' && currentRound) {
        // Add assistant response to current round
        currentRound.assistantMessage = message
        rounds.push(currentRound)
        currentRound = null
      } else if (message.role === 'assistant' && !currentRound) {
        // Assistant message without preceding user message (e.g., error or cancel)
        rounds.push({
          userMessage: null,
          assistantMessage: message,
          config: message.config
        })
      }
    }

    // Push any remaining incomplete round
    if (currentRound) {
      rounds.push(currentRound)
    }

    return rounds
  }

  const conversationRounds = groupMessagesIntoRounds()

  return (
    <div className="space-y-6 py-6">
      {conversationRounds.map((round, roundIndex) => (
        <div key={roundIndex} className="max-w-4xl mx-auto px-4">
          {/* Conversation Round Card */}
          <div className="bg-white dark:bg-gray-800 rounded-2xl shadow-lg border border-gray-200 dark:border-gray-700 overflow-hidden">
            {/* Configuration Header - Only show if config exists */}
            {round.config && (
              <div className="px-6 py-4 bg-gradient-to-r from-blue-50 to-sky-50 dark:from-blue-900/20 dark:to-sky-900/20">
                <div className="flex flex-wrap gap-2">
                  <div className="inline-flex items-center gap-1.5 px-2.5 py-1 bg-blue-50 dark:bg-blue-900/20 border border-blue-200 dark:border-blue-700 rounded-lg text-xs">
                    <span className="text-blue-600 dark:text-blue-400 font-medium">Output:</span>
                    <span className="text-blue-700 dark:text-blue-300 capitalize">{round.config.output}</span>
                  </div>
                  <div className="inline-flex items-center gap-1.5 px-2.5 py-1 bg-blue-50 dark:bg-blue-900/20 border border-blue-200 dark:border-blue-700 rounded-lg text-xs">
                    <span className="text-blue-600 dark:text-blue-400 font-medium">Style:</span>
                    <span className="text-blue-700 dark:text-blue-300 capitalize">{round.config.style}</span>
                  </div>
                  <div className="inline-flex items-center gap-1.5 px-2.5 py-1 bg-green-50 dark:bg-green-900/20 border border-green-200 dark:border-green-700 rounded-lg text-xs">
                    <span className="text-green-600 dark:text-green-400 font-medium">Content:</span>
                    <span className="text-green-700 dark:text-green-300 capitalize">{round.config.content}</span>
                  </div>
                  {round.config.output === 'slides' && round.config.length && (
                    <div className="inline-flex items-center gap-1.5 px-2.5 py-1 bg-amber-50 dark:bg-amber-900/20 border border-amber-200 dark:border-amber-700 rounded-lg text-xs">
                      <span className="text-amber-600 dark:text-amber-400 font-medium">Length:</span>
                      <span className="text-amber-700 dark:text-amber-300 capitalize">{round.config.length}</span>
                    </div>
                  )}
                  {round.config.output === 'poster' && round.config.density && (
                    <div className="inline-flex items-center gap-1.5 px-2.5 py-1 bg-amber-50 dark:bg-amber-900/20 border border-amber-200 dark:border-amber-700 rounded-lg text-xs">
                      <span className="text-amber-600 dark:text-amber-400 font-medium">Density:</span>
                      <span className="text-amber-700 dark:text-amber-300 capitalize">{round.config.density}</span>
                    </div>
                  )}
                </div>
              </div>
            )}

            {/* User Message */}
            {round.userMessage && (
              <div className="px-6 py-5">
                <div className="flex gap-4 items-start">
                  {/* User Avatar */}
                  <div className="flex-shrink-0">
                    <div className="w-10 h-10 rounded-xl bg-gradient-to-br from-blue-300 to-blue-500 flex items-center justify-center shadow-md">
                      <span className="text-white text-sm font-bold">You</span>
                    </div>
                  </div>

                  {/* User Content */}
                  <div className="flex-1 min-w-0">
                    {round.userMessage.content && (
                      <div className="pblue pblue-sm dark:pblue-invert max-w-none">
                        <div className="text-gray-900 dark:text-gray-100 whitespace-pre-wrap break-words leading-relaxed">
                          {round.userMessage.content}
                        </div>
                      </div>
                    )}

                    {/* User Files */}
                    {round.userMessage.files && round.userMessage.files.length > 0 && (
                      <div className="mt-3 flex flex-wrap gap-3">
                        {round.userMessage.files.map((file, fileIndex) => {
                          // Try to get file URL from multiple sources
                          let fileUrl = file.url || file.blobUrl
                          
                          // If no URL in file, search in uploadedFiles
                          if (!fileUrl && uploadedFiles && uploadedFiles.length > 0) {
                            const uploadedFile = uploadedFiles.find(uf => 
                              (uf.name === file.name) || 
                              (uf.filename === file.name) ||
                              (uf.name === file.filename) ||
                              (uf.filename === file.filename)
                            )
                            if (uploadedFile) {
                              fileUrl = uploadedFile.url || uploadedFile.blobUrl
                            }
                          }
                          
                          // Convert relative URL to absolute if needed (for backend file URLs like /uploads/...)
                          if (fileUrl && typeof fileUrl === 'string' && fileUrl.startsWith('/')) {
                            // Get backend URL from current API proxy setup
                            // Vite proxies /api and /uploads to the backend
                            fileUrl = fileUrl // Keep as is - Vite will proxy it
                          }
                          
                          const fileWithUrl = { 
                            ...file, 
                            url: fileUrl, 
                            blobUrl: file.blobUrl,
                            type: file.type || 'application/pdf',
                            name: file.name || file.filename,
                            size: file.size
                          }
                          
                          return (
                            <div
                              key={fileIndex}
                              className="flex items-center gap-3 px-4 py-3 bg-gradient-to-r from-blue-50 to-sky-50 dark:from-blue-900/20 dark:to-sky-900/20 border-2 border-blue-200 dark:border-blue-700 rounded-xl shadow-sm relative group"
                            >
                              <div className="w-10 h-10 rounded-xl bg-gradient-to-br from-blue-500 via-sky-500 to-blue-600 flex items-center justify-center flex-shrink-0 shadow-md">
                                <FileText className="w-5 h-5 text-white" />
                              </div>
                              <div className="flex-1 min-w-0 pr-8">
                                <div className="text-sm font-medium text-gray-900 dark:text-gray-100 truncate">
                                  {fileWithUrl.name}
                                </div>
                                {fileWithUrl.size && (
                                  <div className="text-xs text-gray-500 dark:text-gray-400">
                                    {formatFileSize(fileWithUrl.size)}
                                  </div>
                                )}
                              </div>
                              <button
                                type="button"
                                onClick={() => {
                                  console.log('Preview file:', fileWithUrl)
                                  console.log('File URL:', fileWithUrl.url)
                                  console.log('Available uploadedFiles:', uploadedFiles)
                                  openPreview(fileWithUrl)
                                }}
                                className="absolute top-2 right-2 w-6 h-6 flex items-center justify-center rounded-full bg-white dark:bg-gray-800 border border-gray-300 dark:border-gray-600 hover:bg-blue-100 dark:hover:bg-blue-900/30 text-gray-600 dark:text-gray-300 transition-all opacity-0 group-hover:opacity-100 shadow-sm"
                                title="Preview file"
                              >
                                <Eye className="w-3.5 h-3.5" />
                              </button>
                            </div>
                          )
                        })}
                      </div>
                    )}
                  </div>
                </div>
              </div>
            )}

            {/* Assistant Message */}
            {round.assistantMessage && (
              <div className="px-6 py-5">
                <div className="flex gap-4 items-start">
                  {/* Assistant Avatar */}
                  <div className="flex-shrink-0">
                    <div className="w-10 h-10 rounded-xl bg-gradient-to-br from-blue-500 to-sky-500 flex items-center justify-center shadow-md">
                      <span className="text-white text-sm font-bold">KBF</span>
                    </div>
                  </div>

                  {/* Assistant Content */}
                  <div className="flex-1 min-w-0">
                    {round.assistantMessage.isError && (
                      <div className="flex items-center gap-2 mb-3 text-red-600 dark:text-red-400">
                        <AlertCircle className="w-4 h-4" />
                        <span className="text-sm font-medium">Error</span>
                      </div>
                    )}

                    {round.assistantMessage.content && (
                      <div className="pblue pblue-sm dark:pblue-invert max-w-none">
                        <div className="text-gray-900 dark:text-gray-100 whitespace-pre-wrap break-words leading-relaxed">
                          {round.assistantMessage.content}
                        </div>
                      </div>
                    )}

                    {(round.assistantMessage.pptUrl || round.assistantMessage.posterUrl) && (
                      <div className="mt-4 pt-4 border-t border-blue-100 dark:border-blue-800/30">
                        {/* Slides PDF Preview - Show PDF viewer */}
                        {round.assistantMessage.pptUrl && (
                          <div className="mb-4">
                            <div className="relative rounded-xl overflow-hidden shadow-2xl bg-gray-50 dark:bg-gray-800">
                              <iframe
                                src={round.assistantMessage.pptUrl}
                                className="w-full"
                                style={{ height: '80vh', border: 'none' }}
                                title="Slides PDF Preview"
                              />
                            </div>
                          </div>
                        )}
                        
                        {/* Poster Preview - Show the image directly */}
                        {round.assistantMessage.posterUrl && (
                          <div className="mb-4">
                            <div className="relative rounded-xl overflow-hidden shadow-2xl bg-gray-50 dark:bg-gray-800">
                              <img
                                src={protectedPreviewUrls[round.assistantMessage.posterUrl] || round.assistantMessage.posterUrl}
                                alt="Generated Poster"
                                className="w-full h-auto"
                                style={{ maxHeight: '80vh', objectFit: 'contain' }}
                                onError={() => {
                                  if (!protectedPreviewUrls[round.assistantMessage.posterUrl]) {
                                    ensureProtectedPreviewUrl(round.assistantMessage.posterUrl)
                                  }
                                }}
                              />
                            </div>
                          </div>
                        )}
                        
                        {/* Download Buttons */}
                        <div className="flex flex-wrap gap-2">
                          {round.assistantMessage.pptUrl && (
                            <button
                              type="button"
                              onClick={() => onDownloadAsset?.(
                                round.assistantMessage.pptDownloadUrl || round.assistantMessage.pptUrl,
                                'slides.pdf'
                              )}
                              className="inline-flex items-center gap-2 px-5 py-2.5 bg-gradient-to-r from-blue-500 to-sky-500 hover:from-blue-600 hover:to-sky-600 text-white rounded-xl transition-all text-sm font-medium shadow-lg hover:shadow-xl"
                            >
                              <Download className="w-4 h-4" />
                              <span>Download PDF</span>
                            </button>
                          )}
                          {round.assistantMessage.posterUrl && (
                            <button
                              type="button"
                              onClick={() => onDownloadAsset?.(
                                round.assistantMessage.posterDownloadUrl || round.assistantMessage.posterUrl,
                                'poster.png'
                              )}
                              className="inline-flex items-center gap-2 px-5 py-2.5 bg-gradient-to-r from-blue-500 to-sky-500 hover:from-blue-600 hover:to-sky-600 text-white rounded-xl transition-all text-sm font-medium shadow-lg hover:shadow-xl"
                            >
                              <Download className="w-4 h-4" />
                              <span>Download Poster</span>
                            </button>
                          )}
                        </div>
                      </div>
                    )}
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>
      ))}

      {/* Workflow Status Card - Show when processing AND workflow belongs to this conversation */}
      {isLoading && currentWorkflow && currentWorkflow.conversationId === conversationId && (
        <div className="bg-white/50 dark:bg-gray-900/50">
          <div className="max-w-4xl mx-auto px-4 py-6">
            <div className="bg-gradient-to-r from-blue-50 to-sky-50 dark:from-blue-900/30 dark:to-sky-900/30 border-2 border-blue-200 dark:border-blue-700 rounded-2xl shadow-lg overflow-hidden">
              {/* Workflow Header */}
              <div className="px-6 py-4 bg-gradient-to-r from-blue-500 to-sky-500">
                <div className="flex items-center gap-3">
                  <div className="w-10 h-10 rounded-xl bg-white/20 backdrop-blur-sm flex items-center justify-center">
                    <Loader2 className="w-6 h-6 text-white animate-spin" />
                  </div>
                  <div className="flex-1">
                    <h3 className="text-white font-semibold text-lg">
                      {currentWorkflow.outputType === 'slides' ? 'Generating Slides' : 'Generating Poster'}
                    </h3>
                    <p className="text-white/80 text-sm">
                      Style: {currentWorkflow.style} • Content: {currentWorkflow.content}
                    </p>
                  </div>
                  {/* Cancel Button */}
                  <button
                    onClick={() => setShowCancelConfirm(true)}
                    className="flex items-center gap-2 px-4 py-2 bg-white/20 hover:bg-white/30 backdrop-blur-sm rounded-xl transition-colors border border-white/30 hover:border-white/50"
                    title="Stop generation"
                  >
                    <StopCircle className="w-4 h-4 text-white" />
                    <span className="text-white text-sm font-medium">Stop</span>
                  </button>
                </div>
              </div>

              {/* Workflow Stages */}
              <div className="px-6 py-5 space-y-3">
                {currentWorkflow.stages?.map((stage, stageIndex) => {
                  const status = getStageStatus(stage)
                  const isActive = status === 'active'
                  const isCompleted = status === 'completed'
                  
                  return (
                    <div key={stage.id} className="relative">
                      {/* Connection Line */}
                      {stageIndex < currentWorkflow.stages.length - 1 && (
                        <div
                          className={`absolute left-5 top-10 w-0.5 h-8 ${
                            isCompleted ? 'bg-green-400' : 'bg-gray-200 dark:bg-gray-700'
                          }`}
                        />
                      )}
                      
                      {/* Stage Card */}
                      <div
                        className={`relative flex items-start gap-4 p-4 rounded-xl border-2 transition-all ${
                          isActive
                            ? 'border-blue-300 dark:border-blue-600 bg-white dark:bg-gray-800 shadow-md'
                            : isCompleted
                            ? 'border-green-200 dark:border-green-800 bg-green-50/50 dark:bg-green-900/10'
                            : 'border-gray-200 dark:border-gray-700 bg-white/50 dark:bg-gray-800/50'
                        }`}
                      >
                        <div className="flex-shrink-0 mt-0.5">
                          {getStageIcon(status)}
                        </div>
                        <div className="flex-1 min-w-0">
                          <div
                            className={`text-base font-semibold ${
                              isActive
                                ? 'text-blue-900 dark:text-blue-100'
                                : isCompleted
                                ? 'text-green-900 dark:text-green-100'
                                : 'text-gray-500 dark:text-gray-400'
                            }`}
                          >
                            {stage.name}
                          </div>
                          {stage.description && (
                            <div className="text-sm text-gray-600 dark:text-gray-400 mt-1">
                              {stage.description}
                            </div>
                          )}
                          {isActive && (
                            <div className="mt-2 flex items-center gap-2">
                              <div className="flex gap-1">
                                <div className="w-1.5 h-1.5 bg-blue-500 rounded-full animate-bounce"></div>
                                <div className="w-1.5 h-1.5 bg-blue-500 rounded-full animate-bounce" style={{ animationDelay: '0.15s' }}></div>
                                <div className="w-1.5 h-1.5 bg-blue-500 rounded-full animate-bounce" style={{ animationDelay: '0.3s' }}></div>
                              </div>
                              <span className="text-xs text-blue-600 dark:text-blue-400">In progress...</span>
                            </div>
                          )}
                        </div>
                      </div>
                    </div>
                  )
                })}
              </div>
            </div>
          </div>
        </div>
      )}

      {/* File Preview Modal */}
      {previewFile && (
        <div 
          className="fixed inset-0 bg-black/60 flex items-center justify-center z-50 p-4"
          onClick={closePreview}
        >
          <div 
            className="bg-white dark:bg-gray-800 rounded-2xl shadow-2xl max-w-4xl w-full max-h-[90vh] overflow-hidden flex flex-col"
            onClick={(e) => e.stopPropagation()}
          >
            {/* Modal Header */}
            <div className="flex items-center gap-4 px-6 py-4 border-b border-gray-200 dark:border-gray-700">
              <div className="w-12 h-12 rounded-xl bg-gradient-to-br from-blue-500 via-sky-500 to-blue-600 flex items-center justify-center shadow-lg">
                <FileText className="w-6 h-6 text-white" />
              </div>
              <div className="flex-1 min-w-0">
                <h3 className="text-lg font-semibold text-gray-900 dark:text-gray-100 truncate">
                  {previewFile.name || 'File'}
                </h3>
                <p className="text-sm text-gray-500 dark:text-gray-400">
                  {previewFile.size ? formatFileSize(previewFile.size) : 'Unknown size'} • {getFileTypeName(previewFile)}
                </p>
              </div>
            </div>

            {/* Modal Content */}
            <div className="flex-1 overflow-auto p-6">
              {(previewFile.url || previewFile.blobUrl) && (previewFile.type === 'application/pdf' || previewFile.name?.toLowerCase().endsWith('.pdf')) ? (
                <iframe
                  src={previewFile.url || previewFile.blobUrl}
                  className="w-full h-[60vh] rounded-lg border border-gray-200 dark:border-gray-700"
                  title="PDF Preview"
                />
              ) : (previewFile.url || previewFile.blobUrl) ? (
                <div className="flex flex-col items-center justify-center h-[40vh] text-center">
                  <div className="w-28 h-28 rounded-3xl bg-gradient-to-br from-blue-500 via-sky-500 to-blue-600 flex items-center justify-center mb-6 shadow-xl">
                    <FileText className="w-14 h-14 text-white" />
                  </div>
                  <h4 className="text-xl font-semibold text-gray-900 dark:text-gray-100 mb-2">
                    {previewFile.name}
                  </h4>
                  <p className="text-sm text-gray-500 dark:text-gray-400 mb-6">
                    Preview not available for this file type
                  </p>
                  <div className="flex gap-6 text-sm">
                    <div className="px-4 py-2 bg-gray-100 dark:bg-gray-700 rounded-lg">
                      <span className="text-gray-500 dark:text-gray-400">Size</span>
                      <p className="font-medium text-gray-900 dark:text-gray-100">{formatFileSize(previewFile.size)}</p>
                    </div>
                    <div className="px-4 py-2 bg-gray-100 dark:bg-gray-700 rounded-lg">
                      <span className="text-gray-500 dark:text-gray-400">Type</span>
                      <p className="font-medium text-gray-900 dark:text-gray-100">{getFileTypeName(previewFile)}</p>
                    </div>
                  </div>
                </div>
              ) : (
                <div className="flex flex-col items-center justify-center h-[40vh] text-center">
                  <div className="w-28 h-28 rounded-3xl bg-gradient-to-br from-blue-500 via-sky-500 to-blue-600 flex items-center justify-center mb-6 shadow-xl">
                    <FileText className="w-14 h-14 text-white" />
                  </div>
                  <h4 className="text-xl font-semibold text-gray-900 dark:text-gray-100 mb-2">
                    {previewFile.name}
                  </h4>
                  <p className="text-sm text-gray-500 dark:text-gray-400 mb-2">
                    File preview not available
                  </p>
                  <p className="text-xs text-gray-400 dark:text-gray-500 mb-6">
                    The file URL is missing. This may happen if the page was refreshed before the upload completed.
                  </p>
                  <div className="flex gap-6 text-sm">
                    <div className="px-4 py-2 bg-gray-100 dark:bg-gray-700 rounded-lg">
                      <span className="text-gray-500 dark:text-gray-400">Size</span>
                      <p className="font-medium text-gray-900 dark:text-gray-100">{formatFileSize(previewFile.size)}</p>
                    </div>
                    <div className="px-4 py-2 bg-gray-100 dark:bg-gray-700 rounded-lg">
                      <span className="text-gray-500 dark:text-gray-400">Type</span>
                      <p className="font-medium text-gray-900 dark:text-gray-100">{getFileTypeName(previewFile)}</p>
                    </div>
                  </div>
                </div>
              )}
            </div>

            {/* Modal Footer */}
            <div className="flex justify-end gap-3 px-6 py-4 border-t border-gray-200 dark:border-gray-700 bg-gray-50 dark:bg-gray-800/50">
              <button
                onClick={closePreview}
                className="px-4 py-2 rounded-xl bg-gradient-to-r from-blue-500 to-sky-500 hover:from-blue-600 hover:to-sky-600 text-white font-medium transition-all"
              >
                Close
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Cancel Confirmation Dialog */}
      {showCancelConfirm && (
        <div 
          className="fixed inset-0 bg-black/50 flex items-center justify-center z-50 p-4"
          onClick={() => setShowCancelConfirm(false)}
        >
          <div 
            className="bg-white dark:bg-gray-800 rounded-2xl shadow-2xl max-w-md w-full p-6"
            onClick={(e) => e.stopPropagation()}
          >
            {/* Warning Icon */}
            <div className="flex items-center justify-center mb-4">
              <div className="w-16 h-16 rounded-full bg-red-100 dark:bg-red-900/30 flex items-center justify-center">
                <AlertCircle className="w-8 h-8 text-red-600 dark:text-red-400" />
              </div>
            </div>

            {/* Title */}
            <h3 className="text-xl font-semibold text-gray-900 dark:text-gray-100 text-center mb-2">
              Stop Generation?
            </h3>

            {/* Description */}
            <p className="text-gray-600 dark:text-gray-400 text-center mb-6">
              Are you sure you want to stop the current generation? All progress will be lost and you'll need to start over.
            </p>

            {/* Buttons */}
            <div className="flex gap-3">
              <button
                onClick={() => setShowCancelConfirm(false)}
                className="flex-1 px-4 py-2.5 rounded-xl border-2 border-gray-300 dark:border-gray-600 text-gray-700 dark:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-700 transition-colors font-medium"
              >
                Continue
              </button>
              <button
                onClick={() => {
                  setShowCancelConfirm(false)
                  if (onCancelGeneration) {
                    onCancelGeneration()
                  }
                }}
                className="flex-1 px-4 py-2.5 rounded-xl bg-red-500 hover:bg-red-600 text-white transition-colors font-medium flex items-center justify-center gap-2"
              >
                <StopCircle className="w-4 h-4" />
                Stop Now
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

export default MessageList
