import { useEffect, useId, useRef, useState } from 'react'
import { AlertCircle, Check, ChevronDown, Download, LoaderCircle, RefreshCw, X } from 'lucide-react'

async function responseError(response) {
  let body
  try { body = await response.json() } catch { /* A proxy may return plain text. */ }
  return new Error(typeof body?.detail === 'string' ? body.detail : `The server returned ${response.status}. Please try again.`)
}

async function readPull(response, onProgress) {
  if (!response.body) throw new Error('This browser cannot display download progress. Try a current browser.')
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  let model = ''
  function consume(line) {
    if (!line.trim()) return
    let event
    try { event = JSON.parse(line) } catch { throw new Error('The download returned invalid progress. Refresh the model list and try again.') }
    if (!event || typeof event !== 'object' || Array.isArray(event)) throw new Error('The download returned invalid progress. Refresh the model list and try again.')
    if (event.error) throw new Error(event.error)
    onProgress(event)
    if (event.status === 'success' && typeof event.model === 'string') model = event.model
  }
  try {
    while (true) {
      const { value, done } = await reader.read()
      buffer += done ? decoder.decode() : decoder.decode(value, { stream: true })
      let newline
      while ((newline = buffer.indexOf('\n')) !== -1) {
        consume(buffer.slice(0, newline))
        buffer = buffer.slice(newline + 1)
      }
      if (done) break
    }
    consume(buffer)
    if (!model) throw new Error('The download ended before completion. Refresh the model list and try again.')
    return model
  } catch (error) {
    await reader.cancel().catch(() => {})
    throw error
  } finally {
    reader.releaseLock()
  }
}

function matchingName(models, name) {
  if (models.some((model) => model.name === name)) return name
  if (name && !name.split('/').pop().includes(':') && models.some((model) => model.name === `${name}:latest`)) return `${name}:latest`
  return ''
}

export default function OllamaModels({ defaultModel, baseUrl = '', value, onChange, disabled, onBusyChange }) {
  const [models, setModels] = useState([])
  const [loading, setLoading] = useState(true)
  const [listError, setListError] = useState('')
  const [open, setOpen] = useState(false)
  const [tag, setTag] = useState('')
  const [pulling, setPulling] = useState(false)
  const [progress, setProgress] = useState(null)
  const [pullError, setPullError] = useState('')
  const [success, setSuccess] = useState('')
  const mounted = useRef(false)
  const listRequest = useRef(0)
  const listController = useRef(null)
  const pullController = useRef(null)
  const valueRef = useRef(value)
  valueRef.current = value
  const dialogRef = useRef(null)
  const headingId = useId()
  const helpId = useId()

  async function loadModels(preferred = '') {
    const request = ++listRequest.current
    listController.current?.abort()
    const controller = new AbortController()
    listController.current = controller
    setLoading(true)
    setListError('')
    try {
      const response = await fetch(`/api/ollama/models${baseUrl ? `?base_url=${encodeURIComponent(baseUrl)}` : ''}`, { signal: controller.signal })
      if (!response.ok) throw await responseError(response)
      const data = await response.json()
      if (!Array.isArray(data.models) || data.models.some((model) => typeof model.name !== 'string')) throw new Error('The server returned an invalid model list.')
      if (!mounted.current || controller.signal.aborted || request !== listRequest.current) return false
      setModels(data.models)
      const preferredName = matchingName(data.models, preferred)
      onChange(preferredName || matchingName(data.models, valueRef.current) || matchingName(data.models, data.default_model || defaultModel) || data.models[0]?.name || '')
      if (preferred && !preferredName) {
        setListError('The downloaded model is not in the installed decision model list yet. Refresh to try again.')
        onChange('')
        return false
      }
      return true
    } catch (error) {
      if (!mounted.current || controller.signal.aborted || request !== listRequest.current) return false
      setListError(error.message)
      onChange('')
      return false
    } finally {
      if (mounted.current && !controller.signal.aborted && request === listRequest.current) setLoading(false)
    }
  }

  useEffect(() => {
    mounted.current = true
    loadModels()
    return () => {
      mounted.current = false
      listController.current?.abort()
      pullController.current?.abort()
      onBusyChange(false)
    }
  }, [defaultModel, baseUrl])

  useEffect(() => { onBusyChange(loading || pulling) }, [loading, pulling, onBusyChange])
  useEffect(() => {
    if (!open) return
    const dialog = dialogRef.current
    dialog.showModal()
    return () => dialog.close()
  }, [open])

  async function pullModel(event) {
    event.preventDefault()
    if (!tag.trim() || pulling || disabled) return
    const controller = new AbortController()
    pullController.current = controller
    setPulling(true)
    setPullError('')
    setSuccess('')
    setProgress({ status: 'Starting download…' })
    try {
      const response = await fetch('/api/ollama/pull', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ model: tag.trim(), base_url: baseUrl || null }), signal: controller.signal,
      })
      if (!response.ok) throw await responseError(response)
      const name = await readPull(response, (next) => {
        if (mounted.current && !controller.signal.aborted) setProgress(next)
      })
      if (!mounted.current || controller.signal.aborted) return
      const refreshed = await loadModels(name)
      if (!mounted.current || controller.signal.aborted) return
      setSuccess(refreshed ? `${name} is ready and selected.` : `${name} downloaded. Refresh the model list to select it.`)
      setTag('')
    } catch (error) {
      if (!mounted.current) return
      setPullError(controller.signal.aborted ? 'Download stopped. You can pull the same tag again to resume.' : error.message)
    } finally {
      if (mounted.current && pullController.current === controller) {
        setPulling(false)
        setProgress(null)
        pullController.current = null
      }
    }
  }

  const percent = progress?.total > 0 && Number.isFinite(progress.completed)
    ? Math.min(100, Math.max(0, Math.round(progress.completed / progress.total * 100))) : null

  return <div className="ollama-models">
    <div className="model-picker-row">
      <label className="provider-field model-name-field"><span>Model name</span><span className="select-wrap"><select value={value} onChange={(event) => onChange(event.target.value)} disabled={disabled || loading || pulling || !models.length || !!listError} aria-describedby={listError || !models.length ? helpId : undefined}>
        {!value && <option value="">{loading ? 'Loading models…' : listError ? 'Models unavailable' : 'No decision models installed'}</option>}
        {models.map((model) => <option key={model.name} value={model.name}>{model.name}</option>)}
      </select><ChevronDown size={15} /></span></label>
      <button type="button" className="icon-button model-refresh" onClick={() => loadModels()} disabled={disabled || loading || pulling} aria-label="Refresh Ollama models" title="Refresh installed models"><RefreshCw size={17} className={loading ? 'spin' : ''} /></button>
      <button type="button" className="button button-white button-small" disabled={disabled || loading} onClick={() => setOpen(true)}><Download size={16} />{pulling ? 'Downloading…' : 'Pull model'}</button>
    </div>
    {listError ? <p id={helpId} className="model-list-message model-error" role="alert"><AlertCircle size={15} />{listError} <button type="button" className="text-button" onClick={() => loadModels()} disabled={disabled || loading || pulling}>Retry</button></p>
      : !loading && !models.length && <p id={helpId} className="model-list-message">Pull a decision model to enable Ollama reviews.</p>}
    {!open && pullError && <p className="model-list-message model-error" role="alert"><AlertCircle size={15} />{pullError}</p>}

    {open && <dialog ref={dialogRef} aria-labelledby={headingId} className="dialog" onCancel={() => setOpen(false)} onClick={(event) => { if (event.target === event.currentTarget) setOpen(false) }}>
      <div className="dialog-heading"><h2 id={headingId}>Pull an Ollama model</h2><button type="button" className="icon-button" onClick={() => setOpen(false)} aria-label="Close model download" autoFocus><X size={20} /></button></div>
      <form className="model-pull-form" onSubmit={pullModel}>
        <p>Enter a model tag from the Ollama library. Requirement reviews need a model with the <strong>decision</strong> capability.</p>
        <label className="field"><span>Model tag</span><input value={tag} onChange={(event) => setTag(event.target.value)} placeholder="nimble" maxLength={200} disabled={pulling || disabled} required autoCapitalize="none" autoCorrect="off" spellCheck={false} /></label>
        <div className="model-examples"><span>Examples:</span>{['nimble', 'kev:4b-q4_K_M', 'tev1:4b-q4_K_M'].map((name) => <button type="button" className="text-button" key={name} disabled={pulling || disabled} onClick={() => { setTag(name); setPullError(''); setSuccess('') }}>{name}</button>)}</div>
        <p className="model-pull-note">The model downloads to your Ollama server. Downloads can take several minutes and require free disk space.</p>
        {pulling && <div className="model-pull-progress" role="status" aria-live="polite"><div><LoaderCircle size={16} className="spin" /><span>{progress?.status || 'Downloading…'}</span>{percent != null && <strong>{percent}%</strong>}</div>{percent != null ? <progress aria-label="Current model layer download" max={100} value={percent} /> : <progress aria-label="Downloading model" />}<p>{percent != null ? 'Progress for the current download layer.' : 'Waiting for Ollama…'}</p></div>}
        {pullError && <div className="notice error" role="alert"><AlertCircle size={17} /><span>{pullError}</span></div>}
        {success && <div className="notice model-success" role="status"><Check size={17} /><span>{success}</span></div>}
        <div className="model-pull-actions">{pulling ? <button type="button" className="button button-white" onClick={() => pullController.current?.abort()}>Stop download</button> : <button type="button" className="button button-white" onClick={() => setOpen(false)}>Close</button>}<button className="button button-primary" type="submit" disabled={!tag.trim() || pulling || disabled}>{pulling ? <LoaderCircle size={17} className="spin" /> : <Download size={17} />}{pulling ? 'Pulling model…' : 'Pull model'}</button></div>
      </form>
    </dialog>}
  </div>
}
