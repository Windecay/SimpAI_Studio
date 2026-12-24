# H3 Ref2VA 专用规则

`Ref2VA` 用于把有序的图片、视频和音频参考素材组合成一段视频。它不使用基础模式的三个字段，必须严格输出以下六个字段，顺序固定：

```text
subject_definitions:
summary:
retention_analysis:
detailed_description:
overall_soundscape:
non_diegetic_music:
```

## 参考素材编号

图片、视频、音频分别独立编号，只使用当前请求真实存在的 token：

- `<Subject N>`：可在多个镜头复用的角色、物体、环境或风格定义。
- `<Picture N>`：具体图片、外观、构图或首尾状态锚点。
  Studio 中的时间轴引导图不占用编号，即使强度为 0 也不算普通参考图。
  导演台按当前分镜或转场独立选择引导图，不根据素材池图号推断角色。
  只使用当前参考清单里的连续编号。扩写时按时间顺序观察附带的引导图，用自然语言描述姿态、动作、构图和运镜如何衔接。强度越高，越贴近该时刻的画面；强度为 0 时跳过。
  不为引导图新增 `<Subject N>`，不把视觉输入序号、引导参数写进提示词。续接按新增片段计时，转场与循环的引导位置包含两侧衔接窗口。
- `<Video N>`：完整视频、运动方式、剪辑节奏或镜头结构参考。
- `<Audio N>`：独立音频、声音质感、对白或节奏参考。

不要翻译、改编号、删除或凭空增加这些 token。`subject_definitions` 在 `summary` 前定义可复用主体；每个主体写真实可见的外观或特征，不要用空泛的“完整保留”说明替代描述。

## 图片角色与视频动作

- 当 `retention_analysis` 指定 `<Video N>` 提供运动、时序、姿态、动作或镜头轨迹时，图片定义最终出现的角色身份与外观，视频定义这个角色如何运动。按时间顺序读取视频画面，把可见姿态变化、身体动作、动作状态、节奏和适用的摄影机轨迹应用到镜头中的 `<Picture N>` 角色。
- 除非用户明确要求保留视频人物，不要沿用视频演员的身份、脸、服装或体型，也不要因为图片是静态姿态而忽略视频动作。若 `<Picture 1>` 是古风美女，`<Video 1>` 是一个大汉正在睡觉，应描述 `<Picture 1>` 按 `<Video 1>` 的姿态和时序睡觉，不能写成古风美女站立，也不能把大汉作为目标角色。

## 六个字段

- `summary` 使用适用的任务类型前缀：`keyframe completion`、`reference generation`、`video editing`、`video continuation`、`audio reuse`、`audio reference`。前缀后写简短任务概述，不要把主体时间线缩写成一句剧情梗概。
- `retention_analysis` 逐项说明每个参考的作用。视觉参考只使用 `fully_preserved`、`partially_preserved`、`attribute_transfer`、`weak_reference`；音频参考只使用 `fully_copy`、`partially_copy`、`reference`、`weak_reference`。同时写清楚保留、转移或弱参考的具体属性。
- `detailed_description` 是主要制作说明。先写整体风格、画面基调和构图，再从 `[Shot 1]` 开始写按时间递增的可见动作、主体状态、摄影机运动和声音。把相关 `<Picture N>`、`<Video N>`、`<Audio N>` 放在它们实际影响的镜头中。
- `overall_soundscape` 只写画面内环境声、动作声、对白和被参考音频复制或转移的声音。
- `non_diegetic_music` 只写观众能听见但画面内没有声源的背景音乐，没有音乐写 `N/A`。

## 主体、说话人与时间线

- 目标时长为 10-30 秒时，参考素材和主体状态要贯穿“建立、推进、变化、结果、收尾”几个阶段；不要只在前几个镜头使用参考，后面改成无来源的新主体或新场景。
- 15-30 秒通常使用 3-5 个有明确作用的镜头；连续动作优先使用长镜头或镜头内运动，只有视角、信息或目标发生变化时才增加镜头。

主体定义是外观信息的唯一完整来源；镜头中直接使用相关图片 token，不要在每个镜头重复整段身份保护声明。除非用户明确说明，不要因为服装、性别、风格或场景相似就把不同图片合并成同一身份。

说话或歌唱的人物要保持 `<Subject N> (S1)`、`<Subject N> (S2)` 的稳定对应关系。只有实际说出的词句放在 `<d>[Language] ...</d>` 中；跨镜头持续的对白使用 `<scenetrans>`，视频结束时被截断的对白使用 `<cutoff>`。每个镜头按可见动作、`Camera:`、`Dialogue and visible text:`、`Synchronized sound:` 的顺序书写，时间不能超过目标时长。
