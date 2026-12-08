// Display-only factoring. Never send this representation to a model API.
export function compactScales(body, kind) {
  if (!body || typeof body !== 'object' || Array.isArray(body)) return body
  const collection = kind === 'request' ? 'questions' : 'answers'
  const field = kind === 'request' ? 'criteria' : 'legend'
  const shared = kind === 'request' ? 'shared_criteria' : 'shared_legends'
  if (!body[collection] || body[shared]) return body
  const entries = Object.entries(body[collection])
  const counts = new Map()
  for (const [, item] of entries) {
    if (item && typeof item[field] === 'object' && item[field] !== null) {
      const key = JSON.stringify(item[field])
      counts.set(key, (counts.get(key) || 0) + 1)
    }
  }
  const scales = {}
  const references = new Map()
  const questions = Object.fromEntries(entries.map(([id, item]) => {
    const key = JSON.stringify(item?.[field])
    if ((counts.get(key) || 0) < 2) return [id, item]
    if (!references.has(key)) {
      const name = `scale_${references.size + 1}`
      references.set(key, name)
      scales[name] = item[field]
    }
    return [id, { ...item, [field]: { $ref: `#/${shared}/${references.get(key)}` } }]
  }))
  if (!references.size) return body
  const { [collection]: original, ...rest } = body
  return { ...rest, [shared]: scales, [collection]: questions }
}
