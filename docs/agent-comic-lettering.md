# Agent 图片翻译与漫画嵌字

内置 VLM 创作聊天和独立 Agent 共用 `comic_lettering` 预置标记及区域计划。预置详情返回 `comic_lettering`、源图输入槽和推荐的识别技能。调用时先从 `simpai.presets.list/get` 发现当前身份可用的嵌字预置，再通过 `simpai.skills.list/read` 读取其区域识别规则。

独立 Agent 可上传用户提供的漫画图片，调用 `simpai.comic_lettering.recognize` 执行识别或翻译。`model` 必须是 `simpai.vlm.models` 返回的本地模型 ID，`asset_id` 必须是当前身份可读的图片素材。`operation` 为 `recognize` 时，模型读取图片并返回文本框、原文及目标译文。默认目标语言为简体中文，可在计划中设置 `target_language`。`operation=translate` 只发送现有框的原文和 ID，保留坐标与用户改过的字段。

区域使用版本 1 计划。坐标是相对整张图片的 0–1000 网格，`bbox` 顺序为左、上、右、下。每个区域可以含 `id`、`source`、`replacement`、`direction` 和可选的三至八点 `polygon`。允许的文字方向为 `auto`、`horizontal`、`horizontal-rtl`、`vertical-rl` 和 `vertical-lr`。漏框或需要改框时，Agent 可在 `lettering_plan` 中补充或编辑区域，然后重新调用识别工具。每个框的 replacement 最多 280 个字符，单页最多 48 个框。

```json
{
  "preset_id": "MOSS Edit Lettering",
  "task": "image_edit",
  "instruction": "翻译漫画对白并嵌回原图",
  "inputs": [
    {"ref": "comic", "type": "image", "asset_id": "asset:0123456789abcdef01234567"}
  ],
  "lettering_plan": {
    "version": 1,
    "target_language": "zh-CN",
    "regions": [
      {
        "id": "region-1",
        "bbox": [120, 180, 510, 430],
        "source": "visible source text",
        "replacement": "简洁译文",
        "direction": "auto"
      }
    ]
  }
}
```

先将请求送入 `simpai.routes.preview`。服务会核对当前用户的源图、区域计划和预置标记，编译 MOSS 或 Ideogram 使用的布局 JSON，并返回归一化区域及编译结果。预览未就绪时不提交。调用 `simpai.runs.submit` 时重复相同的 `lettering_plan`、素材与预置，并为这次请求使用唯一 `request_id`。生成后继续通过 `simpai.runs.get` 读取结果。

内置 VLM 聊天直接读取本轮附加的图片并生成区域计划，不需要先把附件转换成 Agent 素材 ID。生成卡显示原文、框位置和 replacement，可逐框修改文字，再沿用原有的模型检查和生成确认。区域计划会在提交到共享队列时按实际源图尺寸校验和编译。内置 Harness 可自动调用只读识别工具，提交生成仍由现有用户确认流程处理。

默认匹配源图中的字体观感、尺度和摆放方向。模型决定最终字形。潜空间遮罩限制改动区，输出再将遮罩外像素从原图回贴。
