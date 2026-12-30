# Studio MCP 适配器

`tools/studio_mcp.py` 是独立的 stdio MCP 适配器，使用官方 Python SDK。它查询 Studio 当前的 `/api/v1/tools`，将工具名称、说明、JSON Schema 和只读属性提供给 MCP 客户端，再把调用交给 `/api/v1/tools/call`。预置、模型和参数继续来自现有 API，不另建清单。

HTTP Agent 可以通过 capabilities 返回的 `tool_index_url` 搜索简短索引，只读取所选工具的 `detail_url` 获取参数。完整 `/tools` 格式保持不变，MCP 适配器继续使用完整清单注册工具；本次索引优化无需重建 MCP 小包，不代表现有 MCP 客户端会自动按需加载参数。

提示词准备同样使用动态工具：先调用 `simpai.prompts.guidance` 查询所选预置，再用 `simpai.skills.read` 阅读推荐规范。Anima/Danbooru 可调用 `simpai.prompts.tags` 查询本地标签，通过 `simpai.prompts.validate` 检查后再预览与提交。`instruction` 保留用户原始需求，`prompt` 使用目标模型要求的格式和语言；Anima 的最终提示词要求英文。协议细节与 Windows UTF-8 示例见 `agent-api-v1.md`。

用户保存的参数预设也通过动态工具发现：`simpai.parameter_profiles.list` 返回当前用户的名称、所属 preset 与选择引用，`simpai.parameter_profiles.get` 读取保存的模型、LoRA 和参数。用户要求先选择时，由 MCP 客户端展示列表并等待用户选择，再把选项中的 `selection` 合并到 `simpai.routes.preview` / `simpai.runs.submit` 请求。列表查询不会生成，也不会改变 Studio 浏览器的会话偏好。详细字段见 `docs/agent-api-v1.md` 的“用户参数预设查询与选择”。

使用单独的 LoRA 文件时，调用 `simpai.models.list`，设置 `kind=lora`，确定预置后带上 `preset_id` 和 `theme`。使用 `next_query` 分页；用户指定文件或授权 Agent 选择后，将返回的 `prompt_tag` 追加到最终 `prompt`，保留用户指定权重和普通文本触发词。worker 解析标签并写入独立堆，无需先保存参数预设。筛选结果不保证模型兼容；固定提示词和 Layout JSON 不追加标签。同模型的手动堆和有效旧槽位优先，缺失标签会提示并跳过。

用户要求已保存的组合时，才用参数预设列表的 `include_lora_summary=true` 读取 LoRA、权重和启用状态。摘要的 `active` 只反映保存的开关与权重；文件是否就绪需要用选定组合查询 `simpai.models.status`。较长组合通过摘要的 `next_read` 调用 `simpai.parameter_profiles.get` 继续读取；列表还有后续页面时不能将当前页描述为完整列表。用户选择后沿用该项的 `selection` 预览和提交，不自行改变组合。已连接的 MCP 适配器动态读取 Studio 工具 schema，无需因这项功能更换 MCP 小包；Studio 需加载更新后的服务。

使用问题可调用 `simpai.help.search` 搜索界面帮助、预置包简介和工作流指南，调用 `simpai.help.read` 按需读取；长文档使用返回的 `next_read` 继续。两个工具只需要 `read` 权限，不加载模型或触发生成。帮助内容不能替代当前参数 schema、模型状态或用户授权。协议与示例见 `docs/agent-api-v1.md` 的“按需阅读使用帮助”。

## 从界面开始配置

Studio 底部的“Agent / API 接入”会打开当前服务的 `/api/v1/connect`。启动器 4.0.9 的运行状态页也提供“接入指引”和“复制接入说明”，仅在 Studio 启动且公开发现接口、接入页面均通过探测后显示；旧版或不可访问的服务不显示。服务地址来自 Studio 前端的启动日志，保留部署前缀。

接入页根据用户填写的**客户端电脑上的 MCP 适配器目录**生成安装命令、配对命令及 JSON / Codex TOML 配置。Python 路径留空时，Windows 的[独立安装包](#windows-小包与独立运行环境)使用 `runtime/python.exe`，其他系统使用 `.venv-mcp/bin/python`。已有独立环境也可指定解释器路径。页面只生成文字，不执行安装或配对，也不读取服务器的私密路径或凭据。

内置 VLM Harness 直接调用 Studio 的 ToolRegistry / AgentService，**不经过 MCP**，无需为内置聊天配置适配器。MCP 用于外部 Agent：客户端启动 `tools/studio_mcp.py` 的 Python 子进程，通过 stdio 与它交换工具请求，再由适配器访问 Studio HTTP API。Studio 服务地址不能直接填入客户端的 HTTP MCP URL 字段。具备 HTTP 调用能力的 Agent 也可以直接使用统一 API，无需 MCP。

## 源码安装与配置

使用支持 Python 3.10 及以上版本的独立环境安装 `tools/requirements-mcp.txt`。不要安装到 Studio 主 Python 环境：MCP SDK 的依赖版本与 Studio 不完全一致。

例如，在仓库根目录用普通 Python 创建独立环境：

```powershell
py -3 -m venv .venv-mcp
.\.venv-mcp\Scripts\python.exe -m pip install --timeout 30 --retries 1 -r tools/requirements-mcp.txt
```

以下示例将 `MCP_SOURCE_DIR` 替换为客户端电脑上的源码目录绝对路径，将 `ACTUAL_STUDIO_URL` 替换为接入页给出的 Studio 服务地址。`SIMPAI_STUDIO_URL` 保留部署前缀，不带末尾的 `/api/v1`。

```json
{
  "mcpServers": {
    "simpai": {
      "command": "MCP_SOURCE_DIR/.venv-mcp/Scripts/python.exe",
      "args": ["MCP_SOURCE_DIR/tools/studio_mcp.py"],
      "env": {"SIMPAI_STUDIO_URL": "ACTUAL_STUDIO_URL"}
    }
  }
}
```

本地模式可直接调用；地址和端口以当前服务为准。适配器的标准输出只用于 MCP 协议，诊断信息发送到标准错误。不应把 access token、refresh token 或浏览器 Cookie 放入 MCP 工具参数。

Codex 使用 TOML 配置，将下列条目加入 `~/.codex/config.toml`，保留其他已有服务。也可在桌面应用的 Settings → MCP servers 中添加 STDIO 服务。目录均填写运行 MCP 客户端的电脑上的绝对路径，不能照抄示例路径：

```toml
[mcp_servers.simpai]
command = "MCP_SOURCE_DIR/.venv-mcp/Scripts/python.exe"
args = ["MCP_SOURCE_DIR/tools/studio_mcp.py"]

[mcp_servers.simpai.env]
SIMPAI_STUDIO_URL = "ACTUAL_STUDIO_URL"
```

配置后在客户端重新加载 MCP 服务或重新打开会话，检查是否能发现 `simpai` 工具。可用“查询当前 Studio 可用的图像编辑预置，不生成图片”验证只读调用。MCP 客户端只启动适配器，Studio 本身仍需保持运行；连接多用户服务前按下节完成人工配对。

## 多用户配对与续期

### 配对前检查地址

先读取 `/api/v1/auth/discovery` 的 `authentication_required`、`pairing_available`、`transport` 和 `next_step`。当 `next_step=use_local_endpoint` 且 Agent 与 Studio 同机时，读取返回的 `local_endpoint.discovery_url`，核对两次发现的 `service_id` 与模式一致后，通过公布的本机入口继续配对。MCP 适配器会自动完成这一步；不会将原地址的凭据发往未经核对的服务。

当前网页地址的 `pairing_available=false` 不再直接代表无法接入：优先检查是否提供了上述可用入口。没有可用入口时才说明连接条件；不扫描相邻端口、不猜 HTTPS 地址、不读取浏览器 Cookie 或凭据文件。

Studio 网页目前允许 HTTP，外部授权接口另外要求 HTTPS 或真正的回环连接。**“同一台电脑”与“本地模式”是不同概念**：多用户模式下，即使 Agent 与 Studio 同机也需要配对；以局域网 IP 访问同机服务仍不满足现有回环条件。

- 当前 Studio 默认启动会保留选定的局域网监听，同时建立真实回环监听。两个入口使用同一个应用、事件循环、身份和任务状态，无需改为监听所有网卡。
- 优先复用相同端口；如回环端口被占用，由系统分配一个实际可用端口并通过发现接口公布，不使用猜测端口、不终止其他监听者。入口随 Studio 停止而关闭。
- 同机 Agent 可继续从原局域网地址发现服务，适配器会验证并使用服务公布的回环入口。接入页显示和复制实际本机地址；配对浏览器也通过该地址打开。回环请求绕过客户端的全局代理。
- 跨电脑：使用管理员配置的 HTTPS 入口。把 URL 中的 `http` 改成 `https` 不会给 Gradio 开启 TLS，也不能改用 ComfyD 或 Forge 端口。

旧版本只监听局域网 IP 时，仅替换 URL 为 `127.0.0.1` 会失败；需要更新并重启到包含双监听的实现。不要把 `local_endpoint` 当作跨电脑通用地址。没有可用入口时，接入页才显示配置说明并禁用配对命令复制。

使用豆包等外部 Agent 时，优先把接入页生成的配置交给其私密连接层或 MCP 客户端。日志中直接执行 curl/PowerShell 的过程属于 HTTP 调用，尚未使用本适配器管理授权；模型不得接收完整 device/token 响应中的设备密钥或令牌。按任务申请权限，`node.read` 和 `models.download` 不应默认全部申请。

### 执行配对

在与 MCP 客户端相同的操作系统账号下，从人工操作的终端执行一次配对：

```powershell
.\.venv-mcp\Scripts\python.exe tools/studio_mcp.py --base-url "https://your-studio.example/studio" --pair
```

终端只显示浏览器授权页和人类配对码。在 Studio 浏览器验证身份并批准权限后，适配器将凭据保存在私密连接目录。配对需要 HTTPS，真实回环地址允许 HTTP；不要把 `--pair` 放到 MCP 客户端的启动参数中。

默认申请 `read`、`assets.write`、`runs.submit`、`runs.cancel`。需要模型下载时显式申请该 scope，且当前身份必须已有下载权限：

```powershell
.\.venv-mcp\Scripts\python.exe tools/studio_mcp.py --base-url "https://your-studio.example/studio" --pair --scope read --scope assets.write --scope runs.submit --scope runs.cancel --scope models.download
```

可用 `--expected-did` 核对指定的公开 DID，用 `--days 7` 请求较短授权期限。下载权限不代表允许 Agent 自行下载，调用仍应遵守用户当前任务的下载授权。

Windows 使用当前系统用户的 DPAPI 加密，目录为 `%LOCALAPPDATA%/SimpAI/agent-connections`；其他系统使用用户配置目录下的私密文件（目录 0700、文件 0600）。文件名由服务地址生成，不存储在仓库或模型提示词中。撤销授权使用 Studio 浏览器授权管理页。

续期由私密连接层在 access token 到期前完成，线程和进程共享同一连接锁，原子替换整组凭据。刷新前保存处理中标记；请求结果丢失或保存失败后要求重新配对，不重用旧 refresh token。每次调用检查服务、模式、DID、角色和存储范围，变化时停止，不自动改用 local 或 guest。浏览器退出登录不等同撤销已批准的授权。

### 专用浏览器登录

浏览器未登录时，授权链接会进入专用身份登录页。使用已有昵称或身份二维码及口令登录后，自动返回同一个配对请求，需要在授权页核对身份、权限和期限并单独批准。已有有效浏览器身份时直接显示授权确认；需要另一身份时使用“更换身份”。口令、二维码和 Cookie 只用于浏览器登录，不提供给适配器或模型。

## 工具与结果

工具目录包含当前 API 注册的操作，实际调用权限由 Studio 再次校验。适配器保留结构化结果和 `isError`，调用者应检查错误码。网络错误不自动重试生成或下载；生成重试必须使用相同 `request_id` 与正文。

Qwen TTS 通过动态目录提供 `simpai.tts.capabilities`、`simpai.tts.voices.list`、`simpai.tts.preview` 和 `simpai.tts.submit`，无需改造为 preset，也无需为新增工具更换 MCP 包或安装新依赖。Studio 需重启以加载接口，客户端重新发现工具。生成音频继续用 `simpai.runs.get` 等待，以返回的 `resource_uri` 调用 `resources/read`；图片工具 `simpai.assets.read` 不读取音频。当前没有新增原生音频内容返回，播放能力取决于客户端。详细示例见 [Qwen TTS Agent 接口](agent-tts.md)。

查看图片时，调用 **`simpai.assets.read`**，参数为 `{"asset_id":"file:<返回的素材 ID>"}` 或上传结果的 `asset:<ID>`。适配器通过 `tools/call` 返回原生 MCP `ImageContent`，图片不会被放进普通 JSON 文本。它支持当前身份的上传图片、蒙版和生成结果，不需要客户端提供文件系统 `read` 工具或开放 `resources/read`。客户端仍需把图片内容传给支持视觉的模型，不能只展示或转述文字元数据。

`simpai.assets.read` 是 1.0.3 适配器提供的只读工具，复用已有素材下载接口和 `read` 权限，不是新增的 Studio HTTP 工具，也不加载本地 VLM。它返回原始图片和 MIME，不重编码；单图上限为 10 MiB。上传结果与任务结果中的图片会附带 `read_image`，包含可直接使用的工具名称和参数；任务与上传工具说明、MCP 初始化说明也会指向该工具。

生成完成后，`simpai.runs.get` 的每个素材仍带有 `resource_uri`，例如 `simpai://assets/file%3A...`。支持资源读取的 MCP 客户端可通过 `resources/read` 获取原始媒体，适用于较大原图、视频和音频，单个资源读取上限为 80 MiB。资源模板为 `simpai://assets/{asset_id}`。两种读取都只接受服务器素材 ID，不接受本地文件路径或任意远端 URL，Bearer 始终由私密连接层使用。

上传沿用 API 的 base64 data URL 协议。大型素材的编码应由调用方连接层完成，避免将完整文件的 base64 内容放进模型上下文。

常见连接错误：`pairing_required` 表示需人工配对；`identity_context_changed` 表示服务身份发生变化；`credentials_require_https` 表示连接不满足凭据传输要求；`authorization_scope_required` 表示缺少已批准权限。不要通过更换身份或扩大授权范围自动重试。

## Windows 小包与独立运行环境

Windows 客户端可使用独立适配器包和随包配置的 Python 运行环境。HTTP Agent 直接连接 Agent API 时无需安装 MCP。Windows 适配器包和运行环境包从魔搭仓库根目录获取：

- [SimpAI_MCP_win.zip](https://www.modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpAI_MCP_win.zip)：适配器、安装脚本及运行环境清单。
- [SimpAI_MCP_runtime_win_x64_py313_2.3.0.zip](https://www.modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpAI_MCP_runtime_win_x64_py313_2.3.0.zip)：Python 3.13 x64 与 MCP SDK 2.3.0；用于离线安装。该归档的 SHA256 为 `bb470c93fc6542bd13f610062005a8d00c80665ca25fc0d3f6ad62952c1cce1e`。

在运行 MCP 客户端的电脑上，将适配器包解压到新目录并在该目录打开 PowerShell。在线安装或使用离线 ZIP，任选一条：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\setup.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File .\setup.ps1 -Archive "RUNTIME_ZIP_PATH"
```

`RUNTIME_ZIP_PATH` 填写下载的运行环境 ZIP 的实际路径。安装程序按包内 `runtime-manifest.json` 校验来源、SHA256 和大小，并检查解压内容。同版本再次安装会验证已有环境。无需系统 Python、pip 安装、管理员权限或虚拟环境。英文输出使用 `-Lang en`。

多用户模式下，安装完成后在同一电脑的终端执行配对命令，并在 Studio 浏览器中核对身份与批准权限：

```powershell
.\runtime\python.exe .\tools\studio_mcp.py --base-url "ACTUAL_STUDIO_URL" --pair
```

local 模式不需要配对命令。将客户端配置中的 `MCP_INSTALL_DIR` 替换为实际解压目录的绝对路径，`ACTUAL_STUDIO_URL` 使用 Studio 接入页或服务发现给出的地址，保留部署前缀：

```json
{
  "mcpServers": {
    "simpai": {
      "command": "MCP_INSTALL_DIR/runtime/python.exe",
      "args": ["MCP_INSTALL_DIR/tools/studio_mcp.py"],
      "env": {"SIMPAI_STUDIO_URL": "ACTUAL_STUDIO_URL"}
    }
  }
}
```

不要把 `--pair` 放进 MCP 启动参数，也不要覆盖其他 MCP 服务。凭据由适配器加密保存在当前 Windows 用户的私密连接目录，不进入小包或模型上下文。

更新到适配器 1.0.3 时，关闭客户端中的 MCP 进程，将新版 `SimpAI_MCP_win.zip` 覆盖解压到原目录，再重新加载 MCP 连接。保留 `runtime`、客户端配置和授权记录。

若旧适配器仍从 `libs/mcp` 下载，请换用 1.0.1 或更新版本；运行环境使用同一份 ZIP。

从源码构建 Windows 包，可使用 [构建脚本](../tools/build_mcp_windows.py)。提供 Windows 嵌入式 Python 目录和已安装好独立依赖的 SDK target 目录，输出到新的目录；脚本不会下载或安装依赖。

## 本地 VLM 工具与推理 API Key

需要把 Studio 本地 llama.cpp 模型设为外部 Harness 的主模型时，直接使用 Chat Completions 接口。用户在 Studio Web 的“Agent / API 接入 → 本地 LLM API → 管理 Key”创建推理 Key，外部客户端填写页面提供的 Base URL、Key 和模型 ID。完整 Key 可以由当前登录用户多次查看和复制。

推理 Key 仅授权模型列表与推理。外部 Harness 同时需要调用 Studio 生成工具时，模型推理连接与 MCP 工具连接分别配置。推理 Key 只由客户端私密配置保管。配置方法见 [推理 API Key](inference-api-keys.md)。

通过 MCP 调用 `simpai.vlm.analyze` 或 `simpai.vlm.chat` 时，在接入页勾选“申请本地 VLM 推理权限”，或在配对命令中显式申请 `vlm.infer`。多用户模式需要在浏览器批准此权限，当前身份也必须允许推理。图片使用当前身份的素材 ID；多轮聊天由调用方提供历史。1.0.2 及以上适配器会为这两个工具按请求设置读取期限；长任务还需核对 MCP 客户端的调用超时。
