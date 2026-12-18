// 低频档沿用原来每群一天一轮。缩短间隔需用户主动选择，所有群合计仍不超过两轮。
const CONSENT = "group_proactive_consent_v1", LEDGER = "group_proactive_daily_v1", MINUTE = 60000;
const TOPICS = ["给今天挑一首合适的歌", "想试试的新口味", "各自最拿手的一道夜宵", "一个意想不到的小爱好",
  "训练间隙怎么偷个闲", "下次休息想去哪里走走", "桌上总舍不得扔的小东西", "最近注意到的天色",
  "挑一部大家都想看的电影", "最适合一起玩的小游戏", "随手画个代表今天的图案", "交换一个省事的小窍门"];

export function speechChoice(account, group) {
  const saved = account?.signed_in && account.group_speech?.[group.groupId];
  if (saved) return saved;
  return { enabled: !group.quiet, muted: Boolean(group.muted), minutes: group.speechMinutes || 0,
    changed_ms: group.speechChanged || 0, revision: 0 };
}

export async function saveSpeechChoice(ui, room, value) {
  const account = ui.state.account, session = account?.session_id;
  if (!account?.signed_in) return { ...value, changed_ms: Date.now() };
  if (!session || account.account?.purge_after_ms) throw Error("record_session_changed");
  const { enabled, minutes, muted, revision } = value;
  try {
    const reply = await ui.v2("/account/group-speech", { method: "POST", headers: {"X-Snow-Record-Session":session},
      body:JSON.stringify({ room, enabled, minutes, muted, revision }) });
    if (ui.state.account?.session_id !== session || reply.setting?.revision !== revision + 1) throw Error("record_session_changed");
    const choices = ui.state.account.group_speech ||= {};
    if ((choices[room]?.revision || 0) <= revision) choices[room] = reply.setting;
    return choices[room];
  } catch (error) {
    if (error.message === "group_speech_conflict") await ui.loadAccount({ verifyOnly: true });
    throw error;
  }
}

function due(group, now, today, account) {
  const plan = speechChoice(account, group);
  if (!plan.enabled || plan.muted || group.createdFromGathering || group.members.length < 2) return false;
  if (Object.values(group.drafts || {}).some(value => typeof value === "string" ? value.trim() :
      value?.text?.trim() || value?.quote || value?.mentions?.length || value?.sticker)) return false;
  const previous = today.findLast(round => round.groupId === group.groupId);
  if (previous && (!plan.minutes || !previous.at)) return false;
  const last = Math.max(Date.parse(group.lastMessageAt || group.createdAt), previous?.at || 0, plan.changed_ms || 0);
  return now - last >= (plan.minutes || 60) * MINUTE;
}

export function eligibleGroup(groups, ledger, now, day, account) {
  const today = ledger?.day === day ? ledger.rounds : [];
  const latest = ledger?.rounds?.at(-1)?.at;
  if (today.length >= 2 || (latest && now - latest < 30 * MINUTE)) return null;
  return groups.filter(group => due(group, now, today, account))
    .sort((a, b) => String(a.lastMessageAt || a.createdAt).localeCompare(String(b.lastMessageAt || b.createdAt)))[0] || null;
}

function topicFor(group, previous) {
  const pool = TOPICS.filter(topic => topic !== previous);
  const topic = pool[Math.floor(Math.random() * pool.length)];
  return group.topic ? [...(group.topic + " · " + topic)].slice(-100).join("") : topic;
}

function sameLine(context, host) {
  const current = host.context();
  return ["provider", "model", "reasoning_effort", "credential"].every(key => context[key] === current[key]);
}
export async function groupSpeechAllowed(host) {
  const account = host.account?.();
  if (account?.signed_in && account.group_speech?.all) return account.group_speech.all.enabled;
  return !(await host.get(CONSENT))?.disabled;
}
export const allowGroupSpeech = (host, allowed) => host.save(CONSENT, allowed ? {} : { disabled: true });

/** Inspect group metadata only. Never scan messages, summaries or private memories on the minute timer. */
export async function sendEligibleGroupRound(runtime, host, ready, reserve) {
  const context = host.context(), account = host.account?.(), day = host.day();
  if (!context.credential || !ready() || host.quiet?.() || !await groupSpeechAllowed(host)) return;
  // Background checks cannot obtain roster consent. An unapproved room
  // must not repeatedly enter send() or crowd out another eligible room.
  const approved = group => runtime.client.host?.approvedRoster?.(group) !== false;
  const groups = async () => (runtime.client.lastState?.groups || (await runtime.client.store.state()).groups).filter(approved);
  const ledger = await host.get(LEDGER);
  const group = eligibleGroup(await groups(), ledger, Date.now(), day, account);
  const current = () => day === host.day() && !host.quiet?.() && account === host.account?.() && sameLine(context, host);
  if (!group || !current() || !ready()) return;
  const rounds = ledger?.day === day ? ledger.rounds : [];
  const topic = host.feature("topic") ? topicFor(group, ledger?.lastTopic) : "";
  // Reserve before the provider boundary. Never retry an uncertain call after waking up.
  const reserveRound = async id => {
    const latest = await host.get(LEDGER);
    if (!await groupSpeechAllowed(host) || !current() || host.interrupted?.() ||
        eligibleGroup(await groups(), latest, Date.now(), day, account)?.groupId !== group.groupId)
      throw Error("proactive_messages_disabled");
    await host.save(LEDGER, { day, lastTopic: topic.split(" · ").at(-1), rounds: [...rounds,
      { groupId: group.groupId, requestId: id, at: Date.now() }] });
    // The page or group preference can change during the durable write.
    if (!await groupSpeechAllowed(host) || !current() || host.interrupted?.() || !approved(group))
      throw Error("proactive_messages_disabled");
    reserve?.();
  };
  await runtime.client.send(group.groupId, { requestId: crypto.randomUUID(), blocks: [], trigger: "proactive", reserveRound, topic });
}
