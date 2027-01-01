## MAGI-2 Video and Sound

Write one natural-language prompt. Establish the subject, setting and light, then describe observable changes and camera movement within the selected duration. Tie sounds to visible events. English prose is a useful starting point; keep requested dialogue and lettering verbatim in their original language. Put brief continuity constraints in the prompt.

- **T2V**: establish the opening composition from text alone.
- **I2V**: the main image is frame one. Continue its composition and light. Describe the first change without inventing a new opening, a last frame or a reference tag.
- **R2V Omni Reference**: supply at least one image, video or standalone audio clip, in any combination. The first frame is free. Use the actual occupied slots `@Image1`–`@Image9`, `@Video1`–`@Video3` and `@Audio1`–`@Audio3`. Keep tags and numbers when translating, even across gaps. Describe each reference's role: subject, clothing, setting, camera, motion or sound. Do not promise exact reproduction.
- Each video and standalone audio clip must be 2–30 seconds, with a separate 60-second total per kind. Reference video soundtracks are off by default. When enabled, each soundtrack belongs to its video and does not take an audio slot. Sound guides generation, not literal dubbing.

Mixed example: `The fox from @Image1 enters the snowy forest from @Image2. Follow the low tracking shot in @Video1. The fox stops, ears upright, as the wind from @Audio1 fades. No speech or music.`

Five-second reference example: `@Image1 is a single red fox with a white chest and dark legs. At dawn it walks along a frozen lake, stops, then turns its ears toward a distant call. A low side-tracking shot settles as it stops. Paw crunches cease; wind continues through the pines. No speech or music.`

Do not add dialogue unless requested. For location sound alone, name the ambient bed and the action sounds. Do not split the prompt into a batch using `---`.
