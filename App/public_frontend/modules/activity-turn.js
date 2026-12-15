import { active, saveRound } from "/modules/activity-journal.js";
import { samples } from "/modules/activity-cast.js";

const post = (host, path, data) => host.v2("/activities/" + path, { method: "POST", cache: "no-store", timeoutMs: 99000, body: JSON.stringify(data) });
export const previewAllowed = host => Boolean(host.state.config?.offline_preview || host.state.config?.local_connected);
export function hasLine(host) {
  const state = host.state;
  return !!((state.config?.group_chat?.features?.activities || state.config?.local_connected) && host.configured() && state.credential !== host.constants.LOCAL_DEMO_SESSION
    && state.provider !== host.constants.SUBSCRIPTION_PROVIDER);
}

export function bodyFor(round, task) {
  const topic = task.phase === "topic", choice = ["poll", "match"].includes(round.kind);
  return { request_id: task.id, kind: round.kind, phase: task.phase, participants: task.members,
    question: round.question, options: choice ? round.options : [],
    published: choice || topic ? [] : round.lines.slice(-8).map(line => line.text.slice(0, 190)),
    place: round.place || "", period: round.period || "" };
}

export async function invoke(ctx, phase, members, recovering = false) {
  const { host, book, round } = ctx;
  const current = () => active(host, book) && host.state.writerOwned;
  if (!current()) throw Error("history_busy");
  if (!round.online) {
    if (!previewAllowed(host) || phase === "topic") throw Error("activity_line");
    return samples(round, members, ctx.name);
  }
  if (recovering !== Boolean(round.pending)) throw Error("activity_changed");
  const pending = round.pending || { id: host.newId(), phase, members, at: Date.now(), model: host.state.model };
  if (!recovering) {
    if (!hasLine(host) || host.state.model !== round.model || host.state.provider !== round.provider) throw Error("activity_line");
    if (host.busy()) throw Error("activity_busy");
    round.pending = pending;
    await saveRound(host, book, round);
    if (!current() || host.state.model !== round.model || host.state.provider !== round.provider) throw Error("activity_line");
  }
  let result;
  try {
    result = recovering ? await post(host, "receipt", { request_id: pending.id }) :
      await post(host, "play", { ...bodyFor(round, pending), model: round.model, provider: round.provider, credential: host.state.credential });
  } catch (error) {
    if (!recovering && ["activity_private", "credential_invalid", "subject_generation_busy", "invalid_request"].includes(error.message)) {
      delete round.pending;
      round.problem = error.message;
      await saveRound(host, book, round);
    }
    throw error;
  }
  if (!current() || result.request_id !== pending.id) throw Error("activity_changed");
  round.calls = (round.calls || 0) + (result.usage?.provider_calls || 0);
  round.unknown ||= result.usage?.accounting_status === "unknown";
  if (result.usage?.provider_calls) {
    const record = await host.operationReceipt(pending.members[0], pending.id, pending.at, "activity", { ...result.usage, model: pending.model });
    if (!current()) throw Error("history_busy");
    await host.saveFeatureState(record.key, record);
    host.emit("usage-saved", record);
  }
  delete round.pending;
  return result;
}

export async function finish(ctx, entry, remember = true) {
  const { host, book, round } = ctx;
  if (!active(host, book)) throw Error("history_busy");
  if (!host.canRecordNotebook()) throw Error("notebook_locked");
  const item = { id: round.id, scope: round.scope, people: round.people, kind: round.kind, at: Date.now(),
    simulated: !round.online, lines: [], ...entry };
  if (remember && item.people.length && item.kind !== "story") {
    const physical = ["date", "encounter"].includes(item.kind);
    try {
      const result = await post(host, "note", { request_id: item.id, participants: item.people,
        kind: item.kind, state_package: physical ? host.state.worldPackage : "" });
      item.memories = result.memories;
    } catch { /* The card can be saved locally even if the scene can no longer be verified. */ }
  }
  await saveRound(host, book, round, { remove: true, entry: item });
  return item;
}
