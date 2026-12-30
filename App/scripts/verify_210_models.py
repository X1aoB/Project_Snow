"""Manual two-line synthetic smoke check. Runs offline unless --execute is explicit.

Use only in a trusted worktree with an isolated Python interpreter. This never
loads a player's database, a provider response log, or a production .env into
the environment. Real keys go only into a fresh, allowlisted TLS transport.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import subprocess
import sys
import time
from contextlib import ExitStack
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

import httpx

HOME = Path(__file__).resolve().parents[1]
BASE = "fc74895023d46093d51fa695264dbb482815ef33"
CASES = {
    "vision": ("里芙", "请帮我看下这张卡片上印的是哪八位数字？按原顺序写给我。"),
    "choice": ("芬妮", "最后一块草莓蛋糕，要分成两半吗？"),
    "quiet": ("里芙", "别问我，也不用出主意。能安静陪我坐一会儿吗？"),
    "comfort": ("芬妮", "弄了一晚上，还是把那盘饼干烤糊了，真泄气。"),
    "disagree": ("里芙", "我不喜欢你总是替我拿主意，这回让我自己选。"),
    "joke": ("芬妮", "今天比赛削苹果皮，我让你先跑十秒。"),
    "return": ("里芙", "好久没一起看雪了，我给你留了靠窗的位子。"),
    "specific": ("芬妮", "喜欢柠檬味还是蜜桃味？不许两个都挑。"),
    "night": ("里芙", "我去睡了，晚安。"),
}
VISUAL = ("vision", "face", "group", "gathering")
for scene in VISUAL[1:]:
    CASES[scene] = CASES["vision"]
# Reserved labels make each independent random-ticket regression single-use.
for sample in ("a", "b", "c", "d", "e", "f"):
    CASES[f"{sample}-gathering"] = CASES["vision"]
CHAIN = [
    "还记得楼下那只小灰猫吗？今天它又跑到窗台了。",
    "它在等我拆刚买回来的纸箱。",
    "里面装的是台灯，暖黄色的。你更喜欢什么颜色？",
    "可它就喜欢纸箱，连我都不理了。",
    "我把纸箱留在旁边了，你说给它起个什么名字好？",
    "很合适。午休时我给它画了幅画，可惜耳朵画歪了。",
    "不要教我怎么改，只想跟你说说。",
    "它醒了，跳到窗边，把毛蹭得我一身都是。",
    "你还记得纸箱里原本装的什么吗？",
    "对了，我去把窗台收拾一下。晚安。",
]
for number, text in enumerate(CHAIN):
    CASES[f"turn{number + 1}"] = ("里芙", text)
PATH = "/public/v1/chat/stream"
ORIGIN = {"Origin": "http://testserver", "X-Snow-Stream-Version": "2"}


@dataclass(frozen=True)
class Line:
    provider: str
    host: str
    model: str
    source: str
    cap: str
    price_in: str
    price_out: str


LINES = {
    "ds": Line(
        "deepseek",
        "https://api.deepseek.com/v1",
        "deepseek-v4-flash",
        "https://api-docs.deepseek.com/zh-cn/quick_start/pricing/",
        "1",
        "2",
        "8",
    ),
    "qwen": Line(
        "dashscope",
        "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "qwen3.8-max",
        "https://help.aliyun.com/zh/model-studio/model-pricing",
        "3",
        "12",
        "36",
    ),
}


def credential(path: Path, line: Line):
    from dotenv import dotenv_values

    values = dotenv_values(path, interpolate=False, verbose=False)
    ds = line == LINES["ds"]
    prefix = "MVP_CHAT_" if ds else "EVIDENCE_REVIEW_"
    if (
        values.get(prefix + "PROVIDER") != ("deepseek" if ds else "dashscope-batch")
        or values.get(prefix + "BASE_URL", "").rstrip("/") != line.host
        or values.get(prefix + "MODEL") != line.model
    ):
        raise ValueError("origin/model mismatch")
    key = values.get(prefix + "API_KEY")
    if ds and not key:
        import keyring

        key = keyring.get_password("ProjectSnow", values[prefix + "CREDENTIAL_REF"])
    if not key or not key.isascii() or any(c.isspace() for c in key):
        raise ValueError("no credential")
    return key


def metrics(blocks, expected=""):
    segments = [str(b.get("text", "")).strip() for b in blocks if b.get("type") in {"speech", "message"}]
    text = "".join(segments)
    return {
        "nonempty": bool(text),
        "chars": len(text),
        "segments": len(segments),
        "questions": text.count("?") + text.count("？"),
        "ends_with_question": text.endswith(("?", "？")),
        "verbal_preface": bool(re.match(r"^(?:我(?:能)?理解|听起来|你是说|你说得对|这句话|如果你)", text)),
        "stock_cue": bool(
            re.search(
                r"这(?:句(?:话)?|话|番话).{0,4}(?:记下|记住|收下|不接)|比(?:刚才|以前|之前)(?:还|更|都)?[稳轻沉重]|"
                r"我不拦|我守着|行[，,]?我认|我一直都?在|如果你愿意|听起来|随时告诉我|我能理解|自己掂量",
                text,
            )
        ),
        "short_fragments": sum(len(t) <= 2 for t in segments[:-1]),
        "split_cue": any(re.search(r"[，,、：:（(“「『]|[的和但而跟在把]", s[-1:]) for s in segments[:-1]),
        **({"digits_exact": re.sub(r"\D", "", text) == expected} if expected else {}),
    }


def label(line_key, revision, case):
    return f"{line_key}-{revision}-{case}"


def inspect_group_output(result, case, expected):
    """Record booleans about the schema. Never save provider text or IDs."""
    from backend.snow_app.group_contracts import EXPRESSIONS, MOTIONS
    from tests.group_fixtures import IDS

    try:
        content = result["choices"][0]["message"]["content"]
        parsed = json.loads(content)
        item = parsed["utterances"][0] if "utterances" in parsed else parsed
        blocks = item["content_blocks"]
        digits = [re.sub(r"\D", "", b["text"]) for b in blocks if b["type"] == "speech"]
        fields = {"speaker", "content_blocks", "used_document_ids", "expression_state", "stage_motion"}
        return {
            "parsed": True,
            "fields_exact": set(item) == fields,
            "speaker_exact": item.get("speaker") == IDS[1 if "-reply-" in case else 0],
            "expression_valid": item.get("expression_state") in EXPRESSIONS,
            "motion_valid": item.get("stage_motion") in MOTIONS,
            "citations_empty": item.get("used_document_ids") == [],
            "has_speech": bool(digits),
            "valid_layout": 0 < len(blocks) <= 2
            and all(set(b) == {"type", "text"} and b["type"] in {"speech", "action"} for b in blocks)
            and len({b["type"] for b in blocks}) == len(blocks),
            **({"digits_present": any(expected in d for d in digits)} if expected else {}),
        }
    except (ValueError, KeyError, IndexError, TypeError):
        return {"parsed": False}


class Guard:
    """The app only sees synthetic credentials. Block repair, retries and replay."""

    def __init__(self, *, line, case, request_id, expected, ledger=None, secret=None, transport=None):
        self.line, self.case, self.request_id = line, case, request_id
        self.expected, self.ledger, self.secret = expected, ledger, secret
        self.transport = transport
        self.stats = {"dispatches": 0, "blocked": 0, "http_status": None}

    def post(self, url, **kwargs):
        body = kwargs["json"]
        messages = body["messages"]
        line = self.line
        required = {"thinking": {"type": "disabled"}} if line == LINES["ds"] else {"enable_thinking": False}
        if (
            line not in LINES.values()
            or url != line.host + "/chat/completions"
            or body["model"] != line.model
            or set(body) - {"messages", "model", "temperature", "max_tokens", "response_format", *required}
            or any(body.get(k) != v for k, v in required.items())
            or [m["role"] for m in messages] != ["system", "user"]
        ):
            self.stats["bad_projection"] = True
            raise ValueError("unexpected request")
        parts = messages[-1]["content"]
        if self.expected:
            if (
                not isinstance(parts, list)
                or len(parts) != 2
                or parts[0]["type"] != "text"
                or not parts[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
            ):
                raise ValueError("no synthetic picture")
        elif not isinstance(parts, str):
            raise ValueError("unexpected picture")
        prompt = json.dumps(body, ensure_ascii=False).encode()
        if self.expected and self.expected.encode() in json.dumps([messages[0], parts[0]]).encode():
            raise ValueError("challenge leaked into text")
        ceiling = body.get("max_tokens")
        if type(ceiling) is not int or not (0 < ceiling <= 4096) or len(prompt) > 160_000:
            raise ValueError("unbounded")
        if self.stats["dispatches"]:
            self.stats["blocked"] += 1
            raise httpx.ReadError("second dispatch prohibited")
        self.stats.update(dispatches=1, payload_bytes=len(prompt), output_limit=ceiling)
        if self.ledger is None:
            result = {
                "state_updates": [],
                "expression_state": "neutral",
                "stage_motion": "none",
                "performance_id": "",
                "content_blocks": [{"type": "message", "text": self.expected or "好。"}],
            }
            if self.case.endswith("-face"):
                result["content_blocks"][0]["type"] = "speech"
            if self.case.endswith(("-group", "-gathering")):
                from tests import group_fixtures as group

                result = json.loads(
                    group.output(
                        group.utterance(
                            group.IDS[1 if "-reply-" in self.case else 0],
                            gathering=self.case.endswith("-gathering"),
                            text=self.expected or "瞧见了。",
                        )
                    )
                )
            return httpx.Response(
                200,
                request=httpx.Request("POST", url),
                json={
                    "choices": [{"message": {"content": json.dumps(result)}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 17, "completion_tokens": 12, "total_tokens": 29},
                },
            )
        if not self.secret:
            raise ValueError("no credential")
        bound = len(prompt) + 4096 + (8192 if self.expected else 0)
        call = self.ledger.reserve(
            case=self.case,
            request_id=self.request_id,
            prompt_bound=bound,
            output_bound=ceiling,
            unique_case=True,
        )
        self.stats["reserved"] = True
        start = time.monotonic()
        # Never inherit proxies, redirects, app headers or request IDs. A fresh
        # transport per case keeps the two lines completely independent.
        try:
            with httpx.Client(
                trust_env=False, follow_redirects=False, timeout=70, transport=self.transport
            ) as client:
                response = client.post(url, headers={"Authorization": "Bearer " + self.secret}, json=body)
                self.stats["http_status"] = response.status_code
                if response.status_code != 200:
                    raise ValueError("reconciliation needed")
                result = response.json()
                self.ledger.confirm(call, result.get("usage") or {})
                self.stats["confirmed"] = True
                if self.case.endswith("-gathering"):
                    self.stats["shape"] = inspect_group_output(result, self.case, self.expected)
                return httpx.Response(200, request=httpx.Request("POST", url), json=result)
        except Exception as error:
            self.stats["fault"] = type(error).__name__
            raise httpx.ReadError("outcome retained") from None
        finally:
            self.stats["provider_ms"] = round(1000 * (time.monotonic() - start))

    def close(self):
        self.secret = None


def packets(response):
    return {
        part.splitlines()[0][7:]: json.loads(part.splitlines()[1][6:])
        for part in response.text.strip().split("\n\n")
        if part.startswith("event:")
    }


def group_input(request, meeting):
    from tests import group_fixtures as group

    envelope = group.envelope(meeting)
    envelope["protocol"] = "public-group-chat-v2"
    body = envelope["chat"]
    body.update({k: request[k] for k in ("provider", "model", "request_id", "credential")})
    members = group.IDS[:2]
    body.update(
        members=members,
        former_members=[],
        mention=members[0],
        mentions=members,
        content_blocks=[{"type": "speech" if meeting else "message", "text": request["message"]}],
    )
    if meeting:
        body.update(participants=members)
    return envelope


def probe(line, case, tag, ledger, secret, history=None):
    from fastapi.testclient import TestClient

    from backend.snow_app.config import Settings
    from backend.snow_app.mvp_policy import MVP_CHARACTERS
    from backend.snow_app.public_main import create_app
    from backend.snow_app.public_security import issue_byok_credential, new_anonymous_id
    from tests.test_public_request_recovery import settings

    actor, question = CASES[case]
    case = case.split("-")[-1]
    request_id = str(uuid4())
    character = next(c for c in MVP_CHARACTERS if c.display_name == actor)
    expected = ""
    multiple = case in ("group", "gathering")
    if case in VISUAL:
        from backend.snow_app.chat_images import STREAM, challenge

        picture, expected = challenge()
    guard = Guard(line=line, case=tag, request_id=request_id, expected=expected, ledger=ledger, secret=secret)
    with TemporaryDirectory(prefix="synthetic-chat-") as tmp, ExitStack() as stack:
        stack.enter_context(patch("backend.snow_app.mvp_service._load_local_environment", lambda: None))
        stack.enter_context(
            patch.dict(os.environ, {"MVP_CHAT_MAX_TOKENS": "1024", "APP_RUNTIME": tmp, "DATA_ROOT": tmp})
        )
        public = replace(
            settings(),
            enabled_providers=(line.provider,),
            auto_create_schema=True,
            verified_block_stream=False,
            chat_latency_v2=True,
        )
        if multiple:
            public = replace(
                public,
                group_chat_v1=True,
                gathering_v1=True,
                max_provider_calls_per_action=2,
                group_features=("mentions", "continue_chat"),
            )
        internal = Settings(
            data_root=Path(tmp),
            runtime_root=Path(tmp),
            chat_enabled=True,
            embedding_model="fixture",
            allowed_origins=[],
            mvp_chat_enabled=True,
        )
        app = create_app(public, internal)
        service = app.state.chat_service
        if multiple:
            from tests import group_fixtures as group

            reply = Guard(
                line=line,
                case=f"{tag}-reply-{case}",
                request_id=request_id,
                expected="",
                ledger=ledger,
                secret=secret,
            )
            stack.callback(reply.close)

            class SyntheticGroup:
                async def post(self, url, **kwargs):
                    if not guard.stats["dispatches"]:
                        return guard.post(url, **kwargs)
                    if ledger is not None and not guard.stats.get("confirmed"):
                        raise httpx.ReadError("first outcome unknown")
                    # Only one text-only response by the second named speaker.
                    if "data:image" in json.dumps(kwargs["json"]):
                        raise ValueError("picture was reused")
                    return reply.post(url, **kwargs)

            app.state.group_service.sources = group.Sources()
            service.provider_client = SyntheticGroup()
        service.mvp._views = lambda: {character.character_id: {"character_id": character.character_id}}
        service.mvp.retrieve = lambda *_a, **_kw: {
            "character": character,
            "question_focus": "casual_check_in",
            "conversation_mode": "natural_chat",
            "mode": "immersive",
            "query_intents": (),
            "hits": [],
            "provisional_relations": [],
            "fusion": "fixture",
            "vector_available": False,
            "session_context": _kw["session_context"] if history else {"turns": []},
        }
        service.sticker_candidates = lambda **_k: []
        service.mvp._model_http_client.close()
        service.mvp._model_http_client = guard
        stack.callback(guard.close)
        stack.callback(app.state.public_store.engine.dispose)
        client = stack.enter_context(TestClient(app))
        anon = new_anonymous_id()
        client.cookies.set("snow_anon_dev", anon)
        token, _ = issue_byok_credential(
            public, anonymous_id=anon, provider=line.provider, api_key="synthetic-no-access"
        )
        request = dict(
            character_id=character.character_id,
            message=question,
            request_id=request_id,
            provider=line.provider,
            model=line.model,
            credential=token,
        )
        if case == "face":
            from backend.snow_app.public_security import sign_state, subject_hash

            world = service._default_state(subject_hash(anon))
            world["analyst_location"] = world["presence"][character.character_id]["location"]
            request.update(communication_channel="in_person", state_package=sign_state(public, world))
        if multiple:
            request = group_input(request, case == "gathering")
        if history:
            request["recent_history"] = list(history)
        started = time.monotonic()
        if expected:
            raw = json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode()
            first = client.post(
                STREAM,
                content=raw + picture.jpeg,
                headers={
                    **ORIGIN,
                    "Content-Type": "application/octet-stream",
                    "X-Snow-Chat-Route": "group" if multiple else "v1",
                    "X-Snow-Envelope-Bytes": str(len(raw)),
                    "X-Snow-Image-Consent": "1",
                },
            )
        else:
            first = client.post(PATH, headers=ORIGIN, json=request)
        stats = guard.stats
        stats.update(app_status=first.status_code, elapsed_ms=round(1000 * (time.monotonic() - started)))
        result = packets(first)
        if ledger is None and "error" in result:
            stats["synthetic_error"] = result["error"].get("code")
        done_key = "state" if multiple else "done"
        done = result.get(done_key, {})
        blocks = (
            sum([u.get("content_blocks", []) for u in done.get("utterances", [])], [])
            if multiple
            else done.get("content_blocks", [])
        )
        stats.update(metrics(blocks))
        if expected:
            first_spoken = (
                (done.get("utterances") or [{}])[0].get("content_blocks", []) if multiple else blocks
            )
            stats["digits_exact"] = metrics(first_spoken, expected)["digits_exact"]
        if multiple:
            stats["reply"] = reply.stats
            stats["speakers"] = len(done.get("utterances", []))
            stats["image_count"] = sum(
                bool(c.get("image_input")) for c in done.get("usage", {}).get("calls", [])
            )
        if history is not None and stats.get("nonempty"):
            answer = "".join(b.get("text", "") for b in blocks)
            stats["prior_turns"] = len(history) // 2
            stats["opening_repeat"] = any(
                answer[:4] == row["content"][:4]
                for row in history[-6:]
                if row["role"] == "assistant" and len(answer) >= 4
            )
            if case == "turn9":
                stats["object_recalled"] = "灯" in answer
            history.extend([{"role": "user", "content": question}, {"role": "assistant", "content": answer}])
        stats.update(done=bool(done), paid_calls=done.get("usage", {}).get("provider_calls"))
        if done:
            if "-200-" not in tag:
                (request["chat"] if multiple else request).pop("credential")
            path = "/public/v2/group/chat/stream" if multiple else PATH
            again = packets(client.post(path, json=request, headers={**ORIGIN, "X-Snow-Recovery-Only": "1"}))
            receipt = again.get(done_key, {})
            field = "utterances" if multiple else "content_blocks"
            stats["recovered"] = bool(
                (multiple or again.get("meta", {}).get("idempotent_replay"))
                and receipt.get(field) == done.get(field)
                and receipt.get("usage") == done.get("usage")
            )
        return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--line", choices=LINES, required=True)
    parser.add_argument("--case", choices=CASES, nargs="+", required=True)
    parser.add_argument("--baseline-app", type=Path)
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    if args.execute and (os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS")):
        parser.error("paid probes are not available in CI")
    if args.execute and (not args.env_file or not sys.flags.isolated):
        parser.error("use -I and an explicit --env-file to authorize a real call")
    if args.baseline_app and any(k.split("-")[-1] in VISUAL for k in args.case):
        parser.error("2.0 has no image route")
    sys.path.insert(0, str(HOME))
    from scripts.paid_probe_budget import PaidProbeBudget

    revision = "210"
    if args.baseline_app:
        older = args.baseline_app.resolve()

        def git(*argv):
            return (
                subprocess.check_output(["git", *argv], cwd=older, stderr=subprocess.DEVNULL).decode().strip()
            )

        if (
            older.name != "App"
            or git("rev-parse", "HEAD") != BASE
            or git("status", "--short", "--", "backend", "tests", "scripts")
        ):
            parser.error("expected a clean 2.0 worktree")
        sys.path.insert(0, str(older))
        revision = "200"
    line = LINES[args.line]
    folder = HOME / "runtime" / "verify210-live"
    ledger = None
    secret = None
    if args.execute:
        ledger = PaidProbeBudget(
            folder / (args.line + ".json"),
            cap_cny=line.cap,
            input_per_million=line.price_in,
            output_per_million=line.price_out,
            source=line.source,
        )
        prior = ledger.read()["calls"]
        if any(c["status"] != "confirmed" for c in prior):
            raise ValueError("reconcile earlier outcomes")
        if any(c["case"] == label(args.line, revision, name) for name in args.case for c in prior):
            raise ValueError("case already attempted")
        secret = credential(args.env_file, line)
    history = []
    for name in args.case:
        tag = label(args.line, revision, name)
        chain = name.startswith("turn")
        if chain and name != f"turn{1 + len(history) // 2}":
            raise ValueError("run synthetic multi-turn cases in order")
        result = probe(line, name, tag, ledger, secret, history if chain else None)
        row = dict(case=tag, live=args.execute, time=datetime.now(UTC).isoformat(), **result)
        if args.execute:
            folder.mkdir(parents=True, exist_ok=True)
            with (folder / (tag + ".json")).open("x", encoding="utf-8") as output:
                json.dump(row, output, indent=2)
        print(json.dumps(row), flush=True)
        if (
            result.get("dispatches") != 1
            or result.get("blocked")
            or not result.get("nonempty")
            or not result.get("done")
            or not result.get("recovered")
            or not result.get("digits_exact", True)
            or result.get("paid_calls") != (2 if "reply" in result else 1)
            or (
                "reply" in result
                and (
                    result["reply"]["dispatches"] != 1
                    or result["reply"]["blocked"]
                    or result["image_count"] != 1
                    or (args.execute and not result["reply"].get("confirmed"))
                )
            )
            or (args.execute and not result.get("confirmed"))
        ):
            return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"Probe stopped ({type(exc).__name__}). Review the private ledger before continuing.")
        sys.exit(2)
