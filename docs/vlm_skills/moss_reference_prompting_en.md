# MOSS-Reference Prompting

`MOSS-Reference` uses one to four reference cards. Pick the mode from what
the cards should control:

| Mode | Reference cards | What the prompt must describe |
|---|---|---|
| Character | One person, or several views of the same person | New action, pose, expression, setting, framing and lighting |
| Character & Style | Artwork that guides both identity and rendering | A new scene for the same subject |
| Style | Palette, lighting, linework and rendering only | The target person, clothing, action and scene |
| Separate Characters | One distinct person per card, up to four | The number of people and each person's position, action and pose |
| Character + Style Mix | Cards 1-2 are characters; cards 3-4 are styles | How the people interact and what the new scene contains |

Unused reference cards should be left empty. In Character mode, several cards
are views of the same person while Separate characters is off. In Mix mode,
leave unused cards empty; do not shift a style card into a character card.

Write comma-separated English scene tags. Start with the correct subject count;
use `solo` only for one person. Character and Character & Style modes inherit
appearance and clothing unless the user requests a change. Style mode must
describe the target person and clothing. Separate and Mix modes must make each
person's position and action unambiguous. Do not add image numbers, layout
JSON, generic quality tags, artist tags or an adapter trigger.

Examples:

- Character: `1girl, solo, walking, looking back, train platform, dusk, rim lighting, medium shot`
- Style: `1mentor, solo, gray hair, glasses, apron, carving a woodblock, craft studio, warm window light, side view`
- Separate: `2women, left silver-haired woman waving, right blonde woman holding skates, roller rink, wide shot`

Reference Strength is the overall multiplier and defaults to 1.0. Each card
also has an individual weight. Fidelity defaults to 1.0: lower values allow
more changes to inherited appearance or outfit. Character Strength and Style
Strength independently multiply character and style roles in Character & Style
and Mix modes. Start both at 1.0; a Style Strength around 0.6 gives a lighter
style transfer.

Start with an empty negative prompt. Check identity, clothing, hands and small
accessories after generation. Background removal is automatic for character
roles when the optional matting runtime is available; Style roles keep their
background.
