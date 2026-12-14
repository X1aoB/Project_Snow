export const DEFAULT_EXPRESSIONS = ['neutral', 'happy', 'embarrassed', 'angry'];
export function queue(index, all = false) {
  const states = all ? index.expressions : DEFAULT_EXPRESSIONS;
  return Object.keys(index.characters).flatMap(characterId =>
    states.flatMap(expressionState => index.motions.map(stageMotion => ({characterId, expressionState, stageMotion})))
  );
}

export function combinationKey({characterId, expressionState, stageMotion}) {
  return [characterId, expressionState, stageMotion].join('/');
}

// One record per combination makes decisions on separate rows independent across tabs.
export function reviewStore(storage, index, packageSha256, now = () => new Date().toISOString()) {
  const prefix = 'snow.reaction-review/1/' + packageSha256 + '/';
  const items = new Map(queue(index, true).map(item => [combinationKey(item), item]));
  const records = new Map();

  function refresh(key) {
    if (!key.startsWith(prefix)) return;
    const combo = key.slice(prefix.length);
    if (!items.has(combo)) return;
    const raw = storage.getItem(key);
    if (raw === null) { records.delete(combo); return; }
    const entry = JSON.parse(raw);
    const item = items.get(combo);
    const options = index.rules[item.stageMotion][item.expressionState];
    const decisions = Object.entries(entry);
    if (decisions.some(([variant, row]) => !Object.hasOwn(options, variant)
      || !['approved', 'needs_revision', 'draft'].includes(row.decision) || typeof row.note !== 'string'
      || typeof row.updatedAt !== 'string') || decisions.filter(([, row]) => row.decision === 'approved').length > 1) {
      throw Error('审阅草稿格式无效');
    }
    records.set(combo, entry);
  }
  for (let i = 0; i < storage.length; i++) refresh(storage.key(i));

  function get(item, variant) {
    return records.get(combinationKey(item))?.[variant] || {decision: 'draft', note: ''};
  }
  // batch marks a row approved together with others, so the receipt shows which ones were opened one by one.
  function save(item, variant, decision, note, batch = false) {
    const options = index.rules[item.stageMotion]?.[item.expressionState];
    const combo = combinationKey(item);
    if (!items.has(combo) || !Object.hasOwn(options, variant)
      || !['approved', 'needs_revision', 'draft'].includes(decision)) throw Error('未知审阅项');
    refresh(prefix + combo);
    const entries = {...records.get(combo)};
    const updatedAt = now();
    if (decision === 'approved') {
      for (const [key, row] of Object.entries(entries)) {
        if (key !== variant && row.decision === 'approved') entries[key] = {...row, decision: 'draft', updatedAt};
      }
    }
    entries[variant] = {decision, note, updatedAt, ...(batch && {batch})};
    storage.setItem(prefix + combo, JSON.stringify(entries));
    records.set(combo, entries);
  }
  function reviewed(item) {
    return Object.values(records.get(combinationKey(item)) || {}).some(row => row.decision !== 'draft');
  }
  function undecided(list) {
    return list.filter(item => { refresh(prefix + combinationKey(item)); return !reviewed(item); });
  }
  /** Approve the standard face of several combinations at once. */
  function approveBatch(list) {
    for (const item of list) save(item, 'standard', 'approved', get(item, 'standard').note, true);
  }
  /** Take back a batch, leaving rows that were decided individually since. */
  function undo(list) {
    for (const item of list) {
      refresh(prefix + combinationKey(item));
      const row = get(item, 'standard');
      if (row.batch && row.decision === 'approved') save(item, 'standard', 'draft', row.note);
    }
  }
  function receipt() {
    const decisions = [];
    for (const [combo, item] of items) {
      for (const [variant, row] of Object.entries(records.get(combo) || {})) {
        if (row.decision === 'draft' && !row.note) continue;
        decisions.push({...item, variant, donorExpression: index.rules[item.stageMotion][item.expressionState][variant],
          characterSha256: index.characters[item.characterId].sha256, ...row});
      }
    }
    return {schema: 'snow.spine.reaction-review/1', candidate: index.candidate, packageSha256,
      exportedAt: now(), defaultTotal: queue(index).length, defaultReviewed: queue(index).filter(reviewed).length,
      approvedInBatches: decisions.filter(row => row.batch && row.decision === 'approved').length,
      totalCombinations: items.size, decisions};
  }
  return {refresh, get, save, reviewed, undecided, approveBatch, undo, receipt};
}
