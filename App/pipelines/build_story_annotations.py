"""Map reviewed Wiki source positions into existing, unchanged document chunks."""
from __future__ import annotations

from collections import Counter, defaultdict

from pipelines.common import clean_wikitext
from pipelines.check_story_evidence import digest, source_path


def compact(text):
    return "".join(text.split())


def annotations(diff, pairs, names):
    rows = []
    for r in (*diff["D5"], *(r for r in diff["D4"] if r["classification"]=="different_known_character")):
        w, g = r["wiki"], r["game"]
        if g["kind"] == "narration":
            label = {"kind":"narration"}
        else:
            speaker = names.get(g["character_id"]) or g["speaker"]
            if speaker.startswith("分析员"):
                speaker = "分析员"
            label = {"kind":"speech" if w["kind"]=="narration" else "speaker","speaker":speaker}
        rows.append((w, g, label))
    choices = {}
    for ordinal, r in enumerate(diff["D6"], 1):
        for alt in r["alternatives"]:
            w, g = alt["wiki"], alt["game"]
            group = f"G{ordinal:03}"
            number = int(g["flag"].split("-")[-1])
            choices[(w["page_id"],g["table"],g["flag"])] = group, number
            rows.append((w, g, {"kind":"option","group":group,"choice":number}))
    for pair in pairs:
        w, g = pair["wiki"], pair["game"]
        prefix, _, child = g["flag"].rpartition("-")
        key = w["page_id"], g["table"], prefix
        if key in choices and child.isdigit():
            group, number = choices[key]
            rows.append((w, g, {"kind":"branch","group":group,"choice":number}))
    return rows


def page_coordinates(lines):
    starts = []
    parts = []
    length = 0
    for line in lines:
        starts.append(length)
        cleaned = compact(clean_wikitext(line))
        parts.append(cleaned)
        length += len(cleaned)
    return "".join(parts), starts, parts


def chunk_offset(page, chunk):
    """Locate the chunk independently of a preamble, overlap or template wrapping."""
    votes = Counter()
    width = min(32,len(chunk))
    if not width:
        return None
    for i in range(0,len(chunk)-width+1,8):
        seed = chunk[i:i+width]
        at = page.find(seed)
        if at >= 0 and page.find(seed,at+1) < 0:
            votes[at-i] += 1
    if not votes:
        return None
    offsets = votes.most_common(2)
    if len(offsets)>1 and offsets[0][1]==offsets[1][1]:
        return None
    return offsets[0][0]


def project_rows(markers, data, docs):
    by_page = defaultdict(list)
    for w,label in markers:
        by_page[w["local_path"]].append((w,label))
    result = []
    for page, entries in sorted(by_page.items()):
        lines = source_path(data,page).read_text(encoding="utf-8-sig").splitlines()
        whole, starts, parts = page_coordinates(lines)
        chunks = []
        for doc in docs[page]:
            physical = [i for i,c in enumerate(doc["text"]) if not c.isspace()]
            flat = compact(doc["text"])
            offset = chunk_offset(whole,flat)
            if offset is not None:
                chunks.append((doc["document_id"],digest(doc["text"]),flat,physical,offset))
        for w,label in sorted(entries,key=lambda x:(x[0]["line"],x[1]["kind"])):
            first, last = w["line"]-1, w["end_line"]-1
            raw = "\n".join(lines[first:last+1])
            a, b = starts[first], starts[last]+len(parts[last])
            if "|对话=" in raw:
                header = raw.partition("|对话=")[0]+"|对话="
            elif "{{人物对话|" in raw:
                header = "|".join(raw.split("|")[:3])+"|"
            else:
                raise ValueError(f"unrecognized Wiki row at {page}:{first+1}")
            body = a+len(compact(clean_wikitext(header)))
            if label["kind"]=="branch":
                body = a  # Keep the existing speaker or narrator on a conditional reply.
            locations = []
            for doc_id, hash_, flat, physical, offset in chunks:
                left, right = max(0,a-offset), min(len(flat),b-offset)
                mid = max(left,body-offset)
                if right <= mid or whole[left+offset:right+offset] != flat[left:right]:
                    continue
                locations.append({"document_id":doc_id,"document_sha256":hash_,
                                  "start":physical[left],"body_start":physical[mid],"end":physical[right-1]+1})
            if not locations:
                raise ValueError(f"no unambiguous chunk projection: {page}:{first+1}")
            result.append({"local_path":page,"line":first+1,"end_line":last+1,**label,"locations":locations})
    return result
