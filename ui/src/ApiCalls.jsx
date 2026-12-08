import { useEffect, useState } from 'react'
import { compactScales } from './apiCallView'

async function getJson(path, signal) {
  const response = await fetch(path, { signal })
  const body = await response.json()
  if (!response.ok) throw new Error(body.detail || 'Cannot load API calls.')
  return body
}

export default function ApiCalls({ review }) {
  const [calls, setCalls] = useState([])
  const [selected, setSelected] = useState(0)
  const [detail, setDetail] = useState(null)
  const [omitted, setOmitted] = useState(0)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [retry, setRetry] = useState(0)
  const [compact, setCompact] = useState(true)
  const running = ['queued', 'running'].includes(review.status)
  useEffect(() => {
    const controller = new AbortController()
    let timer
    setDetail(null)
    async function load() {
      try {
        const base = `/api/reviews/${review.id}/calls`
        const data = await getJson(base, controller.signal)
        if (controller.signal.aborted) return
        setCalls(data.calls)
        setOmitted(data.omitted)
        const id = selected || data.calls[0]?.id
        if (id) {
          const next = await getJson(`${base}/${id}`, controller.signal)
          if (controller.signal.aborted) return
          setDetail(next)
        }
        setError('')
      } catch (err) {
        if (!controller.signal.aborted) setError(err.message)
      } finally {
        if (!controller.signal.aborted && running) timer = setTimeout(load, 1500)
      }
    }
    load()
    return () => { controller.abort(); clearTimeout(timer) }
  }, [review.id, selected, running, retry])

  async function copy(value) {
    try { await navigator.clipboard.writeText(JSON.stringify(value, null, 2)); setMessage('Copied JSON.') }
    catch { setMessage('Copy unavailable. Select the JSON text or download the call.') }
  }
  function download() {
    const url = URL.createObjectURL(new Blob([JSON.stringify(detail, null, 2)], { type: 'application/json' }))
    const link = document.createElement('a')
    link.href = url
    link.download = `model-api-call-${detail.id}.json`
    link.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
  return <div className="api-calls">
    <label className="checkbox"><input type="checkbox" checked={compact} onChange={(event) => setCompact(event.target.checked)} />Show repeated scales once</label>
    {compact && <p className="api-call-intro">Compact display: identical criteria and legends appear once with references below. The Decision API requires criteria per rule; copy and download contain the raw JSON.</p>}
    <p className="api-call-intro">{review.provider} · {review.model}. Model HTTP requests and responses, with credentials redacted. Calls remain available while this review is in memory.</p>
    {error && <div className="notice error" role="alert"><span>{error}</span><button className="text-button" onClick={() => setRetry(retry + 1)}>Retry</button></div>}
    {omitted > 0 && <p role="status">{omitted} additional calls omitted because the viewer reached its memory limit.</p>}
    {calls.length ? <>
      <div className="api-call-toolbar"><label className="field"><span>API call ({calls.length})</span><select value={selected || calls[0].id} onChange={(event) => { setSelected(Number(event.target.value)); setMessage('') }}>{calls.map((call) => <option key={call.id} value={call.id}>#{call.id} · {call.requirement_id} · row {call.row} · {call.status_code || call.status}</option>)}</select></label><button className="button button-white button-small" onClick={download} disabled={!detail}>Download JSON</button></div>
      {detail ? <>
        <div className="api-call-meta"><strong>{detail.method} {detail.endpoint}</strong><span>{detail.status_code ? `HTTP ${detail.status_code}` : detail.status} · {detail.duration_ms == null ? 'Waiting for response' : `${detail.duration_ms} ms`} · {new Date(detail.created_at).toLocaleString()}</span><span>{detail.sheet} · {detail.requirement_id} · row {detail.row}</span></div>
        {detail.error && <p>{detail.error}</p>}
        <div className="api-json-panels">{['request', 'response'].map((kind) => <section key={kind}><div className="api-json-heading"><h3>{kind === 'request' ? 'Request JSON' : 'Response JSON'}</h3><button className="text-button" disabled={detail[kind] == null} onClick={() => copy(detail[kind])}>Copy raw JSON</button></div><pre tabIndex={0} aria-label={`${kind} JSON`}>{detail[kind] == null ? detail.status === 'pending' ? 'Waiting for model response…' : 'No response body was received.' : JSON.stringify(compact ? compactScales(detail[kind], kind) : detail[kind], null, 2)}</pre></section>)}</div>
      </> : <p role="status">Loading call…</p>}
    </> : <p role="status">{running ? 'Model API calls will appear here as the review runs.' : 'No model HTTP calls were recorded for this review.'}</p>}
    {message && <p role="status">{message}</p>}
    <p className="api-call-intro">Large bodies are explicitly marked as truncated.</p>
  </div>
}
