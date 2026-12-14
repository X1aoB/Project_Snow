"""Apply the single-character guard to the owner of each group utterance."""
from __future__ import annotations

import re

from .factual_grounding import affirmative_clauses, unsupported_formal_claims
from .mvp_service import MVPService


def block_text(blocks):
    return "\n".join(b.get("text") or b.get("caption") or "" for b in blocks)


def speaker_history(cid, rounds):
    return [{"user": block_text(turn["user"]["content_blocks"]),
             "assistant": block_text(line["content_blocks"])}
            for turn in rounds for line in turn["utterances"] if line["speaker"] == cid]


def _named_bond(clause, first, second):
    # Preserve the predicate and its polarity. The single-chat recognizer
    # already handles a name used in an action block as well as first person.
    for name in sorted(set(second), key=len, reverse=True):
        if name:
            clause = clause.replace(name, "你")
    return unsupported_formal_claims(clause, speaker_names=first, other_names=())


def _peer_claim(answer, speaker, registry, relations):
    names = {cid: [r["name"], *r.get("aliases", [])] for cid, r in registry.items()}
    for sentence in re.findall(r"[^。！？!?；;\n]+[。！？!?；;]?", answer):
        named = [cid for cid, aliases in names.items() if cid != speaker
                 and any(alias and alias in sentence for alias in aliases)]
        for i, peer in enumerate(named):
            # A vocative binds a following “你/我们” within this sentence.
            addresses_peer = any(re.match(re.escape(alias) + r"[，,:：]", sentence.strip())
                                 for alias in names[peer] if alias)
            for owner in [speaker, *named[:i]]:
                for clause in affirmative_clauses(sentence):
                    if not addresses_peer and not any(alias and alias in clause for alias in names[peer]):
                        continue
                    if not _named_bond(clause, names[owner], names[peer]):
                        continue
                    # A verified graph edge alone does not assert marriage.
                    # Require attributed affirmative evidence naming this pair.
                    pair = {owner, peer}
                    if not any(set(row["speakers"]) == pair and any(
                        all(any(name and name in assertion for name in names[cid]) for cid in pair)
                        and _named_bond(assertion, names[owner], names[peer])
                        for assertion in affirmative_clauses(row["text"]))
                        for row in relations):
                        return True
    return False


def speaker_guard(cid, blocks, previous, prompt, guard, registry):
    answer = block_text(blocks)
    if _peer_claim(answer, cid, registry, prompt["reviewed_relations"]):
        return True
    if not guard:  # Synthetic sources may supply no character data.
        return False
    turns = [*guard["session_context"]["turns"],
             *({"assistant": block_text(line["content_blocks"])} for line in previous if line["speaker"] == cid)]
    context = {**guard, "session_context": {"turns": turns}}
    violations = MVPService._answer_guardrail_violations(
        block_text(prompt["user_input"]), answer, context, "immersive", blocks)
    return any(MVPService._hard_guard_violation(v) or v.startswith((
        "fenny_daily_harshness:", "character_signature_overuse", "register_mismatch:",
        "signature_overuse:", "source_line_copy")) for v in violations)
