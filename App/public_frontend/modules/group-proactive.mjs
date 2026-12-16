// 群里先开口：每个群每天最多一轮，全部群合计两轮。先记账，再发送。
const CONSENT = 'group_proactive_consent_v1', LEDGER = 'group_proactive_daily_v1', QUIET_MS = 60 * 60 * 1000;

export function eligibleGroup(groups, ledger, now, day) {
  const today = ledger?.day === day ? ledger.rounds : [];
  if (today.length >= 2) return null;
  return groups.filter(group => !group.createdFromGathering && !group.muted && !group.quiet && group.members.length >= 2 &&
    !Object.values(group.drafts || {}).some(value => typeof value === 'string' ? value.trim() : value?.text?.trim()) &&
    !today.some(round => round.groupId === group.groupId) &&
    now - Date.parse(group.lastMessageAt || group.createdAt) >= QUIET_MS)
    .sort((a, b) => String(a.lastMessageAt || a.createdAt).localeCompare(String(b.lastMessageAt || b.createdAt)))[0] || null;
}

async function sessionBinding(context) {
  const bytes = new TextEncoder().encode(JSON.stringify([context.provider, context.model, context.reasoning_effort, context.credential]));
  return Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)), n => n.toString(16).padStart(2, '0')).join('');
}
export const groupSpeechAllowed = async host => !(await host.get(CONSENT))?.disabled;
export const allowGroupSpeech = (host, allowed) => host.save(CONSENT, allowed ? {} : { disabled: true });

/** host: context(), day(), feature(name), get(key), save(key, value). ready() says whether nobody is being interrupted. */
export async function sendEligibleGroupRound(runtime, host, ready) {
  const context = host.context();
  if (!context.credential || !await groupSpeechAllowed(host)) return;
  const binding = await sessionBinding(context), day = host.day();
  const pick = async () => eligibleGroup((await runtime.client.store.state()).groups, await host.get(LEDGER), Date.now(), day);
  if (!await pick() || !ready() || binding !== await sessionBinding(host.context()) || day !== host.day()) return;
  const group = await pick(), ledger = await host.get(LEDGER), rounds = ledger?.day === day ? ledger.rounds : [];
  if (!group || !ready()) return;
  // Reserve before sending. A lost response or a closing tab can never spend another slot.
  const reserveRound = async id => {
    if (day !== host.day() || binding !== await sessionBinding(host.context()) || !await groupSpeechAllowed(host) || host.quiet?.()) throw Error('proactive_messages_disabled');
    await host.save(LEDGER, { day, rounds: [...rounds, { groupId: group.groupId, requestId: id }] });
  };
  await runtime.client.send(group.groupId, { requestId: crypto.randomUUID(), blocks: [], trigger: 'proactive', reserveRound, topic: host.feature('topic') ? group.topic || '' : '' });
}
