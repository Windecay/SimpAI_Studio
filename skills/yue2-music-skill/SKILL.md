---
name: yue2-music-skill
description: Prompt and input guide for YuE2 original songs, ABC rearrangement, and reference-audio covers in SimpAI Studio.
---

# YuE2 song generation

Write the musical direction in `prompt`: language, style, vocal character, tempo, instruments, and how the arrangement develops. Use a short description such as `Mandarin folk-rock, 100 BPM, warm lead vocal, acoustic guitar and live drums, quiet verses and an open chorus`. YuE2 does not require Music3's three-section caption. For an instrumental, ask for an instrumental explicitly and leave sung lyrics blank.

Place the sung words in `parameters.scene_additional_prompt`. Keep their language, line breaks, and section markers such as `[Verse]` and `[Chorus]`. Do not translate user-supplied lyrics unless requested or include them in the style description. The length setting is an upper bound, not a guarantee.

- **Original Song**: plan ABC before rendering by default. `scene_switch_option2=true` plans melody only. Disabling `scene_switch_option1` renders without a score.
- **Rearrange from ABC**: pass the user's score in `parameters.scene_additional_prompt_2`. Preserve its notation and whitespace. Set `scene_switch_option2=true` when the supplied score contains only the melody (including a score exported by the cover preset). To give YuE2 freedom over the harmony, supply melody-only notation. If the score is missing, request it rather than generating a replacement without permission.
- **Cover from Reference Audio**: use `audio_to_music` and the supplied reference audio asset. SheetSage2 extracts the melody; it does not copy the original voice or recover the lyrics. For a sung cover, provide the lyrics explicitly and keep syllable counts close to the reference when changing them.

Check the preview before submitting. For results with ABC, the waveform player offers **Save ABC**. Paste the saved text into **Rearrange from ABC** and supply the lyrics and new arrangement. Reuse a seed when comparing arrangements, without assuming bit-identical output across model or runtime changes.
