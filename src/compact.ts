// Every host step carries the full scene state before and after (state.get even three times).
// Agents only need the guards and a short inventory to chain the next call; the full state stays
// available through md_state_get and the broker journal. MD_VERBOSE_RESULTS=1 restores it.
type SceneState = { document_id?: unknown; observation_id?: unknown; project_name?: unknown; project_path?: unknown; pattern_count?: unknown; sewing_count?: unknown; fabric_count?: unknown; patterns?: unknown };
function patternInventory(state: SceneState) {
  return Array.isArray(state.patterns) ? state.patterns.map(item => {
    const p = (item ?? {}) as { index?: unknown; name?: unknown; native_uuid?: unknown; fabric_index?: unknown };
    return { index: p.index, name: p.name, native_uuid: p.native_uuid, fabric_index: p.fabric_index };
  }) : undefined;
}
// before: guards and counts only. after: the pattern inventory only when it differs from before
// (a 30-piece garment otherwise repeats ~60 entries in every tool result).
function stateSummary(state: unknown, previous?: unknown) {
  if (!state || typeof state !== 'object' || Array.isArray(state)) return state;
  const s = state as SceneState;
  const summary = { document_id: s.document_id, observation_id: s.observation_id, project_name: s.project_name, project_path: s.project_path,
    pattern_count: s.pattern_count, sewing_count: s.sewing_count, fabric_count: s.fabric_count, summarized: 'full state: md_state_get' };
  if (previous === undefined) return summary;
  const patterns = patternInventory(s);
  const before = previous && typeof previous === 'object' && !Array.isArray(previous) ? patternInventory(previous as SceneState) : undefined;
  return JSON.stringify(patterns) === JSON.stringify(before) ? { ...summary, patterns_unchanged: true } : { ...summary, patterns };
}
export function compactResult(value: unknown, verbose = process.env.MD_VERBOSE_RESULTS === '1'): unknown {
  if (verbose || !value || typeof value !== 'object' || Array.isArray(value)) return value;
  const data = value as { results?: unknown };
  if (!Array.isArray(data.results)) return value;
  return { ...data, results: data.results.map(step => {
    if (!step || typeof step !== 'object' || Array.isArray(step)) return step;
    const { before, after, ...rest } = step as { before?: unknown; after?: unknown };
    return { ...rest, ...(before !== undefined ? { before: stateSummary(before) } : {}), ...(after !== undefined ? { after: stateSummary(after, before ?? null) } : {}) };
  }) };
}
