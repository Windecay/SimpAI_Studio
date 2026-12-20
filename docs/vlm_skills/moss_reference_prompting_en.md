# MOSS-Reference Prompting

Use one anime character image in the main reference slot. Prefer a single
figure in a neutral pose on a solid white background. A head-to-thigh crop
favors facial details; a full-body picture shows the entire outfit.

Write a short, comma-separated list of English tags describing the new scene,
starting with the appropriate character count and `solo`. Include the
requested action, pose, expression, setting, framing and lighting. Keep hair,
face, outfit and accessories in the reference image unless the user explicitly
asks to change them. Do not add image numbers, layout JSON, generic quality tags,
artist tags or a character-reference trigger.

Example: `1girl, solo, walking, looking back, train platform, dusk, rim lighting, medium shot`

Start with an empty negative prompt. Character Reference Strength uses 1.0 as
the trained default. Raise it for a closer match; lower it to about 0.5 to 0.75
when the prompt needs to change clothing or other details. Eye color, skin tone
and small accessories may still change; try another seed before assuming a
setting preserves them.
