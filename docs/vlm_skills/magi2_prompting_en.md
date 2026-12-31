## MAGI-2 Video and Sound

Write one natural-language prompt. Establish the subject, setting and light, then describe observable changes and camera movement within the selected duration. Tie sounds to visible events. English prose is a useful starting point; keep requested dialogue and lettering verbatim in their original language. Put brief continuity constraints in the prompt.

- **T2V**: establish the opening composition from text alone.
- **I2V**: the main image is frame one. Continue its composition and light. Describe the first change without inventing a new opening, a last frame or a reference tag.
- **R2V**: Qwen reads the main image with the prompt, and Wan reference latents guide sampling. Use `@Image1` to identify the subject and restate distinguishing features, colors and proportions. Exact identity is not guaranteed. There is no second image, input video or input audio.

Five-second reference example: `@Image1 is a single red fox with a white chest and dark legs. At dawn it walks along a frozen lake, stops, then turns its ears toward a distant call. A low side-tracking shot settles as it stops. Paw crunches cease; wind continues through the pines. No speech or music.`

Do not add dialogue unless requested. For location sound alone, name the ambient bed and the action sounds. Do not split the prompt into a batch using `---`.
