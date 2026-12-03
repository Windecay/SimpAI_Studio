# Anima Pose Transfer Prompting

“Character Reference Image” supplies the face, hair and outfit. “Pose Reference Image” supplies the body pose, framing and placement. A full illustration or a pose drawing on white works for the second image. The output follows its aspect ratio by default.

The positive prompt starts empty. For a straightforward pose transfer, the two images suffice. Add a short English description when the user requests an expression, setting, lighting or specific accessory. Character names, trigger words, image numbers and LoRA syntax are unnecessary. Do not add `safe` or `solo` automatically. Keep the user's negative prompt or the preset default.

When tags are useful, use Prompt Tools or `simpai.prompts.tags` and select relevant returned `prompt_tag` values. Express unmatched details in short English sentences, such as `Warm afternoon light falls through the cafe window.` Use `simpai.prompts.validate` to check a prompt prepared through the Agent.
