import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { AlertCircle, Download, FileSpreadsheet, LoaderCircle, Square, Upload, X } from 'lucide-react'
import OllamaModels from './OllamaModels'
import ApiCalls from './ApiCalls'

async function api(path, options = {}) {
  const response = await fetch(`/api${path}`, options)
  if (!response.ok) {
    let value
    try { value = await response.json() } catch { /* A proxy can return text. */ }
    throw new Error(typeof value?.detail === 'string' ? value.detail : JSON.stringify(value?.detail || `Server returned ${response.status}`))
  }
  return response.json()
}
const post = (body) => ({ method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
const running = (run) => ['queued', 'running'].includes(run?.status)
const fmt = (value) => value == null ? 'Unresolved' : Number(value).toLocaleString(undefined, { maximumFractionDigits: 2 })
const zeroWeight = (rule) => (rule.effective_weight ?? rule.original_weight) === 0

function Dialog({ title, onClose, children, wide = false }) {
  const ref = useRef(null)
  const id = useId()
  useEffect(() => { ref.current.showModal(); const node = ref.current; return () => node.close() }, [])
  return <dialog ref={ref} aria-labelledby={id} className={`dialog ${wide ? 'dialog-wide' : ''}`} onCancel={onClose} onClick={(event) => { if (event.target === event.currentTarget) onClose() }}>
    <div className="dialog-heading"><h2 id={id}>{title}</h2><button className="icon-button" onClick={onClose} aria-label="Close"><X size={20} /></button></div>{children}
  </dialog>
}
function Field({ title, children, help }) {
  return <label className="q-field"><span>{title}</span>{children}{help && <small>{help}</small>}</label>
}
function IssueList({ issues }) {
  if (!issues?.length) return null
  return <details className="q-issues" open><summary>{issues.length} input validation finding(s)</summary><ul>{issues.map((issue, i) => <li key={i}>{typeof issue === 'string' ? issue : [issue.sheet, issue.row && `row ${issue.row}`, issue.code, issue.message].filter(Boolean).join(' · ') || JSON.stringify(issue)}</li>)}</ul></details>
}
function Comparison({ rows }) {
  if (!Array.isArray(rows)) return <pre>{JSON.stringify(rows, null, 2)}</pre>
  return <div className="table-scroll"><table><thead><tr><th>Requirement</th><th>Decision disagreements</th><th>Penalty points: primary / comparison</th><th>Needs review: primary / comparison</th><th>Runtime seconds: primary / comparison</th></tr></thead><tbody>{rows.map((row) => <tr key={`${row.requirement_id}:${row.row}`}><td>{row.requirement_id}</td><td>{row.disagreements?.length || 0}{!!row.disagreements?.length && <details><summary>Show rule decisions</summary>{row.disagreements.map((rule) => <p key={rule.rule_id}>{rule.rule_id}: {rule.left_status} / {rule.right_status}</p>)}</details>}</td><td>{fmt(row.left_penalty)} / {fmt(row.right_penalty)}<small> (difference {fmt(row.penalty_difference)})</small></td><td>{row.left_unresolved} / {row.right_unresolved}</td><td>{fmt(row.left_runtime)} / {fmt(row.right_runtime)}</td></tr>)}</tbody></table></div>
}

export default function App() {
  const [config, setConfig] = useState(null)
  const [provider, setProvider] = useState('ollama')
  const [model, setModel] = useState('nimble')
  const [baseUrl, setBaseUrl] = useState('')
  const [, setModelBusy] = useState(false)
  const [workbook, setWorkbook] = useState(null)
  const [mapping, setMapping] = useState({ sheet_name: '', text_column: '', id_column: '', type_column: '' })
  const [grammar, setGrammar] = useState('source_preserving')
  const [grammarWeight, setGrammarWeight] = useState(8)
  const [templates, setTemplates] = useState('strict')
  const [allowedSymbols, setAllowedSymbols] = useState(null)
  const [confidence, setConfidence] = useState(.6)
  const [probability, setProbability] = useState(.65)
  const [compare, setCompare] = useState(false)
  const [comparisonModel, setComparisonModel] = useState('')
  const [single, setSingle] = useState(false)
  const [requirementIndex, setRequirementIndex] = useState(0)
  const [run, setRun] = useState(null)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [loading, setLoading] = useState(false)
  const [filter, setFilter] = useState('all')
  const [search, setSearch] = useState('')
  const [selected, setSelected] = useState(null)
  const [detailFilter, setDetailFilter] = useState('all')
  const [preview, setPreview] = useState(null)
  const [showCalls, setShowCalls] = useState(false)
  const fileRef = useRef(null)
  const isBusy = running(run)
  const sheet = workbook?.sheets.find((value) => value.name === mapping.sheet_name)

  useEffect(() => {
    let active = true
    api('/config').then((next) => {
      if (!active) return
      setConfig(next); setProvider(next.provider_id); setModel(next.model); setBaseUrl(next.base_url || ''); setAllowedSymbols(next.policy_defaults?.allowed_symbols || '')
    }).catch((err) => { if (active) setError(err.message) })
    return () => { active = false }
  }, [])
  useEffect(() => {
    if (!run?.id || !isBusy) return
    let stopped = false
    let timer
    async function poll() {
      try { const next = await api(`/reviews/${run.id}`); if (!stopped) setRun(next) }
      catch (err) { if (!stopped) setError(err.message) }
      if (!stopped) timer = setTimeout(poll, 1000)
    }
    poll()
    return () => { stopped = true; clearTimeout(timer) }
  }, [run?.id, isBusy])
  async function changeProvider(id) {
    setProvider(id); setMessage('')
    try {
      const next = await api(`/config?provider=${id}`)
      setConfig(next); setModel(next.model); if (id === 'ollama') setBaseUrl(next.base_url || '')
    } catch (err) { setError(err.message) }
  }
  function chooseSheet(name, source = workbook) {
    const selectedSheet = source.sheets.find((value) => value.name === name)
    setMapping({ sheet_name: name, text_column: selectedSheet.suggested_text_column || selectedSheet.columns[0]?.key || '', id_column: selectedSheet.suggested_id_column || '', type_column: '' })
    setRun(null); setSelected(null); setRequirementIndex(0); setPreview(null)
  }
  async function importWorkbook(file, sample = false) {
    setError(''); setLoading(true)
    try {
      const body = new FormData()
      if (file) body.append('file', file)
      const next = await api(sample ? '/workbooks/sample' : '/workbooks', { method: 'POST', ...(sample ? {} : { body }) })
      setWorkbook(next); chooseSheet(next.suggested_sheet || next.sheets[0].name, next)
    } catch (err) { setError(err.message) }
    finally { setLoading(false) }
  }
  const request = () => ({ workbook_id: workbook.workbook_id, ...mapping, id_column: mapping.id_column || null, type_column: mapping.type_column || null,
    provider, model, base_url: provider === 'ollama' ? baseUrl || null : null,
    policy: { grammar, grammar_group_weight: Number(grammarWeight), templates, ...(allowedSymbols === null ? {} : { allowed_symbols: allowedSymbols }) },
    uncertainty: { min_confidence: Number(confidence), min_probability: Number(probability), validation_status: 'unvalidated' },
    compare, comparison_model: comparisonModel || null, requirement_index: single ? Number(requirementIndex) : null })
  async function perform(action) {
    setLoading(true); setError(''); setMessage('')
    try {
      if (action === 'test') {
        const value = await api('/providers/test', post({ provider, model, base_url: provider === 'ollama' ? baseUrl || null : null }))
        setMessage(`Native decision endpoint responded: ${JSON.stringify(value)}`)
      } else if (action === 'preview') setPreview(await api('/previews', post({ ...request(), requirement_index: Number(requirementIndex) })))
      else if (action === 'cancel') setRun(await api(`/reviews/${run.id}/cancel`, post({})))
      else {
        const value = action === 'retry' ? await api(`/reviews/${run.id}/retry`, post({})) : await api('/reviews', post(request()))
        setRun(await api(`/reviews/${value.id}`)); setSelected(null)
      }
    } catch (err) { setError(err.message) }
    finally { setLoading(false) }
  }
  const results = run?.results || []
  const visible = useMemo(() => results.filter((result) => {
    const rules = result.rules || []
    const matches = filter === 'all' || (filter === 'failed' && rules.some((r) => r.status === 'FAIL')) ||
      (filter === 'unresolved' && rules.some((r) => r.status === 'UNKNOWN')) ||
      (filter === 'zero' && rules.some((r) => r.status === 'FAIL' && zeroWeight(r)))
    return matches && `${result.id} ${result.text}`.toLowerCase().includes(search.toLowerCase())
  }), [results, filter, search])
  const penalty = results.reduce((total, result) => total + (result.confirmed_penalty || 0), 0)
  const unresolved = results.reduce((total, result) => total + (result.unresolved_count || 0), 0)
  const applicable = results.reduce((total, result) => total + (result.applicable_checks || 0), 0)
  const catalogue = run?.rules || workbook?.rules || config?.rules || []
  const sourceRules = workbook?.rules?.length ? workbook.rules : config?.rules || []
  const sourceWeights = Object.fromEntries(sourceRules.map((rule) => [rule.id, rule.weight]))
  const selectedResult = selected == null ? null : results[selected]
  const rulesById = Object.fromEntries(catalogue.map((rule) => [rule.id, rule]))

  return <div className="q-app">
    <header className="q-header"><a className="q-brand" href="/">Reqcheck<span>Requirement quality checker</span></a><span className="q-backend">React + FastAPI · native decision models</span></header>
    <main className="q-main">
      <div className="q-heading"><div><span className="eyebrow">A traceable review</span><h1>Clear requirements. Explicit decisions.</h1><p>Check each requirement separately against the workbook rules. Failed rules add penalty points.</p></div></div>
      {error && <div className="notice error" role="alert"><AlertCircle size={18} /><span>{error}</span><button className="icon-button" aria-label="Dismiss error" onClick={() => setError('')}><X size={16} /></button></div>}
      {message && <div className="q-message" role="status">{message}</div>}
      <section className="q-card q-import">
        <div><h2><FileSpreadsheet size={21} /> Input workbook</h2><p>Upload an .xlsx workbook with Requirements and Rules sheets. Original IDs, text and weights are retained.</p></div>
        <input ref={fileRef} className="visually-hidden" type="file" accept=".xlsx" onChange={(event) => { if (event.target.files[0]) importWorkbook(event.target.files[0]); event.target.value = '' }} />
        <div className="q-actions"><button className="button button-primary" disabled={isBusy || loading} onClick={() => fileRef.current.click()}><Upload size={16} />{workbook ? 'Change workbook' : 'Upload workbook'}</button>{config?.sample_available && <button className="button button-white" disabled={isBusy || loading} onClick={() => importWorkbook(null, true)}>Open reference workbook</button>}</div>
        {workbook && <><strong>{workbook.filename}</strong><div className="q-grid q-mapping">
          <Field title="Requirement sheet"><select value={mapping.sheet_name} disabled={isBusy} onChange={(event) => chooseSheet(event.target.value)}>{workbook.sheets.map((s) => <option key={s.name}>{s.name}</option>)}</select></Field>
          {[['text_column', 'Content column', false], ['id_column', 'ID column', true], ['type_column', 'Optional type filter', true]].map(([key, title, optional]) => <Field key={key} title={title}><select value={mapping[key]} disabled={isBusy} onChange={(event) => { setMapping({ ...mapping, [key]: event.target.value }); setRun(null) }}>{optional && <option value="">None</option>}{sheet?.columns.map((col) => <option key={col.key} value={col.key}>{col.label}</option>)}</select></Field>)}
        </div><IssueList issues={workbook.issues} /><details><summary>Input preview · {sheet?.row_count} rows</summary><div className="table-scroll"><table><thead><tr><th>Row</th>{sheet?.columns.map((c) => <th key={c.key}>{c.label}</th>)}</tr></thead><tbody>{sheet?.preview.map((r) => <tr key={r.row}><td>{r.row}</td>{sheet.columns.map((c) => <td key={c.key}>{r.values[c.key]}</td>)}</tr>)}</tbody></table></div></details><details><summary>Source rules · {sourceRules.length} rules · sum of workbook weights {fmt(sourceRules.reduce((sum, rule) => sum + rule.weight, 0))}</summary><p className="q-note">{workbook.rules?.length ? 'Source: uploaded workbook Rules sheet.' : 'Source: server misc/rules.xlsx because no valid imported Rules sheet is available. Invalid imported definitions must be corrected before evaluation.'}</p><div className="table-scroll"><table><thead><tr><th>Rule ID</th><th>Original description</th><th>Weight (points if failed)</th></tr></thead><tbody>{sourceRules.map((rule) => <tr key={rule.id}><td>{rule.id}</td><td>{rule.description}</td><td>{fmt(rule.weight)}</td></tr>)}</tbody></table></div></details></>}
      </section>
      <div className="q-settings-grid">
        <section className="q-card"><h2>Decision provider</h2><fieldset disabled={isBusy}>
          <div className="q-grid"><Field title="Provider"><select value={provider} onChange={(event) => changeProvider(event.target.value)}><option value="ollama">Local Ollama</option><option value="jev">TypeSafe Jev</option></select></Field><Field title="Model"><input value={model} maxLength={256} onChange={(event) => setModel(event.target.value)} /></Field></div>
          {provider === 'ollama' && <><Field title="Ollama server URL" help="Requests originate from the backend. localhost refers to the application server."><input type="url" value={baseUrl} onChange={(event) => setBaseUrl(event.target.value)} placeholder="http://localhost:11434" /></Field><details><summary>Installed decision models and downloads</summary><OllamaModels defaultModel={config?.model || 'nimble'} baseUrl={baseUrl} value={model} onChange={setModel} disabled={isBusy} onBusyChange={setModelBusy} /></details></>}
          {provider === 'jev' && <p className="q-note">The Jev API key is read from server configuration. {config?.configured ? 'Server credentials are configured.' : config?.setup_message}</p>}
          <button className="button button-white" disabled={loading || !model} onClick={() => perform('test')}>Test native decision connection</button>
          <label className="q-check"><input type="checkbox" checked={compare} onChange={(event) => setCompare(event.target.checked)} />Compare both providers using the same requirements, rules and scoring settings</label>
          {compare && <Field title={`${provider === 'jev' ? 'Ollama' : 'Jev'} comparison model`} help="Leave blank to use the server default. Both providers must be configured."><input value={comparisonModel} onChange={(event) => setComparisonModel(event.target.value)} /></Field>}
        </fieldset></section>
        <section className="q-card"><h2>Scoring settings</h2>
          <p>Each failed rule adds its weight as <strong>penalty points</strong>. Lower totals are better.</p>
          <p className="q-note">Example: two failed rules with weights 8 and 4 add 8 + 4 = 12 penalty points to that requirement. Points are added separately for each requirement.</p>
          <div className="table-scroll"><table><thead><tr><th>Model answer</th><th>Points added</th></tr></thead><tbody><tr><td>PASS · rule satisfied</td><td>0</td></tr><tr><td>FAIL · rule violated</td><td>The rule’s weight</td></tr><tr><td>NOT_APPLICABLE · rule does not apply</td><td>0</td></tr></tbody></table></div>
          <p className="q-note">Pending checks, request errors and answers needing review are marked UNKNOWN by the application and excluded from confirmed points until resolved.</p>
          <p className="q-note">A failed rule with weight 0 remains a finding. A total of 0 points can still have checks that need review.</p>
          <details><summary>Advanced scoring settings</summary><fieldset disabled={isBusy}>
            <Field title="How to count grammar failures (R12–R14)" help="These rules share one grammar decision when their descriptions match. Choose whether to add each rule’s weight or one combined weight."><select value={grammar} onChange={(event) => setGrammar(event.target.value)}><option value="source_preserving">Add each workbook rule’s weight ({['R12', 'R13', 'R14'].map((id) => sourceWeights[id] ?? '—').join(' + ')})</option><option value="consolidated">Add one combined weight for the grammar group</option></select></Field>
            {grammar === 'consolidated' && <Field title="Points added when the grammar group fails"><input type="number" min="0" step=".5" value={grammarWeight} onChange={(event) => setGrammarWeight(event.target.value)} /></Field>}
            <Field title="Accepted requirement format (R43)"><select value={templates} onChange={(event) => setTemplates(event.target.value)}><option value="strict">Basic format only · {fmt(sourceWeights.R43)} points if failed</option><option value="alternatives">Also accept valid conditional formats (R44–R47)</option></select></Field>
            <Field title="Allowed symbols and punctuation (R42)" help="These symbols are accepted alongside letters, numbers and whitespace. Technical units are also supported."><input value={allowedSymbols ?? ''} onChange={(event) => setAllowedSymbols(event.target.value)} /></Field>
            <p className="q-note">The following thresholds decide when a model answer needs review. An answer below either threshold becomes UNKNOWN.</p>
            <div className="q-grid"><Field title="Minimum model confidence" help="0.60 means 60% reported confidence."><input type="number" min="0" max="1" step=".05" value={confidence} onChange={(event) => setConfidence(event.target.value)} /></Field><Field title="Minimum probability of the chosen answer" help="0.65 means 65% probability assigned to the selected result."><input type="number" min="0" max="1" step=".05" value={probability} onChange={(event) => setProbability(event.target.value)} /></Field></div>
            <p className="q-note q-caution">These thresholds have not been calibrated on labelled project requirements. Model confidence does not guarantee correctness.</p>
          </fieldset></details>
        </section>
      </div>
      {workbook && <section className="q-card q-run-controls"><div className="q-grid"><Field title="Preview requirement number (source order)"><input type="number" min="1" max={sheet?.row_count || 1} value={Number(requirementIndex) + 1} disabled={isBusy} onChange={(event) => setRequirementIndex(Math.max(0, Number(event.target.value) - 1))} /></Field><label className="q-check"><input type="checkbox" checked={single} disabled={isBusy} onChange={(event) => setSingle(event.target.checked)} />Evaluate only the selected requirement</label></div>
        <div className="q-actions"><button className="button button-white" disabled={loading || isBusy} onClick={() => perform('preview')}>Preview outgoing request</button><button className="button button-primary" disabled={loading || isBusy || !model || !mapping.text_column} onClick={() => perform('run')}>{loading && <LoaderCircle size={16} className="spin" />}Evaluate {single ? 'requirement' : 'workbook'}</button>{isBusy && <button className="button button-white" disabled={loading} onClick={() => perform('cancel')}><Square size={14} />Cancel and retain partial results</button>}</div>
        <p className="q-note">The uploaded Rules sheet controls this run. Workbooks without rules use the server rule workbook, identified in the preview and export.</p>
      </section>}
      {run && <section className="q-card q-results"><div className="q-results-heading"><div><h2>Requirement results</h2><p>{run.provider} · {run.model} · {run.status}</p><p>{run.rules_source}</p></div><div className="q-actions"><button className="button button-white" onClick={() => setShowCalls(true)}>API calls</button>{!isBusy && <button className="button button-white" disabled={loading || !unresolved} onClick={() => perform('retry')}>Retry checks needing review</button>}</div></div>
        <div className="q-stats"><div><span>Penalty points</span><strong>{fmt(penalty)}</strong><small>Lower is better · confirmed failures only</small></div><div><span>Checks needing review</span><strong>{unresolved}</strong><small>{unresolved ? 'Not included in penalty points yet' : 'All checks have a decision'}</small></div><div><span>Applicable checks</span><strong>{applicable}</strong><small>Passed or failed · {results.length} requirement(s)</small></div><div><span>Processed</span><strong>{run.completed} / {run.total}</strong><small>{results.every((r) => r.all_applicable_satisfied) && !unresolved ? 'All applicable checks satisfied' : 'Review individual findings'}</small></div></div>
        <p className="q-note">Total penalty points = the sum of failed rule weights across all evaluated requirements, using the selected scoring settings. Open a requirement to see each rule’s contribution. Checks resolved is the percentage of rules with a decision, including rules that do not apply.</p>
        {isBusy && <div className="q-progress"><progress max={run.total || 1} value={run.completed} /><span>{run.compare && run.completed === run.total ? `Comparison: ${run.comparison_completed || 0} / ${run.total}` : 'Evaluating requirements…'}</span></div>}
        {run.error && <div className="q-message">{run.error}</div>}{run.export_error && <div className="notice error">{run.export_error}</div>}{run.checkpoint_error && <div className="notice error">{run.checkpoint_error}</div>}
        <div className="q-actions q-downloads"><a className="button button-white" href={`/api/reviews/${run.id}/export.json`}><Download size={15} />JSON</a><a className="button button-white" href={`/api/reviews/${run.id}/export`}><Download size={15} />CSV</a>{run.report_ready && <a className="button button-white" href={`/api/reviews/${run.id}/export.xlsx`}><Download size={15} />XLSX matrix</a>}</div>
        {run.report_ready && <p className="q-note">Excel lists every requirement in this run as a row and every rule as a column. Each cell shows applied weight and result on separate lines, including pending checks.</p>}
        <div className="q-filters"><input aria-label="Search requirements" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search requirement ID or content" /><select aria-label="Filter results" value={filter} onChange={(event) => setFilter(event.target.value)}><option value="all">All requirements</option><option value="failed">Failed checks</option><option value="unresolved">Checks needing review</option><option value="zero">Failures adding 0 points</option></select></div>
        <div className="table-scroll"><table className="q-result-table"><thead><tr><th>Requirement</th><th>Penalty points</th><th>Needs review</th><th>Checks resolved</th><th>State</th></tr></thead><tbody>{visible.map((result) => <tr key={`${result.sheet}:${result.row}`}><td><button className="q-result-open" onClick={() => { setSelected(results.indexOf(result)); setDetailFilter('all') }}><strong>{result.id || '(blank ID)'}</strong><span>{result.text || '(blank content)'}</span></button></td><td>{fmt(result.confirmed_penalty)}</td><td>{result.unresolved_count}</td><td>{fmt((result.evaluation_coverage || 0) * 100)}%</td><td>{result.all_applicable_satisfied ? 'All applicable satisfied' : result.evaluation_incomplete ? 'Incomplete' : 'Findings confirmed'}</td></tr>)}</tbody></table></div>
        {!visible.length && <p className="q-note">No requirements match this filter.</p>}
        {run.compare && <details open className="q-comparison"><summary>Provider comparison · neither is ground truth</summary>{run.comparison_error && <div className="notice error">{run.comparison_error}</div>}<p className="q-note">{run.provider_id} / {run.model} compared with {run.comparison_provider} / {run.comparison_model}. Differences include decisions, uncertainty, runtime and penalty points.</p>{run.comparison ? <Comparison rows={run.comparison} /> : <p className="q-note">Comparison results will appear when both provider runs finish.</p>}</details>}
        <details><summary>Run identities, policy and effective configuration</summary><pre>{JSON.stringify(run.metadata, null, 2)}</pre></details>
      </section>}
      <footer className="q-footer">Penalty points are added for confirmed rule failures. Lower totals are better. Review pending checks before treating a requirement as complete.</footer>
    </main>
    {preview && <Dialog title="Single-requirement request preview" onClose={() => setPreview(null)} wide><div className="q-dialog-body"><p className="q-note">This is a preview; no provider request has been sent. Independent choice questions may be split to respect provider limits. Weights stay outside the model request.</p><strong>{preview.requirement.id}</strong><p>{preview.requirement.text}</p><p className="q-note">Rule source: {preview.rules_source}</p><pre>{JSON.stringify(preview.requests, null, 2)}</pre><details><summary>Selected policy and identities</summary><pre>{JSON.stringify(preview.metadata, null, 2)}</pre></details></div></Dialog>}
    {showCalls && run && <Dialog title="Native decision API calls" onClose={() => setShowCalls(false)} wide><ApiCalls review={run} /></Dialog>}
    {selectedResult && <Dialog title={selectedResult.id || 'Blank requirement ID'} onClose={() => setSelected(null)} wide><div className="q-dialog-body"><p className="q-note">{selectedResult.sheet} · source row {selectedResult.row}</p><p className="q-original">{selectedResult.text || '(blank content)'}</p><IssueList issues={selectedResult.issues} /><p>Penalty points: {fmt(selectedResult.confirmed_penalty)} · checks needing review: {selectedResult.unresolved_count} · checks resolved: {fmt((selectedResult.evaluation_coverage || 0) * 100)}%</p><p className="q-note">The total adds the points shown for each confirmed failure below. Pending checks are excluded until a decision is available.</p><select aria-label="Filter rule details" value={detailFilter} onChange={(event) => setDetailFilter(event.target.value)}><option value="all">All rule records</option><option value="FAIL">Failed</option><option value="UNKNOWN">Needs review</option><option value="zero">Failures adding 0 points</option></select>
      {(selectedResult.rules || []).filter((rule) => detailFilter === 'all' || rule.status === detailFilter || (detailFilter === 'zero' && rule.status === 'FAIL' && zeroWeight(rule))).map((rule) => <article className="q-rule" key={rule.rule_id}><div><strong>{rule.rule_id}</strong><span className={`q-status q-status-${rule.status}`}>{rule.status}</span><span>{rule.status === 'UNKNOWN' ? 'Points pending' : `${fmt(rule.penalty ?? rule.applied_penalty)} points added`}</span></div><p>{rulesById[rule.rule_id]?.description || rule.description}</p><p className="q-note">Workbook weight: {fmt(rule.original_weight)} · points if failed: {fmt(rule.effective_weight)} · decision from: {rule.source || rule.evaluation_source} · original model answer: {rule.raw_model_status || '—'}</p>{rule.technical_error && <p className="q-technical">{typeof rule.technical_error === 'string' ? rule.technical_error : JSON.stringify(rule.technical_error)}</p>}<details><summary>Decision record, evidence and scoring details</summary><pre>{JSON.stringify(rule, null, 2)}</pre></details></article>)}</div></Dialog>}
  </div>
}
