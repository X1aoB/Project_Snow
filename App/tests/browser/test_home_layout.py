"""The home on every screen it opens on: her face stays free and every entry can be pressed."""
import pytest

SCREENS = {
    True: [(320, 568), (360, 780), (390, 844), (844, 390), (768, 1024)],
    False: [(1024, 700), (1100, 760), (1280, 800), (1440, 900), (1920, 1080)],
}
# A long letter in the largest type is the most the card ever has to hold.
LETTER = "今天的风筝差点飞到窗前。她们说，雨停了还想再去一次，你要不要也一起来？我在楼下等你。"

CHECK = """
const root = document.querySelector('#home-surface'), card = root.querySelector('.spotlight'), wrong = [];
const box = node => node.getBoundingClientRect(), pick = q => [...root.querySelectorAll(q)];
// The row at the bottom holds three entries here and up to five elsewhere.
const row = root.querySelector('.terminal-links');
while (row.childElementCount < 5) row.append(row.lastElementChild.cloneNode(true));
card.querySelector('.spot-tag').scrollIntoView({ block: 'center' });
if (root.scrollWidth > root.clientWidth + 1) wrong.push('scrolls sideways');
const tag = box(card.querySelector('.spot-tag'));
if (!document.elementFromPoint(tag.x + tag.width / 2, tag.y + tag.height / 2)?.matches('.spot-tag')) wrong.push('the tag is covered');
// framing.mjs puts every head between 4.5 and 25 hundredths of the figure's height.
const art = box(card.querySelector('.spot-art')), face = { left: art.x + art.width / 2 - .07 * art.height,
  right: art.x + art.width / 2 + .07 * art.height, top: art.y + .045 * art.height, bottom: art.y + .235 * art.height };
for (const node of card.querySelectorAll('.spot-name > *, .spot-doing > *, .spot-line, .spot-do > *')) {
  const words = document.createRange(); words.selectNodeContents(node);
  for (const r of [...words.getClientRects(), box(node)].filter(r => r.width && (node.matches('button') || r !== box(node))))
    if (r.left < face.right && r.right > face.left && r.top < face.bottom && r.bottom > face.top) { wrong.push('on her face: ' + node.className); break; }
  if (box(node).bottom > box(card).bottom || box(node).right > box(card).right) wrong.push('outside the card: ' + node.className);
}
for (const button of pick('.spot-do button, .home-tiles button, .birthday-note, .terminal-links button')) {
  button.scrollIntoView({ block: 'center' });
  const r = box(button), hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
  if (!button.contains(hit)) wrong.push(button.innerText.split('\\n')[0] + ' is under ' + (hit?.className || hit?.tagName));
  if (row.contains(button) && r.height > 80) wrong.push(button.innerText.split('\\n')[0] + ' is squeezed to ' + Math.round(r.width) + 'x' + Math.round(r.height));
  if (Math.min(r.width, r.height) < 43.5) wrong.push(button.innerText.split('\\n')[0] + ' is only ' + Math.round(r.width) + 'x' + Math.round(r.height));
}
const rows = {};
for (const tile of pick('.quick > .tile')) { const top = Math.round(box(tile).top - box(pick('.quick')[0]).top); rows[top] = (rows[top] || 0) + 1; }
if (new Set(Object.values(rows)).size > 1) wrong.push('a shortcut is left alone in its row');
return wrong;
"""


@pytest.mark.parametrize("phone", [True, False])
@pytest.mark.parametrize("letter", [False, True], ids=["today", "long-letter"])
def test_nothing_covers_her_face_and_every_entry_can_be_pressed(visitor, phone, letter):
    me = visitor(phone=phone)
    me.scene_settled()
    me.connect()
    me.run("host.go('home')")
    me.page.locator(".spot-do button").nth(1).wait_for()
    if letter:
        me.run("""host.state.featurePreferences.viewPreferences = {textSize: 'larger'}; host.syncReadingSize();
            const line = document.createElement('p'); line.className = 'spot-line'; line.textContent = `「${value}」`;
            document.querySelector('.spot-do').before(line);""", LETTER)
    wrong = {}
    for width, height in SCREENS[phone]:
        me.page.set_viewport_size({"width": width, "height": height})
        me.run("await wait(90)")
        if found := me.run(CHECK):
            wrong[width, height] = found
    assert not wrong, "\n".join(f"{size}: {found}" for size, found in wrong.items())
