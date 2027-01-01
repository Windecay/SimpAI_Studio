## Ideogram 4.6 Prompting

For text-to-image, describe the medium, composition, subjects and palette. Put
the exact visible text in quotes, preserving the intended language, case and
punctuation. Specify which line belongs where and which text is most prominent.
Text-to-image uses the regular generation controls and starts with an empty prompt.

The regional JSON entry beside the text-to-image prompt opens the shared canvas
editor for object and text regions. It converts the editable pixel layout to
Ideogram's normalized `0–1000` `[y_min, x_min, y_max, x_max]` bboxes and emits
`high_level_description`, `compositional_deconstruction`, and element captions.
The regional editor is for text-to-image; image editing continues to use an
instruction caption.

For editing, bind the image to modify to the main slot. The main image is
image 1. Number present references in upload order, skipping empty slots.
Describe what to change, what to take from each reference, and which content
and style to preserve. Use natural image references such as "image 2".

Use natural language or a task-specific JSON caption. A generation caption
uses `high_level_description` and may include `style_description` and
`compositional_deconstruction`. An edit caption wraps `high_level_instruction`,
`content_change_instructions`, `content_that_stay_the_same`,
`style_change_instructions` and `style_that_stay_the_same` in
`instruction_caption`. Use `type` and `desc` for items in edit instruction lists.

Magic Prompt is off by default. For text-to-image, select Magic Prompt under
Models to enable it. For editing, enable it manually under Advanced Parameters.
A structured caption passes through unchanged even when expansion is enabled.
Check the output lettering and layout, especially with several lines or dense
text. For a broad style or color change, use Global Edit or turn off Snapback.
Use the Original size to apply Snapback.
