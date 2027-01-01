## Ideogram 4.6 提示词

文生图可以描述媒介、构图、主体和配色。把画面中需要出现的文字放在引号内，
保留原语言、大小写、标点和换行。多行文字可逐条说明位置和主次关系。
文生图使用常规生成界面，提示词默认留空。

文生图提示词框旁的区域 JSON 入口可以用画布编辑对象和文字区域。它会把内部
像素坐标转换成 Ideogram 的 `0–1000` `[y_min, x_min, y_max, x_max]` bbox，
并输出 `high_level_description`、`compositional_deconstruction` 和元素描述。
区域编辑器只适用于文生图；图像编辑继续使用 instruction caption。

编辑时，把要修改的图片放在主图槽。主图是第 1 张，后续有图的参考槽按上传顺序
连续编号，空槽不占编号。用“第 2 张图”这样的自然语言，说明每张参考图提供什么，
以及要修改和保留哪些内容。

可使用自然语言或对应任务的 JSON caption。文生图使用
`high_level_description`，可加 `style_description` 和
`compositional_deconstruction`。编辑使用 `instruction_caption`，
其中可写 `high_level_instruction`、`content_change_instructions`、
`content_that_stay_the_same`、`style_change_instructions` 和
`style_that_stay_the_same`。编辑列表的条目使用 `type` 和 `desc`。

提示词扩写默认关闭。文生图可在模型设置中选择 Magic Prompt 来启用，编辑可在高级参数中手动开启。
已有结构化 caption 会直接使用，即使开启扩写也不会再处理。
成图后检查字形、拼写和位置，尤其是长句和小字。整体换色或风格调整可选择
“整体调整”，也可手动关闭“恢复未修改区域”。恢复未修改区域适用于原图尺寸。
