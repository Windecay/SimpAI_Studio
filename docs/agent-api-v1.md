# Studio Agent API v1

本接口供 Studio 内部 VLM 工具、社区 MCP、脚本和其他 Agent 共用。调用者提供预置 ID、素材 ID 和参数；服务端从当前用户的预置目录生成执行配置，沿用预置中的模型、LoRA、风格和默认值。

Qwen TTS 使用独立 `tts` 工具，不需要 preset。通过 capabilities 返回的 `tts_url` 发现语音模式与模型状态，查询音色后预览并提交；进度、取消和音频资产读取继续使用通用接口。字段、示例与内置聊天行为见 [Qwen TTS Agent 接口](agent-tts.md)。

图片翻译与漫画嵌字可通过 `simpai.comic_lettering.recognize` 和 `lettering_plan` 接入。识别、编辑、路由预览、生成确认与共享队列的调用顺序见 [Agent 图片翻译与漫画嵌字](agent-comic-lettering.md)。

## 提示词规范、技能与 UTF-8 请求

选择预置后先读取 `GET /api/v1/prompts/guidance?preset_id=...&theme=...`，或预置详情中的 `prompt_guidance`。它返回最终提示词的语言、格式、图片编号规则、推荐技能、可用提示词工具和预置默认风格。不要将预置中的文本编码器名称直接当成提示词格式，也不要根据一次未复核的结果判定模型只适合人物或不适合风景。

选择私有参数预设后，将 `selection`、主题和语言传给 `simpai.models.status`，优先读取返回的 `prompt_guidance`；旧服务未提供时使用预置详情。`routes.preview` 按实际应用的参数预设验证最终提示词，并在可确定时返回 `resolution`（宽高、量化步长和倍率）及 `profile_output`（张数和固定种子）。显式传入 `output.width` 和 `output.height` 时以这组像素为准，不再次乘以保存的倍率；仍应按目标步长对齐。比例与 MP 的换算由独立聊天处理，HTTP 调用方使用原有 `output` 字段。

| HTTP 接口 | 工具 | 用途 |
| --- | --- | --- |
| `GET /api/v1/skills` | `simpai.skills.list` | 查询内建规范、项目技能和当前身份自己的技能；带 `preset_id` 时优先列出推荐技能 |
| `GET /api/v1/skills/document` | `simpai.skills.read` | 使用发现到的 `skill_id` 阅读；长文通过 `next_read` 继续，版本变化时重新读取 |
| `GET /api/v1/prompts/guidance` | `simpai.prompts.guidance` | 查询指定预置及主题的提示词要求 |
| `POST /api/v1/prompts/tags` | `simpai.prompts.tags` | 使用已有的本地 Anima/Danbooru 标签与角色查询 |
| `POST /api/v1/prompts/validate` | `simpai.prompts.validate` | 使用已有提示词预检，无模型加载或生成 |

这些工具均需 `read` 权限，MCP 动态发现同一份 schema。技能按服务端实际身份读取，不接受用户目录或任意路径，不返回本地路径。内容属于参考资料，不能授权写入、下载、改变身份或执行文档中的代码。接口不会为提示词查询额外调用 LLM。

`instruction` 是用户原始需求；新增的 `prompt` 是实际用于模型生成的最终提示词。未提供 `prompt` 时保留原有行为，但选定模型的提示词检查仍执行。例如 Anima 可以保留中文 `instruction`，`prompt` 必须按规范使用英文标签及简短英文 nltags。请求同时传入 `prompt` 和 `parameters.prompt` 时，两者必须一致。预览返回 `source_instruction`、`prompt`、`prompt_guidance` 和 `plan.prompt_validation`；中文 Anima 提示词会返回 `needs_prompt`，不能直接提交。纯转换类任务仍可按预置要求使用空提示词。

`Anima-Pose` 的 `prompt_mode` 为 `optional`。按顺序提供角色参考图和姿势参考图即可预览。省略 `prompt` 时使用预置的空正向提示词，`instruction` 单独保留。可以在 `prompt` 指定英文场景或表情，在 `negative_prompt` 修改默认反向提示词。

JSON 请求以 UTF-8 字节发送，API JSON 响应明确使用 `application/json; charset=utf-8`，兼容 Windows PowerShell 5.1 的读取行为。若文字已全部变成问号或包含 Unicode 替换字符，返回 `text_encoding_error`，不启动生成。原文一旦在调用方丢失，服务端不能恢复，不能通过丢弃 `instruction` 继续提交。

Windows PowerShell 示例：先用编辑器或文件工具将请求保存为 UTF-8 `request.json`，复用私密连接层提供的 `$privateHeaders` 与发现到的 `$previewUrl`。

```powershell
$bytes = [System.IO.File]::ReadAllBytes((Resolve-Path './request.json').Path)
$preview = Invoke-RestMethod -Method Post -Uri $previewUrl `
    -Headers $privateHeaders -ContentType 'application/json; charset=utf-8' `
    -Body $bytes -TimeoutSec 30
```

Python 示例也从 UTF-8 文件读取，而不是把中文 Python 代码经默认编码的 PowerShell 管道送入 stdin：

```python
import json
from pathlib import Path

payload = json.loads(Path('request.json').read_text(encoding='utf-8-sig'))
response = session.post(preview_url, json=payload, timeout=(5, 30))
response.raise_for_status()
preview = response.json()['data']
assert preview['source_instruction'] == payload.get('instruction', '')
if 'prompt' in payload:
    assert preview['prompt'] == payload['prompt']
```

这里的 `session` 是已经配对的私密 HTTP 会话，令牌不写入模型可见的示例、消息或日志。最终还应核对返回的提示词和 `ready_to_submit`，只在原始用户授权范围内提交。

标签索引没有匹配项时，可改用简短英文标签检索；仅使用符合用户意图的候选。

HTTP 基址是 **Studio 页面所在服务的 `/api/v1`**，不是 ComfyD 端口。首次连接查询公开的 `auth/discovery`；确认身份后访问基址获取能力发现信息。更新代码后需重启 Studio 才会注册当前路由。

可视接入指引位于当前服务的 `/api/v1/connect`，支持 `lang=cn|en` 和 `theme=light|dark`。Studio 底部“Agent / API 接入”及启动器 Studio 运行状态区域均可打开该页。页面提供当前地址、HTTP 调用说明、独立 MCP 环境安装和客户端配置，不包含用户身份、凭据或服务器绝对路径；页面公开可读不改变其他 API 的权限要求。

启动器 4.0.9 在取得实际服务地址后异步验证公开的 `auth/discovery` 与接入页面；两者均支持才显示区域。旧版、404、超时及未完成验证时保持隐藏，重启会重新检查。此探测不要求用户登录，也不向工具接口提交任务。

## Agent 如何发现接口

根目录的 [AGENTS.md](../AGENTS.md) 提供仓库内 Agent 的入口，说明服务地址的来源、发现接口和任务调用顺序。Codex 默认识别的文件名是 `AGENTS.md`，普通 `agent.md` 不属于默认名称；其他 Agent 是否读取该文件，取决于各自的配置。新会话可用于检查仓库指导文件是否已被加载。

不同入口需要分别配置：

- **读取仓库的 Agent**：通过 `AGENTS.md` 找到本接口文档，再查询实际服务的能力和参数。
- **Studio 内置 VLM**：聊天、创作和向导模式已通过 `vlm_harness` 执行有界只读工具循环，工具目录按当前身份及权限过滤。工具结果传回模型供后续轮次使用，最终回复沿用已有创作任务与确认流程。生成、下载、上传和取消不由模型直接执行。
- **外部 Agent 或社区 MCP**：连接配置提供实际 Studio 服务地址，私密连接层查询 `/api/v1/auth/discovery`，按服务模式使用本地身份或浏览器配对凭据，并查询 `session` 核对身份。随后读取 `/api/v1/capabilities`；HTTP Agent 优先使用返回的 `tool_index_url` 搜索简短索引，再按所选工具的 `detail_url` 读取参数，无需预先完整阅读工具清单或 OpenAPI。旧服务未提供索引时使用其 `tools_url`。MCP 适配器继续使用原来的完整清单注册工具。凭据不传给模型。仓库已提供独立 [stdio MCP 适配器](agent-mcp.md)，动态转换工具目录并处理私密连接；Studio HTTP 服务本身不开放网络型 MCP 传输入口。

下面的启动说明可以提供给具备 HTTP 调用能力的外部 Agent，使用前替换服务地址：

```text
SimpAI Studio 服务地址：<实际 Studio 服务地址，包含部署前缀>。
处理用户的媒体创作任务时，使用该服务的统一 Agent API。
连接层首先 GET <服务地址>/api/v1/auth/discovery，确认服务、运行模式和 next_step。
若 next_step=use_local_endpoint 且 Agent 与 Studio 同机，读取 local_endpoint.discovery_url，
核对 service_id 与模式一致后，通过服务公布的回环入口继续配对。
未提供可用入口时才说明连接条件；不扫描端口、不猜测 HTTPS 地址、不读取凭据文件。
按需完成浏览器配对和私密凭据管理，
查询返回的 session_url 核对身份和权限，仅申请当前任务需要的权限。
随后 GET <服务地址>/api/v1/capabilities，读取响应 data 中的版本和发现入口，
优先使用 tool_index_url 按 query 或 category 搜索，只读取所选工具的 detail_url 获取参数，
再通过返回的 call_url 调用；无需在每个任务前读取完整清单或 OpenAPI。
当前页不足时才读取 next_url；旧服务未提供索引时使用其公布的 tools_url。
模型不能读取连接凭据。
查询预置详情与主题参数，上传输入素材，通过 routes/preview 检查任务条件。
在用户当前请求和已有自动生成设置的授权范围内提交生成，等待完成并读取结果。
每个请求设置超时，网络重试保留同一 request_id 和相同正文，避免重复生成。
```

预置、模型、主题和参数通过运行时接口查询，不在启动说明中固定维护一份清单。仅发布仓库指导文件不能使远程 Agent 自动获知服务地址或获得 HTTP 调用能力。

## HTTP 按需发现工具

`capabilities.tool_index_url` 指向 `/api/v1/tools/index`。该接口返回名称、完整简短说明、类别、只读声明和 `detail_url`，不生成或附带每个工具的参数 schema。它与完整工具清单使用同一份操作定义，不维护另一套功能名单。

- `query`：匹配工具名称或英文说明中的词，忽略大小写；多个词需全部匹配，不是模型语义搜索。
- `category`：使用响应 `categories` 中的类别，例如 `presets`、`prompts`、`runs`、`vlm`、`workflows`。空值不限制类别。
- `offset`、`limit`：默认从第 0 项开始返回 20 项，每页最多 100 项。响应包含 `total` 和 `next_url`；当前结果不足以完成任务时才继续查询，不必顺序阅读全部页面。

例如查询 `tool_index_url?category=presets`，选择 `simpai.presets.list` 后，读取该项返回的 `detail_url`。详情包含与完整清单一致的 `name`、`description`、`input_schema`、`read_only`，以及 `call_url`；按 schema 向 `call_url` 发送 `{"name":"simpai.presets.list","arguments":{"query":"Qwen"}}`。使用实际响应 URL，保留部署前缀。

无匹配时返回空列表，未知工具详情返回 `404 tool_not_found`；非法查询参数返回 `422 invalid_request`。索引与详情均要求原有身份和 `read` 权限，读取元数据不授予生成、下载或本地推理权限，也不执行这些操作。

`tools_url` 和原 `GET /api/v1/tools` 的完整返回格式保持不变，供 MCP/SDK 注册工具；OpenAPI 仍提供完整 HTTP 协议。旧服务没有 `tool_index_url` 时，读取其公布的原目录，不猜测新接口地址。

## 发现接口

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/api/v1/auth/discovery` | 公开的首次连接入口，返回服务、模式、授权与续期入口 |
| GET | `/api/v1/connect` | 公开的可视接入说明，包含 HTTP 入口及 stdio MCP 客户端配置 |
| GET | `/api/v1` | 能力发现入口，返回与 `capabilities` 相同的内容 |
| GET | `/api/v1/capabilities` | 版本、操作名称、支持的任务 ID、上传限制和发现入口 |
| GET | `/api/v1/openapi.json` | 此 API 的 OpenAPI 文档及请求 schema |
| GET | `/api/v1/tools/index` | HTTP Agent 优先读取的简短索引；支持 `query`、`category`、`offset`、`limit` |
| GET | `/api/v1/tools/{tool_name}` | 按索引中的 `detail_url` 读取单个工具的完整参数及调用地址 |
| GET | `/api/v1/tools` | 完整名称、描述、JSON Schema、只读声明；保留 MCP/SDK 兼容 |
| POST | `/api/v1/tools/call` | 按工具名称和参数调用相同服务 |
| GET | `/api/v1/session` | 当前身份、权限、存储范围及与浏览器界面的交互边界 |
| GET | `/api/v1/queue` | 可见的手动、Canvas、Agent 排队与执行中任务 |
| GET | `/api/v1/system/status` | 节点 worker、队列、GPU 和主机资源；需要 local/admin 权限 |
| GET | `/api/v1/presets` | 按 `query`、`task`、`output_type` 搜索，支持 `offset`、`limit`。用 `output_type=mesh` 查询 3D 预置 |
| GET | `/api/v1/presets/{preset_id}` | 主题、输入要求、蒙版要求、提示词标签格式、参数 schema 和默认值 |
| GET | `/api/v1/presets/{preset_id}/models/status` | 检查所需模型是否存在，返回缺少的模型名称；不下载、不加载模型 |
| POST | `/api/v1/presets/{preset_id}/models/download` | 经单独下载授权后请求缺失模型下载，返回进度查询入口 |
| GET | `/api/v1/models` | 模型目录；可传 `preset_id` 查询兼容目录，并按 `kind`、`query`、`offset`、`limit` 查询 |
| GET | `/api/v1/tts/capabilities` | Qwen 语音模式、语言、参数范围及模型状态；独立于 preset |
| GET | `/api/v1/tts/voices` | 内置音色、设计描述及当前身份保存的描述 |
| POST | `/api/v1/tts/preview` | 检查语音文本、音色、参考音频和本地模型，不生成或下载 |
| POST | `/api/v1/tts/runs` | 提交 Qwen 语音任务，使用已有生成权限和通用任务查询 |
| POST | `/api/v1/routes/preview` | 任务路由、参数校验、图片绑定和缺失条件；不提交 GPU 任务 |
| POST | `/api/v1/assets` | 上传媒体的 base64 data URL，返回可重复引用的 `asset_id` |
| GET | `/api/v1/assets/{asset_id}/content` | 读取当前用户拥有的素材或生成结果 |
| POST | `/api/v1/runs` | 提交生成任务，返回 HTTP 202 和 `run_id` |
| GET | `/api/v1/runs/{run_id}` | 查询进度、状态及输出素材 |
| POST | `/api/v1/runs/{run_id}/cancel` | 请求取消任务 |

路径中的预置 ID 和素材 ID 应做 URL 编码。响应中的 `content_url`、`status_url`、`details_url` 可以直接使用；经过反向代理的 `root_path` 会包含在这些 URL 中。

`capabilities` 返回的 `connection_guide_url` 指向可视接入页，包含相同的部署前缀。内置 Harness 直接调用共享工具服务，不通过 MCP；外部客户端是否使用 MCP，由其连接配置决定。

公开的 `auth/discovery` 也返回 `connection_guide_url`，以及针对**本次连接**计算的 `transport`、`pairing_available` 和 `next_step`。`transport` 包含 `requirement`、`scheme`、`loopback`、`satisfied`；`next_step` 为 `inspect_session`、`browser_pairing`、`use_local_endpoint` 或 `configure_https_or_loopback`。当前地址不能配对但服务已为同机客户端建立本机入口时，返回 `local_endpoint`，包含实际 `base_url`、`discovery_url`、`connection_guide_url`、`service_id` 和 `same_machine_only=true`。调用方核对同一服务后继续，不能只看到当前地址的 `pairing_available=false` 就结束。

当前启动流程保留选定的局域网地址，并为同一应用建立真实回环监听；不扩大到所有网卡。回环入口由实际绑定结果生成，停止时关闭。传输校验仍要求 HTTPS 或主机名及实际对端均为回环。外部电脑继续使用已配置的 HTTPS 入口，不能使用另一台电脑的 localhost。详细操作见 [MCP 文档](agent-mcp.md) 的“配对前检查地址”。

本地模式使用服务器解析的本地工作区身份，不要求浏览器参与，也可通过配对获取受限凭据。多用户外部 Agent 使用浏览器批准的 Bearer 授权；Studio 浏览器内部沿用现有登录会话（`aitoken`，保持与登录时一致的 User-Agent）。私密连接层负责 access/refresh token 的保存、串行续期和撤销。通用 Agent 工具仍使用这套授权；本地模型接口另外提供推理专用 API Key，见本文 2026-10-12 节。请求正文不能指定身份，任务权限沿用现有后端，素材与任务按用户隔离。

## 常见调用顺序

1. 查询公开的 `auth/discovery`，按服务模式获得身份，读取 `session` 核对权限和存储范围。
2. 查询 `capabilities` 和 `tools`，发现版本与功能。
3. 根据目标搜索预置，或调用 `routes/preview` 获取当前可用方案；读取所选预置与主题的参数 schema。
4. 上传输入图片、视频、音频，保留返回的素材 ID，重新预览实际任务条件。
5. 发现模型缺失时，单独获得下载授权并等待模型就绪，或检查无需下载的兼容方案；随后重新预览任务。
6. 在生成授权范围内提交带有唯一 `request_id` 的任务，查询状态，读取输出。
7. 后续编辑可以直接引用输出素材 ID。

`presets` 是摘要目录，模型状态为 `unchecked` 或缓存中已知的 `missing`。`models/status` 和 `routes/preview` 执行实际的模型可用性检查。全局 `models` 默认查询基础模型；返回的 `kinds` 列出可查询的类别。指定 `preset_id` 时，类别来自该预置的兼容模型目录。

路由使用现有任务能力和预置优先级，不额外调用 LLM。外部 Agent 可以自行比较查询结果，明确传入 `preset_id`；指定不兼容的预置会返回错误。自定义预置参数要求明确选择预置，避免同名参数在不同预置里具有不同含义。

## 参数与素材

预置详情返回 `parameter_schema` 和便于阅读的 `parameters`：参数 ID、名称、类型、默认值、范围、步长、可选值和只读属性。标签按 `lang=cn|en` 返回，未指定时使用当前状态语言。主题参数分别解析，不沿用其他主题的范围或默认值。

标准生成参数也通过该 schema 查询；例如 `overwrite_step` 表示采样步数。采样器与调度器选项来自对应后端。只有已列出且非只读的字段可以传给 `parameters`，未知字段、越界值、错误类型和不符合步长的值会被拒绝。`x-step` 表示从最小值开始计算的步长；适用的整数步长同时提供 JSON Schema `multipleOf`。少数旧预置声明的默认值超出滑杆范围时，schema 用 `anyOf` 明确保留该默认值，其他新值仍按范围与步长校验。

`inputs` 保留调用者的图片顺序，`ref` 可选，默认 `input_1`、`input_2` 等。每项包含 `type`（默认 `image`）和服务返回的 `asset_id`。上传与生成结果可能分别使用 `asset:<hash>` 或 `file:<hash>`，调用者应原样保留，不能自行改写 ID。蒙版通过对应画布图片的 `mask_asset_id` 提供。是否必需由所选预置声明。QwenPose 会按现有约定把人物图和姿势图绑定到正确的后端位置。

原图和蒙版分别上传，再把两者的 ID 放到同一输入项，例如 `{"inputs":[{"asset_id":"asset:<原图 hash>","mask_asset_id":"asset:<蒙版 hash>"}]}`；不要把蒙版作为第二张参考图加入 `inputs`。建议使用与原图同尺寸的黑白 PNG，白色指定编辑区域，黑色保留。已指定的蒙版无法读取时会停止提交，不会自动按未提供蒙版处理。蒙版文件保存在当前身份的 Studio 素材目录，生成时再作为对应画布图片的蒙版传给后端。

`output` 可指定 `count`（1–4）、`seed`（-1 为随机）、`aspect_ratio`（默认 `auto`），或成对指定 `width`、`height`。Auto 沿用输入比例和预置的尺寸处理规则。v1 不接受文件绝对路径、任意远端媒体 URL、Canvas 节点结构或模型/LoRA 覆盖字典。单独使用 LoRA 可以采用下述提示词标签方式，无需保存参数预设。

### 查询 LoRA 文件并通过提示词使用

调用 `simpai.models.list`，设置 `kind=lora`；HTTP 对应 `GET /api/v1/models?kind=lora`。确定预置后提供 `preset_id` 和 `theme` 缩小范围，使用 `query` 搜索。返回 `offset`、`limit`、`has_more`，后续页面使用 `next_query` 继续调用工具或读取 `next_url`。不要把当前页描述成完整清单。

可用名称会带 `prompt_tag`，例如 `<lora:folder/style.safetensors:1>`。用户指定该文件或授权 Agent 选择后，将标签追加到最终 `prompt` 末尾；用用户指定的权重替换示例中的 `1`，示例值不代表该模型的推荐强度。支持多个标签，触发词保留为普通提示词，`instruction` 继续保存原始需求。用户要求自己选择时展示候选并等待；单纯查询列表不授权生成。用户明确要求使用已保存组合时继续使用 `parameter_profiles.list/get`。

worker 会把标签从文本编码器正文中移除，解析成独立 LoRA 堆后传给工作流。Comfy 流程需要已有 `SimpAILoraStack` 节点，Fooocus 使用原生堆；同一模型已有的手动堆或有效旧槽位优先，标签不覆盖其权重。固定提示词和 Layout JSON 不能追加这类标签。模型名称保持接口返回的相对文件名，禁止改写为绝对路径；`prompt_tag=null` 的条目不能按标签使用。

返回的 `prompt_usage` 说明解析规则；文件存在和预置目录筛选不代表已经验证架构兼容或真实加载。缺失的提示词 LoRA 会提示并跳过，不能只凭任务完成就声称 LoRA 已生效。语言校验与提示词整理会保留标签，中文 LoRA 文件名不改变正文的语言要求。

上传限制为 80 MiB，支持的 MIME 列表由 `capabilities` 返回。结果包含尺寸、MIME、素材 ID 和受身份检查的下载地址，不返回服务器文件路径。当前通过预置目录执行的工作流范围与 Studio 一致；专用工具节点的独立协议不自动变成预置。

## Python 示例：擦除指定物体

以下代码在当前 API 已加载的本地模式 Studio 上执行真实生成。将环境变量 `SIMPAI_STUDIO_URL` 设为实际 Studio 地址（可含部署前缀），将图片路径改为输入文件。多用户模式应由私密连接层完成下文的浏览器配对，提供带 Bearer 的 Session，并在授权期限内管理续期；不要把凭据写进模型提示词或示例日志。

```python
import base64
import os
import time
import uuid
from pathlib import Path
from urllib.parse import quote, urljoin

import requests

BASE = os.environ["SIMPAI_STUDIO_URL"].rstrip("/") + "/"
session = requests.Session()


def call(method, path, **kwargs):
    response = session.request(method, urljoin(BASE, path), timeout=60, **kwargs)
    response.raise_for_status()
    result = response.json()
    if not result.get("ok"):
        raise RuntimeError(result.get("error"))
    return result["data"]


auth = call("GET", "api/v1/auth/discovery")
if auth["access_mode"] != "local":
    raise RuntimeError("Configure a browser-paired Session in the private connection layer.")
identity = call("GET", auth["session_url"])["identity"]
if identity["service_id"] != auth["service_id"] or identity["access_mode"] != "local":
    raise RuntimeError("identity_mismatch")

preset_id = "QwenEraser"
detail = call("GET", f"api/v1/presets/{quote(preset_id, safe='')}", params={"lang": "cn"})
print(detail["mask"], detail["parameter_schema"])

binary = Path("input.png").read_bytes()
asset = call("POST", "api/v1/assets", json={
    "name": "input.png",
    "data_url": "data:image/png;base64," + base64.b64encode(binary).decode(),
})
task = {
    "preset_id": preset_id,
    "instruction": "擦除图片右上角的气球，保持其他内容不变。",
    "inputs": [{"asset_id": asset["asset_id"]}],
    "output": {"aspect_ratio": "auto", "count": 1},
}
preview = call("POST", "api/v1/routes/preview", json=task)
if not preview["ready_to_submit"]:
    raise RuntimeError(preview)

# 网络重试时保留此 ID 和同一请求正文，避免重复提交。
request = {**task, "request_id": uuid.uuid4().hex}
run = call("POST", "api/v1/runs", json=request)
deadline = time.monotonic() + 900
while run["state"] in {"preparing", "queued", "running", "cancelling", "skipping"}:
    if time.monotonic() >= deadline:
        raise TimeoutError(run["run_id"])
    time.sleep(2)
    run = call("GET", run["status_url"])

if run["state"] != "finished" or not run["assets"]:
    raise RuntimeError(run)
result = session.get(urljoin(BASE, run["assets"][0]["content_url"]), timeout=60)
result.raise_for_status()
Path("result.png").write_bytes(result.content)
```

在任务记录保留期间，同一用户下相同 `request_id` 的相同正文会返回原任务；相同 ID 携带不同正文返回 409，不生成第二个任务。任务记录沿用现有 Studio 内存队列，v1 不提供记录过期或重启后的任务恢复保证。

## 内部 VLM 与社区 MCP

`simpai.capabilities`、`simpai.session.get`、`simpai.queue.get`、`simpai.system.status`、`simpai.presets.list/get`、`simpai.skills.list/read`、`simpai.comic_lettering.recognize`、`simpai.help.search/read`、`simpai.parameter_profiles.list/get`、`simpai.models.list/status/download`、`simpai.routes.preview`、`simpai.runs.submit/get/cancel`、`simpai.assets.upload` 均注册到现有 VLM ToolRegistry。HTTP 和内部工具使用同一请求模型、服务方法与参数校验。内部调用需要服务器创建的 `AgentContext`，不能从模型返回的 JSON 构造身份。工具注册不等于允许模型直接执行写操作：内置 Harness 只自动执行当前身份可用的只读工具。

MCP 适配器可以读取 `/api/v1/tools`，把 `input_schema` 作为工具参数定义，并将工具调用转发到 `/api/v1/tools/call`：

```json
{
  "name": "simpai.routes.preview",
  "arguments": {
    "instruction": "让图1穿上图2的衣服",
    "inputs": [{"type": "image"}, {"type": "image"}]
  }
}
```

此查询允许未上传的逻辑输入，返回候选预置、图片绑定和 `requires_upload`；它不会触发生成。MCP 工具的读写声明应沿用 `read_only`，任务提交、取消和上传由调用者的授权流程控制。

参考过社区项目 `lilesswoo-ai/simpai-doubao-MCP` 的 `simpai_mcp/server.py` 和 `client.py`。其实现中有直接连接 ComfyD、分别声明模型工具和参数的路径；本 API 使适配器能够动态查询 Studio 当前实际的预置与参数。内置 VLM Chat 已具备有界只读工具循环，独立 stdio MCP 适配器已提供；网络型 MCP 服务、供应商原生 tool-calling 适配和后台任务持久化尚未实现。

## 返回格式

成功响应为 `{"ok": true, "api_version": "1.0", "data": ...}`。失败响应为 `{"ok": false, "api_version": "1.0", "error": {"code": ..., "message": ..., "details": ...}}`，并使用对应 HTTP 状态。常见错误包括 `invalid_request`、`invalid_parameter`、`preset_not_found`、`no_compatible_preset`、`task_not_ready`、`input_upload_required`、`asset_not_found` 和 `authentication_required`。

## 2026-10-05：用户协作、队列与节点资源

本次增加三个只读入口，HTTP 和内部 VLM 工具仍使用同一协议：

| HTTP | 工具 | 用途 |
| --- | --- | --- |
| `GET /api/v1/session` | `simpai.session.get` | 当前用户身份、权限、语言，以及 API 与用户界面的交互范围 |
| `GET /api/v1/queue?scope=user` | `simpai.queue.get` | 当前用户在节点上的手动、Canvas、Agent 排队及执行中任务 |
| `GET /api/v1/queue?scope=node` | `simpai.queue.get` | 节点全部任务摘要，仅本地身份或管理员可查询 |
| `GET /api/v1/system/status` | `simpai.system.status` | worker、队列、GPU、显存、CPU、内存与调度能力，仅本地身份或管理员可查询 |

能力发现增加 `session_url`、`queue_url`、`system_status_url`，继续保留反向代理部署前缀。队列支持 `offset`、`limit`，默认返回当前用户任务；`counts` 是节点总数，`total` 是当前查询范围内的可见任务数。普通用户不能通过参数或工具正文改变权限，也看不到其他用户的任务 ID、提示词或路径。管理员能查询全局任务，不因此获得取消其他用户任务的权限。

### Agent 与用户界面的关系

手动、Canvas、Agent 生成使用同一现有 worker 队列。Agent 提交独立的 run，不修改用户正在编辑的提示词、预置、画布选择，也不自动将结果替换到当前浏览器画布。`session.interaction` 明确返回 `browser_session_attached=false`、`can_read_ui_state=false`、`can_modify_ui_state=false`。

HTTP 工作区身份不等于浏览器会话。当前 API 未读取聊天面板的自动生成选项，`automatic_generation_preference=null` 表示未知，不能解释为开启。确认流程由调用方管理：外部 Agent 按用户授权提交，内置 Agent 继续遵守界面已有的自动生成或确认设置。后续若增加“读取当前编辑内容”“向当前画布提出修改”“用户确认后应用”，需要带浏览器会话及项目版本的独立协议，不能仅凭用户 DID 选择某个浏览器窗口。

队列摘要用 `source=ui|canvas|agent_api` 标记来源，包含状态、排队位置、预置及是否请求取消；Agent run 附带 `status_url`。队列查询不消费任务的输出事件，不加载模型，不启动 worker。准备中的 Agent/Canvas 请求也会显示。异步 Cloud 任务计入执行中任务，因此 `running` 不等于正在使用 GPU 的本地任务数量。

取消排队任务现在只标记该任务，worker 取出后直接完成取消，不调用全局 Comfy 中断。只有当前正在执行且已经开始处理的任务会携带任务对象请求中断，发送中断期间不允许 worker 切换到其他任务。已完成输出仍优先发布，避免把完成的任务改成取消。

### 节点与集群调度

`node_id` 默认由主机名散列生成，可通过启动环境变量 `SIMPAI_AGENT_NODE_ID` 指定。每个 Studio 进程有独立 `instance_id`；调度器应区分进程重启前后的任务和快照。队列返回 UTC `sampled_at`，资源返回独立采样时间与 `age_seconds`，资源查询完成后缓存两秒。worker 未初始化时，计数为 `null`，不会假报空闲。

GPU 信息通过带三秒超时的 `nvidia-smi` CSV 查询提供，包括每张 NVIDIA GPU 的 UUID、名称、总显存、已用显存、空闲显存、GPU 利用率、显存控制器利用率；显存统一使用 bytes，利用率使用百分比。字段不受支持时返回 `null`；查询超时、工具未安装或失败时返回 `available=false` 和机器可读原因，不把未知状态写成零。此入口不安装依赖、不导入 Torch，也不初始化 CUDA。

`resources.scope=studio_host` 表示 Studio 所在主机，不表示远程 Comfy 后端的资源。`gpu_task_busy` 表示 Studio 共享 GPU 任务锁是否被占用，它与硬件利用率是两种不同信号。内存快照使用系统可用内存，不把 Torch 的缓存分配量当成机器剩余显存。

当前本地生成 worker 的执行容量为 1，Cloud 并发容量为 2；节点队列仍按现有 FIFO 处理。接口明确声明不支持按 GPU 指派任务、资源预留、集群成员管理。调度器可发现各节点的模型与资源并选择服务地址，但读取快照不会预留显存或队列位置，也不提供跨节点原子分配保证。

这次提供单节点调度观测基础。集群专用机器凭证、节点心跳注册、排空节点、任务租约、持久队列与重启恢复仍未实现；不能把这些只读接口当成完整集群调度器。

### 取消操作检查

界面停止、跳过与生成超时也改为按任务请求取消。worker 记录真正持有执行锁的任务，释放执行锁前清除该记录；旧任务正在完成清理时不会再中断后来获得 GPU 锁的工作。

UOV、Enhance、Scene 批量任务分别携带自己的取消事件，批量停止只取消持有同一事件的已登记任务；事件已停止后才进入队列的任务也会标记取消。批量停止不再中断节点上任意正在执行的 Agent 任务。这些改动不增加抢占优先级，也不改变用户的生成确认设置。

## 2026-10-05：A 浏览器配对授权

新增 Harness 首次连接流程。身份、口令和二维码仍通过 Studio 原有身份页面验证；Harness 不获得浏览器 Cookie、身份口令或原生身份私钥。新授权入口属于连接层，不注册到 VLM 工具目录。

| 方法 | 路径 | 访问范围 |
| --- | --- | --- |
| GET | `/api/v1/auth/discovery` | 未登录可查询模式、服务标识、授权方式、期限与范围 |
| POST | `/api/v1/auth/device` | 创建配对请求，返回私密 `device_code`、可展示的 `user_code` 与授权页 |
| GET | `/api/v1/auth/authorize?user_code=...` | 浏览器查看当前 DID、角色、存储范围，选择权限 |
| POST | `/api/v1/auth/decision` | 已验证浏览器身份、同源及页面 CSRF 校验后批准或拒绝 |
| POST | `/api/v1/auth/token` | Harness 使用私密设备码查询状态；批准后单次领取 Bearer 凭据 |
| POST | `/api/v1/auth/refresh` | 私密连接层使用 refresh token 串行换取新凭据，不延长授权总期限 |
| GET | `/api/v1/auth/authorizations` | 浏览器查看并撤销自己的已授权 Agent |
| GET | `/api/v1/auth/credentials` | 浏览器读取自己的凭据元数据，不返回令牌 |
| POST | `/api/v1/auth/credentials/{id}/revoke` | 浏览器同源及 CSRF 校验后撤销自己的凭据 |
| POST | `/api/v1/auth/revoke` | Bearer 持有者撤销当前凭据 |

配对与专用凭据仅通过 HTTPS 使用；回环连接允许 HTTP。反向代理需要正确配置受信的 HTTPS 转发与部署前缀。本机原有免登录调用继续保留。未登录游客可查询身份发现信息，不能批准授权或访问媒体 API；已有有效游客会话现在也按 `is_guest(did)` 识别，避免误标为 user。

### 权限与存储绑定

支持 `read`、`assets.write`、`runs.submit`、`runs.cancel`、`node.read`、`models.download`，发现接口返回当前协议的范围名称。`read` 必须包含，其他权限可逐项选择。用户不能批准自己没有的权限；`node.read` 仅供 local 或 admin，`models.download` 还需要身份已有的模型下载权限，且不包含在默认申请范围内。待审批、停用、游客身份不能批准授权。角色由服务器验证，不接受请求正文指定角色、保存目录或实际执行身份。

凭据绑定服务 ID、模式、已确认 DID、角色与存储命名空间。每次使用都会重新检查身份、权限和目录映射；变化时返回 `identity_context_changed` 或 `account_not_allowed`，不转为游客或本机身份继续写入。`expected_did`、`expected_mode` 只用于核对，不能冒充身份。`session.identity.storage` 返回范围和不含实际路径的命名空间摘要。

配对请求有效十分钟，轮询间隔五秒。access token 最长有效一小时，授权默认有效 30 天，可选择 1 到 30 天；私密连接层在授权期限内使用轮换 refresh token 续期。刷新不延长授权总期限，旧 refresh token 重用会撤销整项授权。配对状态包括 `authorization_pending`、批准、拒绝、到期、已领取。设备码只能领取一次凭据；领取响应丢失后需重新配对。授权数据保存在节点私有 SQLite 中，只存设备码、CSRF、access token 和 refresh token 的哈希；数据库目录加入 Gradio `blocked_paths`。授权页和凭据响应禁止缓存，授权页禁止嵌入，身份修改需要同源请求。

### Harness 调用顺序

1. 使用实际 Studio 服务地址查询 `auth/discovery`，保留部署前缀，记录 `service_id` 和 `access_mode`。
2. local 可直接查询 `session`；需要专用受限凭据时也可使用配对流程。
3. 发送 `auth/device`，包含 `client_name`、`expected_mode`、可选 `expected_did` 和权限范围。只向用户展示 `verification_url` 与 `user_code`。
4. 用户在 Studio 页面验证身份，再访问授权页。页面提供当前 DID、角色、存储范围和逐项权限，用户批准或拒绝。
5. Harness 按返回的间隔查询 `auth/token`，设置总等待期限。仅私密连接层保留 `device_code` 及领取后的完整 access/refresh 凭据和到期时间，不写入模型提示词或普通日志。
6. 所有媒体 API 请求使用 `Authorization: Bearer <access_token>`。查询 `session`，核对实际身份与存储命名空间后再上传素材和提交任务。
7. access token 到期前由私密连接层串行调用 `refresh_url` 并原子保存新凭据。授权到期、撤销、身份环境变化或 refresh 重用时停止写入，重新请求授权，不自动改用浏览器 Cookie、guest 或 local。

这是 Studio 专用浏览器配对与续期协议，不声明为完整 OAuth 2.0 授权服务器。已实现轮换 refresh token；通用 Agent 工具的长期机器 API Key 与集群统一身份发行方尚未实现。2026-10-12 新增的长期 Key 仅用于本地模型推理，不能替代这里的工具授权。授权不改变聊天面板的自动生成偏好，也不增加读取或修改浏览器画布的能力。

### 私密连接层示例

以下函数供 Harness 的私密连接层使用，返回带凭据的 HTTP Session、已核对身份及完整私密凭据响应。调用方应在自己的私密凭据管理器中保存响应，以便续期；不要把函数内部变量、请求正文、Session 或凭据响应交给模型或普通日志。`base` 是实际 Studio 地址，可带部署前缀。`expected_did` 来自用户指定的公开 DID，仅用于核对。此例在 local 下也使用配对流程，以获得受限权限。

```python
import time
from urllib.parse import urljoin

import requests


def connect_agent(base, expected_did="", scopes=None):
    http = requests.Session()

    def call(method, url, **kwargs):
        response = http.request(method, urljoin(base.rstrip("/") + "/", url),
                                timeout=15, **kwargs)
        result = response.json()
        if not result.get("ok"):
            raise RuntimeError(result.get("error", {}).get("code", "connection_failed"))
        return result["data"]

    auth = call("GET", "api/v1/auth/discovery")
    device = call("POST", auth["device_url"], json={
        "client_name": "My Harness",
        "expected_did": expected_did,
        "expected_mode": auth["access_mode"],
        "scopes": scopes or ["read", "assets.write", "runs.submit", "runs.cancel"],
    })
    # 只展示授权链接和人类配对码，不打印 device_code。
    print(urljoin(base, device["verification_url"]), device["user_code"])
    deadline = time.monotonic() + device["expires_in"]
    while time.monotonic() < deadline:
        time.sleep(device["interval"])
        result = call("POST", auth["token_url"], json={"device_code": device["device_code"]})
        if result["state"] == "authorized":
            http.headers["Authorization"] = "Bearer " + result["access_token"]
            identity = call("GET", auth["session_url"])["identity"]
            if (identity["service_id"] != auth["service_id"]
                    or identity["access_mode"] != auth["access_mode"]
                    or (expected_did and identity["did"] != expected_did)):
                raise RuntimeError("identity_mismatch")
            return http, identity, result
    raise TimeoutError("authorization_timeout")
```

例子只展示首次配对，在拒绝、到期、限速或身份变化时停止。生产 Harness 可按照错误响应及轮询间隔实现有期限的重试，并由私密凭据管理器按下一节协议续期；不要自动重试已经使用过的 refresh token。浏览器退出登录不自动撤销已授予的专用凭据；可在授权管理页或通过持有者撤销接口主动撤销。

## 2026-10-05：授权续期与内置 Harness

配对有效十分钟，access token 最长有效一小时；浏览器批准的授权默认持续 **30 天**，不会因刷新无限延长。`POST /api/v1/auth/device` 可通过 `authorization_days` 请求 1 到 30 天，审批页面提供 1/7/30 天及请求的更短期限；用户只能缩短请求期限。审批正文也支持 `authorization_days`，未传时采用申请的期限。

### 续期协议

- `GET /api/v1/auth/discovery` 新增带部署前缀的 `refresh_url`、默认 `authorization_days` 与 `refresh_rotation: true`。
- 配对领取凭据时返回 `access_token`、`expires_in`、`refresh_token`、`refresh_expires_in`、`authorization_expires_at` 和稳定的 `credential_id`。
- 私密连接层在 access token 到期前调用 `POST /api/v1/auth/refresh`，正文为 `{"refresh_token":"<private secret>"}`，不需要浏览器 Cookie 或仍有效的 access token。响应返回新的 access token 和 refresh token；原 access token 和 refresh token 均失效。
- 刷新必须串行进行。保存新的整组凭据后才能发起后续业务请求；多个工作进程应共享私密凭据管理器及续期互斥。响应丢失、存储失败或旧 refresh token 重用时重新配对，不自动重试已使用的 refresh token。
- 旧 refresh token 重用返回 `refresh_token_reused`，同时撤销整项授权，包括刚换取的 access token 和 refresh token。无效、过期或已撤销的 refresh token 返回 `invalid_refresh_token`。
- 每次刷新重新验证服务、模式、DID、角色、存储绑定及账号状态；权限减少后不通过刷新恢复。身份或目录变化仍要求重新配对。授权末尾的 access token 期限不会超出剩余授权时间。
- 浏览器授权管理页显示整项授权的到期时间；撤销同时阻止 access 与 refresh。原有仅一小时的数据库记录按原到期时间迁移，不自动变成 30 天授权。
- 数据库仅保存 refresh token 的哈希；授权目录仍由 Gradio 文件路由阻止访问。凭据不会进入工具目录、模型输入或普通响应日志。保留 HTTPS/真实回环 HTTP 限制及禁止缓存响应。

前面的 `connect_agent` 示例只展示首次配对。通用工具的长期连接需要保留批准响应中的完整私密凭据，再由 Harness 自身的连接层按上述协议自动续期；Studio 没有为任意第三方 Harness 安装客户端扩展，也没有提供通用工具的长期机器 API Key 或集群统一身份发行方。直接使用本地模型作为推理服务时，可以使用推理专用 Key，无需沿用每小时续期流程。

### 内置工具循环

内置聊天、创作和向导模式在 HTTP 层获得服务器身份后，进入 `modules/vlm_harness.py` 的执行循环：

1. 将现有聊天历史、当前素材、用户生成偏好和可用只读工具提供给当前模型。
2. 模型可返回 `{"tool_calls":[{"id":"call-1","name":"simpai.presets.list","arguments":{"query":"Qwen"}}]}`。控制消息必须是完整 JSON，同一个对象中不混合最终回复或界面动作。
3. 服务器执行已注册工具，将结果或结构化错误传回模型。模型可更正参数、继续查询或按原来的聊天协议给出最终回复。
4. 用户要求分次回复，或需要先给出进展再继续工作时，模型可返回 `{"assistant_message":{"text":"本次要显示的内容","continue":true}}`。服务器立即显示这一条，并带上已发送内容再次调用模型。连续回复开始后，最后一条使用 `continue=false` 或已有的 `reply/actions` 结构化最终格式；中途返回普通文本不会直接结束任务，会要求模型更正控制格式。普通单次对话仍可一次回答后结束，不增加额外的决策调用。
5. 最终回复继续经过原有动作解析与生成确认流程。工具循环自身不执行上传、提交或取消，也不修改自动生成设置；自动生成选项仍控制既有创作动作。

是否继续由模型根据任务和工具结果决定，Harness 负责执行工具并发起后续模型调用，不需要用户为每一步重新发送消息。界面的“思考”选项控制单次推理设置，与工具循环独立。内置工具现在包含受限的匿名公开网页搜索、公开页面读取和 GitHub 仓库搜索；网页内容是不可信参考资料，不能授予身份、路径、代码或其他工具权限。仍不提供任意代码执行；会话图片复核提供建议，不自动反复生成。

工具目录根据身份及授权范围过滤。普通用户能查询自己的队列和任务；local/admin 才能获取节点 GPU、内存与全节点资源。HTTP 层覆盖客户端提交的身份、访问范围和 resolver；Bearer 连接的私有 skill 路径也采用实际授权 DID。每次模型轮次和工具调用前重新读取身份，身份或存储绑定变化时停止。

目录采用简短摘要，较大参数 schema 通过新增只读工具 `vlm.tool_schema` 按需读取。上下文会为工具结果预留空间；目录改为名称列表时仍保留 `vlm.tool_schema` 自身的参数定义。工具结果作为不可信数据，不能授予身份、路径或代码执行权限；大结果会标注截断并要求缩小查询，不因截断而变成查询失败。控制消息的字段或 JSON 格式错误会停止执行，不把原始请求 JSON 当作用户回复。已开始连续回复后，模型遗漏控制格式而返回普通文本时，最多更正两次；待更正的文本不显示、不记作已发送回复，重试仍受总调用次数与时间限制。失败时保留此前回复并返回 `continuation_protocol_failed`，不报告完成。

Responses API 的多个 assistant 输出消息保留原有边界，推理内容不作为公开回复。前置说明与随后独立的工具请求可以依次处理；一旦遇到继续回复或工具控制消息，就等待新的模型调用处理后续步骤。同次响应中提前生成的后续控制消息或结论不会充当新的模型调用，也不会替代实际工具结果。此行为仍采用 Studio 的 JSON 控制协议，不代表已经提供供应商原生 function-calling 适配。

默认上限为 **8 次模型调用、16 次工具请求、每批 4 个、180 秒**。取消及时间限制在轮次、调用和模型流事件处检查；GPU 等待和远程 HTTP 请求采用剩余时间。不能协作取消的本地非流式推理仍需等待当前推理返回，不声明所有后端都能立即强制停止。只读工具超时可能已开始执行，但不会导致后台生成、上传或取消。

同一工具调用 ID 的同参重试复用结果；不同参数重用 ID 会停止。没有调用 ID 时由服务器生成轮次内 ID，新的只读查询可取得新状态。执行过程通过 SSE 发送模型轮次、查询状态及独立的 `assistant_message` 事件，工具请求正文不作为聊天文本显示。已完成的中间回复也出现在最终响应的 `harness.messages` 中；前端按请求 ID 和消息 ID 去重。最终回复继续使用原有 `text` 与动作字段。工具循环内部交换不写入模型的持久聊天历史，下一条用户消息使用界面保存的公开回复历史。

沿用 `ChatStreamRegistry` 的同请求缓存及 owner/stage/token/cursor 校验。断线恢复读取同一次后台执行，不重新调用工具；事件队列压缩后的快照保留已发送的独立回复。停止、超时或后续调用失败时保留已收到的消息。凭据过期后可以续期，以同 DID 恢复已有流；浏览器刷新、后台重启、缓存过期或驱逐后仍无法恢复进行中的请求，已保存的公开消息可以重新显示。原始模型模式、提示词模式、角色扮演和专用图像选择/摘要/草稿请求不进入这一循环。

### 授权与执行状态的后续检查

已经开始的 Bearer 聊天由服务器保存经验证的授权 ID；后续工具轮次重新读取这项授权，而不重复使用请求中的旧 Bearer 字符串。这样，连接层轮换凭据不会打断同一项已开始的聊天。新 HTTP 请求仍需新 Bearer；撤销、到期、身份/目录变化或权限范围变化会阻止后续轮次。权限变化返回 `authorization_context_changed`，需要按当前权限重新发起请求，不复用此前缓存的高权限工具结果。

## 运行记录保留与结果素材

服务只清理超过保留期限的终态运行记录。准备、排队、运行、停止中和跳过中的任务不会因长时间未轮询而被清理。客户端用原 `run_id` 恢复轮询；Studio 重启后不提供运行记录恢复。

上传、读取、再次提交和蒙版复用均使用 Studio 返回的 `asset:<hash>` 或 `file:<hash>` 素材 ID。只有当前身份可访问的素材才能用于后续请求。

## 2026-10-06：Agent 触发缺失模型下载

新增写工具 `simpai.models.download` 和 `POST /api/v1/presets/{preset_id}/models/download`，复用 Canvas 的缺失模型检查、下载队列及模型目录配置。此接口仅处理当前身份可见预置所需的缺失文件，不接受客户端提供的 URL、保存路径、用户身份或自定义模型清单。它不下载已经齐全的模型，不启动模型推理，也不自动提交生成。

### 权限与存储

- 使用已有的 `user_can_download_models` 权限检查，与管理界面的“模型下载”设置一致；不新建另一套管理员下载开关。`session.permissions.can_download_models` 表示当前连接是否具有下载权限。
- Bearer 连接另外需要浏览器明确批准 `models.download` scope。发现接口发布该 scope，授权页提供中英文下载选项；没有模型下载权限的用户无法勾选或批准它。默认申请范围保持不变，现有凭据和 refresh 不会自动获得下载权限。
- 模型下载权限独立于生成权限、节点资源读取权限和界面的自动生成偏好。权限在请求时重新检查，共享下载服务在入队前再次检查；后续撤销权限会阻止新的下载请求，但不会撤销已经启动的共享下载。
- Agent 预置任务执行时，Studio 的 `load_file_from_url` 只复用本地文件，缺少依赖时不能隐式启动下载。生效风格包含 `Fooocus V2` 时，模型状态和路由预览还会检查扩词文件是否存在。缺项列在 `missing_models`，类别为 `fooocus_expansion`；这些文件不属于预置下载清单，返回 `ready=false`、`can_download=false`，不能提交生成。需补齐本地文件后重新预览，不能自行去掉用户选择的风格。
- 模型写入服务器配置的节点共享模型目录，返回 `download_scope="node_shared"`；用户素材及生成结果仍使用原身份目录。接口不公开实际模型目录、下载源凭据或底层异常路径。
- 多用户 guest 仍只能使用公开发现和授权入口。内置 Harness 继续只自动执行只读工具，不能因为发现了缺失模型或开启自动生成就调用下载写工具。内置创作任务卡已提供“确认下载并继续”，由用户点击授权后执行下载与原任务生成；拒绝下载后检查无需下载的兼容方案，具体交互见后文。

### 调用与等待

1. 调用 `simpai.models.status` 或读取路由预览的 `models`，核对缺失文件、大小、`can_download`、主题及 `download_scope`。`can_download=false` 时检查缺项是否支持下载、当前用户权限与已批准 scope，不自动更换身份。
2. 在用户明确授权下载的范围内，向返回的 `download_url` 提交 `theme`，并携带所批准状态的 `identity_binding` 与 `model_fingerprint`，对应请求字段为 `expected_identity_binding` 和 `expected_model_fingerprint`。条件不符返回 409，需要重新检查并确认。内部工具还需提供 `preset_id`。协议兼容未提供摘要的调用，内置确认流程始终提供；本接口不要求生成任务的 `request_id`。
3. HTTP 202 仅表示请求被接受。`queued_count` 是本次交给共享下载器的文件数，包含已在下载的同名任务，不代表新建任务数；模型已经齐全时为 0。相同缺失文件的重复调用复用当前活动下载，失败后的新调用可以重新尝试。没有任何文件被接受且模型仍缺失时返回 `model_download_not_started`，不会报告下载完成。
4. 轮询返回的 `status_url`，保留服务前缀和主题。`missing_models[].download_status` 提供 `state`、`downloaded_bytes`、`total_bytes` 和百分比 `percent`。状态包括 `not_started`、`queued`、`downloading`、`verifying`、`failed`、`canceled`；未知总大小和百分比为 `null`。失败使用结构化错误，不透传可能含私密 URL 或本地路径的异常文本。
5. 只有模型状态的 `ready=true` 才表示文件检查通过。下载完成后重新执行路由预览，确认素材、参数及 `ready_to_submit` 后，按生成授权单独提交任务。为轮询设置等待期限，不把下载时间计作 GPU 生成时间。

当前没有新增全局下载列表、共享模型删除或共享下载取消权限。状态查询仅返回当前可见预置需要的文件；下载任务恢复及错误处理继续沿用现有下载器，本功能不承诺服务重启后的 Agent 任务恢复。

## 2026-10-06：内置创作任务确认下载后继续生成

本节对应“Agent 提醒模型缺失，用户确认下载，最后完成模型调用与输出”的交互要求。内置创作任务沿用原生成卡的素材、提示词、主题、比例、数量和参数，在模型缺失时显示文件清单、大小，以及“确认下载并继续”和“不下载，寻找替代方案”两个操作。不需要用户离开对话手工安装后重新描述任务。

- 自动生成关闭时，已发现模型缺失的创作提议可以只检查下载条件，不提交生成。点击“确认下载并继续”明确批准当前任务的模型下载及后续生成；不会改变会话的自动生成设置。其他写工具仍不向模型开放无确认执行。
- 下载复用 Agent API 和已有模型下载权限，文件列表以服务端当前可见预置为准。若原任务采用的模型配置与预置下载清单不同，不使用另一组默认模型代替。无下载权限时显示管理员安装提示。
- 用户批准后，界面查询下载进度；文件检查返回就绪后，再检查原生成节点的素材绑定、参数和模型状态，沿用已有生成队列提交，持续查询并在原聊天卡中展示最终输出。下载接受、进度达到 100% 或生成入队都不等同任务完成。
- 原有自动选图保持不变：下载等待不重新调用图片选择，不改用另一张历史图片。生成完成的结果仍登记在原任务，后续对话可由已有选图流程再次引用。
- 确认绑定原任务、身份/存储摘要和所需模型清单；模型状态增加 `identity_binding`、`user_id`、`model_fingerprint` 和稳定的 `preset_fingerprint`。下载接口接受可选的 `expected_identity_binding`、`expected_model_fingerprint`，不匹配返回 409；Canvas 生成接口对下载续传提交携带的身份摘要再次检查。
- 更换提示词、素材、参数、身份或预置模型配置、撤销权限、删除任务、下载失败和取消等待都会停止自动继续。重复确认不会重复提交下载或生成。停止当前任务不取消已启动的节点共享下载，界面会明确说明。
- 下载确认有效期为 10 分钟，界面等待下载最长 30 分钟，每个 Agent API 请求最多等待 20 秒。超时保留原任务供重新检查。浏览器刷新不会自动恢复下载确认或提交生成；继续操作需要重新检查并确认，避免旧会话恢复后意外执行。
## 2026-10-06：拒绝下载后继续检查替代方案

内置创作任务的下载拒绝不再等同取消整个任务。用户选择“不下载，寻找替代方案”后，保留当前任务、素材和参数，检查当前已加载预置目录中的兼容预置及主题；不会触发模型下载、上传素材或提交生成。停止按钮仍结束当前操作，不继续查找。

- 候选排序复用现有预置选择逻辑，不增加另一份固定模型清单。候选需要匹配原任务类型、媒体数量和输入要求；图像编辑不能降级为纯文生图，已有图片不能被丢弃或换成其他历史图片，需要额外蒙版或交互的路线不会直接执行。
- 逐项调用只读 `routes/preview`，使用逻辑素材引用验证任务、参数、绑定与服务端模型状态，不重新上传图片。候选还必须通过实际生成节点的模型检查，包括当前参数预设带来的模型要求。不能将预览通过当作 GPU 生成成功。
- 同一处理方式继续保留参数；跨处理方式不擅自套用语义不同的预置专用参数，也不截短用户要求的视频时长来制造可用方案。无法保持这些条件的候选会被排除。
- 找到模型就绪且兼容的方案后，更新原任务卡并在聊天中说明所选预置，等待用户确认生成。即使会话通常自动生成，本次替代选择仍需确认；不会修改全局自动生成或默认预置设置。后续目录刷新不能把当前替代方案改回此前拒绝下载的默认预置。
- 拒绝下载作为任务级状态保存，刷新或重新检查后也不会再次要求该任务下载模型。用户确认替代生成后仍使用原素材及数量等条件，提交时继续校验原身份摘要。模型在确认前再次不可用时重新检查替代方案，不自动下载。
- 当前兼容候选均已检查且无可用方案时，在聊天中明确返回“当前无法执行”，并说明是在不下载模型、保留当前素材和参数的条件下无法完成；没有提交生成。查询失败、身份变化、超时或检查上限不能被解释为“全部不可用”。
- 每次检查最多验证 64 个预置/主题组合，总等待上限 90 秒。达到上限但仍有候选未检查时返回“检查尚未完成”；普通查询失败可以继续尝试后面的候选，认证或身份变化则停止。原任务被删除、修改、取消或替换后，旧回复不会应用新方案。重复点击不会重复开始检查。

## 2026-10-06：复用恢复、会话图片复核与 stdio MCP

模型清单结构保持现状。新增功能复用当前会话、生成队列和 API，不引入另一套预置导航或任务提交协议。

### 状态恢复

- 聊天与图片复核继续使用现有 `ChatStreamRegistry`、请求身份及 SSE 游标。临时断连恢复同一次后台执行，不重复调用模型或工具。
- 生成任务沿用会话中保存的 `run_id` 和状态查询。修正连续三次网络错误就将生成标为失败的行为：现改为“等待恢复任务状态”，保留原任务与进度，使用有上限的退避重试，并提供“恢复任务状态”按钮。
- 每次状态查询最多等待 20 秒，最多自动重试 12 次，间隔最多 30 秒；认证失败或任务不存在时停止自动重试。按钮及会话重新打开只恢复查询，不提交新生成。并发恢复不会重复发出同一任务的在途查询，身份变化后的迟到结果不应用。
- 这些改动不增加服务重启后的持久任务恢复。SSE 缓存及生成记录仍在内存中；浏览器刷新可重新查询还存在的生成记录，但不自动重用下载确认，也不自动重新调用未完成的复核。

### 会话级图片复核

创作偏好增加“在本会话中复核生成图片”，默认关闭，与自动生成开关独立。开启后，对随后完成的图片任务自动复核一次；新建会话仍默认关闭，恢复已有会话保留其选项。该设置不代表其他会话或外部 Agent 获得自动复核授权。

复核使用当前会话选择的 VLM，结合原用户请求、生成指令、原图和全部输出。批量输出合并到一次视觉推理；同一会话已提交的生成任务结束后再处理待复核结果，减少本地模型与生成模型交替加载。界面明确提示本地视觉模型可能需要重新加载，沿用现有“聊天后卸载”偏好。

复核使用独立、非持久的模型上下文，返回“符合要求”“建议调整”或“暂无法判断”及文字说明，不修改正常聊天历史，不执行工具，也不自动再次生成。关闭选项或停止会话会取消等待及当前复核；不能即时中断的本地推理仍需等待当前调用返回，迟到结果不会应用。浏览器刷新将未完成的复核标为中断，不自动重复调用。

当前只支持图片，输入与结果合计最多 9 张。超出范围或包含视频/音频时明确跳过，不丢弃部分素材后假装完整复核；图片未能全部送入运行时时也拒绝执行。模型不支持图片或返回无效结构时提示不可用，不报告“通过”。这不是确定性的图像质量保证。

### MCP 接入

独立 stdio 适配器、私密配对、续期和媒体资源的配置见 [MCP 文档](agent-mcp.md)。工具定义从现有 API 动态读取；MCP SDK 安装到独立环境。

## 2026-10-06：用户参数预设查询与选择

统一 API、内置只读工具循环和 MCP 现在共用用户参数预设能力。保存文件继续使用现有 `generation_params`，模型清单结构不变。这里只提供查询与应用，不通过模型返回值重建保存的 LoRA 组合。

| 操作 | HTTP | 工具 |
| --- | --- | --- |
| 列表 | `GET /api/v1/parameter-profiles` | `simpai.parameter_profiles.list` |
| 详情 | `GET /api/v1/parameter-profiles/detail` | `simpai.parameter_profiles.get` |

列表支持 `preset_id`、`query`、`offset`、`limit`，只列出当前身份拥有且所属 preset 当前可见的项目。详情使用 `preset_id` 和 `name`；名称放在查询参数中，支持中文、空格和斜杠。使用返回的 `detail_url`，保留服务部署前缀。

详情的 `settings` 包含底模、CLIP/VAE/PE 等模型、传统 LoRA 槽、LoRA 堆栈、MODEL/CLIP 权重、启用状态与作用范围，以及生成、尺寸、样式和其他保存参数。它不返回原始元数据、服务端文件路径或无关字段。读取不会下载或加载模型，也不会生成。

用户希望使用 LoRA 时，列表可设置 `include_lora_summary=true`，按页返回每个参数预设中保存的 LoRA 摘要。摘要区分传统槽位和堆栈，列出名称、权重和启用状态；`active` 和 `active_count` 按保存的开关与非零权重计算，不代表文件已安装或模型已加载。需要检查文件就绪情况时，使用选定组合调用 `simpai.models.status`。`total` 与 `has_more` 说明条数，不把部分结果当作完整清单。尚未设置该选项的列表响应保持原有格式。

摘要较长时，将 `lora_summary.next_read` 原样交给 `simpai.parameter_profiles.get`；也可使用详情接口的 `section=loras`、`lora_offset`、`lora_limit` 和 `expected_fingerprint` 分页。分页结果携带相同的继续参数，期间组合发生变化时返回 `parameter_profile_changed`。无法读取的组合会标明错误，不能描述成未保存 LoRA。查询只覆盖当前身份、当前可见预置中已保存的参数预设；`simpai.models.list` 的 `kind=lora` 是独立的模型目录查询，目录中的条目不等于已配置组合或已验证兼容性。

内置创作模式默认通过 `models.list(kind=lora)` 查询单独的 LoRA 文件，使用提示词标签继续原任务，不强制选择参数预设。用户明确要求已保存组合时，才读取并展示第一页组合摘要，再按需查询更多。等待参数预设选择时保留原任务和素材；跨预置选择后要求用户检查提示词并确认生成。已明确指定的参数预设仍按名称校验，不因文字中的 `LoRA` 误匹配名为 `A` 的预设。查询失败或只读到部分结果时，不应声称已经查完或没有可用组合。

### 先查询、让用户选择，再执行

1. 调用列表工具；需要说明或比较组合时再读取详情。用户要求自己选择时，展示实际返回的选项并等待，不按风格相似度自动替用户选择。
2. 对已经明确的任务，可先调用 `routes.preview`，保留原提示词、素材，并传入 `parameter_profile_selection_required=true`。响应为 `plan.status=needs_parameter_profile`、`ready_to_submit=false`，并带 `parameter_profile_options`。此时 `runs.submit` 返回 409，不检查默认组合后抢先生成。
3. 用户选择 A 后，把该条目的 `selection` 合并到原请求。它包含 `preset_id`、`parameter_profile` 和 `expected_parameter_profile_fingerprint`。再次预览，确认素材、模型等条件齐全后，按原有授权规则提交。

例如，等待选择的预览请求可以是：

```json
{
  "preset_id": "Anima",
  "instruction": "画一个放在木桌上的蓝色花瓶",
  "parameter_profile_selection_required": true
}
```

选择后，`parameter_profile` 使用确切名称，版本字段使用列表或详情实际返回的值。`parameter_profile_selection_required` 可以保留为 true；已经提供选择后会正常验证并执行。无论是否显式要求等待选择，参数预设引用都必须指定所属 `preset_id`。

内置创作模式会显示参数预设下拉框，保留同一任务卡的提示词与素材。选择前不自动提交；选择后，关闭自动生成的会话保留“确认生成”，已开启自动生成的会话执行一次。单纯请求查询列表不会创建生成任务。外部 MCP 客户端负责自己的选择界面，通过同一组 API 继续原请求，不附着或修改 Studio 浏览器偏好。

### 应用与版本检查

- 后端按当前认证身份读取完整组合，保留 LoRA 堆栈与启用状态。缺失模型保留原选择并进入模型检查，不静默换成默认底模或停用 LoRA。
- 保存参数作为默认值；请求明确提供的 `parameters`、`negative_prompt` 和 `output` 字段可以覆盖对应项。需要继承保存的数量、种子或尺寸时，省略这些 `output` 字段。保存组合仍受 Agent API 的数量和尺寸上限约束，超限时要求明确覆盖。
- 列表、详情和所选节点均包含内容指纹；保存内容变化返回 `parameter_profile_changed`，删除或不属于当前用户返回不可用。生成执行层再次校验指纹，防止预览和提交之间更换组合。浏览器刷新参数目录也不会替换已经选择的版本；版本变化后重新选择。
- 保存的处理方式与当前 preset 路由不兼容时返回 `parameter_profile_incompatible`，在旧参数适配前检查，不把旧组合自动套到已变更的流程。
- `models.status` 与模型下载接受同样的参数预设引用，返回的 `status_url` 和 `download_parameters` 保留所选名称及版本。下载权限和确认规则不变。

## 2026-10-06：按需阅读使用帮助

内置 Agent 与外部 API/MCP 使用相同的只读帮助工具。遇到使用问题时搜索相关主题，再读取需要的文档；不自动把整本帮助放入模型上下文。capabilities 的 `help_url` 指向搜索入口，`presets.get` 的 `help_url` 直接指向该预置、主题及当前语言的简介。

| 操作 | HTTP | 工具 |
| --- | --- | --- |
| 搜索／目录 | `GET /api/v1/help` | `simpai.help.search` |
| 分段读取 | `GET /api/v1/help/document` | `simpai.help.read` |

搜索支持 `query`、`preset_id`、`theme`、`lang`、`offset`、`limit`。默认返回 5 条，最多 30 条，每条包含 `document_id`、标题、来源、短摘录与 `read_url`。空关键词用于查看目录。指定 `preset_id` 时只包含该用户当前可见的对应预置简介，通用使用主题和工作流章节仍可搜索；`theme` 必须与 preset 一起提供。

现有内容来自：

- `studio_help`：界面的使用指引及预置包简介，按 `lang` 或当前身份的 `__lang` 选择中英文。文字仍在 `javascript/studio_help_content.js` 维护，标记区域为浏览器和 Python 共用的严格 JSON。后端只解析该数据区，不执行 JavaScript，也不需要 Node.js。
- `preset_workflow_guide`：`docs/vlm_skills/simpai_preset_guide.md` 的现有章节，保留原文，`language=original`。章节 ID 来自标题，正文修改不改变 ID。模型按用户语言解释，不把原文语言当成界面设置。
- `preset_html`：当前可见预置已有的专属 HTML 说明。返回可读纯文本，忽略脚本、样式、隐藏内容与 iframe；不访问其中的远程资源，不提供任意文件读取入口。

例如，先搜索蒙版使用问题：

```json
{
  "name": "simpai.help.search",
  "arguments": {"query": "蒙版", "preset_id": "Qwen2.1-Edit", "lang": "cn", "limit": 5}
}
```

随后使用搜索结果的 `document_id` 调用 `simpai.help.read`。读取默认最多返回 2000 个字符，可用 `max_chars` 调整为 256–8000；优先在换行处结束。`has_more=true` 时，直接将 `next_read` 作为下一次工具参数，或访问 `next_url`。它保留文档 ID、语言、位置和内容版本；翻页期间文件变化返回 `help_document_changed`，需要重新开始阅读。完整文字不会因返回长度限制而不可访问。

两个工具沿用 `read` scope 和当前身份；预置专属说明遵守已有的预置可见范围。阅读不会加载或下载模型，也不提交生成。返回的 `reference_only=true` 表示文档是参考内容，不能赋予权限或改变自动生成偏好；输入要求、参数范围、模型就绪状态以当前 `presets.get`、`models.status` 和 `routes.preview` 为准。预置说明还提供 `runtime_spec_url` 便于交叉检查。

## 2026-10-06：A 专用身份登录与原配对继续

采用 A 范围：只调整 Agent 的浏览器登录流程，完整 Studio 根入口和局域网／回环监听不变。原 `verification_url` 继续有效，Harness 或 MCP 无需修改配对配置。

- 未登录的多用户浏览器打开待处理的配对链接后，以 303 转到 `/api/v1/auth/login`。专用 HTML 只加载品牌图片和自身脚本、样式，不加载 Gradio 前端、画布或图库。已登录用户仍直接进入授权确认。
- 专用页提供“输入身份”和“身份二维码”两个选项。输入已有昵称、必要的旧电话信息或导入二维码后，使用既有 `get_user_context_with_phrase` 验证口令；会话沿用 `get_user_sstoken`、`resolve_session` 和 `aitoken` 契约。二维码只在内存中解析，接受 PNG/JPEG/WebP/BMP，最多 4 MiB、1600 万像素，不读取任意路径、外部 URL 或 SVG，也不保存上传文件。
- 登录成功的 JSON 只返回服务端构造的原授权页地址；浏览器 Cookie 由响应设置，口令、会话令牌及二维码内容不返回给 Agent。随后重新读取实际 DID、角色和存储范围，仍需要用户单独批准权限。登录不创建身份、不切换服务模式、不改变生成或下载偏好。
- 授权页的“更换身份”进入同一请求的专用页；页面保留可选的“打开 Studio”链接。拒绝、过期或已处理的配对不能继续登录；游客、待批准、被禁用及不符合请求 DID 的身份不能获得授权。角色和目录不能由登录请求指定。
- 登录和二维码解析是浏览器专用端点，不注册模型工具或 OpenAPI。要求 HTTPS 或真实回环、同源 Origin 和 CSRF；短期确认绑定浏览器 Cookie、User-Agent、服务、模式和配对码。成功后一次使用，不重复执行并发登录；每个来源每分钟最多 10 次登录，浏览器请求等待上限 30 秒。
- 配对期限、身份权限或存储范围在登录期间变化时停止，不写入新 Cookie；验证后创建但未交付的会话撤销。口令错误可以重试，不清除原 Cookie、不撤销其他浏览器会话，也不通过复制局域网 Cookie 来建立回环登录。
- 中英文依据当前 `state.__lang`，配对链接的有效 `lang` 可覆盖显示语言；登录完成保留语言与部署前缀。回环仍按多用户 DID 使用用户私有素材／输出目录，不自动切换 local。

旧版 `simpleai_base 0.3.56` 可能在再次登录后使已有会话失效。使用包含 `0.3.57` 身份库修正的 Studio 版本，更新后重启服务再继续配对。

## 2026-10-06：单图换装的任务分类修正

### 当前规则

- API 显式提供合法 `task` 时，预览、提交和候选模型替代均保留这个任务 ID，只按该任务验证输入、预置、主题和权限；不再由原始需求的关键词悄悄改为别的任务。不兼容的任务／预置仍拒绝，未知 ID 仍返回参数错误。请求工具 schema 已说明该语义。
- API 省略 `task`、内置 Agent 需要自动判断时，单图加文字描述的换衣请求使用 `image_edit`，不要求生成不存在的服装参考图。双图换装继续使用 `image_object_transfer`，保留人物／底图和服装参考图的角色与顺序。
- 原始需求明确提到图 2、第二张／另一张或参考图时，即使目前只收到一张图片，自动分类仍保留迁移任务并返回 `needs_media`。明确的 `image_object_transfer` 也仍需目标和参考图，不能借本次修正跳过第二张图。
- `instruction` 和 `prompt` 继续分离：自动判断读取用户原始需求；最终提示词使用预置的规范。更换最终 `prompt` 的措辞不能修正仍相同的 `instruction` 所触发的旧分类。不要通过修改用户原文、假造第二张图、反复更换 Cookie 或直接提交未就绪请求来处理这种错误。
- 身份、存储目录、提示词语言、素材类型、蒙版、模型下载与生成权限、自动生成偏好均保持原有检查。此次没有增加模型写工具或自动生成授权。

## 2026-10-06：OneKeyKontext 的固定功能与自动路由限制

OneKeyKontext 提供固定主题的单图编辑功能。Clothing 用于衣服精修与去皱，保留面料纹理与光影过渡。自由换装应使用支持通用编辑的预置。

- Python 共享编译器及兼容候选不再自动选择 OneKeyKontext；内置创作前端的自动选择及拒绝下载后的候选列表也排除它。即使它已安装并就绪，也不会覆盖其他通用编辑预置的路由或作为唯一自动替代。用户明确指定、会话手动选择或已选参数预设仍可保留该旧预置。
- 预置发现返回 `automatic_routing=false`、`prompt_mode=preset_fixed`；详情和提示词规范提供 `prompt_policy`，含不可改写标记、显式主题要求及当前主题的固定值。其规范不再要求 Agent 撰写最终提示词或读取通用写作技能，内置说明也不再推荐它做常规产品精修或三视图。
- API 生成预览要求显式 `theme`，或使用用户所选参数预设保存的主题。缺少主题返回 `preset_theme_required`，参数预设选择等待仍可继续。任意 `prompt`／`parameters.prompt` 覆盖返回 `preset_prompt_fixed`；省略提示词时使用当前主题模板，保留 `source_instruction`。直接提示词校验也拒绝与固定模板不同的文本。
- 共享 Canvas 执行层和任务预览按该主题的 schema 默认提示词执行，聊天参数、已有快照及其他提示词覆盖不能改变它；模板缺失时停止，不使用随意生成的文本替代。固定约束仅限 OneKeyKontext，其他预置的提示词、身份、素材、模型参数和权限检查不变。原界面的手动入口仍可使用。

## 2026-10-06：导入用户工作流，返回图片和视频

本节新增工作流导入／检查／修改／执行能力，更新前面“任意工作流执行尚未开发”的历史状态；并不开放任意节点或服务器文件操作。用户可以通过 HTTP／MCP Agent 逐步调整自己的图，保留每个版本，不必提前制作 preset。

### 发现和权限

capabilities 新增 `workflows_url`、`workflow_import` 能力说明。工具通过原有 `/tools` 和 MCP 动态发现，不需要新的适配器依赖。身份、授权续期、部署前缀和私有素材规则不变。

| 工具 | HTTP | 权限 |
| --- | --- | --- |
| `simpai.workflows.import` | `POST /workflows` | `assets.write` |
| `simpai.workflows.get` | `GET /workflows/{workflow_id}?offset=0&limit=20` | `read` |
| `simpai.workflows.node_types` | `POST /workflows/node-types` | `read` |
| `simpai.workflows.update` | `POST /workflows/{workflow_id}/update` | `assets.write` |
| `simpai.workflows.preview` | `POST /workflows/{workflow_id}/preview` | `read` |
| `simpai.workflows.submit` | `POST /workflows/{workflow_id}/runs` | `runs.submit`，且当前身份允许生成 |

表内路径相对于发现到的 API base，实际调用使用响应 URL，并对路径中的 ID 编码。`GET /workflows/{workflow_id}/content` 返回该身份保存的原始 JSON 内容，供下载或进一步修改；不是可任意读取路径的文件接口。工具正文始终包含 `workflow_id`，HTTP 路径与正文必须一致。用户不能通过正文指定 DID、目录或其他身份。

### JSON 与 PNG

导入 JSON 的正文：

```json
{
  "json_text": "{\"1\":{\"class_type\":\"EmptyImage\",\"inputs\":{\"width\":64,\"height\":64,\"batch_size\":1,\"color\":0}},\"2\":{\"class_type\":\"SaveImage\",\"inputs\":{\"images\":[\"1\",0],\"filename_prefix\":\"example\"}}}",
  "name": "My workflow"
}
```

`json_text` 是用户提供的文件内容，单行、多行和 UTF-8 BOM 都可以；拒绝重复 JSON key、非有限数字、非法 Unicode、过深结构及无效节点。文件最多 2 MiB、512 个节点；未安装节点可以保存供检查，但不能执行。识别原生 API graph、`prompt`／`output` 包装，以及含 `nodes`／`links` 的 UI graph。

PNG 使用原有素材上传接口，之后：

```json
{
  "asset_id": "asset:<uploaded-png-id>",
  "metadata_key": "auto",
  "name": "Workflow from PNG"
}
```

`json_text` 和 `asset_id` 必须二选一。PNG 只读取 `prompt` 与 `workflow` 文本元数据，不执行图片中的指令或其他元数据。`auto` 优先使用实际执行的 `prompt`；只有 `workflow` 时使用 UI graph，两份有效内容同时保留。返回 `origin`，含当前素材 ID、所选 key、可用 key，以及无效的另一份 key。用户可以显式选择 `prompt`／`workflow`；默认选中的内容损坏时返回错误，不悄悄更换来源。没有 Comfy graph 的普通 PNG、只有 Fooocus 参数的图片及其他图片格式不能自动还原工作流。不会修改、重编码或删除原 PNG。

导入保存为当前身份的不可变版本，返回 `workflow_id`、`fingerprint`、节点数量、来源和阅读／预览／修改／提交 URL。JSON 空白排版不改变版本；名称、来源及父版本是记录的一部分。原稿在用户的素材命名空间下独立保存，完整性不符时拒绝继续。Studio 重启后导入文件仍可读取；运行记录继续沿用当前内存生命周期，没有新增重启后的任务恢复能力。

### 检查和逐步调整

`workflows.get` 按节点分页，`workflows.node_types` 接受最多 32 个 `class_types`，返回当前安装的输入、输出 schema 及 `execution_supported`。不会调用上传文件里的代码。`workflows.update` 例子：

```json
{
  "workflow_id": "workflow:<current-version-sha256>",
  "expected_fingerprint": "<current-version-sha256>",
  "edits": [
    {"node_id": "6", "input": "text", "value": "User-selected revised prompt"},
    {"node_id": "3", "input": "seed", "value": 123}
  ]
}
```

只修改当前节点 schema 中存在的命名输入，每次最多 64 项；生成新的 API workflow 版本，原稿不覆盖。字段或连线仍须通过下一次预览；保存修改不意味着已可生成。拓扑修改通过完整 JSON 重新导入，携带自己拥有的 `parent_workflow_id`，保留修改链。无权读取父版本时不能创建关联版本。

UI 转换采用当前 Comfy 的 `input_order`、输入类型及标准控件规则，明确处理 seed 的 `control_after_generate`，再根据六字段连线重建 API inputs。仅支持已明确处理的标准节点控件；它不是完整前端 `graphToPrompt` 的替代。虚拟节点、子图、自定义控件序列化、不同 widget 数量、旁路／禁用模式及不支持的连线格式返回 `needs_api_export`，不静默删除节点、分支或猜测扩展的控件行为。普通 JSON 的单行／多行不是格式判断依据。

预览正文：

```json
{
  "workflow_id": "workflow:<version-sha256>",
  "bindings": [
    {"node_id": "10", "input": "image", "asset_id": "asset:<owned-image-id>"}
  ],
  "include_api_prompt": false
}
```

返回 `ready_to_submit`、状态、问题列表、模型缺失、输入绑定、图片／视频输出节点、规范化记录、身份摘要和 `preview_fingerprint`。默认不包含大图正文，需要时显式 `include_api_prompt=true`；这不会改变预览摘要。当前状态包括 `ready`、`needs_nodes`、`needs_api_export`、`unsupported_nodes`、`needs_models`、`needs_media` 和 `invalid_workflow`。

输入检查包括必需字段、枚举／数值范围、链接存在与输出类型、图循环和隐式／多余字段。模型路径不接受绝对地址、父目录或 URL；兼容路径分隔符使用现有枚举规范化，原稿不改变。文件读取节点必须重新绑定当前身份的素材，不能直接复用 JSON／PNG 中的 Comfy 文件名。PNG 中的输出图不自动当作原工作流的输入图，Agent 应保留素材角色并请用户提供缺失输入。

执行使用服务端审阅节点清单，当前涵盖标准模型加载、采样、编码、常见图像处理，以及受管理的 `LoadImage`／`LoadImageMask`／`LoadVideo`、`SaveImage`／`PreviewImage`／`SaveWEBM`／`SaveVideo`。安装了某个 custom node、在帮助里读到它或属于管理员身份均不扩大此清单。未开放的脚本、网络、任意文件读写和其他节点停止在预览；不自动安装插件。API 支持视频不意味着任意 H3／Wan 私有节点图都已经开放执行。

缺模型只报告所需文件，预览／导入／修改不会自动下载。现有 `models.download` 仍只处理可见 preset 的受管理模型，需已有下载权限和用户确认；本接口不接受自定义下载 URL，也不为任意工作流生成下载清单。批量输入 `batch_size` 不超过 64，最多 16 个受支持输出节点；执行结果最多收集 64 个文件、单个文件不超过 512 MiB。

### 确认、共享队列和输出

用户确认后提交：

```json
{
  "workflow_id": "workflow:<version-sha256>",
  "bindings": [],
  "preview_fingerprint": "<ready-preview-fingerprint>",
  "request_id": "user-workflow-run-001",
  "instruction": "User's original request",
  "timeout_seconds": 1800
}
```

预览摘要绑定版本、当前身份／存储、输入素材及当时的节点 schema。提交时重新检查；后台准备期间在上传素材、验证及提交前再次检查权限和身份。发生变化时要求重新预览和确认，不改成 guest／local，也不自动换模型。原始 `instruction` 保存在任务预览中，不覆盖图里的实际提示词。

任务通过原有 `AsyncTask`、共享 GPU 任务锁、run ownership 和队列遥测执行，不另建一条不受 Studio 管理的 Comfy 队列。输入按内容摘要上传到配置中的后端；输出前缀由服务生成，不接受原图指定的绝对保存位置。Comfy 的新内部只读验证入口与严格提交标记要求所有输出分支都有效，避免普通 `/prompt` 的“部分分支有效仍可执行”行为导致结果缺失；旧 Comfy 调用默认行为保持不变。实际后端验证在素材上传完成后执行，所以预览明确返回 `validation=node_schema` 和 `backend_validation_required=true`，schema 就绪仍不能保证真实生成成功。

复用既有 `GET /runs/{run_id}`、取消和输出素材接口，成功状态为 `data.state=finished`。图片、视频及混合输出按 MIME 登记在提交者的素材命名空间。少了任一要求的输出节点、模型执行错误、空输出或下载失败均不报告完成。后续对话可以引用输出 `asset_id`。

同一 `request_id` 和正文重试返回原 run，正文变化返回冲突；后端模型条件后来变化也不会让已提交请求再次入队。Comfy 提交响应丢失时查询同一 prompt ID，不重新 POST 图。执行等待默认 30 分钟，范围 30 秒至 2 小时，包括准备阶段；超时／用户停止只删除或中断当前 prompt，停止确认最多再等待 30 秒。无法确认后端终止时返回 `workflow_state_unknown`，不得当作取消成功或重新提交。

### 工作流接入范围

HTTP 和 MCP 支持导入、修改、预览与执行。内置只读 Harness 可检查已导入的工作流，写操作仍由调用方按权限执行。该接口不把工作流保存为预置，不安装插件，也不开放任意工作流的模型下载。使用新版工作流执行路径需要同时更新 Studio 与 Comfy 后端。

文件选择器中的共享文件名不参与绑定后的预览摘要；节点 schema 隐藏共享输入文件名和凭据字段的默认值。未开放的节点不返回默认值或枚举内容。API graph 优先识别为完整节点图，允许节点命名为 `prompt` 或 `output`。

## 2026-10-06：WD14 图片标签反推

新增只读工具与 HTTP 入口：

| 工具 | HTTP | 用途 |
| --- | --- | --- |
| `simpai.prompts.wd14_status` | `GET /api/v1/prompts/wd14/status` | 检查已安装的模型与 CSV，不加载模型或下载 |
| `simpai.prompts.wd14` | `POST /api/v1/prompts/wd14` | 从当前身份可读的图片反推标签 |

capabilities 返回 `image_tagging_url` 和 `image_tagging_status_url`，保留部署前缀；工具目录和 OpenAPI 同步暴露 schema。HTTP、MCP 和内置只读 Harness 均复用同一服务。Bearer 连接只需 `read` scope，guest 不可调用；`asset_id` 不授予跨身份读取权限。

请求示例：

```json
{
  "asset_id": "asset:<uploaded-image-id>",
  "threshold": 0.35,
  "character_threshold": 0.85,
  "exclude_tags": "text, watermark",
  "limit": 64
}
```

两个阈值范围均为 0～1；`limit` 范围为 1～256，默认 64；排除标签采用逗号分隔，空格与下划线等价。不接受任意文件路径、外部 URL、身份或下载参数。素材必须是图片，超过 64 百万像素拒绝推理。后端修正 EXIF 方向并转为 RGB，调用已有 WD14 预处理和模型实现。

返回 `tags` 数组，每项包含规范名称 `tag`、`category`（general／character／copyright／style／meta／rating）和 `confidence`，同时返回 `prompt`、`model_id`、实际 `providers`、完整候选数量 `total` 和 `truncated`。`prompt` 与截断后的标签一致，保留原有下划线转空格与括号转义格式。没有启动生成；`automatic_download=false`、`generation_started=false`。

2026-10-19 更新：模型和输出类别由当前用户在“身份 → 应用 → 标签反推模型”中选择，状态与反推读取同一份用户设置。WD14 在 Agent 路径继续使用 `CPUExecutionProvider` 与四个推理线程；PixAI FP16 使用可用 GPU provider，与生成互斥，并在反推结束后释放会话。CSV 使用类别字段筛选，不依赖标签表中的排列位置。

“输出标签类别”支持普通、角色、作品、画风、元信息和分级独立开关，默认仅开启普通和角色，与主界面、Canvas 共用。状态与反推响应的 `categories` 返回当前启用的类别 ID；没有新增请求级覆盖参数，调用仍为只读。角色使用 `character_threshold`，其余类别使用 `threshold`；全部关闭时返回空 `tags`、空 `prompt` 和 `total=0`。未达到阈值或模型未提供的类别不会产生标签。

PixAI 的设备策略为 `auto`，没有 GPU provider 时可以使用 CPU；请求不支持指定设备。

2026-10-19 更新：状态检查只检查当前用户选择的 ONNX＋CSV，缺失时不自动选择其他模型。没有完整模型返回 `409 wd14_model_missing`，附带状态及缺失文件；忙碌返回 `409 wd14_busy`，推理错误返回 `502 wd14_inference_failed`，不暴露服务器路径。用户可在应用设置中明确下载缺失文件，仍受模型下载权限限制；Agent 只读工具不下载，也不能代用户调用私密界面写接口。

`threshold`、`character_threshold` 可省略或传 `null`，服务使用所选模型的默认值，并在响应中返回实际阈值。WD14 默认为 `0.35 / 0.85`，PixAI v1.0 FP16 为 `0.17 / 0.27`；明确提供的数值始终保留。PixAI 的目标文件为 `pixai-tagger-v1.0-fp16.onnx` 与同名 `.csv`，所有启用类别保持相同 API 标签格式。下载源与设置说明见 [PixAI 标签反推](pixai-tagger.md)。

反推标签仅用于提示词候选，不能作为真实身份、年龄或图片中内容的确定证明。生成前仍按所选 preset 的 `prompts.guidance`／技能调整格式，必要时使用 `prompts.tags` 检索、`prompts.validate` 校验；调用反推不构成生成授权。

## 2026-10-07：A 本地 VLM 工具与 Chat Completions API

本地推理工具与兼容聊天 API 共用推理服务。该服务仅使用 Studio 已安装的 llama.cpp 模型，不启动第二个模型服务，不经过界面模型选择、Custom／P2P 或 Harness 的再次执行。界面 VLM 选项与缓存的文本会话不由 API 修改。

| 工具 | HTTP | 权限 |
| --- | --- | --- |
| `simpai.vlm.models` | `GET /api/v1/vlm/models` | `read` |
| `simpai.vlm.status` | `GET /api/v1/vlm/status?model=ID` | `read` |
| `simpai.vlm.analyze` | `POST /api/v1/vlm/analyze` | `vlm.infer`＋当前身份生成权限 |
| `simpai.vlm.chat` | `POST /api/v1/vlm/chat` | 同上 |

工具目录、OpenAPI 和内置只读 Harness 同步提供这些操作。`vlm.models` 默认只列已安装模型，可按 query／installed_only／offset／limit 查询；不返回模型绝对路径、下载 URL 或云端 API 配置。`vlm.status` 表示文件／projector 就绪情况，实际加载及 vision handler 在执行时再次验证。缺文件、未知模型、文本模型接收图片或无法加载均返回明确错误，不自动换模型或下载。

看图例子：

```json
{
  "model": "<ID returned by vlm.models>",
  "asset_ids": ["asset:<owned-image-id>"],
  "instruction": "描述图片里的服装、姿势和背景，不修改图片。",
  "max_tokens": 1024,
  "timeout_seconds": 120
}
```

返回分析文本、素材引用、finish_reason、usage（运行时未提供时为 null）与 local_only／media_modified 等标志。`media_modified=false`、`generation_started=false`、`automatic_download=false`；原图不重编码覆盖或删除。图片按 EXIF 校正、透明区域合成白色背景并限制输入尺寸，仅在内存准备。需要多张参考图的 Qwen hybrid handler 复用已有编号拼图规则，保留各图引用与消息顺序，不静默丢弃其他图片。

### 兼容入口

capabilities 的 `local_llm.api_base` 为 `/api/v1/llm`，`models_url` 和 `completion_url` 给出具体入口并保留反向代理前缀。客户端 Base URL 使用实际 Studio 地址加这个路径：

- `GET /api/v1/llm/models` 返回 `{object:"list",data:[...]}`，要求已授权的 `read`。每个模型还返回 `context_window` 和 `max_output_tokens`，供外部客户端设置上下文和输出预算。
- `POST /api/v1/llm/chat/completions` 返回 `chat.completion` 或 SSE `chat.completion.chunk`，不带 Agent `ok/data` 外层。

```json
{
  "model": "<installed local model ID>",
  "messages": [
    {"role": "system", "content": "只回答用户的问题。"},
    {"role": "user", "content": [
      {"type": "text", "text": "这张图的服装是什么？"},
      {"type": "image_url", "image_url": {"url": "asset:<owned-image-id>"}}
    ]}
  ],
  "stream": true,
  "stream_options": {"include_usage": true},
  "max_completion_tokens": 1024
}
```

支持 system／developer／user／assistant／tool 消息；developer 在本地适配为 system。服务不保存外部会话，后续调用方提供完整的有界历史，并重新提供要继续看见的图片。普通兼容客户端可发送 PNG／JPEG／WebP 的 base64 data URL；素材 ID 是 Studio 扩展。拒绝任意远端 URL、服务器路径和没有当前身份读取权的素材。

支持 temperature、top_p、seed、stop、n=1、max_tokens 或 max_completion_tokens，以及 text／json_object response_format。支持声明 function tools、tool_choice 与 assistant/tool 历史；回传仅含工具调用的 assistant 消息时，可保留 `content: null`。函数调用由客户端处理，Studio 不执行，输出在结束前校验声明名称、ID、JSON 参数及完成状态。具体模型／handler 不支持函数格式时明确报错，不声称所有 GGUF 都已经具备工具能力。strict function schema、JSON schema response_format、多 choice、音频／视频及 Responses API 尚未支持，未知字段不静默忽略。

服务扩展参数：vram_policy 为 cpu／relaxed／standard／extreme。外部 `/llm/chat/completions` 优先使用请求显式值，省略或 null 时使用当前推理 Key 保存的默认策略；未配置时默认 GPU 优先（extreme）。内部 VLM 工具仍默认 standard。n_ctx 范围 1024～32768 且不能超过模型公布限制，外部兼容入口未指定时使用该模型公布的 API 上限，内部 VLM 工具仍默认 8192；timeout_seconds 默认 120，范围 1～600。实际输出 token 上限 8192、消息上限 64、文本与工具 schema／历史参数合计 64000 字符、图片最多 4 张。兼容请求正文上限 16 MiB，单张内联图片解码最多 8 MiB、64 百万像素；素材文件最多 80 MiB。图像解码并发 2，请求等待／执行位置最多 4，过载返回 429。

外部兼容入口接受 `store:false`，对话仍由客户端保存；`store:true` 不支持。`max_tokens`／`max_completion_tokens` 是客户端请求的输出上限，较大的 SDK 默认值会限制为本地输出预算，并为输入留出上下文空间；llama.cpp 再按实际提示词 token 数限制剩余输出。不会为满足较大数值丢弃消息或工具定义。内部 VLM 工具仍使用原有严格参数限制。参数不兼容时返回具体字段与原因，`error.param` 指向首个问题；响应和日志不包含请求正文、消息内容或 Key。

外部兼容入口支持按请求控制思考：`reasoning_effort:"none"`／`"off"` 关闭，`minimal`／`low`／`medium`／`high`／`xhigh`／`max` 启用；也支持 `enable_thinking` 或 `chat_template_kwargs.enable_thinking` 布尔值。多个选项必须一致，否则返回参数错误。各启用档位目前都表示启用模型思考，不另外分配不同档位的计算预算；思考与答案共用输出 token 上限。全部省略或为 null 时使用原生 handler／模型模板的默认行为，不继承 Studio 内部聊天的开关。内部 VLM 工具仍默认关闭，需显式设置 `enable_thinking` 才改变本次请求。

SSE 返回 assistant role、最终回复 `content`、独立的 `reasoning_content`／函数 delta、finish_reason；请求带 `stream_options:{"include_usage":true}` 时，结束前返回一条 `choices:[]` 的 usage，最后为 `[DONE]`。普通回复始终携带本地生成路径的 usage。统计字段为 `prompt_tokens`、`completion_tokens`、`total_tokens`：输入按模型实际接收的完整 token 序列统计，包含模板、工具定义、历史与图像位置，缓存复用也不会缩小输入数；输出按实际生成 token 统计，包含思考与工具调用，并遵循底层的结束 token 规则。思考已计入输出总量，当前没有单独估计 reasoning/cache 命中细分数。

普通回复通过 `message.reasoning_content` 返回思考，最终答案仍在 `message.content`。适配器分离跨 chunk 的 think 标签、Qwen 预填充思考前缀和 Gemma／Harmony 思考频道；显式关闭时不返回思考字段。后续 assistant 历史可携带 `reasoning_content`，参与相同的输入长度限制。请求结束、异常或取消后恢复原运行时开关与统计状态。

等待时每 10 秒发送 SSE keepalive 注释，不把等待当成模型结果。中途错误返回 error 事件，不追加成功 finish；非流式错误使用标准 error 外层。只有思考且输出预算耗尽时保留 `finish_reason:length`，不能当作完成的答案；正常 stop 却没有答案／工具结果则返回错误。`length` 与 `content_filter` 不应当成完整创作结果。

### 身份与执行

`vlm.infer` 不是默认配对权限，read／runs.submit 均不能代替它；账号仍须有既有生成权限，guest 不可调用。接入页新增独立权限选项及本地 LLM Base URL。普通浏览器／local 身份沿用已有授权方式；Bearer 由私密连接层保管，兼容接口不提供免授权口令或第二套身份。

请求绑定身份、角色与存储范围，排队前、取得 GPU 位置后、输出期间及结束前再次验证。正常 refresh 使用稳定授权 ID 复核已开始的请求，旧 Bearer 仍不能开始新请求；撤销、权限减少、账号禁用、服务模式或身份／目录变化停止输出。队列中模型配置／文件版本变化要求重查。

推理复用 GPU 互斥，等待／取消不停止其他人的生图。模型 load 与采样保持运行时锁；CPU 请求也取得共享位置以避免在生图中更换模型。没有新增 UI 自动卸载／停止 Comfy 逻辑。取消和超时为协作式：等待和 token 边界可停止，正在执行的原生模型加载／单 token 计算必须先到安全返回点，不能报告它已被强制中断。连接断开与 MCP 工具超时传播停止信号，不重新提交生成。

模型是否可运行以当前目录和状态接口为准。需同时检查 GGUF 分片和视觉组件；模型详情中的上下文与输出上限用于配置外部客户端。

## 2026-10-07：外部 HTTP 按需读取工具参数

新增简短工具索引、关键词／类别查询、分页和单项详情，具体协议见前文“HTTP 按需发现工具”。capabilities、仓库 Agent 指南、网页接入说明和启动器的复制说明均引导 HTTP Agent 按需读取；旧服务没有索引入口时使用其公布的完整目录。工具注册表、调用权限、内置 Harness 与 MCP 的完整工具发现格式不变。

## 2026-10-07：资产生命周期

新增只读工具 `simpai.assets.storage`，返回当前身份的资产占用、保留策略、保护状态、可清理数量和管理页面地址。HTTP 入口通过 capabilities 的 `asset_storage_url` 发现，管理页面通过 `asset_management_url` 发现；当前分别为服务前缀下的 `/api/v1/assets/storage` 和 `/api/v1/assets/manage`。工具支持 `offset`、`limit` 分页，不返回其他身份的资产或服务器绝对路径。

默认自动保留临时素材 30 天，API 读取、上传复用和任务输入使用会重新计算时间。项目、模板、备份等引用及用户保留的资产受到保护。旧文件首次纳入管理时获得完整保留期；只有可确认原件存在且未变化的生成结果副本允许自动清理。素材过期后读取返回 `asset_not_found`，需要重新上传，不改变身份或猜测文件路径。

用户可在浏览器管理页修改策略、保留素材、清理过期文件。已有 Bearer 的 `read`、`assets.write`、生成权限均不授权这些管理写操作。容量上限默认不限；用户设置上限后，新上传／生成超额时返回 `asset_storage_limit`，已存在素材的重复上传和已有任务的幂等重试继续按原规则处理。完整保护范围、UI 入口和验证记录见 [资产空间管理](asset-lifecycle.md)。

空间不足时路由预览返回 `ready_to_submit=false`、`plan.status=storage_full` 和 `plan.storage_error.management_url`。资产统计尚未完成时，使用 `storage_check_incomplete`／`asset_storage_scan_incomplete` 表达检查未完成，不把它误报为容量超限。大目录会保存分批登记进度；重复查询可以继续登记。`scan_complete` 表示引用检查是否完整，`inventory_complete` 表示文件登记是否完成，只有引用检查完整的已登记资产才可能被清理。

## 2026-10-12：外部 Harness 的推理 API Key

在 Studio Web 的“Agent / API 接入 → 本地 LLM API → 管理 Key”中创建 Key，设置名称、有效期和模型范围。默认 90 天，界面可选 30／90／365 天或不过期。用户登录后可以多次查看完整 Key、复制和撤销；列表不自动返回完整值。capabilities 的 `local_llm.inference_api_keys=true` 表示支持，`local_llm.key_management_url` 给出界面入口。

外部客户端使用实际 `local_llm.api_base` 和允许的模型 ID，通过 `Authorization: Bearer <API Key>` 请求 `GET /api/v1/llm/models` 或 `POST /api/v1/llm/chat/completions`。Key 不需要每小时刷新，但不能用于 Agent 工具、生成任务、上传、下载或私有素材 ID；图片使用请求自带的 data URL。模型范围在查询和推理时都生效。local 模式允许使用当前 HTTP／HTTPS 地址，多用户模式仍要求 HTTPS 或真实回环连接。

认证保存哈希，完整值使用 AES-GCM 加密保存，Windows 下加密主密钥由 DPAPI 保护。查看和管理需要当前浏览器身份、同源请求、CSRF 和身份绑定；不提供对应 Agent 工具，也不允许推理 Key 或配对 Bearer 取回密钥。过期、撤销、权限及身份变化在推理过程中继续核对。详细使用及存储说明见 [推理 API Key](inference-api-keys.md)。

## 2026-10-19：标签反推设置的用户帮助

`simpai.help.search`／`simpai.help.read` 新增 `topic:image_tagger`，与发布程序现有的中英文界面帮助共用内容。可搜索 PixAI、pixai-tagger、WD14、标签反推、输出类别、下载和阈值；“PixAI在哪里设置”等连写的中英问题会保留模型名参与排序。设置入口为“身份 → 应用 → 标签反推模型”，类别和模型选择按当前用户保存。状态与标签接口仍使用原工具名，通过实际返回的 `model_id` 判断选择，不把 `wd14` 名称当作固定模型。

自由对话、向导与创作模式按需查询用户帮助，外部 Agent 接入说明同步提供查询引导。帮助采用既有的语言、分页、版本检查和部署前缀处理，不启动标签推理、生成或下载，也不修改用户设置。开发文档、测试和性能记录不作为知识库来源；

## 2026-10-21：输出登记与部分交付错误

运行查询除检查`state`外，还应检查`output_error`和所需输出是否齐全。素材复制或登记失败时返回`output_error.code=asset_registration_failed`；成功登记的部分素材仍保留在`assets`，失败引用不生成公开`content_url`。当前共享runner会将未取消任务的交付失败记为`failed`，用户停止仍保留`canceled`；部分后端的生成终态可以与输出错误同时存在，不能只凭`finished`报告全部交付成功。

客户端通过成功素材返回的`content_url`读取内容后再交付。错误响应不开放任意原始服务器路径读取；已生成的原文件在Studio侧保留。本次没有新增自动重提生成或失败素材修复接口，不应把状态查询或输出读取失败自动变成第二次生成。

时间轴已生成视频但图库发布失败时，内部运行结果使用`gallery_publication_failed`，保留可用视频和错误信息。

## 2026-10-21：已接受预置请求的原计划重放

相同身份使用同一`request_id`和相同正文重试预置生成，原运行记录仍存在时，返回当前原任务状态、`idempotent_replay=true`及首次接受时的`preset_id`／`plan`快照。不会重新查找模型、选择预置、解析输入或重新读取参数预设；快照里的模型就绪状态描述首次接受时的条件，当前模型条件应另外查询。

当前生成权限、请求正文指纹、身份和存储范围仍会校验。正文不同返回`request_id_conflict`，身份／存储范围变化返回`identity_context_changed`。参数预设请求中显式输出覆盖字段的差异继续计入正文指纹。

旧记录缺少原提交快照时返回`run_metadata_unavailable`及原`run_id`，调用方读取原运行状态，不用新计划替代旧计划，也不自动创建第二次生成。本次仍使用现有内存记录与清理策略，没有增加Studio重启后的恢复能力。

## 2026-10-22：显式清空负面词

生成请求的`negative_prompt`区分默认值与主动清空：

| 请求值 | 行为 |
| --- | --- |
| 省略或`null` | 使用当前预置或所选参数预设的默认值 |
| `""` | 清空手工负面词，不在执行时恢复预置负面词 |
| 纯空白字符串 | 保留到执行参数，再按现有文本规范化处理，不恢复预置词 |
| 非空文本 | 使用提供的文本 |

参数预设选择后显式提供的空值继续优先，再次应用该预设也保留清空。Canvas沿用同一规则；新节点在创建时显示初始默认负面词，已有节点保存的空值视为主动清空。

清空手工负面词不关闭已选风格，风格中的负面片段仍按现有规则添加。

## 2026-10-22：预置生成请求的固定seed范围

`output.seed`使用Studio当前执行范围：

| 值 | 行为 |
| --- | --- |
| `-1` | 使用随机seed，覆盖参数预设保存的种子 |
| 省略 | 使用所选参数预设保存的种子；未选择参数预设时使用随机seed |
| `0`至`1125899906842623`（`2**50-1`） | 使用该固定整数 |
| 范围外整数 | HTTP预览和提交返回422／`invalid_request`，错误字段为`body.output.seed` |

越界请求在查询模型及提交前拒绝，不会接受一个固定值后改用随机seed。此前使用更大整数的客户端应改用支持范围内的固定值，需要随机时发送`-1`。

请求校验、共享工具input schema和OpenAPI都使用同一上限，运行时发现的schema同时返回范围说明。

## 2026-10-22：Scene尺寸的明确选择与默认auto

Scene请求包含多个尺寸来源时，按以下顺序确定本次尺寸：

1. 成对明确提供的`output.width`和`output.height`。
2. 明确提供的`output.aspect_ratio`，包括用户明确选择的`auto`。
3. 明确提供的`parameters.scene_aspect_ratio`。
4. 原参数预设和缺省规则：选择参数预设且没有尺寸覆盖时保留保存值；未选择参数预设时默认auto继续沿输入尺寸。

未发送`output.aspect_ratio`时，模型中的默认auto不再覆盖已经明确选择的Scene尺寸。需要用Scene选项时，从当前预置／主题详情读取枚举；例如合法的`1536|1:1`会解析为1536×1536尺寸目标。数字前缀表示宽度，右侧表示比例，保持worker原规则。枚举未返回的选项仍不能提交。

Original采用输入尺寸作为基准，继续执行已有量化、倍率和预处理规则，不保证原始像素数完全不变。

## 2026-10-22：参数预设名称的精确匹配

在当前身份与指定预置范围内，参数预设优先按列表返回的完整名称精确匹配。大小写不同的名称可以分别保存；客户端应原样使用返回的名称及selection，不主动改写大小写或把显示名称当成服务器文件路径。

没有精确记录时，继续支持唯一的大小写无关匹配；有多个候选时返回`parameter_profile_ambiguous`，不能任意选择。已有记录仍可按原名称读取和更新，新存储方式不要求客户端迁移文件。

## 2026-12-13：角色库与剧本选角

授权后从 `capabilities` 读取 `roleplay_library` 和 `visual_library`，按返回 URL 访问，保留服务部署前缀。这些接口供用户操作的选卡窗口使用，不加入模型工具目录。旧服务没有相应能力时仍可在独立窗写卡和导入文件。

| 能力 | 请求 | 多用户配对权限（另需 `read`） |
| --- | --- | --- |
| RP 列表、详情 | `GET roleplay_library.characters_url`、`GET roleplay_library.character_url` | `roleplay.read` |
| 视听列表、详情 | `GET visual_library.characters_url`、`GET visual_library.character_url` | `characters.read` |
| 新建视听文字卡 | `POST visual_library.create_url` | `characters.create` |

本机模式读取工作区，多用户模式须持有对应配对授权。默认配对不含这些权限；推理 Key 不能访问角色库。列表接受 `offset`、`limit`（默认 50，最多 100），返回 `characters`、`next_offset` 和 `binding_id`。视听列表另含 `folders`，只给出素材类型。按当前身份选择卡片，详情带上列表返回的 `id` 和 `fingerprint`；卡片变化返回 `character_changed`，重新选卡。RP 详情不返回原始导入包和私有素材；视听详情可包含当前身份的图片、音频素材 ID。

创建时提供当前 `session.identity.binding_id` 作为 `expected_binding`，以及 `name`、可选的 `appearance`、`personality`、`voice_description` 和 `folder_id`。成功返回新 `id` 与 `binding_id`，不接受覆盖目标 ID、文件路径和任意媒体。若创建响应丢失，先刷新列表核对，避免重复创建。

当 `visual_library.sample_runs=true` 时，新建还可带 `samples`，最多一张定妆照和一段试音。每项包含 `kind`（`image` / `audio`）、`run_id` 和 `asset_id`；声音卡另可传 `sample_text` 保存台词。除新建权限外还要求 `characters.read`。服务按身份逐项查询已完成的图片或 Qwen TTS 任务，核实唯一输出、素材 ID、种类和文件校验值，再复制到角色资产目录。仅持有素材 ID 不足以挂入角色卡。制作样本本身仍走 `simpai.routes.preview` / `simpai.runs.submit` 和 `simpai.tts.preview` / `simpai.tts.submit`，分别确认，复用 Studio 任务队列与生成权限。

独立 Agent 的剧本写卡只返回可编辑草稿。用户选定角色后，视频规划按角色顺序绑定素材、读取预置规范并预览，提示词模型只拿到文字与素材代号。确认提交仍要求原有生成权限，提交前复核身份、选卡版本和路线预览。详情见[剧本选角](standalone-roleplay.md#用当前模型写卡)。

### H3 时间轴引导图（实验）

仅在预置详情的 `parameter_schema.properties` 提供 `h3_guide_spec` 时传递。沿用原图片上传和素材 ID。按普通输入顺序绑定时，第 6 至 9 张图片分别对应 `scene_input_image5` 至 `scene_input_image8`；稀疏绑定时可把某张图片输入的 `ref` 设为配置中的槽位名，无需填满前面的槽位。这些是工作流输入名，导演台的每个分镜可独立选择素材池中的任意图片。下列请求片段只使用一张普通参考图和一张引导图：

```json
{
  "inputs": [
    {"ref": "boat", "type": "image"},
    {"ref": "scene_input_image5", "type": "image"}
  ],
  "parameters": {
    "h3_guide_spec": {
      "schema_version": 1,
      "guides": [
        {"slot": "scene_input_image5", "position_mode": "percent", "position_value": 50, "strength": 0.8}
      ]
    }
  }
}
```

预览时核对 `plan.picture_references`（示例中只有 `boat` 能使用 `<Picture 1>`）、`plan.h3_frame_count` 和 `plan.h3_guides`。提交前给每张图补上当前身份的 `asset_id`。切换为引导图后不要引用它原来的 Picture 编号；在正文描述对应时刻的动作即可。修改配置后使用新的 `request_id`。

位置模式 `frame` 使用从 0 开始的整数帧号，`percent` 使用 0–100，按 `round(percent / 100 * (frame_count - 1))` 换算。全能参考以 H3 对齐帧数为准，续写以新增片段为准；转场和循环以含两侧上下文的生成窗口为准，短源视频以实际可用上下文为限。启用的引导图不能同帧，首尾条件可以重叠。强度 0 保留配置但不编码、不参与编号，省略强度按 1（原生）读取；中间值越低约束越弱，非线性，整次采样不变。空 `guides` 或不配置时沿用原路径。
