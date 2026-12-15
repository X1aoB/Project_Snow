// Measured against the approved neutral frames. Values in thousandths:
// image centre of the subject, top of the silhouette, cut at the legs,
// and horizontal offset from the centre of the Spine bounds (in heights).
// Long hair, sleeves and trailing fabric must never set the bottom of the body.
const frames = {
  "9f5804761c56": [503, 2, 1000, 2], // base-001
  "ca0144ccd81b": [477, 0, 1000, -6], // base-002
  "4370a74d6fda": [505, 0, 1000, 5], // base-003
  "a2ffc5b44d7f": [673, 2, 1000, 100], // base-004
  "daab0f4cceb4": [429, 0, 1000, -19], // base-005
  "921f9ef0cc4e": [462, 0, 1000, -16], // base-006
  "8d5b5c3912bb": [470, 1, 1000, -4], // base-007
  "1b0a6b35719a": [487, 0, 1000, -3], // base-008
  "cf0569ac6de9": [561, 0, 1000, 24], // base-010
  "43f05917bfa1": [474, 0, 1000, -16], // base-011
  "6862c43d2ac9": [506, 0, 1000, 18], // base-012
  "85b205f6f623": [614, 0, 1000, 65], // base-013
  "98322bd505f4": [535, 0, 1000, 12], // base-014
  "25b23cb64398": [484, 1, 1000, -4], // base-015
  "78aa7ab99154": [457, 2, 1000, -14], // base-016
  "673ba6851b05": [513, 0, 1000, 9], // base-017
  "5157b8972632": [494, 0, 1000, -6], // base-018
  "6455a5dcff6a": [507, 2, 1000, 9], // base-020
  "41b7444e39cc": [526, 1, 1000, -1], // base-021
  "d5ecfceba959": [616, 0, 1000, 52], // base-022
  "702f4375675b": [612, 23, 1000, 52], // base-023
  "447ed3c401c9": [471, 2, 1000, -31], // base-024
  "look-001": [502, 38, 969, -1],
  "look-001a": [504, 36, 951, 3],
  "look-001b": [532, 36, 928, 36],
  "look-002": [447, 29, 958, -62],
  "look-002a": [492, 30, 971, -10],
  "look-002a-02": [485, 32, 945, -19],
  "look-002b": [465, 28, 723, -40],
  "look-003": [501, 34, 972, 2],
  "look-003a": [498, 31, 971, -2],
  "look-004": [569, 34, 972, 82],
  "look-004-02": [579, 33, 972, 91],
  "look-004a": [556, 34, 969, 63],
  "look-004b": [560, 27, 973, 70],
  "look-004c": [561, 31, 960, 70],
  "look-005": [491, 36, 972, -11],
  "look-005a": [470, 36, 972, -33],
  "look-005b": [468, 34, 885, -46],
  "look-005b-02": [479, 37, 972, -33],
  "look-005c": [480, 34, 900, -26],
  "look-006": [498, 33, 972, -2],
  "look-006a": [500, 35, 969, 2],
  "look-006b": [489, 31, 972, -11],
  "look-007": [495, 25, 972, -3],
  "look-007a": [498, 28, 972, -2],
  "look-007a-04": [516, 31, 973, 10],
  "look-008": [490, 26, 972, -11],
  "look-008-02": [537, 29, 972, 41],
  "look-008a": [526, 27, 971, 31],
  "look-008b": [514, 29, 940, 18],
  "look-008c": [497, 30, 970, -3],
  "look-008c-02": [516, 28, 830, 22],
  "look-010": [506, 41, 919, 7],
  "look-010a": [462, 36, 839, -44],
  "look-010b": [503, 40, 972, 3],
  "look-011": [479, 31, 936, -24],
  "look-011-02": [485, 31, 787, -19],
  "look-011a": [483, 29, 899, -19],
  "look-011a-03": [465, 31, 972, -37],
  "look-011b": [472, 31, 972, -26],
  "look-012": [507, 30, 967, 10],
  "look-012a": [524, 36, 973, 28],
  "look-012a-02": [525, 31, 965, 28],
  "look-012b": [524, 29, 972, 31],
  "look-013": [510, 34, 807, 11],
  "look-013-02": [551, 35, 951, 58],
  "look-013a": [527, 35, 952, 29],
  "look-013b": [528, 34, 972, 35],
  "look-013b-02": [544, 35, 968, 49],
  "look-014": [494, 34, 872, -13],
  "look-014a": [478, 34, 973, -27],
  "look-014a-03": [498, 36, 937, -5],
  "look-014b": [486, 37, 955, -15],
  "look-015": [497, 33, 972, -3],
  "look-015a": [485, 33, 972, -19],
  "look-015a-02": [516, 31, 874, 13],
  "look-015b": [508, 33, 970, 7],
  "look-016": [494, 36, 972, 0],
  "look-017": [492, 27, 972, -7],
  "look-017a": [515, 26, 938, 16],
  "look-018": [509, 25, 936, 8],
  "look-018a": [501, 25, 965, 2],
  "look-018a-03": [548, 25, 970, 54],
  "look-020": [499, 36, 971, -5],
  "look-020a": [521, 35, 971, 21],
  "look-021": [507, 36, 971, 10],
  "look-021-03": [487, 36, 972, -18],
  "look-022": [512, 25, 865, 12],
  "look-023": [556, 28, 932, 59],
  "look-024": [450, 25, 890, -58],
};

export function actorFrame(characterId, lookId, view, animated = false) {
  const key = lookId || characterId;
  if (!Object.hasOwn(frames, key)) return null;
  const [centre, hair, legs, offset] = frames[key];
  // Base actors have 5% breathing room above and below their tight source image.
  // Costume stills are already rendered in their animated coordinate system.
  const padded = animated && !lookId;
  const top = padded ? .05 / 1.1 : hair / 1000;
  // The primary 024 actor carries a long accessory absent from its cropped still.
  const bottom = padded ? (characterId === "447ed3c401c9" ? .98 : 1.05) / 1.1 : legs / 1000;
  // The tall accessory on 012a-02 rises above its resting silhouette on startle.
  const headroom = lookId === "look-012a-02" ? .068 : view === "home" ? .045 : .038;
  const overlap = view === "home" ? .20 : view === "solo" ? .083 : .035;
  // Mia's two sources reach much farther down the leg than her peers.
  // Match the face scale in conversations while keeping the entire fitting view.
  const mia = characterId === "702f4375675b" && (!lookId || lookId === "look-023");
  const focus = mia && ["solo", "home", "gathering"].includes(view) ? (view === "gathering" ? 1.29 : 1.34) : 1;
  const zoom = (1 + overlap - headroom) * focus / (bottom - top);
  return { x: centre / 1000, dx: offset / 1000, zoom, top: headroom - top * zoom };
}

export function placePortrait(image, characterId, lookId, view) {
  const frame = actorFrame(characterId, lookId, view);
  const { x, top, zoom } = frame || { x: .5, top: 0, zoom: 1 };
  image.style.setProperty("--actor-anchor-x", String(x));
  image.style.setProperty("--actor-top", top.toFixed(5));
  image.style.setProperty("--actor-zoom", zoom.toFixed(5));
  image.dataset.actorAnchor = String(x);
  return !!frame;
}
