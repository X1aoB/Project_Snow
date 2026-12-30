"""Style mistakes that only show on some pages or some engines. Read the sheets, start no browser."""
import re
from pathlib import Path

APP = Path(__file__).parents[1]
FRONT = APP / "public_frontend"
SHEETS = sorted(FRONT.rglob("*.css")) + sorted((APP / "mobile/android/app/src/release/assets").glob("*.css"))
SCRIPTS = [path for kind in ("*.js", "*.mjs", "*.html") for path in FRONT.rglob(kind)]
SCRIPTS += [APP / "mobile/android/app/src/release/assets/phone.js"]


def plain(path):
    return re.sub(r"/\*.*?\*/", "", path.read_text("utf-8"), flags=re.S)


def test_every_colour_and_length_that_is_read_is_also_set():
    """An unknown name silently becomes the inherited colour or no background at all."""
    sheets = {path: plain(path) for path in SHEETS}
    scripts = "\n".join(path.read_text("utf-8") for path in SCRIPTS)
    known = set(re.findall(r"(?<![\w-])(--[\w-]+)\s*:", "\n".join(sheets.values())))
    known |= set(re.findall(r"[\"'`](--[\w-]+)", scripts)) | set(re.findall(r"(--[\w-]+)\s*:", scripts))
    # app.js and interaction.js build a few names from a list: "--" + name.
    built = "\n".join(line for line in scripts.splitlines() if '"--" +' in line or "`--${" in line or '("visible-' in line or '["visible-' in line)
    known |= {"--" + name for name in re.findall(r"\"([a-z][\w-]+)\"", built)}
    unknown = {}
    for path, text in sheets.items():
        for name in re.findall(r"var\(\s*(--[\w-]+)\s*\)", text):
            if name not in known:
                unknown.setdefault(name, set()).add(path.name)
    assert not unknown


def test_nothing_is_placed_with_a_property_the_oldest_engine_ignores():
    """Chromium 91 has no separate translate, rotate and scale. Pressing and hovering may
    use them. A part that is placed with them needs the transform fallback beside it."""
    lost = []
    for path in SHEETS:
        text = re.sub(r"@keyframes[^{]+\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", plain(path))
        fallback = "".join(re.findall(r"@supports not \(translate: 1px\)\s*\{((?:[^{}]*\{[^{}]*\})*)", text))
        for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", text):
            if not re.search(r"(?:^|;)\s*(?:translate|rotate|scale)\s*:", body):
                continue
            if re.search(r"data-motion-level|:active|:hover|data-dragging", selectors):
                continue
            lost += [(path.name, one.strip()) for one in selectors.split(",") if one.split()[-1] not in fallback]
    assert not lost


def rules(text):
    """Every rule with its selectors and declarations, in or outside a media query."""
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", re.sub(r"@keyframes[^{]+\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", text)):
        yield re.sub(r"\s+", " ", selectors).strip(), body


def parts(selectors):
    """Split a selector list at the commas that are not inside :is(), :not() or :has()."""
    return [one.strip() for one in re.split(r",(?![^()]*(?:\([^()]*\)[^()]*)*\))", selectors)]


def test_boxes_are_aligned_with_values_the_oldest_engine_knows():
    """Chromium 91 ignores start and end in a flex box: the words of the home card stood on her face.
    flex-start and flex-end do the same everywhere, also in a grid."""
    wrong = [(path.name, selectors, found[0]) for path in SHEETS for selectors, body in rules(plain(path))
             if (found := re.findall(r"(?:align-(?:items|self|content)|justify-content)\s*:\s*(?:start|end)\b", body))]
    assert not wrong


def test_a_selector_the_oldest_engine_does_not_know_stands_alone():
    """An engine without :has() drops every selector of the list, not only that one."""
    mixed = [(path.name, selectors) for path in SHEETS for selectors, _ in rules(plain(path))
             if 0 < sum(":has(" in one for one in parts(selectors)) < len(parts(selectors))]
    assert not mixed


# Without these colours the page only looks plainer: no text stands on them and nothing is told by them.
PLAINER = {".pola .pic", ".pg::before", ".scene-fade", ".fit-display", ".model-picker .line-model i",
           ".unread-mark::before", ".unread-mark::after", ".btn.danger:hover:not(:disabled)",
           ':is(#stage-activities, .stage-quick-menu button):hover:not(:disabled)'}


def test_mixed_colours_have_a_plain_one_for_engines_that_cannot_mix():
    """color-mix() needs Chromium 111. With a variable inside, the whole declaration is lost only when it
    is used, so a plain declaration before it does not help: the tab bar had no background at all."""
    missing = []
    for path in SHEETS:
        text = plain(path)
        blocks = {kind: "".join(re.findall(r"@supports " + kind + r"\(color: color-mix[^{]*\{((?:[^{}]*\{[^{}]*\})*)", text))
                  for kind in ("not ", "")}
        covered = {one for selectors, _ in rules(blocks["not "]) for one in parts(selectors)}
        for selectors, body in rules(text):
            used = re.findall(r"(?:^|;)\s*([\w-]+)\s*:[^;]*color-mix\(", body)
            if not set(used) - {"box-shadow", "background-image"} or body in blocks[""]:
                continue
            missing += [(path.name, one, used) for one in parts(selectors) if one not in covered | PLAINER]
    assert not missing


def test_the_shade_behind_a_dialog_does_not_depend_on_inherited_values():
    # ::backdrop has inherited custom properties only since Chromium 122 and Safari 17.4.
    for path in SHEETS:
        for selector, body in rules(plain(path)):
            if "::backdrop" in selector:
                assert not re.search(r"var\(--[\w-]+\)", body), (path.name, selector)
