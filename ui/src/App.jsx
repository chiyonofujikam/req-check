import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { Check, CheckCheck, FileSpreadsheet, Upload, ChevronDown, ChevronRight, X, Search, Download, SlidersHorizontal, CircleHelp, LoaderCircle, AlertCircle, ListChecks, Square } from 'lucide-react'
import OllamaModels from './OllamaModels'
import ApiCalls from './ApiCalls'

async function api(path, options = {}) {
  const response = await fetch(`/api${path}`, options)
  if (!response.ok) {
    let body
    try { body = await response.json() } catch { /* A proxy or server may return plain text. */ }
    const detail = body?.detail
    const error = new Error(typeof detail === 'string' ? detail : detail ? JSON.stringify(detail) : `The server returned ${response.status}. Please try again.`)
    error.status = response.status
    throw error
  }
  return response.json()
}

const json = (body) => ({ method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
const number = (value) => Number(Number(value).toFixed(2)).toString()
const scoreClass = (score) => score >= 8 ? 'good' : score >= 6 ? 'fair' : 'low'
const isRunning = (review) => ['running', 'queued'].includes(review?.status)

function Score({ value, large = false }) {
  return value == null ? <span className="unscored">—</span> : <span className={`score ${scoreClass(value)} ${large ? 'score-large' : ''}`}>{number(value)}<span>/ 10</span></span>
}

function SelectField({ label, value, onChange, columns, optional = false }) {
  return <label className="field"><span>{label}</span><span className="select-wrap"><select value={value || ''} onChange={(event) => onChange(event.target.value || null)}>
    {optional && <option value="">None</option>}
    {columns.map((column) => <option key={column.key} value={column.key}>{column.label}</option>)}
  </select><ChevronDown size={15} /></span></label>
}

function Dialog({ title, onClose, children, wide = false }) {
  const dialogRef = useRef(null)
  const titleId = useId()
  useEffect(() => {
    const dialog = dialogRef.current
    dialog.showModal()
    return () => dialog.close()
  }, [])
  return <dialog ref={dialogRef} aria-labelledby={titleId} className={`dialog ${wide ? 'dialog-wide' : ''}`} onCancel={onClose} onClick={(event) => { if (event.target === event.currentTarget) onClose() }}>
    <div className="dialog-heading"><h2 id={titleId}>{title}</h2><button className="icon-button" onClick={onClose} aria-label="Close dialog" autoFocus><X size={20} /></button></div>
    {children}
  </dialog>
}

export default function App() {
  const [config, setConfig] = useState(null)
  const [configLoading, setConfigLoading] = useState(true)
  const [selectedProvider, setSelectedProvider] = useState('')
  const [selectedModel, setSelectedModel] = useState('')
  const [modelBusy, setModelBusy] = useState(false)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [workbook, setWorkbook] = useState(null)
  const [sheetName, setSheetName] = useState('')
  const [textColumn, setTextColumn] = useState('')
  const [idColumn, setIdColumn] = useState(null)
  const [typeColumn, setTypeColumn] = useState(null)
  const [review, setReview] = useState(null)
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState('all')
  const [sort, setSort] = useState('source')
  const [dragging, setDragging] = useState(false)
  const [rulesOpen, setRulesOpen] = useState(false)
  const [helpOpen, setHelpOpen] = useState(false)
  const [apiCallsOpen, setApiCallsOpen] = useState(false)
  const [selected, setSelected] = useState(null)
  const [detailsFilter, setDetailsFilter] = useState(false)
  const [advanced, setAdvanced] = useState(false)
  const inputRef = useRef(null)
  const configRequestRef = useRef(0)
  const busy = isRunning(review)
  const modelReady = config?.provider_id !== 'ollama' || (!modelBusy && !!selectedModel)
  const sheet = workbook?.sheets.find((item) => item.name === sheetName)

  async function loadConfig(providerId) {
    const request = ++configRequestRef.current
    setConfigLoading(true)
    try {
      const suffix = typeof providerId === 'string' && providerId ? `?provider=${encodeURIComponent(providerId)}` : ''
      const next = await api(`/config${suffix}`)
      if (request === configRequestRef.current) {
        setConfig(next)
        setSelectedProvider(next.provider_id)
        setError('')
      }
    } catch (err) {
      if (request === configRequestRef.current) {
        setSelectedProvider(config?.provider_id || '')
        setError(`Cannot load scoring configuration. ${err.message}`)
      }
    } finally {
      if (request === configRequestRef.current) setConfigLoading(false)
    }
  }
  useEffect(() => { loadConfig() }, [])

  function changeProvider(providerId) {
    setSelectedProvider(providerId)
    loadConfig(providerId)
  }

  useEffect(() => {
    if (!review?.id || !isRunning(review)) return
    let stopped = false
    let timer
    async function poll() {
      try {
        const next = await api(`/reviews/${review.id}`)
        if (!stopped) { setReview(next); setError('') }
      } catch (err) {
        if (!stopped && err.status === 404) {
          setReview((current) => ({ ...current, status: 'failed', error: 'This review expired or the server restarted. Upload the workbook again to begin a new review.' }))
          setError(err.message)
          return
        }
        if (!stopped) setError(`Review updates interrupted. Retrying… ${err.message}`)
      }
      if (!stopped) timer = setTimeout(poll, 1200)
    }
    poll()
    return () => { stopped = true; clearTimeout(timer) }
  }, [review?.id, busy])

  function chooseSheet(name, data = workbook) {
    const next = data.sheets.find((item) => item.name === name)
    setSheetName(name)
    setTextColumn(next?.suggested_text_column || next?.columns[0]?.key || '')
    setIdColumn(next?.suggested_id_column || null)
    setTypeColumn(next?.suggested_type_column || null)
    setReview(null)
    setQuery('')
    setFilter('all')
  }

  async function importFile(file, sample = false) {
    if (loading || busy) return
    setError('')
    if (!sample && !file?.name.toLowerCase().endsWith('.xlsx')) { setError('Please choose an Excel workbook in .xlsx format.'); return }
    setLoading(true)
    try {
      const body = new FormData()
      if (file) body.append('file', file)
      const data = await api(sample ? '/workbooks/sample' : '/workbooks', { method: 'POST', ...(sample ? {} : { body }) })
      setWorkbook(data)
      chooseSheet(data.suggested_sheet || data.sheets[0].name, data)
      setAdvanced(false)
    } catch (err) { setError(err.message) }
    finally { setLoading(false); if (inputRef.current) inputRef.current.value = '' }
  }

  async function startReview() {
    if (configLoading || !config?.configured || selectedProvider !== config.provider_id || !modelReady) return
    setLoading(true)
    setError('')
    setSelected(null)
    try {
      const model = config.provider_id === 'ollama' ? selectedModel : config.model
      const data = await api('/reviews', json({ workbook_id: workbook.workbook_id, sheet_name: sheetName, text_column: textColumn, id_column: idColumn, type_column: typeColumn, provider: config.provider_id, ...(config.provider_id === 'ollama' ? { model } : {}) }))
      setReview({ id: data.id, status: 'queued', results: [], completed: 0, total: previewRows.length, provider_id: config.provider_id, provider: config.provider, model })
      setFilter('all')
    } catch (err) { setError(err.message) }
    finally { setLoading(false) }
  }

  async function cancelReview() {
    try { await api(`/reviews/${review.id}/cancel`, { method: 'POST' }); setReview(await api(`/reviews/${review.id}`)) }
    catch (err) { setError(err.message) }
  }

  const previewRows = useMemo(() => (sheet?.preview || []).filter((row) => {
    const text = row.values[textColumn]
    return String(text ?? '').trim() && (!typeColumn || /^(requirements?|req)$/i.test(String(row.values[typeColumn] ?? '').trim()))
  }).map((row) => ({ id: String(row.values[idColumn] || `Row ${row.row}`), text: String(row.values[textColumn]), row: row.row, sheet: sheetName, score: null })), [sheet, textColumn, idColumn, typeColumn, sheetName])

  const results = review ? review.results || [] : previewRows
  const scored = (review?.results || []).filter((result) => result.score != null && result.status === 'completed')
  const average = scored.length ? scored.reduce((sum, item) => sum + item.score, 0) / scored.length : null
  const attention = scored.filter((item) => item.score < 7).length
  const failed = (review?.results || []).filter((item) => item.status === 'failed').length
  const visibleRows = useMemo(() => {
    let rows = results.filter((row) => `${row.id} ${row.text}`.toLowerCase().includes(query.toLowerCase()))
    if (filter === 'attention') rows = rows.filter((row) => row.score != null && row.score < 7)
    if (filter === 'good') rows = rows.filter((row) => row.score >= 8)
    if (filter === 'failed') rows = rows.filter((row) => row.status === 'failed')
    return [...rows].sort((a, b) => sort === 'lowest' ? (a.score ?? Infinity) - (b.score ?? Infinity) : sort === 'highest' ? (b.score ?? -Infinity) - (a.score ?? -Infinity) : a.row - b.row)
  }, [results, query, filter, sort])
  const ruleMap = useMemo(() => Object.fromEntries((review?.rules || config?.rules || []).map((rule) => [rule.id, rule])), [config, review?.rules])
  const selectedResult = selected ? review?.results?.find((item) => item.row === selected.row && item.sheet === selected.sheet) || selected : null
  const selectedRules = [...(selectedResult?.rules || [])].filter((rule) => !detailsFilter || rule.score < 7).sort((a, b) => a.score - b.score)

  return <>
    <main aria-label="Requirements review">
      <div className="workspace-tools">
        <button className="button button-white button-small" onClick={() => setApiCallsOpen(true)} disabled={!review?.id}>API calls</button>
        <div className="provider-settings" aria-busy={configLoading}>
          <label className="provider-field"><span>Scoring provider</span><span className="select-wrap"><select value={selectedProvider} onChange={(event) => changeProvider(event.target.value)} disabled={!config || configLoading || loading || busy || modelBusy}>
            {!selectedProvider && <option value="">{configLoading ? 'Loading providers…' : 'Select provider'}</option>}
            {(config?.providers || []).map((provider) => <option key={provider.id} value={provider.id}>{provider.name}</option>)}
          </select><ChevronDown size={15} /></span></label>
          {!configLoading && selectedProvider === 'ollama' && config?.provider_id === 'ollama'
            ? <OllamaModels defaultModel={config.model} value={selectedModel} onChange={setSelectedModel} disabled={loading || busy} onBusyChange={setModelBusy} />
            : <div className="provider-model"><span>Model name</span><strong title={config?.model}>{configLoading ? 'Loading…' : config?.model || '—'}</strong></div>}
        </div>
        <button className="button button-white rules-trigger" onClick={() => setRulesOpen(true)} disabled={!config}><ListChecks size={17} />Review rules<span className="count">{config?.rules.length ?? '—'}</span></button><button className="icon-button" onClick={() => setHelpOpen(true)} aria-label="About scores"><CircleHelp size={19} /></button>
      </div>

      {error && <div className="notice error" role="alert"><AlertCircle size={19} /><span>{error}</span>{!config && <button className="text-button" onClick={() => loadConfig()}>Retry connection</button>}<button className="icon-button" onClick={() => setError('')} aria-label="Dismiss error"><X size={17} /></button></div>}
      {config && !config.configured && <div className="notice setup"><CircleHelp size={18} /><span><strong>Before you review.</strong> {config.setup_message || `Configure ${config.provider} on the server to enable scoring.`} You can explore your workbook now.</span></div>}

      <input ref={inputRef} className="visually-hidden" type="file" accept=".xlsx" aria-label="Select requirements workbook" onChange={(event) => { if (event.target.files[0]) importFile(event.target.files[0]) }} disabled={loading || busy} />

      {!workbook ? <>
        <section className={`upload-card ${dragging ? 'dragging' : ''}`} onDragOver={(event) => { event.preventDefault(); setDragging(true) }} onDragLeave={() => setDragging(false)} onDrop={(event) => { event.preventDefault(); setDragging(false); if (event.dataTransfer.files[0]) importFile(event.dataTransfer.files[0]) }} aria-busy={loading}>
          <div className="upload-icon"><FileSpreadsheet size={31} strokeWidth={1.5} /><span><Check size={13} strokeWidth={3} /></span></div>
          <p>Drop an Excel workbook here to get started.</p>
          <button className="button button-primary" disabled={loading || !config} onClick={() => inputRef.current.click()}>{loading ? <LoaderCircle className="spin" size={17} /> : <Upload size={17} />}{loading ? 'Opening workbook…' : 'Choose Excel file'}</button>
          <span className="file-hint">.xlsx files · up to 10 MB</span>
          {config?.sample_available && <div className="sample-link"><button className="text-button" onClick={() => importFile(null, true)} disabled={loading}>Open provided workbook</button></div>}
        </section>
      </> : <div className="workspace">
        <aside className="source-panel">
          <div className="section-label">SOURCE WORKBOOK</div>
          <div className="source-file"><span className="file-icon"><FileSpreadsheet size={23} /></span><div><strong title={workbook.filename}>{workbook.filename}</strong><span>{workbook.sheets.length} {workbook.sheets.length === 1 ? 'sheet' : 'sheets'} detected</span></div></div>
          <button className="text-button change-file" onClick={() => inputRef.current.click()} disabled={loading || busy}>{loading ? 'Opening workbook…' : 'Change workbook'}</button>
          <div className="source-fields"><label className="field"><span>Worksheet</span><span className="select-wrap"><select disabled={loading || busy || !!review} value={sheetName} onChange={(event) => chooseSheet(event.target.value)}>{workbook.sheets.map((item) => <option key={item.name}>{item.name}</option>)}</select><ChevronDown size={15} /></span></label>
            <fieldset disabled={loading || busy || !!review}><SelectField label="Requirement text" value={textColumn} onChange={setTextColumn} columns={sheet.columns} /><SelectField label="Requirement ID" value={idColumn} onChange={setIdColumn} columns={sheet.columns} optional />
              <button className="text-button mapping-toggle" onClick={() => setAdvanced(!advanced)} type="button"><SlidersHorizontal size={14} />{advanced ? 'Fewer options' : 'More options'}</button>
              {advanced && <><SelectField label="Type column (optional)" value={typeColumn} onChange={setTypeColumn} columns={sheet.columns} optional /><p className="field-hint">When selected, only rows marked “Requirement” are checked.</p></>}
            </fieldset>
          </div>
          {!!review && !busy && <button className="text-button" disabled={loading} onClick={() => { setReview(null); setFilter('all') }}>Edit column selection</button>}
          <div className="rules-note"><ListChecks size={18} /><div><strong>{config?.rules.length} rules. One standard.</strong><p>Weighted using your rules workbook.</p><button className="text-button" onClick={() => setRulesOpen(true)}>View the checklist</button></div></div>
          <button className="button button-primary review-button" disabled={loading || busy || configLoading || !config?.configured || selectedProvider !== config.provider_id || !modelReady || !textColumn || !sheet?.row_count} onClick={startReview}>{loading ? <LoaderCircle className="spin" size={17} /> : <CheckCheck size={18} />}{busy ? 'Review in progress' : review ? 'Run a new review' : 'Review requirements'}</button>
          <p className="privacy-note">{config?.provider_id === 'ollama' ? 'Reviewing sends requirement text and rules to the configured Ollama server.' : `Reviewing sends requirement text and rules to ${config?.provider || 'the selected provider'}.`} Results are saved locally as an Excel report.</p>
        </aside>

        <section className="results-panel">
          <div className="stats"><div><span>{review ? 'REVIEWED' : 'IN THIS SHEET'}</span><strong>{review ? scored.length : sheet.row_count}<small>{review ? `/ ${review.total}` : 'rows'}</small></strong></div><div><span>AVERAGE QUALITY</span><strong>{average == null ? '—' : number(average)}<small>/ 10</small></strong></div><div><span>NEEDS ATTENTION</span><strong className={attention ? 'attention-number' : ''}>{review ? attention : '—'}<small>{review ? 'below 7' : 'not reviewed'}</small></strong></div></div>
          {busy && <div className="progress-section" role="status"><div><span><LoaderCircle size={15} className="spin" />{review.report_saving ? 'Saving Excel report…' : `Checking against ${review.rules?.length || config?.rules.length} rules…`} <strong>{review.completed} of {review.total}</strong></span>{!review.report_saving && <button className="text-button" onClick={cancelReview}><Square size={12} />Stop review</button>}</div><progress max={review.total || 1} value={review.completed || 0} /></div>}
          {review && !busy && <div className={`review-status ${review.status === 'failed' ? 'status-error' : ''}`} role="status">{review.status === 'failed' ? <AlertCircle size={16} /> : <Check size={16} />}<span>{review.status === 'completed' ? 'Review complete' : review.status === 'cancelled' ? 'Review stopped. Completed scores are available below.' : 'Review could not finish.'}{failed > 0 && ` ${failed} ${failed === 1 ? 'requirement could' : 'requirements could'} not be scored.`}{review.error && ` ${review.error}`}</span></div>}
          {review?.export_error && <div className="notice error export-error" role="alert"><AlertCircle size={17} /><span>{review.export_error}</span></div>}
          <div className="table-heading"><div><h2>{review ? 'The review' : 'Your requirements'}</h2><span>{review?.report_ready ? 'Excel report saved. Download a copy when you need it.' : review?.report_saving ? 'Saving your Excel report…' : review ? 'Open a requirement to explore its rule scores.' : 'Check the selected columns, then start your review.'}</span>{review && <span className="review-provider">{review.provider || 'Scoring provider'}{review.model && ` · ${review.model}`}</span>}</div>{!busy && review?.report_ready && <a className="button button-primary button-small" href={`/api/reviews/${review.id}/export.xlsx`} download={review.report_filename || 'requirement-review.xlsx'}><Download size={16} />Download Excel</a>}</div>
          <div className="table-tools"><label className="search"><Search size={17} /><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Find a requirement…" aria-label="Find a requirement" />{query && <button className="icon-button" onClick={() => setQuery('')} aria-label="Clear search"><X size={14} /></button>}</label><div className="filters"><span className="select-wrap"><select value={filter} onChange={(event) => setFilter(event.target.value)} aria-label="Filter scores"><option value="all">All requirements</option><option value="attention">Needs attention · below 7</option><option value="good">Strong · 8 and above</option><option value="failed">Scoring failed</option></select><ChevronDown size={14} /></span><span className="select-wrap sort-select"><select value={sort} onChange={(event) => setSort(event.target.value)} aria-label="Sort requirements"><option value="source">Source order</option><option value="lowest">Lowest score</option><option value="highest">Highest score</option></select><ChevronDown size={14} /></span></div></div>
          <div className="table-scroll"><table><thead><tr><th>REQUIREMENT</th><th className="score-heading">QUALITY</th><th className="row-action-heading"><span className="visually-hidden">Details</span></th></tr></thead><tbody>{visibleRows.map((result) => <tr key={`${result.sheet}-${result.row}`} className={result.score != null || result.status === 'failed' ? 'clickable-row' : ''}>
            <td><button className="requirement-button" onClick={() => { setSelected(result); setDetailsFilter(false) }}><span className="requirement-id">{result.id}<span>ROW {result.row}</span></span><span className="requirement-text">{result.text}</span></button></td><td className="score-cell">{result.status === 'failed' ? <span className="failed-badge">Failed</span> : <Score value={result.score} />}</td><td><button className="icon-button detail-button" onClick={() => { setSelected(result); setDetailsFilter(false) }} aria-label={`View ${result.id}`}><ChevronRight size={17} /></button></td>
          </tr>)}</tbody></table></div>
          {!visibleRows.length && <div className="table-empty"><Search size={24} /><h3>{busy && !results.length ? 'The first scores are on their way.' : 'No requirements found.'}</h3><p>{busy && !results.length ? 'Results appear here as each check completes.' : query || filter !== 'all' ? 'Try another search or score filter.' : 'Choose a column with requirement text, or check the type filter.'}</p>{(query || filter !== 'all') && <button className="text-button" onClick={() => { setQuery(''); setFilter('all') }}>Clear filters</button>}</div>}
          <div className="table-footer"><span>{visibleRows.length} {visibleRows.length === 1 ? 'requirement' : 'requirements'} shown{!review && sheet.row_count > (sheet.preview?.length || 0) ? ' · preview only; all matching rows will be reviewed' : ''}</span><span><span className="tiny-dot" />{review ? `Scored by ${review.provider || 'the selected provider'}` : 'Ready when you are'}</span></div>
        </section>
      </div>}
    </main>
    {apiCallsOpen && review?.id && <Dialog title="Model API calls" onClose={() => setApiCallsOpen(false)} wide><ApiCalls key={review.id} review={review} /></Dialog>}

    {rulesOpen && <Dialog title="The review checklist" onClose={() => setRulesOpen(false)} wide><p className="dialog-intro">{config.rules.length} rules from your rules workbook. Higher weights contribute more to the overall quality score.</p><div className="rule-list">{config.rules.map((rule) => <div className="rule-item" key={rule.id}><span className="rule-id">{rule.id}</span><p>{rule.description}</p><span className="weight">Weight {rule.weight}</span></div>)}</div></Dialog>}
    {helpOpen && <Dialog title="A score with a clear basis" onClose={() => setHelpOpen(false)}><div className="help-content"><p>{config?.provider || 'The selected provider'} checks each requirement against every rule in your rules workbook and returns a quality score from 1 to 10.</p><div className="score-guide"><span className="score good">8–10</span><div><strong>Strong</strong><p>Meets the rules well.</p></div><span className="score fair">6–7.9</span><div><strong>Room to improve</strong><p>Take a closer look at the lowest rule scores.</p></div><span className="score low">1–5.9</span><div><strong>Needs work</strong><p>Several parts may need a clearer statement.</p></div></div><p>The overall score is the weighted average of all rule scores. “Needs attention” highlights overall scores below 7.</p><p className="muted">Both providers return typed scores and confidence, rather than written explanations. Use the rule descriptions to guide your edits. Each review keeps the provider and model it used, even if you switch providers afterward. Scores support engineering judgment; they do not verify technical correctness or compliance.</p></div></Dialog>}
    {selectedResult && <Dialog title="Requirement details" onClose={() => setSelected(null)} wide><div className="detail-summary"><div><span className="section-label">{selectedResult.id}</span><span className="detail-location">{selectedResult.sheet} · row {selectedResult.row}</span></div><Score value={selectedResult.score} large /></div><p className="full-requirement">{selectedResult.text}</p>{selectedResult.status === 'failed' && <div className="notice error"><AlertCircle size={18} /><span>{selectedResult.error || 'This requirement could not be scored. Start a new review to try again.'}</span></div>}{selectedResult.rules?.length ? <><div className="detail-rules-heading"><h3>Rule scores <span>Lowest first</span></h3><label className="checkbox"><input type="checkbox" checked={detailsFilter} onChange={(event) => setDetailsFilter(event.target.checked)} />Below 7 only</label></div><div className="detail-rules">{selectedRules.map((rule) => <div className="detail-rule" key={rule.rule_id}><div><span className="rule-id">{rule.rule_id}</span><Score value={rule.score} /></div><p>{ruleMap[rule.rule_id]?.description || rule.description || 'Rule description unavailable.'}</p><div className="rule-meter"><span className={scoreClass(rule.score)} style={{ width: `${rule.score * 10}%` }} /></div><span className="rule-meta">Weight {rule.weight ?? ruleMap[rule.rule_id]?.weight}{Number.isFinite(rule.confidence) ? ` · ${Math.round(rule.confidence * 100)}% confidence` : ''}</span></div>)}{!selectedRules.length && <p className="muted">Every rule scored 7 or higher.</p>}</div></> : selectedResult.status !== 'failed' && <p className="muted detail-unscored">This requirement has not been reviewed yet.</p>}</Dialog>}
  </>
}
