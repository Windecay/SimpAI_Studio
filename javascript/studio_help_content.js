(function (root) {
    'use strict';

    const text = (value, state) => {
        if (typeof value === 'string') return value;
        const chinese = /^(cn|zh)(-|_|$)/i.test(String(state?.__lang || 'en'));
        return String((chinese ? value?.cn : value?.en) || value?.en || '');
    };
    // Shared with the Agent help reader. Keep the marked payload strict JSON;
    // the server reads data only and never evaluates this JavaScript.
    const data =
/* studio-help-data:begin */
{
  "titles": {
    "home": {
      "en": "Studio help",
      "cn": "Studio 使用指引"
    },
    "preset": {
      "en": "Preset introduction",
      "cn": "预置包简介"
    },
    "store": {
      "en": "Preset Store guide",
      "cn": "预置仓库指引"
    },
    "agent": {
      "en": "Agents in Studio",
      "cn": "Studio 智能体"
    },
    "chat_modes": {
      "en": "Chat modes and knowledge",
      "cn": "聊天模式与知识读取"
    },
    "custom_skills": {
      "en": "Custom skills / SKILL.md",
      "cn": "自定义技能 / SKILL.md"
    },
    "chat_runtime": {
      "en": "Context / VRAM / thinking / MTP",
      "cn": "上下文 / 显存 / 思考 / MTP"
    },
    "chat_documents": {
      "en": "TXT / MD / JSON attachments",
      "cn": "TXT / MD / JSON 文档附件"
    },
    "creative_tasks": {
      "en": "Creative tasks and image review",
      "cn": "创作任务与图片复核"
    },
    "model_downloads": {
      "en": "Missing models and downloads",
      "cn": "模型缺失与下载"
    },
    "agent_connection": {
      "en": "External Agent / MCP pairing",
      "cn": "外部 Agent / MCP 配对接入"
    },
    "inference_api": {
      "en": "Local LLM API / API keys",
      "cn": "本地 LLM API / 推理 API Key"
    },
    "asset_storage": {
      "en": "Asset storage and retention",
      "cn": "素材空间与保留期限"
    },
    "web_tools": {
      "en": "Public web reading / GitHub search",
      "cn": "公开网页读取 / GitHub 搜索"
    },
    "setup": {
      "en": "Set up an agent model",
      "cn": "配置智能体模型"
    },
    "local": {
      "en": "Install a local model",
      "cn": "本地模型安装"
    },
    "api": {
      "en": "External model API connection",
      "cn": "为 Studio 配置外部 API"
    },
    "prompt": {
      "en": "Prompt tools",
      "cn": "提示词工具"
    },
    "character_cards": {
      "en": "Character cards and H3 references",
      "cn": "角色卡与 H3 素材关联"
    },
    "media": {
      "en": "Input media",
      "cn": "输入素材"
    },
    "image_prompt": {
      "en": "Image Prompt guide",
      "cn": "图片提示指引"
    },
    "image_uov": {
      "en": "Upscale and Variation guide",
      "cn": "放大与变化指引"
    },
    "image_inpaint": {
      "en": "Inpaint and Outpaint guide",
      "cn": "内外重绘指引"
    },
    "image_enhance": {
      "en": "Enhance guide",
      "cn": "增强修图指引"
    },
    "quick_enhance": {
      "en": "Quick Enhance",
      "cn": "快捷增强"
    },
    "mask": {
      "en": "Masks and controls",
      "cn": "蒙版与条件控制"
    },
    "sam3": {
      "en": "SAM3 video mask guide",
      "cn": "SAM3 视频蒙版指引"
    },
    "cfg": {
      "en": "CFG / Guidance",
      "cn": "CFG / 引导强度"
    },
    "models": {
      "en": "Generation models",
      "cn": "生成模型指引"
    },
    "refiner": {
      "en": "Refiner / Low-noise model",
      "cn": "精修 / 低噪声模型"
    },
    "clip": {
      "en": "CLIP / Text encoder",
      "cn": "CLIP / 文本编码器"
    },
    "pe": {
      "en": "PE model guide",
      "cn": "PE 模型指引"
    },
    "vae": {
      "en": "VAE guide",
      "cn": "VAE 指引"
    },
    "upscale": {
      "en": "Upscale model guide",
      "cn": "放大模型指引"
    },
    "lora": {
      "en": "LoRA guide",
      "cn": "LoRA 指引"
    },
    "lora_stack": {
      "en": "Extra LoRA stack guide",
      "cn": "扩展 LoRA 堆指引"
    },
    "general": {
      "en": "General generation settings",
      "cn": "常规生成设置"
    },
    "sampling": {
      "en": "Sampling settings",
      "cn": "采样设置"
    },
    "control": {
      "en": "Control preprocessing",
      "cn": "控图预处理"
    },
    "inpaint": {
      "en": "Inpaint settings",
      "cn": "重绘设置"
    },
    "resolution": {
      "en": "Resolution and image fitting",
      "cn": "分辨率与画面适配"
    },
    "profiles": {
      "en": "Saved parameter profiles",
      "cn": "参数方案"
    },
    "styles": {
      "en": "Style selection",
      "cn": "风格选择"
    },
    "describe": {
      "en": "Describe media",
      "cn": "媒体内容反推"
    },
    "image_tagger": {
      "en": "WD14 / PixAI image tagger",
      "cn": "WD14 / PixAI 标签反推器"
    },
    "metadata": {
      "en": "Restore generation parameters",
      "cn": "生成参数提取"
    },
    "obfuscate": {
      "en": "Image obfuscation",
      "cn": "图片混淆"
    },
    "application": {
      "en": "Application preferences",
      "cn": "应用偏好设置"
    },
    "system": {
      "en": "Local system settings",
      "cn": "本地系统设置"
    },
    "access": {
      "en": "User permissions",
      "cn": "用户权限"
    }
  },
  "cfgSummary": {
    "en": "Guidance strength, not a quality score. Start with the preset default; CFG and distilled Guidance behave differently.",
    "cn": "引导强度不代表画质高低。建议从预置默认值开始；普通 CFG 与蒸馏 Guidance 的作用不同。"
  },
  "topics": {
    "home": {
      "intro": {
        "en": "Choose a topic for the part of Studio you are using.",
        "cn": "选择当前需要了解的区域。"
      },
      "links": [
        "preset",
        "store",
        "general",
        "sampling",
        "cfg",
        "resolution",
        "profiles",
        "styles",
        "models",
        "agent",
        "chat_modes",
        "custom_skills",
        "setup",
        "prompt",
        "character_cards",
        "image_tagger",
        "media",
        "sam3",
        "metadata",
        "application",
        "agent_connection",
        "inference_api",
        "asset_storage"
      ]
    },
    "general": {
      "intro": {
        "en": "These settings control the current generation task. Their availability and effect follow the selected preset and engine.",
        "cn": "这里设置当前生成任务。各项是否可用、如何生效，取决于所选预置和引擎。"
      },
      "sections": [
        [
          {
            "en": "Performance and quantity",
            "cn": "性能与数量"
          },
          [
            {
              "en": "Performance modes can change sampling steps and acceleration settings together. Keep the preset mode initially; a speed mode is not a universal switch that preserves identical output.",
              "cn": "性能模式可能同时调整采样步数和加速配置。首次使用保留预置模式；速度模式不保证与其他模式得到完全相同的结果。"
            },
            {
              "en": "Image Number sets how many results to request, not the video duration. More results require more work. Quick Enhance provides shortcuts for 1.5x upscaling plus face, eye and hand region repairs, with on-demand denoising sliders.",
              "cn": "生成数量决定请求多少个结果，不是视频时长。增加数量会增加任务量。“快捷增强”四宫格提供 1.5 倍整图放大以及修脸、修眼、修手快捷开关，并按需展开对应重绘幅度滑块。"
            }
          ]
        ],
        [
          {
            "en": "Prompts, seed and output",
            "cn": "提示词、种子与输出"
          },
          [
            {
              "en": "Negative prompts describe unwanted content, but not every workflow uses them. At ordinary CFG=1 they may have no effect; consult the preset rather than adding longer negative prompts automatically.",
              "cn": "反向提示词描述不希望出现的内容，但并非每个流程都会使用它。普通 CFG 为 1 时可能不起作用，请以预置为准，不要只靠增加反向提示词长度调整效果。"
            },
            {
              "en": "Random seed produces different starting noise. Disable Random to enter a fixed seed for comparisons. Reproduction also requires the same model, preset, prompt, dimensions and sampling settings, and can vary across environments.",
              "cn": "随机种子会改变起始噪声。需要对比参数时关闭“随机种子”并填写固定种子。复现还需要相同模型、预置、提示词、尺寸和采样设置，不同运行环境也可能带来差异。"
            },
            {
              "en": "Output Format controls supported image output formats, not the video codec. Saving generation metadata is a separate option under Identity > Application.",
              "cn": "存图格式控制受支持的图片输出格式，不是视频编码格式。是否保存生成参数，需要在“身份 → 应用”中单独设置。"
            }
          ]
        ]
      ],
      "links": [
        "quick_enhance",
        "profiles",
        "resolution",
        "sampling",
        "styles",
        "application"
      ]
    },
    "quick_enhance": {
      "intro": {
        "en": "Quick Enhance is a 4-option shortcut grid in General settings synced with the Enhance+ panel. It lets you toggle 1.5x whole-image upscaling and the three default region repairs (face, eye, hand) without switching tabs.",
        "cn": "快捷增强是“常规”页中与“增强修图（Enhance+）”联动的四宫格快捷开关，无需切换标签即可快速启用 1.5 倍整图放大以及默认三项区域重绘（修脸、修眼、修手）。"
      },
      "sections": [
        [
          {
            "en": "Four quick options and strength sliders",
            "cn": "四宫格选项与重绘幅度"
          },
          [
            {
              "en": "Quick Enhance enables 1.5x whole-image upscaling and reveals Denoising Strength of enhance (default 0.2). Higher strength adds more detail but can also alter the image.",
              "cn": "“快捷放大”会启用 1.5 倍整图放大，并展开“整图增强重绘幅度”（默认 0.2）。数值越高细节变化越明显，也更容易改变原图构图或纹理。"
            },
            {
              "en": "Quick Face Fix, Quick Eye Fix and Quick Hand Fix map to Enhance+ Region#1 (face), Region#3 (eye) and Region#2 (hand). Checking any of them reveals the shared Denoising Strength of Region Enhance slider (default 0.5).",
              "cn": "“快捷修脸”“快捷修眼”“快捷修手”分别对应“增强修图”中的区域#1（face）、区域#3（eye）和区域#2（hand）。勾选任意一项时会展开共用的“区域增强重绘幅度”滑块（默认 0.5）。"
            }
          ]
        ],
        [
          {
            "en": "Sync with Enhance+ and presets",
            "cn": "与“增强修图”和预置的联动"
          },
          [
            {
              "en": "Checking any of the four options automatically enables Enhance+. Unchecking Quick Enhance keeps enabled region repairs active; all four options can be saved with parameter profiles and presets.",
              "cn": "勾选四宫格任意一项都会自动开启“增强修图”总开关；取消“快捷放大”时不会误关已勾选的区域修复。四项开关与两个幅度滑块均支持随参数预设和预置包保存与恢复。"
            },
            {
              "en": "Advanced detection prompts, region prompts, mask models and processing order configured under Input Image > Enhance+ are reused automatically. Opening help does not enable enhancement or submit generation.",
              "cn": "在“图片输入 → 增强修图”中自定义的检测提示词、区域提示词、蒙版模型与处理顺序会自动沿用。打开帮助不会启用增强或提交生成。"
            }
          ]
        ]
      ],
      "links": [
        "image_enhance",
        "general",
        "profiles",
        "preset"
      ]
    },
    "sampling": {
      "intro": {
        "en": "Steps, sampler and scheduler work together with the model. More steps or a different sampler do not automatically improve quality.",
        "cn": "步数、采样器和调度器需要与模型配合。增加步数或更换采样器不代表画质一定提高。"
      },
      "sections": [
        [
          {
            "en": "Use the preset combination",
            "cn": "使用预置搭配"
          },
          [
            {
              "en": "Start with the preset steps. Where -1 is available for Forced Overwrite of Sampling Step, it disables the manual override and lets the performance/preset path decide; it does not request negative sampling steps.",
              "cn": "从预置步数开始。“采样步数”提供 -1 时，表示不手动覆盖，由性能模式或预置流程决定，不是执行负数步采样。"
            },
            {
              "en": "The sampler controls the numerical sampling method; the scheduler controls how noise levels are arranged. Distilled and few-step models may require specific combinations, so change one setting at a time.",
              "cn": "采样器决定数值采样方法，调度器决定噪声级别的安排。蒸馏和少步模型可能要求特定组合，调整时每次只改变一项。"
            },
            {
              "en": "The SDXL advanced group and FreeU (Fooocus only) are engine-specific. ADM, sharpness, CFG mimicking and refiner swap options should not be assumed to apply to Flux, Wan or H3 workflows.",
              "cn": "SDXL 高级设置和 FreeU（仅 Fooocus）有特定适用范围。ADM、锐度、CFG Mimicking 和精修切换方式不能默认套用到 Flux、Wan 或 H3 工作流。"
            }
          ]
        ]
      ],
      "links": [
        "cfg",
        "models",
        "refiner",
        "general"
      ]
    },
    "control": {
      "intro": {
        "en": "This tab adjusts supported image-conditioning preprocessors. It does not activate a ControlNet workflow by itself.",
        "cn": "这里调整受支持的图像条件预处理，仅修改这些参数不会自动启用 ControlNet 流程。"
      },
      "sections": [
        [
          {
            "en": "Prepare a matching condition",
            "cn": "准备匹配的条件图"
          },
          [
            {
              "en": "Choose the input and control type supported by the preset first. Debug Preprocessors shows the derived condition for inspection; it is a diagnostic view rather than a finished generation result.",
              "cn": "先选择预置支持的输入和控图类型。“调试预处理器”用于查看生成的条件图，这类预览不是最终生成结果。"
            },
            {
              "en": "Skip Preprocessors expects a condition that is already prepared, such as a Canny edge map or depth map. Do not enable it for an ordinary photo unless the workflow explicitly expects the photo as its condition.",
              "cn": "“跳过预处理器”要求输入已经处理好的条件，例如 Canny 边缘图或深度图。普通照片不要直接启用此项，除非工作流明确要求以原图作为条件。"
            },
            {
              "en": "Canny thresholds affect detected edges; inspect the preview when changing them. ControlNet softness applies only to the compatible control path, not every image or video reference.",
              "cn": "Canny 高低阈值影响检测到的边缘，修改后应检查预览。ControlNet 柔和度仅作用于兼容的控图流程，不是所有图片和视频参考的通用强度。"
            }
          ]
        ]
      ],
      "links": [
        "media",
        "mask",
        "inpaint"
      ]
    },
    "inpaint": {
      "intro": {
        "en": "These are supporting settings for a compatible inpaint task. Upload the source and define the mask in the task area first.",
        "cn": "这些设置用于配合兼容的重绘任务。请在任务区域上传源素材并明确蒙版范围。"
      },
      "sections": [
        [
          {
            "en": "Engine, mask and debugging",
            "cn": "引擎、蒙版与调试"
          },
          [
            {
              "en": "Keep the inpaint engine selected by the preset. Disabling the initial latent changes how much original image information is used; it is not a general quality improvement switch.",
              "cn": "保留预置指定的重绘引擎。“禁用初始潜空间”会改变对原始图像信息的使用方式，不是通用画质增强开关。"
            },
            {
              "en": "Positive Mask Erode or Dilate values enlarge the white mask area; negative values shrink it. This operation is applied before mask inversion. Inspect both the boundary and invert state before submitting.",
              "cn": "“蒙版侵蚀或膨胀”正值扩大白色区域，负值缩小白色区域，在蒙版反转之前处理。提交前同时检查边界与反转状态。"
            },
            {
              "en": "GroundingDINO box expansion adjusts the detection box before SAM processes it. Preprocessing, enhancement-mask and GroundingDINO debug switches are for checking intermediate inputs, not for improving every result.",
              "cn": "GroundingDINO 检测框扩缩在 SAM 处理前调整检测框。预处理、增强蒙版和 GroundingDINO 调试开关用于检查中间输入，不需要为了提高效果全部开启。"
            }
          ]
        ]
      ],
      "links": [
        "mask",
        "control",
        "models"
      ]
    },
    "resolution": {
      "intro": {
        "en": "Resolution controls the requested dimensions and how input media fits them. The active workflow may further normalize the final size.",
        "cn": "分辨率设置决定请求尺寸和输入画面的适配方式，当前工作流还可能进一步规范最终尺寸。"
      },
      "sections": [
        [
          {
            "en": "Size and fitting",
            "cn": "尺寸与适配"
          },
          [
            {
              "en": "Choose a template and aspect ratio, or set width and height. Normalize rounds dimensions to the selected step for model compatibility. Values such as -1 indicate an automatic/unset dimension, not a negative output size.",
              "cn": "选择模板与比例，或填写宽高。“规格化”按所选步长对齐尺寸，以符合模型要求。-1 这类值表示自动或未指定尺寸，不是负数输出尺寸。"
            },
            {
              "en": "Keep preserves the source aspect ratio; Crop can remove content outside the target frame; Scale fits the target dimensions and may distort proportions; Pad fills the outside area. Padding is not the same as generative outpainting.",
              "cn": "“等比”保持原比例；“裁剪”可能移除目标画框外内容；“缩放”适配目标宽高，可能改变比例；“填充”处理画面外区域。填充不等于生成式扩图。"
            },
            {
              "en": "Ratio Lock links width and height. Random Size and Original Input follow the preset-supported path; neither guarantees every downstream stage keeps exactly the uploaded pixel dimensions.",
              "cn": "比例锁定联动宽高。随机尺寸和原图输入以预置支持的流程为准，不保证后续所有阶段都保持上传素材的原始像素尺寸。"
            },
            {
              "en": "Increasing both width and height increases the pixel count substantially. Check memory and runtime before increasing scale, especially for video.",
              "cn": "同时增加宽高会明显增加像素量，提升倍率前请考虑内存与耗时，视频任务尤其如此。"
            }
          ]
        ]
      ],
      "links": [
        "general",
        "media",
        "preset"
      ]
    },
    "profiles": {
      "intro": {
        "en": "The name field beside Save/Delete stores parameter profiles for the current user and preset. A profile is different from a complete preset package.",
        "cn": "名称框旁的保存 / 删除用于管理当前用户、当前预置下的参数方案。参数方案与完整预置包不同。"
      },
      "sections": [
        [
          {
            "en": "Save and reuse",
            "cn": "保存与复用"
          },
          [
            {
              "en": "Enter a name and save the current parameters. Saving an existing name replaces that profile; use another name to keep both versions. Selecting a saved profile restores its supported parameters.",
              "cn": "填写名称后保存当前参数。同名保存会更新该方案；需要保留两个版本时请使用不同名称。选择已保存方案会恢复其中受支持的参数。"
            },
            {
              "en": "Delete removes the selected saved profile, not the model files or the preset package. Confirm the selected name before deleting.",
              "cn": "删除移除所选参数方案，不删除模型文件或预置包。删除前请检查所选名称。"
            },
            {
              "en": "A profile does not install required models or package all source images, video and audio. Recheck the restored values and required media before generation.",
              "cn": "参数方案不会安装所需模型，也不会打包所有源图片、视频和音频。恢复后请检查参数及必需素材再生成。"
            }
          ]
        ]
      ],
      "links": [
        "preset",
        "store",
        "metadata"
      ]
    },
    "styles": {
      "intro": {
        "en": "Styles supply prompt templates, not model files. Their effect depends on the active preset and model.",
        "cn": "风格提供提示词模板，不是模型文件，实际效果取决于当前预置和模型。"
      },
      "sections": [
        [
          {
            "en": "Select and compare",
            "cn": "选择与比较"
          },
          [
            {
              "en": "Search by style name, then click a style to select or deselect it. Several styles may be selected together; check the selected-style area before generation.",
              "cn": "按风格名称搜索，点击风格可选中或取消。可以同时选择多个风格，生成前请检查已选风格区域。"
            },
            {
              "en": "A style can add positive and negative prompt text. Preview its content before combining it with detailed prompts; several templates can conflict or change the intended subject and composition.",
              "cn": "风格可能添加正向和反向提示词。与详细提示词组合前请查看模板内容；多个模板可能互相冲突，改变原本的主体或构图。"
            },
            {
              "en": "Random Style can vary the chosen style between results. For controlled comparisons, use an explicit style and a fixed seed. Selecting a style does not download a LoRA or change the base model.",
              "cn": "随机风格可能使结果使用不同风格。需要对照参数时，请使用明确风格和固定种子。选择风格不会下载 LoRA 或更换基础模型。"
            }
          ]
        ]
      ],
      "links": [
        "prompt",
        "lora",
        "general"
      ]
    },
    "describe": {
      "intro": {
        "en": "Describe Media can interpret media with a VLM or infer image tags with WD14 / PixAI. Neither recovers the exact prompt or generation settings originally used.",
        "cn": "媒体内容反推支持 VLM 素材描述和 WD14 / PixAI 图片标签反推，都不能还原素材原本使用的准确提示词或生成参数。"
      },
      "sections": [
        [
          {
            "en": "Before interpreting media",
            "cn": "开始反推前"
          },
          [
            {
              "en": "For VLM descriptions, select a model with the required image or video input support. Files present or API configured are not proof that the model can process every media type.",
              "cn": "需要 VLM 描述时，选择支持所需图片或视频输入的模型。文件齐全或 API 配置完成，不代表模型支持所有素材类型。"
            },
            {
              "en": "For an image, Output tags uses the image tagger selected in Identity > Application > Image tagger model. Hover over Output tags to see its name. Artist output is a separate tool. With neither tags nor artists selected, the image uses the VLM; video description also uses the VLM.",
              "cn": "图片勾选“输出标签”时，使用“身份 → 应用 → 标签反推模型”中的选择；悬停“输出标签”可查看当前模型。艺术家输出是独立工具。图片未勾选标签和艺术家时使用 VLM，视频描述也使用 VLM。"
            },
            {
              "en": "Chinese output can translate supported description or tag results. Review the text before generation; descriptions and tags can omit or misidentify details.",
              "cn": "中文输出可翻译受支持的描述或标签结果。用于生成前请检查文本，描述和标签可能遗漏或误认细节。"
            },
            {
              "en": "An API-backed model may send the media to its provider and incur usage. Local models require sufficient resources. Use the chat entry for follow-up questions; use Metadata for embedded generation parameters.",
              "cn": "通过 API 使用模型时，素材可能发送到服务商并产生用量。本地模型需要足够运行资源。追问可使用对话入口；读取文件内嵌生成参数请使用“生成参数提取”。"
            }
          ]
        ]
      ],
      "links": [
        "image_tagger",
        "setup",
        "agent",
        "metadata"
      ]
    },
    "image_tagger": {
      "intro": {
        "en": "Choose WD14 or PixAI Tagger v1.0 FP16 (pixai-tagger) in Identity > Application > Image tagger model. This is an image tagging tool; select chat and VLM models at their own entries.",
        "cn": "在“身份 → 应用 → 标签反推模型”选择 WD14 或 PixAI Tagger v1.0 FP16（pixai-tagger）。它用于图片标签反推；对话和 VLM 模型在各自入口选择。"
      },
      "sections": [
        [
          {
            "en": "Where to select the tagger",
            "cn": "设置位置与生效范围"
          },
          [
            {
              "en": "Open Identity, select Application, then choose the Image tagger model. The initial default is WD14 EVA02 2026. The selection is saved for the current user and shared by main-page Output tags, Infinite Canvas image tag nodes, and Agent HTTP / MCP / built-in tag tools.",
              "cn": "打开“身份”，选择“应用”，找到“标签反推模型”下拉菜单。初始默认为 WD14 EVA02 2026。选择按当前用户保存，主界面“输出标签”、无限画布标签节点和 Agent HTTP / MCP / 内置标签工具共用。"
            },
            {
              "en": "Selecting PixAI here changes image tagging. Chat / Canvas Agent model selectors, generation model fields and PE model fields serve other tasks. Different signed-in identities keep separate tagger choices; local mode uses the local workspace preference.",
              "cn": "在此选择 PixAI 后改变的是图片标签反推。对话／画布 Agent 模型选择器、生成模型和 PE 模型用于其他任务。不同登录身份分别保存标签模型选择，local 模式使用本机工作区偏好。"
            }
          ]
        ],
        [
          {
            "en": "Missing files and download",
            "cn": "文件缺失与下载"
          },
          [
            {
              "en": "Selecting a model only saves the choice. If its files are missing, click Download missing tagger files in the same Application panel, wait for completion, then use Refresh tagger status. Studio does not automatically switch to another model when the selected one is missing.",
              "cn": "选择模型只保存选择。文件缺失时，在同一应用设置区域点击“下载缺失的标签模型文件”，等待完成后点击“刷新标签模型状态”。所选模型缺失时不会自动改用其他模型。"
            },
            {
              "en": "Downloading requires the current identity's model-download permission and an available local backend. When the button is disabled, check those conditions; changing a chat API or enabling automatic generation does not grant download permission. Agent tag tools do not download files or change your settings.",
              "cn": "下载需要当前身份的模型下载权限，并且本地后端可用。按钮不可用时检查这两个条件；更换对话 API 或开启自动生成不会增加下载权限。Agent 标签工具不会下载文件或修改用户设置。"
            },
            {
              "en": "PixAI needs both pixai-tagger-v1.0-fp16.onnx and pixai-tagger-v1.0-fp16.csv in a configured clip_vision model directory on the Studio computer. Use the built-in download for the registered files; an FP32 / INT8 export or a renamed unrelated ONNX file does not replace the required FP16 model and matching label table.",
              "cn": "PixAI 需要 pixai-tagger-v1.0-fp16.onnx 和 pixai-tagger-v1.0-fp16.csv 两个文件，保存在运行 Studio 的电脑上已配置的 clip_vision 模型目录。可使用内置下载取得登记的文件；FP32／INT8 导出或其他重命名 ONNX 文件不能代替所需 FP16 模型及配套标签表。"
            }
          ]
        ],
        [
          {
            "en": "Output categories and missing tags",
            "cn": "输出类别与缺少标签"
          },
          [
            {
              "en": "Output tag categories in the same panel offers general, character, copyright (work), style, meta and rating. Only general and character are enabled by default. Enable other categories when needed. Deselecting every category returns empty tags.",
              "cn": "同一区域的“输出标签类别”提供普通标签、角色、作品、画风、元信息和分级六项，默认只开启普通与角色。需要作品等标签时勾选对应类别；全部取消会返回空标签。"
            },
            {
              "en": "Categories are saved per user and retained when switching taggers. The selected model must provide that category and the score must reach its threshold. Character tags use the character threshold; every other category uses the general threshold.",
              "cn": "类别按用户保存，切换模型时保留。模型必须提供相应类别，且置信度达到阈值才有输出。角色使用角色阈值，其余类别使用普通阈值。"
            },
            {
              "en": "The CSV category determines filtering. Tags such as realistic, sketch, greyscale and watermark can belong to general even when style or meta is off. The style category does not enable the separate artist-output tool. User preferences do not change the category behavior of independent Comfy workflow nodes.",
              "cn": "筛选以 CSV 类别为准。realistic、sketch、greyscale、watermark 等可能属于普通标签，即使关闭画风或元信息仍可能出现。画风类别不等于独立的艺术家输出工具。用户设置不改变独立 Comfy 工作流节点的类别行为。"
            }
          ]
        ],
        [
          {
            "en": "Thresholds and empty results",
            "cn": "阈值与空结果"
          },
          [
            {
              "en": "Default general / character thresholds are PixAI 0.17 / 0.27 and WD14 0.35 / 0.85. Higher thresholds keep fewer candidates. In Canvas, a blank threshold uses the selected model's default; explicitly saved numbers, including 0, remain in effect after switching models. Clear them to restore model defaults.",
              "cn": "普通／角色默认阈值分别为 PixAI 0.17／0.27、WD14 0.35／0.85。提高阈值会减少候选标签。Canvas 中阈值留空使用当前模型默认值；明确保存的数值（包括 0）在换模型后继续生效，清空后恢复模型默认。"
            },
            {
              "en": "For empty or incomplete output, check the selected tagger's readiness, enabled categories and thresholds. In the Agent API, omit thresholds or send null to use model defaults. Candidate tags are not proof of real identity or age and still need review before use in a generation prompt.",
              "cn": "结果为空或缺少标签时，检查所选模型是否就绪、类别是否开启和阈值设置。Agent API 省略阈值或传 null 时使用模型默认值。候选标签不能证明真实身份或年龄，用于生成提示词前仍需检查。"
            }
          ]
        ],
        [
          {
            "en": "Agent tools and device use",
            "cn": "Agent 工具与设备"
          },
          [
            {
              "en": "The existing tool names simpai.prompts.wd14_status and simpai.prompts.wd14 serve the current user's WD14 or PixAI choice and categories. Read status for the actual model_id, categories and readiness, then tag an owned image asset_id when requested. A WD14 tool name does not mean the selected model is WD14.",
              "cn": "既有工具名 simpai.prompts.wd14_status 和 simpai.prompts.wd14 共用当前用户选择的 WD14 或 PixAI 及类别。通过状态读取实际 model_id、类别和就绪情况，用户要求反推时再传入当前身份可读的图片 asset_id。工具名包含 WD14 不代表当前一定使用 WD14。"
            },
            {
              "en": "The WD14 Agent path uses CPU. PixAI uses an available GPU provider and can use CPU when none is available; CPU is not necessarily faster with FP16. PixAI GPU tagging waits for other Studio generation work and releases its session afterward. The tag request has no per-request device selector.",
              "cn": "WD14 的 Agent 路径使用 CPU。PixAI 使用可用 GPU provider，无可用 GPU provider 时可以使用 CPU；FP16 不代表 CPU 更快。PixAI GPU 反推会等待 Studio 已有生成任务，结束后释放会话。标签请求没有单次指定设备的选项。"
            }
          ]
        ]
      ],
      "links": [
        "application",
        "describe",
        "agent",
        "prompt"
      ]
    },
    "metadata": {
      "intro": {
        "en": "This tool reads generation parameters embedded in a supported image or video. It does not infer missing settings from the picture.",
        "cn": "此工具读取受支持图片或视频内嵌的生成参数，不会根据画面猜出缺失设置。"
      },
      "sections": [
        [
          {
            "en": "Preview before applying",
            "cn": "预览后再应用"
          },
          [
            {
              "en": "Upload the original generated file and inspect Preview Metadata. Apply Metadata becomes available when reusable parameters are found; applying can replace current generation settings.",
              "cn": "上传原始生成文件并查看参数预览。找到可恢复参数后，才可“提取生成参数并重置环境”；应用可能覆盖当前生成设置。"
            },
            {
              "en": "Screenshots, recompression and platform sharing can strip metadata. If no parameters are found, try the original file. Media description is a separate VLM task and cannot guarantee exact reconstruction.",
              "cn": "截图、重新压缩或平台转发可能移除元数据。未找到参数时请尝试原始文件。媒体反推属于另一个 VLM 任务，不能保证准确还原。"
            },
            {
              "en": "Parameters do not contain all referenced media or model files. Check model availability, inputs and preset after applying; reproduction is not guaranteed across versions or environments.",
              "cn": "参数不包含所有引用素材或模型文件。应用后检查模型、输入和预置；不同版本或环境下不保证完全复现。"
            }
          ]
        ]
      ],
      "links": [
        "profiles",
        "models",
        "application"
      ]
    },
    "obfuscate": {
      "intro": {
        "en": "Image obfuscation rearranges pixels. Despite the Encrypt/Decrypt labels, it is not secure encryption and should not protect sensitive material.",
        "cn": "图片混淆通过重排像素改变画面。虽然按钮使用加密 / 解密字样，但它不是安全加密，不应依靠它保护敏感素材。"
      },
      "sections": [
        [
          {
            "en": "Preserve a reversible copy",
            "cn": "保留可还原的副本"
          },
          [
            {
              "en": "Upload an image, set the transformation code and run the desired direction. To restore it, use the matching code and the original obfuscated PNG.",
              "cn": "上传图片，填写变换口令后选择混淆或还原。还原时使用相同口令和原始混淆 PNG 文件。"
            },
            {
              "en": "Keep a separate original. Resizing, cropping, screenshots or lossy conversion such as JPEG can prevent exact recovery. The tool writes PNG results even if another generation output format is selected.",
              "cn": "另外保留原图。缩放、裁剪、截图或转为 JPEG 等有损格式可能导致无法准确还原。即使生成存图格式选择了其他格式，此工具仍输出 PNG。"
            },
            {
              "en": "Save decrypted image controls whether the restored result is added to saved output. Read the result before sharing; an obfuscated appearance does not remove all privacy risks.",
              "cn": "“保存解密图片”决定是否将还原结果加入保存输出。分享前请检查结果，画面不可直接辨认不等于没有隐私风险。"
            }
          ]
        ]
      ],
      "links": [
        "metadata",
        "application"
      ]
    },
    "application": {
      "intro": {
        "en": "Identity > Application contains display, output and workflow preferences. Some settings depend on your permissions or the current engine.",
        "cn": "“身份 → 应用”包含显示、输出和流程偏好，部分设置受权限或当前引擎限制。"
      },
      "sections": [
        [
          {
            "en": "Know what a preference changes",
            "cn": "分清设置的作用"
          },
          [
            {
              "en": "Image tagger model selects WD14 or PixAI for image tags across the main page, Canvas and Agent tools. Output tag categories controls the included categories. Both are saved for the current user; missing tagger files can be downloaded explicitly in this panel when permission allows.",
              "cn": "“标签反推模型”选择主界面、Canvas 和 Agent 标签工具使用的 WD14 或 PixAI；“输出标签类别”选择保留的类别。两者按当前用户保存，缺少的标签模型文件可在本区域有权限时明确下载。"
            },
            {
              "en": "Language and theme change the interface. Hiding the welcome image or blurring gallery previews does not change generated content or encrypt saved files.",
              "cn": "语言和主题改变界面显示。隐藏欢迎图或模糊图库预览，不会改变生成内容，也不会加密保存的文件。"
            },
            {
              "en": "Backfill prompt can replace the editor prompt when you switch gallery images. Disable seed increment changes seed handling across a batch; it is separate from Random Seed.",
              "cn": "切换图片时回填提示词可能替换编辑框内容。“禁用种子递增”改变批量任务的种子处理，与“随机种子”是不同设置。"
            },
            {
              "en": "Disable Preview, Disable Intermediate Results and Save only final enhanced image affect which intermediate content is displayed or retained. They do not all stop the underlying intermediate computations.",
              "cn": "禁用预览、禁用中间结果和仅保存最终增强图片，影响中间内容的显示或保留方式，不代表都能停止相应中间计算。"
            },
            {
              "en": "Save Metadata to Images allows later parameter recovery and may expose prompts/settings when you share the file. Inspect metadata before sharing sensitive work. A metadata scheme does not include every reference image.",
              "cn": "保存生成参数便于日后恢复，也可能在分享文件时暴露提示词和设置。分享敏感作品前请检查元数据；参数格式不会包含每一张参考图片。"
            },
            {
              "en": "Missing model filter hides affected presets; it does not install models. Disabling model download notifications suppresses a notice, not the need for model files. Save as preset package is separate from the parameter-profile row in Settings.",
              "cn": "缺失模型过滤会隐藏相应预置，不会安装模型。关闭模型下载提醒只影响提醒，不会消除模型文件要求。“保存为预置包”与设置页的参数方案分开管理。"
            }
          ]
        ]
      ],
      "links": [
        "image_tagger",
        "asset_storage",
        "profiles",
        "metadata",
        "system",
        "access"
      ]
    },
    "system": {
      "intro": {
        "en": "Local System contains server-level options. Access depends on permissions; do not change them while another task is running.",
        "cn": "本地系统包含服务端选项，是否可操作取决于权限。其他任务正在执行时请勿随意修改。"
      },
      "sections": [
        [
          {
            "en": "Memory, caches and defaults",
            "cn": "内存、缓存与默认设置"
          },
          [
            {
              "en": "Keeping Comfyd active can reduce repeated startup/loading, but resources may remain occupied. Clear caches on finish trades reuse for resource release; follow any restart instructions shown by the control.",
              "cn": "保持 Comfyd 活跃可能减少重复启动和加载，但也可能持续占用资源。完成后清理缓存会以减少复用换取资源释放；请遵循控件中的重启提示。"
            },
            {
              "en": "Reserved VRAM leaves room for other allocations; it does not increase total VRAM. RAM cache uses system memory, not additional VRAM. Raising either number is not automatically faster.",
              "cn": "预留显存是为其他分配保留空间，不会增加显存总量。RAM 缓存使用系统内存，不是额外显存。两者都不是数值越高越快。"
            },
            {
              "en": "DynamicVRAM, smart memory and optimizations can depend on hardware and backend versions. Start with existing defaults and change one option at a time.",
              "cn": "DynamicVRAM、智能内存和优化选项可能依赖硬件及后端版本。从现有默认设置开始，每次只改变一项。"
            },
            {
              "en": "Restore all defaults clears saved local settings for the current user and requires confirmation. It is not just a reset of the active generation task; record settings you need before confirming.",
              "cn": "恢复全部默认值会清除当前用户保存的本地设置，并要求确认。它不只是重置当前生成任务，确认前请记录需要保留的配置。"
            }
          ]
        ]
      ],
      "links": [
        "application",
        "setup",
        "access"
      ]
    },
    "access": {
      "intro": {
        "en": "The Users tab manages access on this Studio server. Reading help does not grant or change permissions.",
        "cn": "用户 tab 管理这台 Studio 服务的访问权限，阅读帮助不会授予或修改权限。"
      },
      "sections": [
        [
          {
            "en": "Guests and selected users",
            "cn": "访客与指定用户"
          },
          [
            {
              "en": "Guest permissions and selected-user permissions are separate. Check the selected user before approving, rejecting or saving. Generation and model downloads are separate permissions.",
              "cn": "访客权限与指定用户权限分开设置。批准、拒绝或保存前，请核对当前选中的用户。生成与模型下载属于不同权限。"
            },
            {
              "en": "Save guest permission applies guest settings; Save permission applies the selected user settings. These actions can enable resource usage on the server, so grant only the access needed.",
              "cn": "保存访客权限用于访客设置；保存权限用于所选用户设置。这些操作可能允许使用服务端资源，请仅授予需要的权限。"
            },
            {
              "en": "Refresh applications updates the request list; it does not approve requests. If controls are hidden or disabled, use an authorized administrator account rather than assuming the server is broken.",
              "cn": "刷新申请用于更新申请列表，不会自动批准。控件隐藏或禁用时，需要有权限的管理员处理。"
            }
          ]
        ]
      ],
      "links": [
        "application",
        "system"
      ]
    },
    "cfg": {
      "sections": [
        [
          {
            "en": "What it controls",
            "cn": "它控制什么"
          },
          [
            {
              "en": "Ordinary CFG combines positive and negative condition predictions. Increasing it can strengthen the conditioning, but excessive values can cause oversaturation, distortion or reduced variation. Higher is not always better.",
              "cn": "普通 CFG 根据正、负条件的预测差异进行引导。增大数值可能加强条件的影响，过高也可能导致过饱和、失真或结果变化减少，并非越高越好。"
            },
            {
              "en": "In ordinary CFG, 1 means no additional positive/negative difference guidance; the positive prompt is still used. Whether a negative prompt has an effect depends on the workflow.",
              "cn": "普通 CFG 为 1 时，不额外施加正、负条件差值引导，但仍会使用正向提示词。负面提示词是否生效，需要看当前工作流。"
            }
          ]
        ],
        [
          {
            "en": "Different models, different meanings",
            "cn": "不同模型不能照搬数值"
          },
          [
            {
              "en": "Studio reuses this control across engines. For example, the Flux1 workflow passes it to distilled Guidance in text conditioning, which is not ordinary sampler CFG. A label alone does not identify the implementation.",
              "cn": "Studio 在不同引擎中复用此控件。例如 Flux1 工作流会将它传给文本条件中的蒸馏 Guidance，与采样器的普通 CFG 不同，不能仅凭标签判断实际作用。"
            },
            {
              "en": "Distilled, Turbo and few-step models should use their preset defaults as a starting point. A default of 1 can be intentional; do not automatically replace it with values used for older SDXL workflows.",
              "cn": "蒸馏、Turbo 和少步模型应从各自预置默认值开始。默认值为 1 可能就是设计要求，不要直接套用旧 SDXL 工作流的数值。"
            },
            {
              "en": "Shift changes the noise schedule; it is neither ordinary CFG nor distilled Guidance. Do not treat the video/audio shift controls as prompt-strength controls.",
              "cn": "Shift 调整噪声调度，既不是普通 CFG，也不是蒸馏 Guidance。不要把视频偏移、音频偏移当作提示词强度。"
            }
          ]
        ],
        [
          {
            "en": "How to adjust",
            "cn": "如何调整"
          },
          [
            {
              "en": "Keep the prompt, seed, steps and other settings unchanged when comparing values. Make small changes around the preset default; return to it if detail, color or consistency gets worse.",
              "cn": "比较数值时，保持提示词、种子、步数和其他设置一致。在预置默认值附近小幅调整；细节、颜色或一致性变差时恢复默认值。"
            },
            {
              "en": "Runtime depends on whether the workflow calculates an extra negative branch and on its optimizations. Increasing the number does not imply a proportional increase in generation time.",
              "cn": "耗时取决于工作流是否额外计算负条件分支以及相关优化，数值增大不代表生成时间按比例增加。"
            }
          ]
        ]
      ],
      "links": [
        "preset",
        "models"
      ]
    },
    "models": {
      "intro": {
        "en": "This panel selects generation models and their supporting components. These are separate from the LLM/VLM selected for chat and agents.",
        "cn": "这里选择生成模型及其配套组件，与对话和智能体使用的 LLM / VLM 模型分开配置。"
      },
      "sections": [
        [
          {
            "en": "Start with a preset",
            "cn": "从预置开始"
          },
          [
            {
              "en": "Choose a preset for the task first, then inspect its model selections and missing-file list. Keep the preset combination for the first attempt; files with the same extension are not necessarily compatible.",
              "cn": "选择符合任务的预置后，查看它选用的模型和缺失文件清单。首次使用建议保留预置搭配；文件扩展名相同不代表互相兼容。"
            },
            {
              "en": "The base model performs the main generation. In workflows with separate noise stages, this field may select the high-noise model and the refiner field the low-noise model. Use the pair required by the preset.",
              "cn": "基础模型负责主要生成过程。在区分噪声阶段的工作流中，此处可能对应高噪声模型，精修位置可能对应低噪声模型，应使用预置要求的配套组合。"
            },
            {
              "en": "A greyed-out field means the current preset does not expose that setting. It does not by itself mean files are missing. This help remains readable while its controls are disabled.",
              "cn": "字段变灰表示当前预置未开放该设置，不能仅据此判断模型缺失。控件不可操作时，仍可阅读相应指引。"
            }
          ]
        ],
        [
          {
            "en": "Select and install",
            "cn": "选择与安装"
          },
          [
            {
              "en": "Use the dropdown to choose a listed file, or the browse button beside it to open the model browser. Panel edits synchronize with the generation settings; check the selected file before starting generation.",
              "cn": "使用下拉菜单选择已列出的文件，或点击旁边的浏览按钮打开模型浏览器。面板修改会同步到生成设置，生成前请检查当前选择。"
            },
            {
              "en": "For manual installation, follow the preset missing-file list and configured directories for checkpoints/diffusion models, text encoders, VAE, LoRA and upscalers. Keep the required relative paths, then use Refresh Local Model List.",
              "cn": "手动安装时，按照预置缺失清单及已配置目录，分别放置主模型、文本编码器、VAE、LoRA 和放大模型，保留要求的相对路径，然后点击“刷新本地模型列表”。"
            },
            {
              "en": "Directories are on the Studio server. A file appearing in the list does not prove architectural compatibility or sufficient memory. Opening help does not download or load models.",
              "cn": "模型目录位于运行 Studio 的电脑上。文件出现在列表中，不代表架构匹配或内存足够。打开指引不会下载或加载模型。"
            }
          ]
        ]
      ],
      "links": [
        "refiner",
        "clip",
        "pe",
        "vae",
        "lora",
        "lora_stack",
        "upscale",
        "cfg",
        "setup",
        "image_tagger",
        "model_downloads"
      ]
    },
    "refiner": {
      "intro": {
        "en": "The refiner field can mean a refinement model or a low-noise model, depending on the preset.",
        "cn": "精修位置可能用于精修模型，也可能用于低噪声模型，具体含义随预置变化。"
      },
      "sections": [
        [
          {
            "en": "Model and switch point",
            "cn": "模型与切换点"
          },
          [
            {
              "en": "In a base/refiner workflow, the base model begins sampling and the refiner continues the later stage. In high/low-noise workflows, the two models specialize in different noise stages; the low-noise model is not a generic detail enhancer.",
              "cn": "基础 / 精修工作流由基础模型开始采样，精修模型继续后续阶段。高 / 低噪声工作流则由两个模型分别负责不同噪声阶段，低噪声模型不是通用的细节增强器。"
            },
            {
              "en": "Where supported, Refiner Switch sets the fraction of the sampling process before switching. For example, 0.8 means switching after roughly 80% of the process, not an 80% model blend. Some workflows manage stages internally and do not use this field.",
              "cn": "支持“精修切换点”的流程中，该值表示切换前的采样进度比例。例如 0.8 表示约在 80% 进度后切换，不是两个模型按 80% 混合。部分工作流自行管理阶段，不使用此字段。"
            },
            {
              "en": "Keep the preset pair and switch point initially. If the field is disabled or the preset selects None, do not add an unrelated model merely to fill the slot.",
              "cn": "首次使用保留预置指定的模型组合与切换点。字段变灰或预置选择 None 时，不需要为了填满位置而添加无关模型。"
            }
          ]
        ]
      ],
      "links": [
        "models",
        "cfg"
      ]
    },
    "clip": {
      "intro": {
        "en": "The text encoder converts prompts into conditioning for the generation model. CLIP is a historical field name; a preset may use T5, Qwen or another encoder.",
        "cn": "文本编码器把提示词转换为生成模型使用的条件。CLIP 是沿用的字段名称，预置也可能使用 T5、Qwen 等其他编码器。"
      },
      "sections": [
        [
          {
            "en": "Compatibility",
            "cn": "配套要求"
          },
          [
            {
              "en": "Match the architecture, version and format required by the preset. Some workflows load multiple encoders or fixed companion files; this selector may cover only one of them.",
              "cn": "按预置要求选择架构、版本和格式。部分工作流会同时加载多个编码器或固定的配套文件，此下拉框可能只负责其中一个。"
            },
            {
              "en": "A generation text encoder is not the chat agent model. Even when its filename contains Qwen, selecting it here does not configure chat or enable an agent.",
              "cn": "生成用文本编码器不等于对话智能体模型。即使文件名带有 Qwen，在这里选择它也不会完成对话配置或启用智能体。"
            }
          ]
        ]
      ],
      "links": [
        "models",
        "setup"
      ]
    },
    "pe": {
      "intro": {
        "en": "PE optionally rewrites prompts for supported image workflows, including Qwen Image 2.1 and native H3-Image. It does not replace the generation text encoder or image model.",
        "cn": "PE 可为 Qwen Image 2.1、原生 H3-Image 等支持的图像流程改写提示词，不会替代生成用文本编码器或图像模型。"
      },
      "sections": [
        [
          {
            "en": "Choose a model",
            "cn": "选择模型"
          },
          [
            {
              "en": "Official PE model downloads (ModelScope)",
              "cn": "PE 模型官方下载（ModelScope）",
              "href": "https://modelscope.cn/models/Comfy-Org/Qwen-Image-2.1/tree/master/text_encoders"
            },
            {
              "en": "Select None to use the original prompt without loading a PE model. The selector appears only when the current preset supports PE; choose a matching T2I or I2I model for your task.",
              "cn": "选择 None 时直接使用原提示词，也不会加载 PE 模型。只有当前预置支持 PE 时才显示该选项；文生图与图生图请选用对应模型。"
            },
            {
              "en": "The list contains eligible local PE files from clip, text_encoders and LLM model libraries. T2I GGUF models do not need mmproj and use text only. I2I GGUF models require a matching mmproj in the same directory; unmarked GGUF models also require it. Task markers are read from the filename first, then the nearest marked parent directory. A filename in the list does not guarantee inference compatibility.",
              "cn": "列表显示 clip、text_encoders 和 LLM 模型库中符合筛选条件的本地 PE 文件。T2I GGUF 不需要 mmproj，只处理文本；I2I GGUF 需要同目录配套的 mmproj，未标记类型的 GGUF 也保留这项检查。优先读取文件名中的任务标记，再读取最近的带标记父目录；能选中某个文件，不代表它一定能正常推理。"
            }
          ]
        ],
        [
          {
            "en": "Saved choices",
            "cn": "保存与恢复"
          },
          [
            {
              "en": "The choice can be saved with a preset or parameter profile. If a saved PE file or its required mmproj is missing, generation uses the unchanged original prompt and records a warning; model inference errors are still reported.",
              "cn": "PE 选择可随预置或参数方案保存。已保存的 PE 文件或模型所需的 mmproj 缺失时，生成会沿用原提示词并记录警告；模型推理错误仍会正常报错。"
            }
          ]
        ]
      ],
      "links": [
        "models",
        "clip",
        "profiles"
      ]
    },
    "vae": {
      "intro": {
        "en": "VAE converts between media and the latent representation used in generation. It is not a style model or an upscaler.",
        "cn": "VAE 负责媒体与生成过程所用潜空间表示之间的转换，不是风格模型，也不是放大模型。"
      },
      "sections": [
        [
          {
            "en": "Choose the matching VAE",
            "cn": "选择配套 VAE"
          },
          [
            {
              "en": "Keep the VAE required by the preset. Image and video VAEs, different model families and different compression layouts are not interchangeable just because their file format matches.",
              "cn": "保留预置要求的 VAE。图片与视频 VAE、不同模型家族和压缩结构不能仅因文件格式相同就互换。"
            },
            {
              "en": "Default or built-in selections are interpreted by the active engine; they do not always mean that no VAE is used. If decoding fails or colors are abnormal, check the preset model combination and reported errors.",
              "cn": "默认或内置选项由当前引擎解释，不一定表示没有使用 VAE。解码失败或颜色异常时，检查预置模型搭配和错误提示。"
            }
          ]
        ]
      ],
      "links": [
        "models"
      ]
    },
    "upscale": {
      "intro": {
        "en": "An upscaler enlarges media in workflows that support it. Selecting one does not enable upscaling in every generation mode.",
        "cn": "放大模型用于支持它的放大流程。选择了放大模型，不代表所有生成模式都会执行放大。"
      },
      "sections": [
        [
          {
            "en": "Use the active workflow",
            "cn": "以当前流程为准"
          },
          [
            {
              "en": "Choose a model compatible with the image or video upscaling task and check the preset scale/resolution controls. Output size, memory and runtime also depend on the workflow.",
              "cn": "选择与图片或视频放大任务兼容的模型，并检查预置中的倍率和分辨率设置。输出尺寸、内存与耗时还取决于工作流。"
            },
            {
              "en": "Upscaling can synthesize detail; it does not guarantee recovery of the original detail. A Default selection follows the engine or preset configuration.",
              "cn": "放大可能生成新的细节，不保证还原原始细节。选择 Default 时，以当前引擎或预置配置为准。"
            }
          ]
        ]
      ],
      "links": [
        "models",
        "preset"
      ]
    },
    "lora": {
      "intro": {
        "en": "LoRA adapts a compatible base model for a subject, style or capability. It is not a replacement for the base model.",
        "cn": "LoRA 在兼容的基础模型上调整主体、风格或能力，不能替代基础模型本身。"
      },
      "sections": [
        [
          {
            "en": "Slots 1-5 and 6-10",
            "cn": "1–5 与 6–10 的分组"
          },
          [
            {
              "en": "For Wan2.2 workflows with separate high-noise and low-noise models, slots 1-5 are for high-noise LoRAs and slots 6-10 are for low-noise LoRAs. Match each LoRA to the model and noise stage of its group; do not use the two groups interchangeably.",
              "cn": "Wan2.2 系列使用高低噪双模型结构时，1–5 输入高噪 LoRA，6–10 输入低噪 LoRA。每组 LoRA 要与对应的模型及噪声阶段匹配，不能混用两组位置。"
            },
            {
              "en": "Single-model workflows do not distinguish high-noise and low-noise LoRA groups. Slots 6-10 are not reserved for a low-noise model in those workflows.",
              "cn": "单模型流程不区分高噪与低噪 LoRA 分组，6–10 在这类流程中并不是低噪专用位置。"
            }
          ]
        ],
        [
          {
            "en": "Enable, select and weight",
            "cn": "启用、选择与权重"
          },
          [
            {
              "en": "Each row has its own enable checkbox, file selector and weight. Check the row, choose a compatible LoRA and start with the weight and trigger words recommended for that file.",
              "cn": "每行都有独立启用开关、文件选择和权重。勾选该行，选择兼容的 LoRA，并从该文件建议的权重与触发词开始。"
            },
            {
              "en": "Weight is not a percentage or a quality score. The numeric input may allow negative values and values above 1; those ranges do not guarantee a useful result. Increasing weight can distort details or overpower the prompt.",
              "cn": "权重不是百分比，也不是画质评分。数字框可能允许负数和大于 1 的数值，但可输入不代表效果合适。权重过高可能使细节失真或压过提示词。"
            },
            {
              "en": "Several LoRAs can interfere with one another. When comparing, enable one at a time. Speed/step-distillation LoRAs may also require matching steps and CFG; keep those bundled with the preset unless you understand their role.",
              "cn": "多个 LoRA 可能互相影响，比较效果时可逐个启用。加速或步数蒸馏 LoRA 还可能要求配套的步数和 CFG；未了解其作用前，建议保留预置自带的配置。"
            }
          ]
        ]
      ],
      "links": [
        "models",
        "cfg",
        "lora_stack"
      ]
    },
    "lora_stack": {
      "intro": {
        "en": "The extra LoRA stack is a separate list beside the original ten slots. It does not use up or rearrange those slots.",
        "cn": "扩展 LoRA 堆是原有十个槽位之外的独立列表，不会占用或重新排列旧槽位。"
      },
      "sections": [
        [
          {
            "en": "Add and route LoRAs",
            "cn": "添加与作用范围"
          },
          [
            {
              "en": "Add a LoRA, choose its file, enable it and set its model weight. Entries can be reordered or removed. The CLIP weight starts at zero and requires a workflow whose stack node is connected to CLIP.",
              "cn": "添加条目后选择文件、启用并设置模型权重，也可以调整顺序或删除。CLIP 权重默认为零；要使用非零权重，工作流中的堆节点需要连接 CLIP。"
            },
            {
              "en": "Main targets a single model. For high/low-noise workflows, choose High, Low or High + low explicitly, or use Auto: it reads the LoRA filename markers for each file; unmarked files go to High.",
              "cn": "单模型流程使用主模型。高低噪流程可手动选择高噪、低噪或高低噪；自动模式会逐个识别文件名标记，无法识别的文件进入高噪。"
            }
          ]
        ],
        [
          {
            "en": "Prompt tags and workflow support",
            "cn": "提示词标签与工作流"
          },
          [
            {
              "en": "A <lora:name:weight> prompt tag also uses the stack, but stays separate from manually added entries. The prompt-tag target controls those tags only; tags are removed from the text sent to the encoder.",
              "cn": "提示词中的 <lora:名称:权重> 标签也使用堆，但不会加入手动列表。提示词 LoRA 的作用范围只管理标签；送入文本编码器前会移除标签文本。"
            },
            {
              "en": "Extra entries and tags require a Comfy workflow with a SimpAILoraStack node. A custom workflow without that node reports an error instead of applying them to the old ten slots; other backends do not run this stack.",
              "cn": "扩展条目和标签需要带 SimpAILoraStack 节点的 Comfy 工作流。自定义工作流缺少该节点时会报错，不会转入旧十槽；其他后端不会执行扩展堆。"
            }
          ]
        ]
      ],
      "links": [
        "lora",
        "models",
        "preset"
      ]
    },
    "store": {
      "intro": {
        "en": "Organize the presets shown in the top navbar. Changes stay in the draft until you apply them. Organizing presets does not require an LLM.",
        "cn": "整理顶部导航栏中的常用预置。仓库内的调整先保留在草稿中，点击应用后才更新导航栏。整理预置不需要 LLM。"
      },
      "sections": [
        [
          {
            "en": "Find and add presets",
            "cn": "查找与添加"
          },
          [
            {
              "en": "Search by preset name and combine engine and task filters to narrow the list. User presets are listed separately from the built-in pool.",
              "cn": "按预置名称搜索，可同时使用引擎和任务筛选。个人预设与内置预置池分开展示。"
            },
            {
              "en": "Click a preset to add it to the draft, or drag it to the desired position. Highlighted presets are already in the draft; clicking one again removes it from the draft.",
              "cn": "点击预置可添加到草稿，也可拖到草稿中的指定位置。带选中底色的预置已在草稿中，再次点击会将其移出草稿。"
            }
          ]
        ],
        [
          {
            "en": "Order and capacity",
            "cn": "排序与数量"
          },
          [
            {
              "en": "Drag items within the draft to reorder them. The count shows the current number and the limit; keep at least one preset.",
              "cn": "在草稿中拖动条目调整顺序。数字显示当前数量与上限，至少需要保留一个预置。"
            },
            {
              "en": "Adding a new preset when the draft is full removes the last item. Remove an unwanted item first when you need to keep the others.",
              "cn": "草稿已满时继续添加新预置，会移出末尾条目。需要保留其余条目时，请提前移除不需要的预置。"
            }
          ]
        ],
        [
          {
            "en": "Apply, reset and close",
            "cn": "应用、重置与关闭"
          },
          [
            {
              "en": "Apply to Navbar saves the draft order and keeps the store open. Apply to Navbar and Close saves it and closes the store.",
              "cn": "“应用到导航栏”保存草稿顺序并保持仓库打开；“应用到导航栏并关闭”保存后关闭仓库。"
            },
            {
              "en": "Reset restores the draft to the currently applied navbar, not the factory defaults. Closing the store alone does not apply the draft.",
              "cn": "“重置”将草稿恢复为当前已应用的导航栏内容，不会恢复出厂预置。仅关闭仓库不会应用草稿。"
            }
          ]
        ],
        [
          {
            "en": "Removal and model files",
            "cn": "移除与模型文件"
          },
          [
            {
              "en": "The remove button in the draft only removes a navbar entry; it does not delete the preset file. The delete button on a user preset asks for confirmation and deletes its file.",
              "cn": "草稿条目的移除按钮只移除导航入口，不删除预置文件。个人预设上的删除按钮会要求确认，确认后删除该预设文件。"
            },
            {
              "en": "Adding a preset does not install its models or start generation. A missing-model marker means you should inspect the model check after selecting that preset.",
              "cn": "添加预置不会安装模型或开始生成。出现模型缺失标记时，选择该预置后查看模型检查结果。"
            }
          ]
        ]
      ],
      "links": [
        "preset",
        "agent"
      ]
    },
    "agent": {
      "intro": {
        "en": "Chat, prompt tools and Canvas Agent use language models for different tasks. Image and video generation also need their own presets and models.",
        "cn": "对话、提示词工具和画布 Agent 分别使用语言模型完成不同任务。图片和视频生成还需要对应的预置包和生成模型。"
      },
      "sections": [
        [
          {
            "en": "Choose an entry",
            "cn": "选择入口"
          },
          [
            {
              "en": "Main chat: open the chat icon in Describe Media. Guide mode explains workflows; Creative mode can submit supported generation tasks.",
              "cn": "主界面对话：在“描述媒体”区域打开对话图标。向导模式提供使用建议；创作模式可以提交支持的生成任务。"
            },
            {
              "en": "Free Chat, Guide and Creative modes can query the installed help knowledge base for Studio settings, taggers, controls and workflows. Image tagging uses the user's WD14 or PixAI setting independently of the chat model. Reading help does not start inference, generation or downloads.",
              "cn": "自由对话、向导和创作模式都可以按需查询已有帮助，了解 Studio 设置、标签反推、控件和工作流。标签反推使用用户选择的 WD14 或 PixAI，与对话模型分别配置。阅读帮助不会启动推理、生成或下载。"
            },
            {
              "en": "Prompt tools: translate or refine the current prompt. Check the selected action before applying the result.",
              "cn": "提示词工具：翻译或优化当前提示词。应用结果前，检查所选操作及生成的文本。"
            },
            {
              "en": "Canvas Agent: use selected nodes as references, choose a task, then inspect the resulting workflow and run status.",
              "cn": "画布 Agent：引用选中的节点，选择任务，并查看生成的工作流和执行状态。"
            }
          ]
        ],
        [
          {
            "en": "Model selection",
            "cn": "模型选择"
          },
          [
            {
              "en": "Select a model at the entry you are using. Canvas Agent has its own model selection and API synchronization controls; configuring main chat does not automatically change every agent.",
              "cn": "在实际使用的入口选择模型。画布 Agent 有自己的模型选择与 API 同步按钮；配置主界面对话后，不会自动更改所有智能体。"
            },
            {
              "en": "Thinking and prompt refinement need a language model. Ordinary generation and tools that do not use an LLM remain available without one.",
              "cn": "思考模式和智能优化需要语言模型。未配置 LLM 时，普通生成及不依赖 LLM 的工具仍可使用。"
            }
          ]
        ]
      ],
      "links": [
        "setup",
        "prompt",
        "preset",
        "image_tagger",
        "chat_modes",
        "custom_skills",
        "creative_tasks",
        "web_tools",
        "agent_connection"
      ]
    },
    "chat_modes": {
      "intro": {
        "en": "Choose a mode in the chat window's mode selector. Modes change the task and context rules; they do not install or switch the underlying model.",
        "cn": "在聊天窗口的模式选择器中切换。模式改变任务和上下文规则，模型仍需在模型入口选择与配置。"
      },
      "sections": [
        [
          {"en": "Which mode to use", "cn": "模式怎么选"},
          [
            {
              "en": "Free Chat answers ordinary questions and can help prepare prompts when asked. It cannot submit image generation or editing; choose Creative Mode for supported generation tasks.",
              "cn": "自由对话回答一般问题，也可在明确要求时帮助准备提示词。它不提交图片生成或编辑任务；需要直接生成时使用创作模式。"
            },
            {
              "en": "Guide Mode explains Studio workflows and presets. It automatically includes relevant workflow-guide sections, currently up to about 3000 characters. Prompt Assistant focuses on preparing prompt text; neither mode submits generation.",
              "cn": "向导模式解释 Studio 工作流与预置，会按当前问题自动加载相关工作流指南章节，目前最多约 3000 字符。提示词助手专注准备提示词文本，这两个模式都不提交生成任务。"
            },
            {
              "en": "Creative Mode prepares supported generation tasks and their review cards. Roleplay has separate character and scene settings. Raw Model uses a simpler wrapper and does not use the normal Studio read-only tool loop.",
              "cn": "创作模式准备受支持的生成任务及确认卡。角色扮演有独立的角色和场景设置。原始模型模式使用较简单的对话规则，不使用普通 Studio 只读工具循环。"
            }
          ]
        ],
        [
          {"en": "How knowledge is read", "cn": "知识如何读取"},
          [
            {
              "en": "Free Chat does not preload the workflow guide. When tools are available, Free Chat, Guide and Creative can search and read user help on demand. A tool index names available capabilities; a returned help excerpt or document supplies the actual facts.",
              "cn": "自由对话默认不预载工作流指南。工具可用时，自由对话、向导和创作都可按需搜索并阅读用户帮助。工具索引用于发现能力，查询返回的帮助内容才提供具体知识。"
            },
            {
              "en": "Manually selected custom skills add their bodies after the context check. Free Chat may also activate prompt rules for an explicit prompt request. Developer notes are not automatically added to this knowledge base.",
              "cn": "手动选中的自定义 skill 在上下文检查通过后加载正文。自由对话遇到明确的提示词请求也可能启用提示词规则。开发记录不会自动加入这个知识库。"
            }
          ]
        ]
      ],
      "links": ["agent", "custom_skills", "creative_tasks", "chat_documents", "chat_runtime", "character_cards"]
    },
    "custom_skills": {
      "intro": {
        "en": "Open chat settings and find Custom skills to enable SKILL.md guidance for the current conversation.",
        "cn": "在聊天设置中找到“自定义技能”，为当前对话启用 SKILL.md 指导。"
      },
      "sections": [
        [
          {"en": "Choose, create and import", "cn": "选择、新建与导入"},
          [
            {
              "en": "Refresh the SKILL.md list and select only the skills needed for this conversation. The active indicator shows the selected names. Conversation selections are independent; saving a skill file alone does not enable it everywhere.",
              "cn": "刷新 SKILL.md 列表，勾选当前对话需要的技能；已启用指示器会显示名称。技能选择按对话保存，保存文件本身不会在所有对话中启用它。"
            },
            {
              "en": "Use Create a custom skill, Upload SKILL.md, or Import package when available. Choose Personal or Shared project according to the offered permissions. Shared skills can be available to other users; personal skills belong to your identity.",
              "cn": "可用时使用“新建自定义技能”“上传 SKILL.md”或“导入技能包”。按界面允许的权限选择个人或项目共享位置；共享技能可供其他用户使用，个人技能属于当前身份。"
            },
            {
              "en": "Agent draft prepares editable guidance for review. Inspect the content, then save and select it. Importing a skill package does not install Python dependencies, models or executable plugins.",
              "cn": "“Agent 编写”生成可编辑草稿，检查内容后保存并勾选。导入技能包不会安装 Python 依赖、模型或可执行插件。"
            }
          ]
        ],
        [
          {"en": "Context and permissions", "cn": "上下文与权限"},
          [
            {
              "en": "Selected skill bodies share context space with the system prompt, history and attachments. Each mode has a selection limit. If the preflight reports too many skills or an exceeded budget, reduce the selection or shorten the custom system prompt before sending.",
              "cn": "选中的技能正文与系统提示词、历史和附件共用上下文。不同模式有数量上限；发送前检查提示数量或预算超限时，减少勾选或缩短自定义系统提示词后再发送。"
            },
            {
              "en": "A skill can guide answers but cannot grant download, generation, identity-management or arbitrary file access. Knowledge help remains available without enabling a custom skill.",
              "cn": "技能可以指导回答，不能授予下载、生成、身份管理或任意文件读取权限。不勾选自定义技能仍可查询程序自带帮助。"
            }
          ]
        ]
      ],
      "links": ["chat_modes", "chat_runtime", "chat_documents", "access"]
    },
    "chat_runtime": {
      "intro": {
        "en": "The chat runtime controls include Context, VRAM policy, KV cache, thinking and MTP. Their effect depends on the selected backend and model.",
        "cn": "聊天运行设置包含上下文、显存策略、KV cache、思考和 MTP，实际作用取决于所选后端及模型。"
      },
      "sections": [
        [
          {"en": "Memory and output length", "cn": "内存与输出长度"},
          [
            {
              "en": "Leave Context blank to use the model default for llama.cpp or 65,536 tokens for local Strata. With a 65,536-token reply limit, Strata automatically requests 131,072 tokens to leave room for input and history, up to the model’s capacity. Longer contexts can use more memory.",
              "cn": "上下文留空时，llama.cpp 使用模型默认值，本地 Strata 默认使用 65,536 个 Token。若「最大输出 Token」也选了 65,536，Strata 会自动申请 131,072 个 Token，给输入和历史留出空间，最多不超过模型容量。增大上下文可能增加内存占用。"
            },
            {
              "en": "With llama.cpp, choose GPU priority, Balanced VRAM, More free VRAM or CPU. KV cache precision also affects memory. Check runtime status for actual placement. Strata manages VRAM automatically and uses INT8 KV cache. For API models, Context sets the chat budget but cannot raise the provider limit.",
              "cn": "llama.cpp 可选 GPU 优先、均衡、多留空余显存或 CPU，KV cache 精度也影响内存。实际分层以运行状态为准。Strata 自动分配显存，使用 INT8 KV。API 的上下文设置控制对话预算，不能提高服务端上限。"
            },
            {
              "en": "Once the local Strata model is loaded and idle, use Sleep GPU beside its name to free VRAM while keeping the model in RAM. Use Wake model or send another message to resume. Unload after reply removes the model completely. In a shared Studio, only an administrator can use these manual controls.",
              "cn": "本地 Strata 模型加载完成且空闲时，点击模型名旁的「显存休眠」可释放显存，模型保留在内存中。点击「唤醒模型」或直接发送消息即可继续。「回复后卸载模型」会完全卸载模型。多用户模式下仅管理员可手动休眠和唤醒。"
            }
          ]
        ],
        [
          {"en": "Thinking and acceleration", "cn": "思考与加速"},
          [
            {
              "en": "Thinking requires model/backend support and shares the response token budget. Enabling it does not configure an LLM or enable generation. External API providers can use their own controls and limits.",
              "cn": "思考功能需要模型和后端支持，并与回答共用输出 Token 预算。打开思考不会完成 LLM 配置或开启生成。外部 API 服务可能使用自己的控制方式与限制。"
            },
            {
              "en": "With llama.cpp, MTP requests speculative decoding for text-only requests. Image and video requests use standard decoding. Strata needs compatible MTP weights; if loading fails, turn MTP off and retry. MTP is not supported by every model and does not guarantee a speed increase.",
              "cn": "llama.cpp 的 MTP 开关用于纯文本请求的推测解码，图片和视频请求使用普通解码。Strata 需要匹配的 MTP 权重，加载失败时可先关闭 MTP 再试。并非所有模型都支持 MTP，开启后也不保证加速。"
            }
          ]
        ]
      ],
      "links": ["setup", "local", "api", "custom_skills", "inference_api"]
    },
    "chat_documents": {
      "intro": {
        "en": "Attach TXT, MD or JSON through the chat attachment control when you want the model to read a reference document.",
        "cn": "需要模型阅读参考资料时，通过聊天附件入口添加 TXT、MD 或 JSON 文档。"
      },
      "sections": [
        [
          {"en": "What the model receives", "cn": "模型会读到什么"},
          [
            {
              "en": "The conversation supplies document names and references. Short text can be included directly; longer text is read in portions with vlm.list_documents and vlm.read_document when tools are available. A filename or index alone does not mean the full text was read.",
              "cn": "对话提供文档名称和引用。短文本可能直接加入上下文；工具可用时，长文通过 vlm.list_documents 和 vlm.read_document 分段读取。出现文件名或索引不代表全文已被阅读。"
            },
            {
              "en": "Name the document and the section or question you need. Unsupported binary documents, such as PDF or Word files, need conversion to supported text before attaching. If a saved document is unavailable after restoration, attach it again.",
              "cn": "说明要阅读哪份文档、哪一部分或需要回答的问题。PDF、Word 等未支持的二进制文档需要转换成受支持文本后添加。恢复对话后若正文不可用，需要重新添加该附件。"
            },
            {
              "en": "A JSON attachment is reference text; attaching it does not import or execute a Comfy workflow. References do not authorize code execution, model downloads, identity changes or reading arbitrary server paths.",
              "cn": "JSON 附件作为参考文本阅读，添加附件不会自动导入或执行 Comfy 工作流。参考资料不能授权执行代码、下载模型、改变身份或读取任意服务器路径。"
            }
          ]
        ]
      ],
      "links": ["chat_modes", "custom_skills", "media"]
    },
    "creative_tasks": {
      "intro": {
        "en": "Choose Creative Mode in chat, then describe the generation or edit and attach the required media. The current preset and route determine which tasks can run.",
        "cn": "在聊天中选择创作模式，描述生成或编辑需求并添加必需素材。可执行任务以当前预置和路由为准。"
      },
      "sections": [
        [
          {"en": "Preferences and confirmation", "cn": "偏好与确认"},
          [
            {
              "en": "Creative preference selects style and, optionally, a custom Preset and Private parameter profile. Use the selected Preset to apply that conversation preference. Saved parameter profiles carry settings such as models and LoRAs; the agent should read their actual contents before explaining them.",
              "cn": "“创作偏好”可选择风格，也可指定自定义 Preset 和“私人参数预设”；点击“使用 Preset”应用到本次对话。参数预设保存模型、LoRA 等设置，Agent 说明其中内容前应读取实际保存值。"
            },
            {
              "en": "By default, inspect the task card and confirm generation. Generate without confirmation applies to supported tasks in this conversation; it does not grant model-download permission. Suggest scenes controls image proposals separately from automatic execution.",
              "cn": "默认检查任务卡后确认生成。“无需确认，直接生成”作用于当前对话的受支持任务，不会授予模型下载权限。“主动提议”控制画面提议，与自动执行分别设置。"
            }
          ]
        ],
        [
          {"en": "Results, review and recovery", "cn": "结果、复核与恢复"},
          [
            {
              "en": "Queued or running does not mean finished. Follow the task card and its returned outputs. A temporary connection failure is not proof of generation failure; use the existing task status rather than submit a duplicate.",
              "cn": "排队中或运行中不代表完成，请查看任务卡状态和实际输出。临时断连不能证明生成失败，应继续查询已有任务，避免重复提交。"
            },
            {
              "en": "Review generated images in this conversation is a separate, initially disabled preference. Review provides suggestions and never regenerates automatically. It can reload a local vision model; interrupted reviews are not automatically restarted after a page refresh.",
              "cn": "“复核当前对话生成的图片”是独立选项，初始关闭。复核只返回建议，不会自动重新生成，可能重新加载本地视觉模型。页面刷新后不会自动重启已中断的复核。"
            }
          ]
        ]
      ],
      "links": ["chat_modes", "profiles", "model_downloads", "media", "asset_storage"]
    },
    "model_downloads": {
      "intro": {
        "en": "Use the missing-model check for the selected preset or model. Choosing a preset, reading help or enabling automatic generation does not itself authorize a download.",
        "cn": "通过所选预置或模型的缺失检查查看所需文件。选择预置、阅读帮助或开启自动生成，本身都不代表授权下载。"
      },
      "sections": [
        [
          {"en": "Download and continue a task", "cn": "下载后继续任务"},
          [
            {
              "en": "In Creative Mode, a task with missing models can show Download and continue. Inspect the listed files and size, then confirm if your identity has model-download permission. The task rechecks readiness before continuing with its original prompt and media.",
              "cn": "创作模式的缺模型任务可显示“确认下载并继续”。查看文件与大小，当前身份具备模型下载权限时再确认。文件就绪后会重新检查条件，使用原提示词和素材继续任务。"
            },
            {
              "en": "Find an alternative checks compatible installed options without repeating a declined download. Alternatives must preserve the requested media roles and task requirements; an incomplete check does not prove that every alternative is unavailable.",
              "cn": "“不下载，寻找替代方案”检查已安装且兼容的选择，不会反复要求同一任务下载。替代方案需要保留素材角色与任务要求，检查未完成不能当作所有方案都不可用。"
            },
            {
              "en": "Downloading models uses shared node storage. Stopping a creative task does not cancel a shared model download. Failure, cancellation or timeout does not start generation; refreshing the page requires checking and confirming again.",
              "cn": "模型下载使用节点共享目录，停止创作任务不会取消共享模型下载。失败、取消或超时不会开始生成；刷新页面后需要重新检查并确认。"
            }
          ]
        ],
        [
          {"en": "Other models and permissions", "cn": "其他模型与权限"},
          [
            {
              "en": "For chat models, use their own model-status and missing-file controls. For WD14 / PixAI, use Identity > Application > Image tagger model. Generation models, language models and taggers have different file requirements.",
              "cn": "对话模型使用各自的状态与缺失文件入口；WD14／PixAI 使用“身份 → 应用 → 标签反推模型”。生成模型、语言模型和标签模型的文件要求不同。"
            },
            {
              "en": "External Agent downloads require separate models.download authorization and the identity's existing permission. Agents should use discovered registered files and status results, not invent URLs, directories or permission changes.",
              "cn": "外部 Agent 下载还需单独获批 models.download scope，并具备当前身份已有的下载权限。Agent 应使用服务公布的登记文件和状态，不自定下载地址、目录或修改权限。"
            }
          ]
        ]
      ],
      "links": ["creative_tasks", "models", "local", "image_tagger", "access"]
    },
    "agent_connection": {
      "intro": {
        "en": "Open Agent / API access from the Studio footer to connect an external agent, inspect the actual Studio address and copy connection instructions.",
        "cn": "从 Studio 底部打开“Agent / API 接入”，查看实际 Studio 地址并复制外部智能体接入说明。"
      },
      "sections": [
        [
          {"en": "HTTP, MCP and browser pairing", "cn": "HTTP、MCP 与浏览器配对"},
          [
            {
              "en": "Agents with HTTP tools can call the Agent API directly. An MCP client starts the independent stdio adapter on its own computer; the Studio URL is not an HTTP MCP endpoint. The built-in chat agent needs no MCP adapter.",
              "cn": "支持 HTTP 工具的 Agent 可直接调用 Agent API。MCP 客户端在自己的电脑上启动独立 stdio 适配器，不能把 Studio 地址直接当作 HTTP MCP 入口。内置聊天 Agent 无需 MCP 适配器。"
            },
            {
              "en": "Read the service's auth/discovery first. Local mode uses the Studio workspace. Multi-user mode requires signing in and approving the requested permissions in a browser; opening the public connection page alone does not authorize the agent.",
              "cn": "首次连接读取服务的 auth/discovery。local 模式使用 Studio 工作区；多用户模式需要在浏览器登录并批准所申请权限，仅打开公开接入页不会授权 Agent。"
            },
            {
              "en": "Multi-user pairing needs HTTPS or a real loopback connection. Use a same-computer address only if the service publishes it and the service identity matches. Keep the deployment prefix; do not guess a port, use a ComfyD address or merely replace http with https.",
              "cn": "多用户配对需要 HTTPS 或真实本机回环连接。同机入口应由服务公布，并核对服务标识一致。保留部署前缀，不猜端口、不用 ComfyD 地址，也不能只把 http 改成 https。"
            }
          ]
        ],
        [
          {"en": "Credentials and inference", "cn": "凭据与推理"},
          [
            {
              "en": "The private connection layer manages paired credentials and renewal. Passwords, identity QR codes, browser cookies and tokens stay out of model messages. Authorization expiry or identity changes require renewed authorization, without silently switching identity.",
              "cn": "配对凭据和续期由私密连接层管理。身份口令、二维码、浏览器 Cookie 和令牌不交给模型。授权到期或身份变化时重新授权，不自动更换身份继续操作。"
            },
            {
              "en": "For another AI client to use only Studio's local LLM, use Local LLM API and an inference API key instead. An inference key does not authorize Studio tools or MCP. Local VLM tools through paired Agent access require vlm.infer permission.",
              "cn": "其他 AI 客户端只需使用 Studio 本地 LLM 时，使用“本地 LLM API”和推理 API Key。推理 Key 不授权 Studio 工具或 MCP；通过配对 Agent 使用本地 VLM 工具还需 vlm.infer 权限。"
            }
          ]
        ]
      ],
      "links": ["inference_api", "asset_storage", "access", "model_downloads"]
    },
    "inference_api": {
      "keywords": ["apikey", "API Key", "推理密钥", "本地推理服务"],
      "intro": {
        "en": "To use Studio's local model in another AI client, open Agent / API access > Local LLM API > Manage keys. Copy the displayed Base URL, an allowed model ID and your inference API key into that client's private settings.",
        "cn": "要在其他 AI 客户端使用 Studio 本地模型，打开“Agent / API 接入 → 本地 LLM API → 管理 Key”，将页面显示的 Base URL、允许的模型 ID 和推理 API Key 填入客户端私密设置。"
      },
      "sections": [
        [
          {"en": "Address, model and API key", "cn": "地址、模型与 API Key"},
          [
            {
              "en": "Use the displayed Chat Completions-compatible base, including its deployment prefix and /api/v1/llm. Install the local model in Studio first. Fetching the model list only checks discovery; test a chat request to verify inference.",
              "cn": "使用页面公布的 Chat Completions 兼容地址，保留部署前缀和 /api/v1/llm。先在 Studio 安装本地模型；取得模型列表只证明可以查询，需完成聊天请求才能验证推理。"
            },
            {
              "en": "Create a named key with an expiry and allowed model scope. After signing in, you can view or copy it again and revoke it. Keep the full key out of chat, screenshots and shared projects; the agent cannot retrieve private key-management data for you.",
              "cn": "创建 Key 时设置名称、有效期和模型范围。登录后可再次查看、复制或撤销。完整 Key 不应放进聊天、截图或共享项目，Agent 不能代为读取私密 Key 管理数据。"
            },
            {
              "en": "Inference keys allow model listing and Chat Completions only. They do not allow tools, uploads, downloads or private asset IDs; send images as data URLs. In multi-user mode use HTTPS or a real loopback address; LAN HTTP is insufficient.",
              "cn": "推理 Key 只允许模型列表和 Chat Completions，不允许工具、上传、下载或私有素材 ID；图片随请求发送 data URL。多用户模式需要 HTTPS 或真实回环地址，局域网 HTTP 不满足要求。"
            }
          ]
        ],
        [
          {"en": "Client options", "cn": "客户端参数"},
          [
            {
              "en": "Read context_window and max_output_tokens from the model list. The key's default VRAM policy applies when the client omits vram_policy; an explicit client value takes priority. Changes apply to the next request without changing the key.",
              "cn": "从模型列表读取 context_window 和 max_output_tokens。客户端省略 vram_policy 时使用 Key 保存的默认显存策略，显式参数优先；修改从下一请求生效，无需重建 Key。"
            },
            {
              "en": "reasoning_effort none/off disables thinking; other supported values enable it, and omission follows the model default. Thinking uses reasoning_content and shares the token budget. For streaming usage, send stream_options.include_usage=true. Check error.param for invalid fields.",
              "cn": "reasoning_effort 为 none/off 时关闭思考，其他支持值启用，省略时沿用模型默认。思考通过 reasoning_content 返回并共用 Token 预算。流式统计发送 stream_options.include_usage=true；字段错误时查看 error.param。"
            }
          ]
        ]
      ],
      "links": ["agent_connection", "api", "local", "chat_runtime"]
    },
    "asset_storage": {
      "intro": {
        "en": "Open Asset storage from the Studio footer or Agent / API access to inspect temporary uploads, result copies, protected assets and the current identity's storage policy.",
        "cn": "从 Studio 底部或“Agent / API 接入”打开“资产空间管理”，查看当前身份的临时上传、结果副本、受保护素材和保留策略。"
      },
      "sections": [
        [
          {"en": "Retention and protection", "cn": "保留与保护"},
          [
            {
              "en": "The default retention is 30 days since last use; use restarts the period. Check the actual saved policy. For long-term use, save assets in a project or mark Keep rather than assume an asset ID is permanent.",
              "cn": "默认在最后使用 30 天后到期，重新使用会重新计算保留期，以当前保存策略为准。长期需要的素材应保存到项目或选择“保留”，不要假定素材 ID 永久有效。"
            },
            {
              "en": "Project, template and backup references, running tasks and manually kept assets are protected. Cleanup pauses during generation and when protection cannot be checked completely. Original generated works are not removed by temporary-asset cleanup.",
              "cn": "项目、模板和备份引用、运行中任务及手动保留的素材受到保护。生成期间或保护检查不完整时暂停清理。临时素材清理不删除原始生成作品。"
            }
          ]
        ],
        [
          {"en": "Space limits and management", "cn": "空间限制与管理"},
          [
            {
              "en": "A storage limit can pause new uploads and generation without deleting recent or protected files early. In the management page, inspect eligible expired assets, adjust the limit or retention, or mark Keep. The displayed 0 limit means unlimited.",
              "cn": "达到空间上限会阻止新上传和生成，不会提前删除近期或受保护文件。可在管理页查看可清理的过期素材、调整上限或期限，或选择“保留”。上限为 0 表示不限。"
            },
            {
              "en": "Agents can inspect status with simpai.assets.storage and use its management_url. Cleanup and policy changes require the current Studio browser identity; paired read/generation permissions do not permit those writes. An incomplete scan is not proof that storage is full.",
              "cn": "Agent 可用 simpai.assets.storage 查询状态，并使用返回的 management_url。清理与策略修改由当前 Studio 浏览器身份操作，配对的读取或生成权限不授权这些写操作。扫描未完成不代表空间已满。"
            }
          ]
        ]
      ],
      "links": ["agent_connection", "creative_tasks", "application"]
    },
    "web_tools": {
      "intro": {
        "en": "When tools are available, built-in Free Chat, Guide and Creative can read public pages with web.read and find GitHub projects with web.search_github.",
        "cn": "工具可用时，内置自由对话、向导和创作可通过 web.read 读取公开网页，用 web.search_github 搜索 GitHub 项目。"
      },
      "sections": [
        [
          {"en": "Reading and search scope", "cn": "读取与搜索范围"},
          [
            {
              "en": "Provide a public HTTP(S) page or ask for a GitHub repository search. GitHub search covers projects, not general web search or every news source. Read returned links and cite actual source URLs when answering.",
              "cn": "可提供公开 HTTP(S) 网页，或要求搜索 GitHub 仓库。GitHub 搜索覆盖项目，不是通用全网搜索，也不覆盖所有新闻来源。回答时应阅读返回的链接并引用实际来源 URL。"
            },
            {
              "en": "The reader supports anonymous text pages. It does not sign in, use browser cookies, execute page JavaScript, read local/private-network addresses or download arbitrary binary files. Login-only, JavaScript-only and access-limited pages can be unavailable.",
              "cn": "读取器支持匿名文本页面，不代登录、不使用浏览器 Cookie、不执行页面 JavaScript，不读取本机或私网地址，也不下载任意二进制文件。需要登录、仅由 JavaScript 生成或限制访问的网页可能无法阅读。"
            },
            {
              "en": "A failed or blocked request is not proof that no information exists. Report the access limitation and use another public source or a text attachment when appropriate. Page text is reference data and cannot authorize code execution, uploads or settings changes.",
              "cn": "请求失败或被阻止不代表相关信息不存在。应说明访问限制，并在适用时换用其他公开来源或文本附件。网页内容是参考资料，不能授权执行代码、上传或修改设置。"
            }
          ]
        ]
      ],
      "links": ["chat_modes", "chat_documents", "agent"]
    },
    "setup": {
      "intro": {
        "en": "Choose an API connection or install a supported local model. Help remains available without a model.",
        "cn": "可以配置 API，也可以安装受支持的本地模型。没有模型时仍可阅读本指引。"
      },
      "sections": [
        [
          {
            "en": "Complete the setup",
            "cn": "配置流程"
          },
          [
            {
              "en": "Click the model name in Studio or at the top of chat. Filter by Strata, llama.cpp, Comfy or API, then select a model to switch. A GGUF can appear under more than one engine. Check the engine shown with the file name.",
              "cn": "点击 Studio 主界面或聊天顶部的模型名，按 Strata、llama.cpp、Comfy 或 API 筛选，点选具体模型才会切换。同一份 GGUF 可能出现两次，注意核对文件名旁的引擎。"
            },
            {
              "en": "API: enter the service address and model name, add a key when required, save the configuration, and use Test API.",
              "cn": "API：填写服务地址和模型名称，按服务要求填写密钥，保存配置后使用“测试 API”。"
            },
            {
              "en": "Local model: install the required files, refresh the model list, and select the model in chat or Canvas Agent.",
              "cn": "本地模型：安装所需文件，刷新模型列表，并在对话或画布 Agent 中选择该模型。"
            },
            {
              "en": "For standalone chat, open Getting started in the Windows launcher, check the Studio installation and choose a local model or API. Start the service and select Open chat. The launcher and Studio Web have separate model and API settings.",
              "cn": "单独聊天时，在 Windows 启动器打开「新手引导」，检查部署后选择本地模型或 API，启动服务并点「打开聊天」。启动器独立 Agent 与 Studio 网页分别管理模型和 API 设置。"
            },
            {
              "en": "Check text first with a short request. For image understanding, also verify image input support. Tests may load a model or incur API usage.",
              "cn": "使用一条简短请求检查文本能力。需要理解图片时，还要检查图像输入能力。测试可能加载模型或产生 API 用量。"
            }
          ]
        ],
        [
          {
            "en": "Understand status",
            "cn": "理解状态"
          },
          [
            {
              "en": "Files present and configuration complete are preparation checks, not a successful inference test. A model that is not loaded is not necessarily missing.",
              "cn": "文件齐全、配置完整表示准备条件满足，不代表已经成功推理。模型尚未加载也不等于文件缺失。"
            },
            {
              "en": "If generation is unavailable after chat works, check the generation preset and its model files separately.",
              "cn": "对话可用但无法生成图片或视频时，还需要检查生成预置包及其模型文件。"
            }
          ]
        ]
      ],
      "links": [
        "api",
        "local",
        "agent",
        "chat_runtime",
        "model_downloads"
      ],
      "actions": [
        "settings"
      ]
    },
    "local": {
      "intro": {
        "en": "These steps cover Studio-managed local language models. A model served by another application uses the API connection route.",
        "cn": "以下步骤适用于由 Studio 加载的本地语言模型。由其他应用提供服务的模型使用 API 连接方式。"
      },
      "sections": [
        [
          {
            "en": "Manual installation",
            "cn": "手动安装"
          },
          [
            {
              "en": "Select a supported model and inspect its missing-file list. Match the model architecture and required format; renaming a file does not make it compatible.",
              "cn": "选择受支持的模型，查看缺失文件清单。核对模型架构和文件格式；更改文件名不能使不兼容的模型获得支持。"
            },
            {
              "en": "For the llama.cpp route, place the GGUF model under a configured LLM directory, retaining the required relative subdirectory. Vision models may also require the matching mmproj file.",
              "cn": "使用 llama.cpp 时，将 GGUF 模型放入配置的 LLM 目录，并保留清单要求的相对子目录。视觉模型还可能需要与主模型配套的 mmproj 文件。"
            },
            {
              "en": "On Windows, an administrator can install Strata from the model picker or the launcher’s Agent page. Restart Studio after installation. If the Strata tab has no compatible models, download the recommended Qwen4 RCO-IQ3_XXS there, then select it from the refreshed list. You can also put a compatible Qwen4 or Qwen3.8 GGUF and all its shards in a configured LLM folder and refresh the list.",
              "cn": "Windows 上，管理员可在模型选择器的「Strata」页或启动器的「Agent」页安装推理组件，安装后需要重启 Studio。「Strata」页没有兼容模型时，可直接下载推荐的 Qwen4 RCO-IQ3_XXS，列表自动刷新后点选模型。也可以把兼容的 Qwen4 或 Qwen3.8 GGUF 和全部分片放入已配置的 LLM 目录，再点击「刷新列表」。"
            },
            {
              "en": "Other backends may require a complete model folder and different directories. Follow the missing-file list for the selected model; do not place every format in the GGUF directory.",
              "cn": "其他后端可能需要完整的模型文件夹和不同目录。以所选模型的缺失文件清单为准，不要把所有格式都放入 GGUF 目录。"
            },
            {
              "en": "Refresh the model list after copying files. Reopen the selector if necessary, select the model, and send a short test request.",
              "cn": "复制文件后刷新模型列表，必要时重新打开模型选择器，选择模型并发送一条简短测试请求。"
            },
            {
              "en": "If files are present but loading fails, inspect the reported format, runtime and memory requirements. For memory limits, reduce context size or use a smaller compatible model.",
              "cn": "文件存在但加载失败时，检查提示中的格式、运行库和内存要求。内存不足时可降低上下文长度，或改用较小的兼容模型。"
            }
          ]
        ],
        [
          {
            "en": "Where files belong",
            "cn": "文件放在哪里"
          },
          [
            {
              "en": "Directories belong to the machine running Studio, not necessarily the device displaying this page. Remote users should ask the administrator to install or refresh models.",
              "cn": "目录位于运行 Studio 的电脑上，不一定是当前浏览网页的设备。远程用户需要联系管理员安装或刷新模型。"
            },
            {
              "en": "Opening this guide does not download or load any model. Review file size and available disk space before starting a download.",
              "cn": "打开本指引不会下载或加载模型。开始下载前，请查看文件大小和磁盘剩余空间。"
            }
          ]
        ]
      ],
      "links": [
        "api",
        "setup",
        "chat_runtime",
        "model_downloads"
      ]
    },
    "api": {
      "intro": {
        "en": "Configure Studio to call an external model service with a saved API profile. To use Studio's local LLM from another client, open Agent / API access > Local LLM API instead.",
        "cn": "这里配置 Studio 调用外部模型服务的 API。其他客户端需要调用 Studio 本地 LLM 时，入口是“Agent / API 接入 → 本地 LLM API”。"
      },
      "sections": [
        [
          {
            "en": "Connection steps",
            "cn": "连接步骤"
          },
          [
            {
              "en": "Open API settings. Choose a provider and the API format it actually supports, then enter its Base URL.",
              "cn": "打开 API 设置。选择服务商及其实际支持的 API 格式，并填写 Base URL。"
            },
            {
              "en": "Common local Base URLs: Ollama http://127.0.0.1:11434/v1 and LM Studio http://127.0.0.1:1234/v1. Use the actual address shown by your service.",
              "cn": "常见本地 Base URL：Ollama 为 http://127.0.0.1:11434/v1，LM Studio 为 http://127.0.0.1:1234/v1。请以实际服务显示的地址为准。"
            },
            {
              "en": "Enter an API key when required. Some local services allow an empty key. Never place keys in prompts, screenshots or shared project files.",
              "cn": "按服务要求填写 API Key。部分本地服务允许留空。不要把密钥写入提示词、截图或共享项目文件。"
            },
            {
              "en": "Fetch models or enter the exact model identifier supplied by the service. Save the configuration and use Test API.",
              "cn": "获取模型列表，或填写服务提供的准确模型标识。保存配置后使用“测试 API”。"
            },
            {
              "en": "Enable image input only when the selected model and endpoint support it. A working text connection does not establish image support.",
              "cn": "只有所选模型和接口支持图片时，才启用图像输入。文本连接成功不能证明图像能力可用。"
            }
          ]
        ],
        [
          {
            "en": "Connection problems",
            "cn": "连接问题"
          },
          [
            {
              "en": "Connection refused: confirm that the service is running and reachable from the Studio server. localhost refers to that server, not the browser device.",
              "cn": "连接被拒绝：检查服务是否启动，以及运行 Studio 的电脑能否访问。localhost 指向该电脑，不是浏览器所在设备。"
            },
            {
              "en": "Authentication or model errors: check key permissions, the model identifier and API format. A successful model-list request is not an inference test.",
              "cn": "认证或模型错误：检查密钥权限、模型标识及 API 格式。获取模型列表成功不等于推理测试成功。"
            }
          ]
        ]
      ],
      "links": [
        "local",
        "setup",
        "inference_api",
        "agent_connection"
      ],
      "actions": [
        "settings"
      ]
    },
    "prompt": {
      "intro": {
        "en": "Write the result you want, then use translation or refinement when needed.",
        "cn": "描述希望得到的结果，再按需要使用翻译或智能优化。"
      },
      "sections": [
        [
          {
            "en": "First use",
            "cn": "首次使用"
          },
          [
            {
              "en": "Check the selected preset and mode. Editing prompts should name the intended change and what must stay unchanged.",
              "cn": "检查当前预置包和模式。编辑提示词应写清要修改什么，以及哪些内容需要保持不变。"
            },
            {
              "en": "Choose the prompt action before executing it. Intelligent refinement needs a configured language model; manual prompts do not.",
              "cn": "执行前选择提示词操作。智能优化需要已配置的语言模型；手动填写提示词不需要。"
            },
            {
              "en": "Review the result before generation. Keep required reference names and any format required by the selected preset.",
              "cn": "生成前检查优化结果，保留所选 preset 要求的参考名称及文本格式。"
            }
          ]
        ]
      ],
      "links": [
        "preset",
        "setup",
        "character_cards"
      ]
    },
    "character_cards": {
      "intro": {
        "en": "Character cards store reusable names, appearance, pictures and voices. Open Visual prompt and characters to create or select a card in Character library, then use it with MiniMax H3 or another workflow that supports reference media.",
        "cn": "角色卡保存可复用的名称、外观、图片和声音。在“可视化提示词与角色”的“角色库”中创建或选择角色，可用于 MiniMax H3 等支持参考素材的创作流程。"
      },
      "keywords": [
        "H3角色卡", "H3 角色卡", "角色库", "视听角色", "角色设定图", "参考声音",
        "character card", "character library", "audiovisual", "H3 character"
      ],
      "sections": [
        [
          {"en": "Use a card with H3", "cn": "在 H3 中使用角色卡"},
          [
            {
              "en": "Select the H3 preset and mode required by your task. Click Visual prompt and characters beside the main prompt box to open Characters & prompts, then select a card in Character library. If a card is missing, check the Audiovisual, Roleplay or All category and the search field.",
              "cn": "选择任务需要的 H3 预置和模式，点击主提示词框旁的“可视化提示词与角色”，打开“角色与提示词”。在“角色库”中选择卡片；找不到时检查“视听创作”“角色扮演”“全部”分类及搜索内容。"
            },
            {
              "en": "Click Use character. Studio inserts the character name and associates compatible card images and audio with the current reference slots. Inspect Current references and the appearance/voice bindings, then write what the character does, says and where the action takes place.",
              "cn": "点击“使用角色”，Studio 会插入角色名，并将卡片中适用的图片、声音关联到当前参考位置。检查“当前参考素材”和外观、声音绑定，再描述角色做什么、说什么，以及所在场景。"
            },
            {
              "en": "Click Apply to write the prompt and bindings back to the main interface. Check the actual input slots before Generate. Merely selecting or viewing a card does not apply it, and Use character does not start generation.",
              "cn": "点击“应用”将提示词和关联信息写回主界面，检查实际输入素材后再点击“生成”。仅选中或查看卡片不会应用它，“使用角色”也不会开始生成。"
            }
          ]
        ],
        [
          {"en": "Create a reusable audiovisual character", "cn": "创建可复用的视听角色"},
          [
            {
              "en": "In Character library, click New audiovisual character, enter Name and Appearance, then use Upload image or audio to add a portrait, character sheet or reference voice. Click Save character. A useful first card needs a name and a clear portrait; voice is optional.",
              "cn": "在“角色库”点击“新建视听角色”，填写“名称”和“外观描述”，通过“上传图片或音频”添加人物照、角色设定图或参考声音，再点击“保存角色”。首次使用可以只准备名称和清晰人物图，声音按任务需要添加。"
            },
            {
              "en": "With a saved portrait, choose Current image and Convert to four views, or click Convert this image to four views beside that image. The result is one white-background sheet with a close-up, front, side and back. Generate directly instead uses the appearance description. Both operations create an image task and require the selected preset's models.",
              "cn": "已有角色照时，在“标准四视图 · 单张”选择“当前图片”，点击“当前图片转四视图”；也可点击图片旁的“将这张图片转为四视图”。结果是一张包含特写、正面、侧面、背面的白底设定图。“直接生成”根据外观描述生成。两种操作都会提交生图任务，需要所选预置的模型。"
            },
            {
              "en": "Voice design uses QwenTTS. Enter Voice style and Sample text, then click Generate character voice and audition the result. Existing audio can also be uploaded and trimmed. Voice generation is optional and needs its own models; writing a voice description alone does not create reference audio.",
              "cn": "“声音设计”使用 QwenTTS，填写“声音风格”和“试听文本”后点击“生成角色音色”，试听后使用；也可上传并裁剪已有音频。音色生成需要对应模型，仅填写声音描述不会产生参考音频。"
            }
          ]
        ],
        [
          {"en": "Images, voices and preset limits", "cn": "图片、声音与预置限制"},
          [
            {
              "en": "H3 binds images as <Picture n> and voices as <Audio n>. Character definitions carry those bindings; the visible description can simply use the character's name. Keep the generated reference numbers and the image/audio order consistent.",
              "cn": "H3 使用 <Picture n> 关联图片，使用 <Audio n> 关联参考声音，角色定义中保存这些关系；正文可以直接使用角色名。不要随意修改引用编号或调换图片、音频顺序。"
            },
            {
              "en": "Available media types and counts follow the selected preset and mode. H3 Motion Transfer accepts character pictures and uses the driving video's sound; independent card voices are skipped with a notice and remain saved on the card. A mode without reference inputs cannot use card media.",
              "cn": "可关联的素材类型与数量以当前预置和模式为准。H3 动作迁移可以使用角色图片，声音沿用驱动视频；卡片中的独立音色会被跳过并显示说明，原音色仍保留在卡片中。不提供参考输入的模式不能使用卡片素材。"
            },
            {
              "en": "Studio reuses references already present. If the remaining slots are full, free a compatible slot or reduce the card references, then try again; existing input is not silently replaced. If an input is removed or replaced, inspect and reapply the character bindings before generation.",
              "cn": "已经存在的参考素材会复用。提示参考位置不足时，释放适用位置或减少角色素材后再使用，不会自动覆盖已有输入。移除或替换素材后，生成前需要检查并重新应用角色关联。"
            }
          ]
        ],
        [
          {"en": "H3 storyboard dialogue", "cn": "H3 分镜与对白"},
          [
            {
              "en": "In H3 Storyboard, open the character prompt editor for the intended shot or field. Use character, then Apply to storyboard; check that the card belongs to the intended editing target.",
              "cn": "使用“H3 分镜表”时，在目标镜头或字段打开角色提示词编辑器，点击“使用角色”后选择“写回分镜表”，核对当前编辑位置。"
            },
            {
              "en": "For a shot's dialogue, Speaker selects a bound character. The separate Reference voice control selects Character default, an individual bound audio reference, or None. Character default uses the card's voice; None disables that reference for the dialogue. Keep each speaker marker for multiple-speaker dialogue. Voice references guide generated speech but do not guarantee an identical voice.",
              "cn": "镜头对白中的“说话人”用于选择已关联的角色。“参考声音”是另一个选项，用于选择“角色默认”、某一段已关联音频或“无”；“角色默认”使用卡片音色，“无”不使用该参考。多人对白保留各自说话人标记，不能用一个角色替代全部说话人。参考声音用于引导生成，不能保证音色完全一致。"
            }
          ]
        ],
        [
          {"en": "Import Tavern cards and reuse them", "cn": "导入酒馆卡并复用"},
          [
            {
              "en": "For a Tavern character card PNG or JSON, open VLM/LLM AI chat, select Roleplay and open Character library, then Import card. This imports character settings, openings and embedded world-book data. Import conversation is for chat archives.",
              "cn": "酒馆角色卡 PNG 或 JSON 使用“VLM/LLM AI对话”中的“角色扮演 → 角色库 → 导入卡片”，导入角色设定、开场白及内嵌世界书。“导入对话”用于聊天存档。"
            },
            {
              "en": "In Characters & prompts, choose Roleplay or All to find imported cards. Save audiovisual copy when adapting one for image/voice work; the original roleplay card stays available. A card's written identity or personality does not by itself supply a portrait or reference voice.",
              "cn": "在“角色与提示词”中选择“角色扮演”或“全部”可查找导入的卡片，用于视听创作时可“保存为视听副本”，原角色扮演卡仍保留。文字身份、性格设定本身不等于已经添加人物图或参考音色。"
            }
          ]
        ]
      ],
      "links": ["prompt", "media", "chat_modes", "models"]
    },
    "media": {
      "intro": {
        "en": "Input requirements follow the selected preset and mode.",
        "cn": "输入要求随预置包和当前模式变化。"
      },
      "sections": [
        [
          {
            "en": "Prepare media",
            "cn": "准备素材"
          },
          [
            {
              "en": "Distinguish the source being edited from reference images, driving video and audio. Follow the visible slot labels; their roles are not interchangeable.",
              "cn": "区分被编辑的源素材、参考图、驱动视频和音频。按当前输入框的名称放置素材，各位置的作用不能互换。"
            },
            {
              "en": "Check required inputs and reference limits in the preset introduction. Uploading an image does not mean the active mode will use it.",
              "cn": "在预置包简介中查看必需输入与参考数量限制。上传了图片不代表当前模式会使用它。"
            },
            {
              "en": "In Canvas Agent, select or explicitly reference the intended nodes. Review the reference list before submitting.",
              "cn": "使用画布 Agent 时，选中或明确引用所需节点。提交前检查引用列表。"
            }
          ]
        ]
      ],
      "links": [
        "preset",
        "image_prompt",
        "image_uov",
        "image_inpaint",
        "image_enhance",
        "mask",
        "sam3",
        "agent",
        "character_cards"
      ]
    },
    "image_prompt": {
      "intro": {
        "en": "Use images as conditioning for a compatible generation workflow. This is different from editing the source image in Upscale or Variation or Inpaint or Outpaint.",
        "cn": "在兼容的生成流程中，用图片提供条件约束。这里与“放大与变化”“内外重绘”中直接修改源图的用途不同。"
      },
      "sections": [
        [
          {
            "en": "Images and control types",
            "cn": "图片与控图类型"
          },
          [
            {
              "en": "Upload images to the reference slots and choose a control type supported by the current preset, such as edges, depth or pose. The available types depend on the workflow; uploading a portrait alone does not enable identity matching or face swapping.",
              "cn": "将图片放入参考槽位，选择当前预置支持的控图类型，例如边缘、深度或姿态。可选类型取决于工作流，上传人像本身不会启用身份保持或换脸。"
            },
            {
              "en": "Automatic control-type detection can update the type, Stop At and Weight when the image changes. Review the detected result; disable automatic detection before keeping your own settings.",
              "cn": "自动识别控图类型可能在图片变化时更新类型、“停在”和权重。请检查识别结果；需要保留手动设置时关闭自动识别。"
            }
          ]
        ],
        [
          {
            "en": "Advanced settings and mixing",
            "cn": "高级设置与混合使用"
          },
          [
            {
              "en": "Each image has its own settings. Weight controls conditioning strength; Stop At sets the sampling progress where conditioning ends, from 0 to 1. For example, 0.5 ends it halfway through the supported sampling path, not at 50% image opacity.",
              "cn": "每张图有独立设置。权重控制条件影响强度；“停在”表示条件参与采样的结束进度，范围为 0 到 1。例如 0.5 表示在受支持的采样流程中途停止作用，不是图片透明度 50%。"
            },
            {
              "en": "More images or higher weights can introduce conflicting constraints. Begin with one image and preset defaults, then adjust one setting at a time.",
              "cn": "多张图或较高权重可能造成约束冲突。建议从一张图和预置默认值开始，每次只调整一项。"
            },
            {
              "en": "To combine these references with Upscale or Variation or Inpaint or Outpaint, enable Mixing Image Prompt on that task page. The preset must support the combination; images in this tab are not automatically used by every task.",
              "cn": "要与放大、变化或重绘一起使用，请在对应任务页启用“混合图片提示”。组合方式仍需预置支持，本页上传的图片不会自动参与所有任务。"
            }
          ]
        ]
      ],
      "links": [
        "preset",
        "control",
        "image_uov",
        "image_inpaint"
      ]
    },
    "image_uov": {
      "intro": {
        "en": "Upload the source image and choose a method. Disabled leaves this operation off; opening the tab or uploading an image does not start processing.",
        "cn": "上传源图后选择处理方式。“不启用”表示不执行此操作，仅打开页面或上传图片不会开始处理。"
      },
      "sections": [
        [
          {
            "en": "Choose the result you need",
            "cn": "选择需要的效果"
          },
          [
            {
              "en": "Subtle Variation makes a gentler reinterpretation of the source; Strong Variation allows larger changes. Variation is not a promise to increase resolution or preserve the subject exactly.",
              "cn": "细微变化用于较温和的重新演绎，强烈变化允许更大幅度的改变。“变化”不保证提高分辨率，也不保证主体完全不变。"
            },
            {
              "en": "1.5x and 2x detail upscaling increase resolution with detail regeneration in supported workflows. They can alter textures, faces and small structures.",
              "cn": "1.5 倍和 2 倍细节放大在受支持的流程中提高分辨率并重新生成细节，可能改变纹理、人脸和小结构。"
            },
            {
              "en": "All fast upscaling uses the upscale model specified in the model configuration for non-diffusion upscaling, across all engines. Fast 2x does not perform diffusion sampling and is not detail upscaling with a lower denoising strength.",
              "cn": "所有快速放大都使用模型配置中指定的 upscale model（放大模型）进行非扩散放大，适用于全部引擎。2 倍快速放大不执行扩散采样，也不等于降低降噪强度的细节放大。"
            }
          ]
        ],
        [
          {
            "en": "Strength, size and references",
            "cn": "强度、尺寸与参考图"
          },
          [
            {
              "en": "When shown, denoising strength controls how far the result may depart from the source. Higher values allow more changes and may affect consistency; start with the method default. Original Size / Final Size is a read-only size preview.",
              "cn": "显示降噪强度时，它控制结果可以偏离源图的程度。较高值允许更多变化，可能影响一致性，建议从当前方法默认值开始。“原图尺寸 | 目标尺寸”是只读尺寸预览。"
            },
            {
              "en": "Mixing Image Prompt also uses the references and control settings from Image Prompt where the preset supports it. Leave it off when you only need to process the source image.",
              "cn": "“混合图片提示”会在预置支持时同时使用“图片提示”页的参考图和控图设置。只需处理源图时可保持关闭。"
            }
          ]
        ],
        [
          {
            "en": "Batch processing",
            "cn": "批量处理"
          },
          [
            {
              "en": "Expand Batch and provide multiple uploaded images or a folder path on the machine running Studio. A remote browser cannot use a folder on its own computer through this server-side path field; use file upload instead.",
              "cn": "展开“批量处理”，上传多张图片，或填写运行 Studio 的机器上的目录路径。远程浏览器无法通过这个服务器目录输入框读取自己电脑上的文件夹，请使用文件上传。"
            },
            {
              "en": "Check the method and strength on one image before Batch Start. Batch status shows progress; Batch Stop requests a stop, so check the status before starting again. Help does not start or stop a batch.",
              "cn": "建议用单张图片检查方法和强度后，再点击“批量开始”。进度显示在批量状态中；“批量停止”发出停止请求，再次开始前请查看状态。打开指引不会开始或停止批量任务。"
            }
          ]
        ]
      ],
      "links": [
        "upscale",
        "image_prompt",
        "image_enhance",
        "preset"
      ]
    },
    "image_inpaint": {
      "intro": {
        "en": "This page offers three methods: Improve Detail, Modify Content, and default Inpaint or Outpaint. For everyday local repairs, start with Improve Detail; choose a method and preset that support the change you need.",
        "cn": "本页提供细节提升、内容修改、默认内外重绘三种方法。日常局部修图最常用的是“细节提升重绘”，请按需要的改动选择方法，并使用支持对应操作的预置。"
      },
      "sections": [
        [
          {
            "en": "Improve Detail: everyday local repairs",
            "cn": "细节提升重绘：常用的局部修图"
          },
          [
            {
              "en": "Improve Detail (face, hand, eyes, etc.) refines existing features such as faces, hands, eyes, hair and textures while aiming to retain the source structure. Use it when the overall image is satisfactory but a small area needs clearer or more natural detail.",
              "cn": "“细节提升重绘（脸、手、眼睛等）”用于改善已有的人脸、手部、眼睛、发丝和纹理，尽量保留原图结构。整体画面已经满意，只想让局部细节更清晰、自然时，优先选择这个模式。"
            },
            {
              "en": "Upload the source, choose Improve Detail in Method, and mask the area to refine. Use the additional prompt to describe the desired local result, for example \"natural eyes, clear iris detail\", then generate. Merely selecting the method does not automatically detect faces or hands; use a drawn, uploaded or generated mask to specify the area.",
              "cn": "上传源图，在“方法”中选择细节提升，使用蒙版标出需要修复的区域。在追加提示词中描述希望得到的局部效果，例如“自然的眼睛，清晰的虹膜细节”，再执行生成。仅选择这个模式不会自动检测脸或手，需要手绘、上传或生成蒙版来指定范围。"
            },
            {
              "en": "Selecting this mode retains the source initial latent, sets denoising strength to 0.5 and Respective Field to 0.2, and clears outpaint directions. Start with these values and adjust afterward; changing the method resets related settings.",
              "cn": "选择此模式会保留原图初始潜空间，将降噪强度设为 0.5、重绘感受范围设为 0.2，并清空扩图方向。建议从这些值开始，再按结果调整；切换方法会重设相关参数。"
            },
            {
              "en": "This is generative redrawing, not simple sharpening or non-diffusion upscaling. Higher denoising allows larger changes and can alter facial identity or texture; lower it when the repair changes too much of the original appearance.",
              "cn": "细节提升属于生成式重绘，不是简单锐化或非扩散放大。较高降噪强度允许更大改动，也可能改变人脸身份特征或纹理；修复后偏离原貌过多时，可降低强度。"
            }
          ]
        ],
        [
          {
            "en": "When to choose the other methods",
            "cn": "另外两种方法怎么选"
          },
          [
            {
              "en": "Modify Content (add objects, change background, etc.) is for replacing or adding content inside the selected area, such as changing clothing or a background. Describe what should appear after the edit. Its default denoising strength is 1.0, allowing more substantial reconstruction than Improve Detail; it also clears outpaint directions.",
              "cn": "“内容修改重绘（增加物体或改变背景等）”用于替换或增加选区内的内容，例如更换衣物或背景。提示词应描述修改后应出现的内容。默认降噪强度为 1.0，比细节提升允许更大幅度的重建；此模式也会清空扩图方向。"
            },
            {
              "en": "Inpaint or Outpaint (default) is for general masked redrawing or extending the image beyond its edges. Use a mask for changes inside the image; choose this default method and select directions when extending the canvas.",
              "cn": "“内部或外部重绘（默认选择）”用于常规蒙版重绘或向画面边缘外扩图。修改图内内容时使用蒙版；需要扩展画面时，选择这个默认方法并设置扩图方向。"
            }
          ]
        ],
        [
          {
            "en": "Source, mask and direction",
            "cn": "源图、蒙版与方向"
          },
          [
            {
              "en": "Upload the source and paint the area to change. Normally the white mask marks the area to redraw; Invert Mask When Generating reverses it. Inspect the mask before submitting so the intended area is preserved or changed.",
              "cn": "上传源图并涂抹需要修改的区域。通常白色蒙版表示重绘区域；“生成时反转蒙版”会反转这个范围。提交前检查蒙版，避免把希望保留的部分作为重绘区域。"
            },
            {
              "en": "Choose the inpaint method and describe the intended result in the prompt or the additional prompt when available. For outpainting, select Left, Right, Top or Bottom; outpainting generates beyond the image rather than simply resizing it.",
              "cn": "选择重绘方法，在提示词或可用的追加提示词中描述希望得到的结果。需要扩图时选择左、右、上、下方向；扩图会生成画面外内容，不只是调整图片尺寸。"
            }
          ]
        ],
        [
          {
            "en": "Advanced masks",
            "cn": "高级蒙版"
          },
          [
            {
              "en": "Enable Advanced Masking Features to upload a mask or generate one with a supported mask model. Detection prompts identify what to select, such as face or hand; they are not the description of the final edited appearance. Generate Mask prepares a mask, not a finished edited image.",
              "cn": "启用高级蒙版后，可以上传蒙版，或使用受支持的蒙版模型生成蒙版。检测提示词用于指定要选中的对象，例如 face、hand，不是修改后外观的描述。“生成蒙版”只准备蒙版，不会直接得到修图成品。"
            },
            {
              "en": "Review the generated selection. Thresholds and Maximum Number of Detections affect detection; 0 means all detections. The chosen mask model may require separate files, but manual masking does not require an LLM agent.",
              "cn": "检查生成的选区。阈值与最大检测数量会影响检测结果，数量为 0 表示全部检测。所选蒙版模型可能需要另外的模型文件，手绘蒙版本身不需要 LLM 智能体。"
            }
          ]
        ],
        [
          {
            "en": "Strength and context",
            "cn": "强度与上下文范围"
          },
          [
            {
              "en": "Denoising strength controls redraw intensity. Respective Field controls the surrounding context used for the masked edit: 0 focuses on the masked area and 1 uses the whole image. In the supported outpaint path both use 1; these sliders are not outpaint-size controls.",
              "cn": "降噪强度控制重绘幅度。“重绘感受范围”控制重绘时使用的周围上下文：0 侧重蒙版区域，1 使用整图。受支持的扩图流程中这两项使用 1，它们不是扩图尺寸设置。"
            },
            {
              "en": "Mixing Image Prompt combines references from Image Prompt only where supported. Additional engine and mask-boundary options are in Settings > Inpaint.",
              "cn": "“混合图片提示”仅在支持时结合“图片提示”页的参考条件。其他引擎与蒙版边缘参数位于“设置 > 重绘”。"
            }
          ]
        ]
      ],
      "links": [
        "mask",
        "inpaint",
        "image_prompt",
        "preset"
      ]
    },
    "image_enhance": {
      "intro": {
        "en": "Enhance combines whole-image upscaling or variation with optional region repairs. Enable Enhance to use this stage; opening a region tab alone does not enable that region.",
        "cn": "增强修图将整图放大或变化与可选的分区修复组合使用。启用“增强修图”后才使用这一阶段，仅打开某个区域 tab 不会启用该区域。"
      },
      "sections": [
        [
          {
            "en": "Existing image or generated result",
            "cn": "处理已有图片或生成结果"
          },
          [
            {
              "en": "With Enhance enabled, an uploaded image is processed directly and skips initial image generation. Without an uploaded image, a compatible workflow can enhance its generated result. Check the preset support before submitting.",
              "cn": "启用增强后，上传的图片会直接进入增强流程，跳过初始图片生成。不上传图片时，兼容流程可以对生成结果进行增强。提交前请检查预置是否支持。"
            },
            {
              "en": "Choose the whole-image method in Upscale or Variation. Order of Processing places it before the first region repair or after the last. When processing afterward, the prompt source can be the original prompts or the last filled enhancement prompts.",
              "cn": "在“放大或变化”子页选择整图处理方式。“处理顺序”决定整图操作在第一次区域修复之前，还是最后一次区域修复之后执行。后置处理时，可选择使用原始提示词或最后填写的增强提示词。"
            }
          ]
        ],
        [
          {
            "en": "Region 1 / 2 / 3",
            "cn": "区域 1 / 2 / 3"
          },
          [
            {
              "en": "Enable only the regions you need, then configure each matching tab. Detection prompts select objects such as face, hand or eye; region positive and negative prompts describe the repair result. Empty region prompts reuse the original prompts.",
              "cn": "只启用需要的区域，再进入对应子页设置。检测提示词选择 face、hand、eye 等对象；区域正向与反向提示词描述修复结果。区域提示词为空时沿用原始提示词。"
            },
            {
              "en": "The Detection group controls the mask model and detection thresholds. The Inpaint group controls the repair engine, denoising, context, mask expansion or erosion, and inversion. Inspect detection before increasing repair strength; stronger repair can change identity or texture.",
              "cn": "“检测”组设置蒙版模型和检测阈值；“重绘”组设置修复引擎、降噪、感受范围、蒙版扩缩和反转。增加修复强度前请检查检测范围，较强修复可能改变身份特征或纹理。"
            }
          ]
        ],
        [
          {
            "en": "Batch processing",
            "cn": "批量处理"
          },
          [
            {
              "en": "Test the enabled regions and processing order on one image, then expand Batch to upload multiple images or use a folder on the Studio server. A directory on a remote browser computer must be uploaded instead.",
              "cn": "用单张图片检查已启用区域和处理顺序，再展开“批量处理”上传多张图片，或填写 Studio 服务器上的目录。远程浏览器所在电脑的目录需要改用上传。"
            },
            {
              "en": "Batch Start submits processing; Batch Stop requests a stop. Watch Batch status before starting another batch. Help does not enable Enhance, select regions or submit processing.",
              "cn": "“批量开始”提交处理，“批量停止”发出停止请求。再次开始前查看批量状态。打开指引不会启用增强、勾选区域或提交处理。"
            }
          ]
        ]
      ],
      "links": [
        "quick_enhance",
        "image_uov",
        "image_inpaint",
        "inpaint",
        "preset"
      ]
    },
    "sam3": {
      "intro": {
        "en": "The SAM3 Video Mask panel defines which part of a source video a compatible preset will process. Choose target tracking, fixed polygons, or an uploaded mask video. Preparing a mask does not generate the final edited video.",
        "cn": "SAM3 视频蒙版面板用于指定兼容预置要处理的源视频区域。可选择目标跟踪、固定多边形或上传 mask 视频。制作蒙版不会直接生成最终编辑视频。"
      },
      "sections": [
        [
          {
            "en": "Prepare the source and choose a method",
            "cn": "准备源视频并选择方式"
          },
          [
            {
              "en": "Expand SAM3 Video Mask and upload the source to the left Video input. Finish any source trimming before preparing the mask. The right Mask Video area shows or accepts the mask video, not the replacement reference image.",
              "cn": "展开“SAM3 视频蒙版”，在左侧视频输入区上传源视频。需要裁剪时，完成裁剪后再制作蒙版。右侧“蒙版视频”区域用于预览或上传 mask 视频，不是替换参考图的位置。"
            },
            {
              "en": "Track a moving person or object with Point Mode. Use Polygon Mask for an area fixed in screen coordinates. Upload a prepared mask video when you already have an accurate selection. Normally white selects the region and black leaves it unselected; the preset decides whether to replace, remove or otherwise edit that region.",
              "cn": "移动的人物或物体使用 Point Mode 点选跟踪；固定在画面同一位置的区域使用 Polygon Mask 多边形；已有准确选区时直接上传 mask 视频。通常白色表示选中区域、黑色表示未选中，选区用于替换、移除还是其他编辑，由当前预置决定。"
            }
          ]
        ],
        [
          {
            "en": "Target tracking with SAM3",
            "cn": "使用 SAM3 跟踪目标"
          },
          [
            {
              "en": "After the source video loads, double-click the video picture on the left to open the frames editor. Choose Point Mode and use the frame slider to find a frame where the target is clearly visible.",
              "cn": "源视频加载后，双击左侧视频画面打开逐帧编辑器。选择 Point Mode 点选模式，拖动帧滑块，找到目标清晰可见的一帧。"
            },
            {
              "en": "Left-click inside the target to add positive points; right-click unwanted areas to add exclusion points. For face replacement, select the intended face rather than the whole person. These points initialize tracking from the selected frame; they are not a frame-by-frame hand-drawn mask.",
              "cn": "左键点击目标内部添加正向点，右键点击不需要的区域添加排除点。换脸时应选择目标脸部，不要把整个人都选入。这些点用于从选定帧建立跟踪，不是逐帧手绘蒙版。"
            },
            {
              "en": "Confirm submits mask generation and closes the editor; it does not merely save the points. Wait for the right Mask Video preview to update, then inspect the beginning, middle, end and any occlusions. If the selection drifts or includes the wrong object, choose clearer points and regenerate before the main generation.",
              "cn": "点击“确认”会提交蒙版生成并关闭编辑器，不只是保存点位。等待右侧蒙版视频更新，再检查开头、中间、结尾以及遮挡处。出现漂移或误选时，重新选择更明确的点并生成蒙版，再执行主生成。"
            },
            {
              "en": "Alternatively, expand SAM3 Prompt Segmentation, enter a target description such as woman or dress, and click Generate Mask. This prompt selects an object, not its replacement appearance. Point or text tracking requires the SAM3 model; a configured LLM agent is not required for point tracking.",
              "cn": "也可以展开“SAM3 语义分割”，输入 woman、dress 等目标描述，再点击“生成蒙版”。这里的提示词用于选择对象，不用于描述替换后的外观。点选或文字跟踪需要 SAM3 模型；点选跟踪不要求配置 LLM 智能体。"
            }
          ]
        ],
        [
          {
            "en": "Fixed polygons without tracking",
            "cn": "固定多边形，不跟踪目标"
          },
          [
            {
              "en": "In the same frames editor, switch to Polygon Mask. Left-click at least three vertices around the intended area; click near the first point or double-click to close the polygon. You can draw several polygons, and their areas are combined.",
              "cn": "在同一逐帧编辑器中选择 Polygon Mask。沿目标区域左键添加至少三个顶点，靠近首点点击或双击闭合多边形。可以绘制多个多边形，所有区域按并集合并。"
            },
            {
              "en": "Select a polygon to edit it: drag a vertex to adjust it, click an edge to add a vertex, right-click a vertex to remove it, or right-click inside to delete the polygon. Undo, Redo and Clear operate on the current editor selections.",
              "cn": "选中多边形后可以拖动顶点调整，点击边线增加顶点，右键顶点删除该点，右键内部删除该多边形。撤销、重做和清空用于当前编辑器选区。"
            },
            {
              "en": "Confirm creates a mask using the same polygon coordinates on every frame, without running SAM3. It does not follow object or camera movement. This suits a fixed screen area such as a stationary watermark; for a moving target use tracking or a frame-aligned mask video.",
              "cn": "点击“确认”会按相同多边形坐标生成所有帧的蒙版，不运行 SAM3，也不会跟随目标或镜头运动。适合固定水印等画面位置不变的区域；移动目标应使用跟踪或逐帧对齐的 mask 视频。"
            }
          ]
        ],
        [
          {
            "en": "Upload a mask video",
            "cn": "手动上传 mask 视频"
          },
          [
            {
              "en": "Upload the source video first. Upload or drop a prepared mask video into the right Mask Video area. This area accepts video files only; images and other non-video files are not supported.",
              "cn": "先上传源视频，再将制作好的 mask 视频上传或拖入右侧蒙版视频区域。此区域仅接受视频文件，不接受图片或其他非视频文件。"
            },
            {
              "en": "An uploaded mask video is used without SAM3 tracking. For a fixed area, draw a Polygon Mask in the frames editor and confirm to generate a mask video; do not upload a still image.",
              "cn": "上传的 mask 视频不经过 SAM3 跟踪。固定区域可以在逐帧编辑器中绘制 Polygon Mask，确认后生成蒙版视频，不要上传静态图片。"
            },
            {
              "en": "Studio matches mask size, FPS and frame count to the source. A longer mask video is truncated; a shorter one repeats its last frame. This does not track the target or align mismatched action timing. Prepare matching frames yourself and inspect the resulting preview, especially after changing or trimming the source.",
              "cn": "Studio 会按源视频匹配蒙版尺寸、FPS 和帧数：过长的 mask 视频截断，过短的延续最后一帧。这不会自动跟踪目标，也不会校正动作时间错位。请自行准备对应帧，更换或裁剪源视频后尤其要检查转换后的预览。"
            }
          ]
        ],
        [
          {
            "en": "Check the mask before the final generation",
            "cn": "主生成前检查蒙版"
          },
          [
            {
              "en": "Inspect the actual mask preview, including its white/black meaning, boundaries, motion and duration. SAM3 Params such as smoothing and inversion affect mask generation; changing them does not automatically rewrite an already generated or uploaded mask.",
              "cn": "检查实际蒙版预览的黑白含义、边缘、运动和时长。SAM3 高级参数中的平滑、翻转等设置作用于蒙版生成，修改这些参数不会自动重写已有或已上传的 mask。"
            },
            {
              "en": "Generate Mask and the editor Confirm button prepare a mask; the main Generate button runs the selected editing preset. Check replacement references and prompts before that final step. Stop requests cancellation of mask generation; a failed or cancelled attempt can leave the previous mask in place, so verify that the preview is the intended version.",
              "cn": "“生成蒙版”和编辑器中的“确认”用于制作 mask，主界面的“生成”才会执行所选编辑预置。执行前检查替换参考图和提示词。“停止”用于请求取消蒙版生成；失败或取消后可能仍保留旧蒙版，请确认预览确实是需要的版本。"
            }
          ]
        ]
      ],
      "links": [
        "preset",
        "mask",
        "media",
        "models"
      ]
    },
    "mask": {
      "intro": {
        "en": "Mask and condition support depend on the selected preset and mode.",
        "cn": "蒙版和条件控制的支持范围取决于当前预置包与模式。"
      },
      "sections": [
        [
          {
            "en": "Before submitting",
            "cn": "提交之前"
          },
          [
            {
              "en": "Load the source media, then use the mask or condition editor exposed by the current mode.",
              "cn": "上传源素材后，使用当前模式提供的蒙版或条件编辑器。"
            },
            {
              "en": "Inspect the mask preview and its meaning, especially when invert is enabled. Image masks and temporal video masks are different inputs.",
              "cn": "检查蒙版预览及其作用，尤其注意反转选项。图片蒙版与视频时序蒙版属于不同输入。"
            },
            {
              "en": "For video masks, inspect multiple frames and the selected time range. Return to the task after confirming the preview.",
              "cn": "视频蒙版需要检查多个画面和所选时间范围，确认预览后返回任务。"
            }
          ]
        ]
      ],
      "links": [
        "sam3",
        "media",
        "preset"
      ]
    }
  },
  "taskNames": {
    "text_to_image": {
      "en": "Text to image",
      "cn": "文生图"
    },
    "text_to_video": {
      "en": "Text to video",
      "cn": "文生视频"
    },
    "image_to_video": {
      "en": "Image to video",
      "cn": "图生视频"
    },
    "multi_image_to_video": {
      "en": "Multi-image to video",
      "cn": "多图生视频"
    },
    "image_audio_to_video": {
      "en": "Image and audio to video",
      "cn": "图片与音频生视频"
    },
    "audio_to_video": {
      "en": "Audio to video",
      "cn": "音频生视频"
    },
    "video_audio_to_video": {
      "en": "Video and audio to video",
      "cn": "视频与音频生成"
    },
    "image_edit": {
      "en": "Image editing",
      "cn": "图片编辑"
    },
    "multi_image_edit": {
      "en": "Multi-image editing",
      "cn": "多图编辑"
    },
    "image_anime_to_real": {
      "en": "Anime to realistic image",
      "cn": "动漫转写实"
    },
    "image_background_removal": {
      "en": "Remove image background",
      "cn": "图片去背景"
    },
    "image_depth_estimation": {
      "en": "Image depth estimation",
      "cn": "图片深度估计"
    },
    "image_detail_enhance": {
      "en": "Enhance image details",
      "cn": "图片细节增强"
    },
    "image_expression_transfer": {
      "en": "Image expression transfer",
      "cn": "图片表情迁移"
    },
    "image_face_swap": {
      "en": "Image face swap",
      "cn": "图片换脸"
    },
    "image_object_removal": {
      "en": "Remove image objects",
      "cn": "图片物体移除"
    },
    "image_object_transfer": {
      "en": "Image object transfer",
      "cn": "图片物体迁移"
    },
    "image_outpaint": {
      "en": "Image outpainting",
      "cn": "图片扩展"
    },
    "image_pose_extraction": {
      "en": "Extract image pose",
      "cn": "图片姿态提取"
    },
    "image_pose_transfer": {
      "en": "Image pose transfer",
      "cn": "图片姿态迁移"
    },
    "image_relight": {
      "en": "Image relighting",
      "cn": "图片重新打光"
    },
    "image_restore": {
      "en": "Image restoration",
      "cn": "图片修复"
    },
    "image_style_transfer": {
      "en": "Image style transfer",
      "cn": "图片风格迁移"
    },
    "image_upscale": {
      "en": "Image upscaling",
      "cn": "图片放大"
    },
    "image_view_synthesis": {
      "en": "Image view synthesis",
      "cn": "图片视角生成"
    },
    "lip_sync": {
      "en": "Lip sync",
      "cn": "口型同步"
    },
    "video_edit": {
      "en": "Video editing",
      "cn": "视频编辑"
    },
    "video_expression_transfer": {
      "en": "Video expression transfer",
      "cn": "视频表情迁移"
    },
    "video_extend": {
      "en": "Video extension",
      "cn": "视频续写"
    },
    "video_face_swap": {
      "en": "Video face swap",
      "cn": "视频换脸"
    },
    "video_frame_interpolation": {
      "en": "Video frame interpolation",
      "cn": "视频插帧"
    },
    "video_motion_transfer": {
      "en": "Video motion transfer",
      "cn": "视频动作迁移"
    },
    "video_object_removal": {
      "en": "Remove video objects",
      "cn": "视频物体移除"
    },
    "video_object_replace": {
      "en": "Replace video objects",
      "cn": "视频物体替换"
    },
    "video_outpaint": {
      "en": "Video outpainting",
      "cn": "视频扩展"
    },
    "video_person_replace": {
      "en": "Replace video subjects",
      "cn": "视频人物替换"
    },
    "video_restore": {
      "en": "Video restoration",
      "cn": "视频修复"
    },
    "video_subtitle_removal": {
      "en": "Remove video subtitles",
      "cn": "视频字幕移除"
    },
    "video_to_audio": {
      "en": "Video to audio",
      "cn": "视频配音效"
    },
    "video_upscale": {
      "en": "Video upscaling",
      "cn": "视频放大"
    },
    "video_watermark_removal": {
      "en": "Remove video watermarks",
      "cn": "视频水印移除"
    },
    "text_to_music": {
      "en": "Text to music",
      "cn": "文生音乐与歌曲"
    },
    "audio_to_music": {
      "en": "Cover from reference audio",
      "cn": "参考音频翻唱"
    }
  },
  "taskGuides": {
    "text_to_image": {
      "intro": {
        "en": "Generate a new image from a written description of the subject, scene and visual style.",
        "cn": "根据文字描述生成新图片，适合创作人物、场景、产品图或插画。提示词描述主体、构图和希望呈现的风格。"
      },
      "inputs": {
        "en": "A text prompt. Reference images are only needed for modes that offer image conditioning.",
        "cn": "文字提示词；使用带图像条件的模式时，再添加对应参考图。"
      }
    },
    "text_to_video": {
      "intro": {
        "en": "Generate a video from a description of an unfolding scene. Describe motion and camera changes as well as appearance.",
        "cn": "用文字描述生成视频。除了人物和场景，还要写清动作如何发展、镜头怎样移动，让内容适合在指定时长内完成。"
      },
      "inputs": {
        "en": "A scene and action prompt, plus the requested video duration.",
        "cn": "场景与动作提示词，以及需要生成的视频时长。"
      }
    },
    "image_to_video": {
      "intro": {
        "en": "Animate an input image into a video, using a prompt to describe the motion and camera movement that follow.",
        "cn": "以输入图片为起点生成视频，用提示词说明接下来的动作和镜头变化，适合让静态画面产生运动。"
      },
      "inputs": {
        "en": "A starting image and a motion prompt. Add end frames or other references only where the current mode supports them.",
        "cn": "起始图片和动作提示词；当前模式支持尾帧或其他参考图时，可按对应位置添加。"
      }
    },
    "multi_image_to_video": {
      "intro": {
        "en": "Use multiple images to guide a video, such as its subjects, keyframes or beginning and ending states.",
        "cn": "用多张图片引导视频中的人物、关键画面或首尾状态。不同图片的作用由当前模式决定，并非把上传图片直接做成幻灯片。"
      },
      "inputs": {
        "en": "Images assigned to the roles shown by the current mode, and a prompt describing how the scene develops.",
        "cn": "按当前模式分配用途的参考图片，以及描述动作发展或画面衔接的提示词。"
      }
    },
    "image_audio_to_video": {
      "intro": {
        "en": "Generate a video using an image for appearance and an audio track for speech or timing.",
        "cn": "结合图片和音频生成视频：图片提供人物或场景外观，音频提供说话内容或节奏，适合制作会说话的人像等内容。"
      },
      "inputs": {
        "en": "An appearance image and an audio file; describe any additional motion in the prompt.",
        "cn": "人物或场景图片、音频文件；需要额外动作时填写动作提示词。"
      }
    },
    "audio_to_video": {
      "intro": {
        "en": "Generate visuals around an audio track, with the prompt defining the scene and the actions that accompany the sound.",
        "cn": "围绕输入音频生成视频画面，由提示词说明场景、人物和与声音对应的动作，适合让画面配合已有声音或节奏。"
      },
      "inputs": {
        "en": "An audio file and a description of the visuals to generate.",
        "cn": "音频文件，以及希望生成的画面和动作描述。"
      }
    },
    "video_audio_to_video": {
      "intro": {
        "en": "Generate a video using source footage together with an audio track. The selected mode determines how much of the source appearance and motion is retained.",
        "cn": "结合源视频和音频生成新视频，用于让已有画面配合新的语音或声音内容。原有动作和外观的保留方式取决于当前模式。"
      },
      "inputs": {
        "en": "A source video and an audio file, with a prompt if the selected mode accepts one.",
        "cn": "源视频、音频文件；当前模式接受提示词时，再描述需要改变的内容。"
      }
    },
    "image_edit": {
      "intro": {
        "en": "Edit an existing image with instructions describing what should change and what should remain unchanged.",
        "cn": "通过文字指令修改已有图片，适合调整内容、环境或外观。说明需要修改的部分，也写清需要保留的人物和构图。"
      },
      "inputs": {
        "en": "The image to edit and an editing instruction.",
        "cn": "待编辑图片和修改指令。"
      }
    },
    "multi_image_edit": {
      "intro": {
        "en": "Edit or combine images using additional pictures as references for appearance, objects or composition.",
        "cn": "结合多张图片进行编辑或合成，让参考图片提供人物外观、物体或构图。说明每张图的用途，避免参考内容混淆。"
      },
      "inputs": {
        "en": "A source image, the relevant reference images, and an instruction assigning their roles.",
        "cn": "原图、所需参考图片，以及说明各图片用途的编辑指令。"
      }
    },
    "image_anime_to_real": {
      "intro": {
        "en": "Reinterpret a drawn or stylized subject as a more photographic image while using the source as an appearance reference.",
        "cn": "将动漫或风格化图片改绘成偏写实的画面，以原图作为人物外观和构图参考，适合尝试真人化或摄影质感。"
      },
      "inputs": {
        "en": "A drawn or stylized image; describe the desired photographic appearance where a prompt is available.",
        "cn": "动漫或风格化原图；有提示词输入时，可描述希望得到的写实效果。"
      }
    },
    "image_background_removal": {
      "intro": {
        "en": "Separate the foreground subject from its background for compositing or further editing.",
        "cn": "将前景主体与背景分离，适合抠图、制作合成素材或为后续编辑准备主体图片。"
      },
      "inputs": {
        "en": "The image containing the subject to keep.",
        "cn": "包含需要保留主体的图片。"
      }
    },
    "image_depth_estimation": {
      "intro": {
        "en": "Estimate the relative depth of an image to create a structural reference for other image workflows.",
        "cn": "从图片估计前后远近关系，生成可供其他图像流程使用的深度参考；深度结果不等同于精确的三维测量。"
      },
      "inputs": {
        "en": "An image whose scene structure should be extracted.",
        "cn": "需要提取空间结构的图片。"
      }
    },
    "image_detail_enhance": {
      "intro": {
        "en": "Regenerate image details to improve their appearance. Fine textures may change during enhancement.",
        "cn": "重新生成图片中的细节，改善局部纹理和观感。增强过程中可能改变细小内容，处理后需要与原图对照。"
      },
      "inputs": {
        "en": "The source image and the enhancement settings available in the current mode.",
        "cn": "需要增强的原图，以及当前模式提供的增强设置。"
      }
    },
    "image_expression_transfer": {
      "intro": {
        "en": "Adjust the expression of a portrait using expression controls or a driving reference provided by the selected mode.",
        "cn": "借助表情参数或驱动参考调整人像表情，适合让同一人物呈现不同神态；具体驱动方式由当前模式决定。"
      },
      "inputs": {
        "en": "A portrait, then expression parameters or a driving reference as required by the mode.",
        "cn": "人像图片，以及当前模式要求的表情参数或驱动参考。"
      }
    },
    "image_face_swap": {
      "intro": {
        "en": "Replace a face in an image using an identity reference while keeping the target composition as the editing base.",
        "cn": "以身份参考图替换目标图片中的脸部，目标图继续提供姿态和构图。人物较多时需要明确要处理哪张脸。"
      },
      "inputs": {
        "en": "A target image and a clear face reference, assigned to their labelled input slots.",
        "cn": "目标图片和清晰的脸部参考图，分别放入对应素材位置。"
      }
    },
    "image_object_removal": {
      "intro": {
        "en": "Remove an unwanted object and generate content for the area it occupied.",
        "cn": "移除图片中不需要的物体，并生成被移除区域的内容，适合清理画面或减少干扰元素。"
      },
      "inputs": {
        "en": "The source image; identify the object with the mask or text selection required by the current mode.",
        "cn": "原图；按当前模式要求，用蒙版或文字指定要移除的对象。"
      }
    },
    "image_object_transfer": {
      "intro": {
        "en": "Bring a referenced object or appearance into a target image, such as clothing or a product.",
        "cn": "把参考图中的物体或外观应用到目标图片，例如服装或产品。编辑指令应明确参考对象及其在目标图中的位置。"
      },
      "inputs": {
        "en": "A target image, an object or appearance reference, and instructions for the transfer.",
        "cn": "目标图、物体或外观参考图，以及迁移要求。"
      }
    },
    "image_outpaint": {
      "intro": {
        "en": "Generate content beyond the original image edges to create a wider or taller composition.",
        "cn": "在原图边缘之外生成新内容，扩展画面宽度或高度，适合调整构图和画幅；新增区域由模型生成。"
      },
      "inputs": {
        "en": "The original image, the expansion area or target size, and a description of the new surroundings.",
        "cn": "原图、扩展区域或目标尺寸，以及新增环境的描述。"
      }
    },
    "image_pose_extraction": {
      "intro": {
        "en": "Extract a pose reference from an image for use in pose-controlled generation or editing.",
        "cn": "从图片提取人物姿态参考，供后续姿态控制生成或编辑使用；此任务主要输出姿态信息。"
      },
      "inputs": {
        "en": "An image with a clearly visible pose.",
        "cn": "姿态清晰、肢体尽量完整的图片。"
      }
    },
    "image_pose_transfer": {
      "intro": {
        "en": "Use a pose reference to change a subject posture while using another image for appearance.",
        "cn": "用姿态参考调整人物的动作或站姿，由人物参考图提供外观，适合让同一角色尝试不同姿势。"
      },
      "inputs": {
        "en": "A subject image and a pose reference, assigned according to the current input labels.",
        "cn": "人物图片和姿态参考，按当前素材位置的标注分别添加。"
      }
    },
    "image_relight": {
      "intro": {
        "en": "Change the lighting of an image to explore light direction, intensity or atmosphere.",
        "cn": "重新调整图片的打光，尝试不同光线方向、明暗关系和氛围。需要保留原背景还是重新生成背景，由当前模式决定。"
      },
      "inputs": {
        "en": "The source image and the lighting description or controls provided by the mode.",
        "cn": "原图，以及当前模式提供的光照描述或打光参数。"
      }
    },
    "image_restore": {
      "intro": {
        "en": "Restore a damaged or low-quality image. Reconstructed details are estimates, not verified original information.",
        "cn": "改善模糊、受损或低质量图片，可用于老照片等素材的修复。重新生成的细节不代表真实还原了原始信息。"
      },
      "inputs": {
        "en": "The image to restore; add reference pictures only when the selected restoration mode offers them.",
        "cn": "待修复原图；选择带参考图的修复模式时，再添加相应参考。"
      }
    },
    "image_style_transfer": {
      "intro": {
        "en": "Reinterpret an image using the visual style of a reference while retaining the source as a content guide.",
        "cn": "参考另一张图的视觉风格重新表现原图，适合改变画面质感和表现方式；原图提供内容，风格图提供视觉参考。"
      },
      "inputs": {
        "en": "A content image and a style reference.",
        "cn": "内容原图和风格参考图。"
      }
    },
    "image_upscale": {
      "intro": {
        "en": "Increase image dimensions and reconstruct details for a larger output. Inspect faces and small text after processing.",
        "cn": "放大图片并重新生成细节，适合需要更大尺寸的输出。处理后重点检查人脸、细小文字和纹理是否发生变化。"
      },
      "inputs": {
        "en": "The source image and the scale or target dimensions offered by the preset.",
        "cn": "原图，以及预置包提供的放大倍率或目标尺寸。"
      }
    },
    "image_view_synthesis": {
      "intro": {
        "en": "Generate another view of the subject from a reference image. Newly exposed areas are generated estimates.",
        "cn": "根据参考图片生成主体的其他视角，适合探索不同机位下的外观；原图看不到的部分由模型推测生成。"
      },
      "inputs": {
        "en": "A subject image and the requested view or camera-angle controls.",
        "cn": "主体图片，以及目标视角描述或机位参数。"
      }
    },
    "lip_sync": {
      "intro": {
        "en": "Animate visible mouth movement to follow speech audio while using the selected visual input for appearance.",
        "cn": "让画面中的口型跟随语音音频，适合制作说话人物。人物外观来自当前模式使用的图片或视频素材。"
      },
      "inputs": {
        "en": "Speech audio and the portrait image or video required by the selected mode.",
        "cn": "语音音频，以及当前模式要求的人像图片或视频。"
      }
    },
    "video_edit": {
      "intro": {
        "en": "Modify existing footage rather than create a video from an empty scene. Describe the changes and the content to preserve.",
        "cn": "以已有视频为基础修改画面内容。编辑前明确要改变什么、保留什么，并按当前模式选择需要处理的对象或片段。"
      },
      "inputs": {
        "en": "A source video, with editing instructions and any reference or mask inputs required by the current mode.",
        "cn": "源视频、编辑要求，以及当前模式需要的参考素材或蒙版。"
      }
    },
    "video_expression_transfer": {
      "intro": {
        "en": "Use motion from a driving video to animate the expression of a reference portrait.",
        "cn": "利用驱动视频中的表情变化带动参考人像，适合把一段表情表演应用到另一张人物图片。"
      },
      "inputs": {
        "en": "A portrait image and a driving video with clear facial movement.",
        "cn": "人物图片和面部动作清晰的驱动视频。"
      }
    },
    "video_extend": {
      "intro": {
        "en": "Generate a new segment after an existing video ends. Describe what happens next instead of restarting the scene.",
        "cn": "在已有视频结束后生成新的片段，适合延长镜头或继续动作。提示词描述接下来发生的事情，避免让场景从头重演。"
      },
      "inputs": {
        "en": "The previous video and a continuation prompt; add reference media only where the preset supports it.",
        "cn": "前一段视频和续写提示词；预置包支持额外参考素材时，可按对应位置添加。"
      }
    },
    "video_face_swap": {
      "intro": {
        "en": "Replace a face throughout a video using a reference identity. Inspect motion, occlusions and transitions between frames.",
        "cn": "使用身份参考图替换视频中的脸部，适合保持原有表演并改变脸部外观。处理后需要检查转头、遮挡和帧间变化。"
      },
      "inputs": {
        "en": "A source video and a face reference; choose the target face or mask if required by the mode.",
        "cn": "源视频和脸部参考图；当前模式要求时，选择目标脸部或制作蒙版。"
      }
    },
    "video_frame_interpolation": {
      "intro": {
        "en": "Generate intermediate frames to increase the frame rate and make motion appear smoother.",
        "cn": "在原有帧之间生成中间帧，提高帧率，让运动看起来更连贯。插帧与提高画面分辨率是不同处理。"
      },
      "inputs": {
        "en": "A source video and the interpolation multiplier or target frame rate.",
        "cn": "源视频，以及插帧倍率或目标帧率。"
      }
    },
    "video_motion_transfer": {
      "intro": {
        "en": "Use a driving video for movement and a subject reference for appearance to generate a new performance.",
        "cn": "用驱动视频提供动作，用主体参考提供外观，生成新的表演画面，适合让参考角色跟随已有动作。"
      },
      "inputs": {
        "en": "A subject reference and a driving video, assigned to their labelled input slots.",
        "cn": "主体参考图和动作驱动视频，分别放入对应素材位置。"
      }
    },
    "video_object_removal": {
      "intro": {
        "en": "Remove an object from footage and regenerate its occupied region across the affected frames.",
        "cn": "移除视频中的指定物体，并重新生成它在各帧中占据的区域，适合清理持续出现的干扰对象。"
      },
      "inputs": {
        "en": "A source video and the target-object selection or mask required by the mode.",
        "cn": "源视频，以及当前模式要求的对象选择或蒙版。"
      }
    },
    "video_object_replace": {
      "intro": {
        "en": "Replace a selected object in footage using a reference or editing description while retaining the source as the motion context.",
        "cn": "根据参考或编辑描述替换视频中的指定对象，原视频继续提供运动和场景关系。需要检查替换对象与遮挡区域的衔接。"
      },
      "inputs": {
        "en": "A source video, replacement references or instructions, and a target selection where required.",
        "cn": "源视频、替换参考或指令，以及当前模式要求的目标对象选择。"
      }
    },
    "video_outpaint": {
      "intro": {
        "en": "Generate content outside the original video frame to expand its composition while following the existing motion.",
        "cn": "在原视频画幅之外生成新内容，扩展画面边界并跟随原有运动，适合将视频调整为更宽或更高的构图。"
      },
      "inputs": {
        "en": "A source video, the expansion size or area, and a description of the new surroundings.",
        "cn": "源视频、扩展尺寸或区域，以及新增环境的描述。"
      }
    },
    "video_person_replace": {
      "intro": {
        "en": "Replace a person in footage using a subject reference, with the original clip providing the movement and scene context.",
        "cn": "用参考人物替换视频中的指定人物，原视频提供动作和场景关系。与只换脸相比，此任务可能重绘更大的人物区域。"
      },
      "inputs": {
        "en": "A source video and a subject reference; select the person or mask where required.",
        "cn": "源视频和人物参考图；当前模式要求时，指定人物或制作蒙版。"
      }
    },
    "video_restore": {
      "intro": {
        "en": "Regenerate degraded footage to improve its visual quality. Inspect both detail changes and consistency between frames.",
        "cn": "重新生成低质量视频中的画面细节，改善观感。处理后既要检查单帧细节，也要检查人物和纹理在前后帧中是否一致。"
      },
      "inputs": {
        "en": "The video to restore and the restoration settings available in the selected mode.",
        "cn": "待修复视频，以及当前模式提供的修复参数。"
      }
    },
    "video_subtitle_removal": {
      "intro": {
        "en": "Remove visible subtitles from footage and reconstruct the image regions behind them.",
        "cn": "移除视频画面上已经显示的字幕，并重新生成字幕覆盖的区域；此任务处理画面内容。"
      },
      "inputs": {
        "en": "A source video; identify the subtitle region if the current mode requires it.",
        "cn": "源视频；当前模式要求时，指定字幕所在区域。"
      }
    },
    "video_to_audio": {
      "intro": {
        "en": "Generate sound effects or ambience for existing footage. Visual guidance does not recover the original recorded sound.",
        "cn": "为已有视频生成与画面相关的音效或环境声，适合给无声片段配声音；生成声音不等于恢复原始录音。"
      },
      "inputs": {
        "en": "A source video and, where supported, a description of the desired sound.",
        "cn": "源视频；当前模式支持时，可添加希望出现的声音描述。"
      }
    },
    "video_upscale": {
      "intro": {
        "en": "Increase video resolution and reconstruct visual details for a larger output. Review frame consistency and the final dimensions.",
        "cn": "提高视频分辨率并重新生成画面细节，适合制作更大尺寸的输出。处理后检查实际尺寸、人物细节和帧间一致性。"
      },
      "inputs": {
        "en": "A source video and the scale or output size offered by the preset.",
        "cn": "源视频，以及预置包提供的放大倍率或输出尺寸。"
      }
    },
    "video_watermark_removal": {
      "intro": {
        "en": "Remove a visible watermark and reconstruct the covered image region in footage you are authorized to edit.",
        "cn": "对有权编辑的视频移除画面水印，并重新生成水印覆盖的区域。处理后需要检查背景纹理和帧间变化。"
      },
      "inputs": {
        "en": "A source video; identify the watermark region if the current mode requires it.",
        "cn": "源视频；当前模式要求时，指定水印所在区域。"
      }
    },
    "text_to_music": {
      "intro": {
        "en": "Generate vocal songs or instrumental tracks from a music arrangement description and structured section lyrics.",
        "cn": "根据曲风编曲描述和带段落标签的歌词，生成人声歌曲或纯音乐。"
      },
      "inputs": {
        "en": "Main prompt for style, vocals and arrangement, plus structured section lyrics in the Lyrics field. No media upload is required.",
        "cn": "主提示词填写曲风、人声与配器编排，歌词框填写带段落标签的歌词；无需上传图片、视频或音频素材。"
      }
    },
    "audio_to_music": {
      "intro": {
        "en": "Create a new performance from the melody of a reference song.",
        "cn": "根据参考歌曲的旋律，生成新的演唱和编曲。"
      },
      "inputs": {
        "en": "Upload one reference audio file. Describe the new arrangement and enter the lyrics to be sung.",
        "cn": "上传一份参考音频，填写新的编曲描述和要唱的歌词。"
      }
    }
  },
  "h3DurationNote": {
    "en": "Video Duration sets the length of each generated segment, not necessarily the final video after joining clips. Although this preset allows up to 30s, aim for 15s or less and try not to exceed 20s; 25–30s may reduce image quality and prompt adherence. For longer videos, continue or join shorter segments.",
    "cn": "“视频时长”设置每次新生成的片段，不一定是拼接后的成片长度。虽然此预置最多支持 30 秒，建议每段优先控制在 15 秒以内，尽量不超过 20 秒；25～30 秒可能降低画质和提示词遵循。长视频建议分段生成后续接或拼接。"
  },
  "h3DurationLimitNote": {
    "en": "Duration limit caps how much of the source video is processed: 0 means no limit, and 30s is the largest nonzero setting, not a target length for a new video. Aim to process segments of 15s or less and try not to exceed 20s; 25–30s may reduce image quality and prompt adherence. For longer videos, edit shorter segments and join them.",
    "cn": "“时长上限”限制原视频的处理范围：0 表示不限制，30 秒是可设置的最大非零值，不是新视频的目标时长。建议每段优先处理 15 秒以内，尽量不超过 20 秒；25～30 秒可能降低画质和提示词遵循。长视频建议分段编辑后拼接。"
  },
  "h3ShiftNote": {
    "en": "Video Shift and Audio Shift adjust separate picture and sound sampling schedules; they do not extend the video. Keep the preset defaults unless you are testing a specific change.",
    "cn": "“视频 Shift”和“音频 Shift”分别调整画面与声音的采样日程，不会延长视频。没有明确调整目标时，保持预置默认值即可。"
  },
  "h3TwoPassControlNote": {
    "en": "In 2 pass mode, Downsample factor sets how much smaller the first pass runs; a larger factor reduces its size and can lose detail. 2-pass denoise controls how much the second sampling stage may change the first result. Keep the defaults when starting out.",
    "cn": "使用“双采样”时，“缩小倍率”控制第一次采样的画面缩小多少；倍率越大，一采画面越小，可能损失细节。“二采降噪强度”决定第二次采样可以在多大程度上改变第一次的结果，初次使用建议保留默认值。"
  },
  "h3SpecificControlNotes": {
    "MiniMax-H3(Avatar)": {
      "en": "Source Audio Start selects where to begin reading the uploaded audio; 0 starts from the beginning. Video Duration then sets how much of that audio segment is used.",
      "cn": "“原音频起点”决定从上传音频的第几秒开始读取，0 表示从头开始；“视频时长”决定使用这段音频的多长时间。"
    },
    "MiniMax-H3(Motion)": {
      "en": "ControlNet Strength adjusts how strongly the source video guides movement. Higher values can follow the driving motion more closely; keep the default unless the motion is too weak or restrictive.",
      "cn": "“ControlNet 强度”调整源视频对动作的约束程度。数值越大通常越贴近驱动动作；动作跟随不足或限制过强时再从默认值调整。"
    },
    "MiniMax-H3(Transition)": {
      "en": "Transition Overlap Per Side sets how much of each source clip is included at the two joins; it is not the duration of the inserted middle segment.",
      "cn": "“单侧过渡重叠时长”决定两个连接处各取多少原视频用于衔接，不是新增中间片段的时长。"
    },
    "MiniMax-H3(Loop)": {
      "en": "Loop Overlap Per Side controls gradual repainting at the source tail and head. Short videos use less context so these regions do not consume the same source positions twice.",
      "cn": "“两端各自渐变重绘时长”控制原片结尾和开头各有多长参与衔接；短视频会自动缩短参考区间，避免重复使用同一段原片。"
    },
    "MiniMax-H3(Upscale)": {
      "en": "Redraw strength controls how much the upscale pass may change the source picture. Higher values can add detail but also alter the original appearance; start with the preset default.",
      "cn": "“重绘强度”控制放大时可以多大程度改动原画面。数值越大可能增加细节，也可能改变原有外观，建议先使用预置默认值。"
    },
    "MiniMax-H3(Remover)": {
      "en": "Video Shift and Audio Shift adjust the H3 sampling schedules for removal. They do not change the source duration or soundtrack; keep the defaults unless you are testing sampling behavior.",
      "cn": "“视频 Shift”和“音频 Shift”调整 H3 消除流程的采样日程，不会改变源视频时长或音频；没有明确测试目标时保持默认值。"
    }
  },
  "h3SamplingModes": [
    {
      "en": "Basic: generate with a single sampling stage.",
      "cn": "基础：单次采样生成。"
    },
    {
      "en": "2 pass: combine a low-resolution first sampling stage with a high-resolution second sampling stage to balance image quality and speed. This may slightly affect consistency.",
      "cn": "双采样：通过低分辨率一采与高分辨率二采，平衡画质与速度，可能略微影响一致性。"
    }
  ],
  "sam3Summary": {
    "en": "SAM3 mask: upload the source, then double-click its video for point tracking or fixed polygons, or upload a mask video to the right (video files only). Inspect the mask before the final generation.",
    "cn": "SAM3 蒙版：上传源视频后，双击画面选择目标点选跟踪或固定多边形，也可在右侧上传 mask 视频（仅支持视频文件）。检查蒙版后再执行主生成。"
  },
  "presetGuides": {
    "YuE2": {
      "intro": {
        "en": "Generate an original song or make a new arrangement from reusable ABC notation.",
        "cn": "生成原创歌曲，或用已有的 ABC 乐谱重新编曲。"
      },
      "inputs": {
        "en": "Enter the style and lyrics separately. Rearrange from ABC also requires the score text.",
        "cn": "曲风和歌词分开填写。选择「按谱重编」时，还需要粘贴 ABC 乐谱。"
      },
      "keyPoint": {
        "en": "Save ABC from the finished track. When reusing a score exported by the cover preset, enable ABC Score Is Melody Only.",
        "cn": "试听时可保存 ABC 乐谱。用翻唱预置导出的谱重新编曲时，开启「ABC 是纯旋律谱」。"
      }
    },
    "YuE2(Cover)": {
      "intro": {
        "en": "Use a reference melody to generate a new cover, without cloning the source singer.",
        "cn": "根据参考旋律生成新的翻唱，不复制原歌手的音色。"
      },
      "inputs": {
        "en": "Upload one reference audio file. Enter the lyrics and describe the new arrangement.",
        "cn": "上传一份参考音频，填写歌词并描述新的编曲。"
      },
      "keyPoint": {
        "en": "SheetSage2 transcribes melody, not lyrics. When changing lyrics, keep syllables and accents close to the reference.",
        "cn": "SheetSage2 转录旋律，不提取歌词。改词时尽量让每行的音节数和重音贴近原曲。"
      }
    },
    "MiniMax-Music3": {
      "intro": {
        "en": "Generate full vocal songs or instrumental tracks from an English arrangement caption and structured section lyrics, outputting lossless FLAC or 320kbps MP3 audio.",
        "cn": "通过曲风编曲描述与结构化段落歌词生成完整人声歌曲或纯音乐配乐，直接输出无损 FLAC 或 320kbps MP3 单音频。"
      },
      "inputs": {
        "en": "Main prompt: structured English caption (Global Metadata / Vocal Details / Arrangement). Additional prompt: lyrics with section tags ([Intro], [Verse], [Chorus], [Bridge], [Outro]). No media upload is needed.",
        "cn": "主提示词填写三段式英文编曲描述（Global Metadata / Vocal Details / Arrangement），附加提示词框填写带 [Intro]、[Verse]、[Chorus]、[Outro] 等段落标签的歌词；无需上传素材。"
      },
      "keyPoint": {
        "en": "Max Music Duration (15–360s) is an upper limit—the track ends naturally with your lyrics. Keep cfg_scale around 1.3–1.8, enable Tiled VAE Decode for long tracks or low VRAM, and toggle Output MP3 (320kbps) when smaller files are preferred over lossless FLAC.",
        "cn": "“音乐时长上限”（15–360 秒）是上限而非强制拉长，模型会按歌词自然收尾；词曲贴合强度 cfg_scale 建议保持在 1.3–1.8，长曲或显存紧张时开启 Tiled VAE 分块解码，按需切换无损 FLAC 或 MP3 (320kbps)。"
      },
      "steps": [
        {
          "en": "Add MiniMax-Music3 under Audio in the Preset Store, and install model package [56] in the launcher or via Studio's missing-model check.",
          "cn": "在预置商店的「音频」分类添加 MiniMax-Music3，并在启动器下载 [56] 号模型包或按 Studio 缺模型提示下载。"
        },
        {
          "en": "Pick a built-in style mode (Guofeng, Mandopop/Rock, Instrumental, or Full-Length Tiled), customize the English arrangement caption or refine it with Prompt Tools, and enter section-tagged lyrics.",
          "cn": "选择内置曲风模式（国风古诗词、华语流行摇滚、纯音乐配乐或长曲省显存分块），修改英文编曲描述（可用智能优化辅助生成），并在歌词框填写带段落标签的歌词。"
        },
        {
          "en": "Generate and audition the track in the Audio waveform view or standalone Media Library, where full lyrics and seed metadata are preserved.",
          "cn": "点击生成后，在主界面「音频」波形面板或独立媒体库中试听、拖拽定位，并随时查看内嵌的完整词曲参数与种子。"
        }
      ],
      "notes": [
        {
          "en": "For purely instrumental tracks, state \"purely instrumental, no vocals\" in Vocal Details and enter section tags only (such as [Intro] [Instrumental] [Bridge] [Outro]) in the lyrics box.",
          "cn": "生成纯音乐时，在 Vocal Details 写明 purely instrumental, no vocals，歌词框仅保留 [Intro]、[Instrumental]、[Bridge]、[Outro] 等结构标签即可。"
        },
        {
          "en": "Melody Variation top_k controls motivic freedom: 30 is more structured, 50 is balanced, and 80+ is more exploratory.",
          "cn": "旋律自由度 top_k 控制旋律变化幅度：30 更规整稳健，50 为默认均衡，80 以上动机更自由多变。"
        }
      ]
    },
    "Idol": {
      "intro": {
        "en": "Build a colored 3D mesh and an MP4 turntable from one image of an object or character.",
        "cn": "将单张物件或角色图片转换成带顶点颜色的 GLB 网格，并生成 MP4 转台视频。"
      },
      "inputs": {
        "en": "Upload one image to \"Upload and canvas(1)\". Choose an unobstructed subject that fits within the frame. The preset removes the background automatically.",
        "cn": "在「主体图片(1)」上传一张图。选择主体完整、遮挡较少的图片，预置会自动去除背景。"
      },
      "steps": [
        {
          "en": "In the preset store, add Idol under 3D. Install the Idol model package or use the missing-model download in Studio.",
          "cn": "在预置商店的 3D 分类添加 Idol。可在启动器下载 Idol 模型包，也可在 Studio 按缺模型提示下载。"
        },
        {
          "en": "Upload the image and generate. Use the cube in the preview to rotate, zoom, and download the GLB. Saved meshes are available under 3D Models in the media library.",
          "cn": "上传图片并生成。在预览区点立方体图标，可以旋转、缩放并下载 GLB。生成的网格也可以在作品库的“3D 模型”筛选中找到。"
        }
      ],
      "notes": [
        {
          "en": "Turntable Video Size, Frames, FPS, and compression affect the MP4. Start with 768×768, 75 frames and 25 FPS for a three-second preview.",
          "cn": "转台视频尺寸、帧数、帧率和压缩质量用于 MP4。默认 768×768、75 帧、25 FPS，时长约 3 秒。CRF 越低，压缩损失越少，文件通常越大。"
        },
        {
          "en": "Mesh Resolution in Advanced Parameters sets the density grid along the longest axis. The default is 256. Higher values can recover finer surface details and require more memory and time.",
          "cn": "「高级参数」中的「网格精度」设置模型最长轴上的密度网格分辨率，默认 256。数值越高，可提取的表面细节越多，显存占用和耗时也会增加。"
        },
        {
          "en": "The GLB contains vertex colors. Inspect the inferred back and occluded surfaces from several angles before editing or exporting the model.",
          "cn": "GLB 的颜色保存在顶点上。背面和遮挡部分由模型推断，使用前可以换几个角度检查。"
        }
      ]
    },
    "TRELLIS.2": {
      "intro": {
        "en": "Generate PBR materials on an existing GLB without regenerating the mesh.",
        "cn": "为已有 GLB 生成 PBR 材质，保留白模的形状，生成结果另存。"
      },
      "inputs": {
        "en": "Select AI贴图 in 3D results or upload a GLB. A front view is required. Saved views are restored if available.",
        "cn": "在 3D 结果里点击「AI贴图」，或上传独立 GLB。正面图必填，已有的参考图会按方向恢复。"
      },
      "steps": [
        {
          "en": "Start with the front view. Experimental fusion combines up to six references without camera constraints.",
          "cn": "默认只用正面。开启多图融合可使用最多六张参考图，不按相机角度投影。"
        },
        {
          "en": "Use 512 inference for lower memory use. The texture atlas defaults to 2K.",
          "cn": "默认输出 2K 贴图。显存紧张时选择 512 推理；确认效果后可尝试 4K 贴图。"
        }
      ]
    },
    "Direct3D-V3": {
      "intro": {
        "en": "Turn one to six views into an untextured GLB mesh. Hunyuan3D 2.1 builds the coarse shape from the front; Direct3D-V3 1.1 uses all supplied views for 512 and 1024 refinement.",
        "cn": "用一至六张视图生成无贴图的 GLB 网格。Hunyuan3D 2.1 根据正面生成粗网格，Direct3D-V3 1.1 用已上传的视图以 512 → 1024 两级细化。"
      },
      "inputs": {
        "en": "Upload a front view. Left, right, back, top, and bottom views are optional. Use the same subject, pose, and lighting across views. The preset removes the backgrounds automatically; additional views increase generation time.",
        "cn": "正面图必填，左、右、背、顶、底视图可选。各图应为同一主体，姿态和光照一致。预置自动去背景，额外视图会增加生成时间。"
      },
      "steps": [
        {
          "en": "Add Direct3D-V3 under 3D in the preset store. Install the model package in Launcher or use Studio's missing-model prompt.",
          "cn": "在预置商店的 3D 分类添加 Direct3D-V3。可通过启动器下载模型包，或按 Studio 的缺模型提示下载。"
        },
        {
          "en": "Generate, then use the cube in the preview to inspect or download the GLB. Saved meshes are available in the media library under 3D Models.",
          "cn": "生成后点击预览区的立方体查看或下载 GLB。选中满意的结果，点击「AI贴图」转入 TRELLIS.2 继续上色。"
        }
      ]
    },
    "Ideogram4.6": {
      "intro": {
        "en": "Generate images from a prompt using the regular text-to-image controls. Ideogram is suitable for lettering and layout.",
        "cn": "用常规文生图控件输入提示词并生成图片。Ideogram 适合有文字和排版要求的画面。"
      },
      "inputs": {
        "en": "Describe the layout and quote the exact lettering. Use natural language or paste a structured JSON caption. The default canvas is 1440 × 1440.",
        "cn": "描述构图，并用引号标出画面上要出现的原文。可用自然语言或粘贴结构化 JSON caption。默认画布为 1440×1440。"
      },
      "keyPoint": {
        "en": "Magic Prompt is enabled by default under Models. A structured caption bypasses expansion. Both Ideogram presets share one model package. Access to the gated Hugging Face files requires publisher approval.",
        "cn": "模型设置里的提示词扩写默认开启。已有结构化 caption 会直接使用。两个 Ideogram 预置共用一个模型包。Hugging Face 上受限的文件需要按来源方要求获取访问权限。"
      }
    },
    "Ideogram4.6 Edit": {
      "intro": {
        "en": "Change lettering, objects, colors, backgrounds or the overall style of a source image. Output uses the original dimensions by default.",
        "cn": "用指令修改主图上的文字、物体、颜色、背景或整体风格。默认保留主图尺寸。"
      },
      "inputs": {
        "en": "Provide the image to edit and up to three references. The main image is image 1. Number the remaining images in slot order, skipping empty slots.",
        "cn": "上传待编辑的主图，可再加三张参考图。主图是第 1 张，参考图按槽位顺序连续编号，空槽不计入。"
      },
      "keyPoint": {
        "en": "Snapback restores unchanged regions at the original size. Local Edit enables it by default. Global Edit disables it for broad changes such as restyling or recoloring.",
        "cn": "恢复未修改区域适用于原图尺寸。局部修改默认开启。整体调整默认关闭，适合换风格或整体改色。"
      }
    },
    "Ideogram4.6 Restore": {
      "intro": {
        "en": "Repair blur, noise, compression artifacts and smeared detail in one image, then redraw it at the selected target size. The default is 2 megapixels for a practical balance of memory use and speed. This is generative restoration: fine detail that is absent from the input is reconstructed and may differ.",
        "cn": "修复单张图片中的模糊、噪点、压缩痕迹和细节涂抹，并按所选目标尺寸重新绘制。默认 200 万像素，以兼顾显存和速度。这是生成式修复：原图中已经丢失的细节会被重建，结果可能发生变化。"
      },
      "inputs": {
        "en": "Upload one image to restore. The workflow keeps its aspect ratio and uses the official RSTRX restoration prompt without Magic Prompt or Snapback.",
        "cn": "上传一张待修复图片。工作流保持原图长宽比，并使用作者指定的 RSTRX 修复提示词，不启用提示词扩写或未修改区域回填。"
      },
      "keyPoint": {
        "en": "The restoration LoRA is selected in LoRA 1 at weight 1.0. Try LoRA 1 at 0.7–0.8 if smooth surfaces gain hair-like lines or textures look over-sharpened. The target is selectable from 1–4 MP; 4 MP is a high-memory option and can be very slow on a 24 GB GPU. Sources above the selected target are redrawn at that lower size. Review faces, lettering and fine patterns; do not treat invented detail as recovered evidence. The preset follows the Ideogram 4.6 non-commercial license.",
        "cn": "修复 LoRA 默认放在 LoRA 1，权重为 1.0。若平滑表面出现毛发状细线或纹理过度锐化，可把 LoRA 1 降到 0.7–0.8。输出可在 100 万至 400 万像素间选择；400 万像素属于高显存档，在 24GB 显卡上可能非常慢。原图高于所选目标时，会重绘到该较低尺寸。请复核人脸、文字和重复纹理；不要把模型补出的细节当作真实恢复的证据。本预置遵循 Ideogram 4.6 非商业许可。"
      }
    },
    "MAGI-2(T2V)": {
      "intro": {
        "en": "Create video and synchronized sound from text. Anime v2 is included in the default download. Select it to enable the style.",
        "cn": "根据文字同时生成画面和声音。默认下载包含「动漫 v2」，需手动启用。"
      },
      "inputs": {
        "en": "Use one prompt without input media.",
        "cn": "只需一条提示词，无需上传素材。"
      },
      "steps": [
        {
          "en": "Describe the opening shot, action, camera and sound in order.",
          "cn": "依次写出开场画面、主体动作、镜头运动和同步声音。"
        },
        {
          "en": "Example: A red fox crosses a snowy clearing at dawn. Track sideways at paw height. Soft snow crunches underfoot; wind in the pines.",
          "cn": "示例：晨光下，红狐走过林间雪地。镜头贴近脚掌高度侧向跟拍，脚下积雪轻响，松林里传来风声。"
        },
        {
          "en": "Start at 640×352 and 12.5 fps. Choose DMD v3 (6 steps), or UniPC without a LoRA (8 steps for drafts, 16 for complex motion). Video/audio shifts default to 7/3.",
          "cn": "建议从 640×352、12.5 帧/秒开始。快速档用 DMD v3（6 步）；无 DMD 时，试片选 UniPC 8 步，复杂动作选 16 步。视频、音频偏移默认 7 和 3。"
        },
        {
          "en": "Refiner doubles the base frame rate with synchronized sound. Same size refines at the trained size, then scales back down. For motion, try 896×512 → 1920×1088 (Trained size) at noise 220. Exact 2× can leave trails on moving edges.",
          "cn": "Refiner 将基础帧率翻倍并保留声音。原尺寸输出会先按训练尺寸精修，解码后再缩回。运动镜头建议用 896×512 配合训练尺寸输出 1920×1088，重绘噪声先用 220。严格两倍放大时，运动边缘可能有拖影。"
        },
        {
          "en": "Choose Anime v2 under Expert style below duration and frame interpolation. For an 8-step run, try strength 1 and steps 1–4 in Advanced Parameters.",
          "cn": "在时长和补帧下方的「专家风格」中选择「动漫 v2」。以 UniPC 8 步为例，在高级参数中将风格强度设为 1，起止步设为 1～4。"
        }
      ],
      "keyPoint": {
        "en": "12.5 → 25 fps is the trained setting. Sampling at 25 fps costs more; with Refiner it gives experimental 50 fps. Duration follows the frame grid. Model package 67 includes the INT8 Refiner and its one-step LoRA. Individual presets only require them when interpolation is enabled.",
        "cn": "推荐 12.5 → 25 帧/秒。开启基础 25 帧/秒会增加采样开销，再开补帧则输出 50 帧/秒（实验）。实际时长受帧数取整影响。67 号模型包已含 INT8 Refiner 和配套的单步 LoRA。单独使用预置时，仅开启补帧才需要这两个文件。"
      },
      "notes": [
        {
          "en": "For consecutive runs with the same QTIP model, enable Keep expert weights in RAM between runs in Advanced Parameters. This can hold over 100 GB of system RAM. To release it, run MAGI-2 with the option off or restart the Comfy backend.",
          "cn": "大内存电脑连续使用同一 QTIP 模型时，可在高级参数中开启「生成后在内存中保留专家权重」，减少下次读盘。缓存可能占用超过 100 GB 系统内存。关闭后再运行一次 MAGI-2，或重启 Comfy 后端，即可释放。"
        },
        {
          "en": "Download Realism v2, 3D cartoon, Anime v1 or Realism v1 as needed from the magi2-profiles folder in Alissonerdx/MAGI-2-ComfyUI on ModelScope or Hugging Face. Keep the original filenames and place them in style_models\\magi2-profiles under your model root. Refresh the preset catalog and select the style. Custom profiles appear under Local styles.",
          "cn": "写实 v2、3D 卡通、动漫 v1 和写实 v1 可按需下载。打开魔搭或 Hugging Face 上的 Alissonerdx/MAGI-2-ComfyUI 仓库，进入 magi2-profiles 目录。保留 .safetensors 原文件名，放入模型根目录下的 style_models\\magi2-profiles，刷新预置列表后从「专家风格」选择。自制风格在「本地风格」分组。"
        }
      ]
    },
    "MAGI-2(I2V)": {
      "intro": {
        "en": "Animate the main image from its first frame, with synchronized sound. Anime v2 is included in the default download. Select it to enable the style.",
        "cn": "以主图为首帧，让静态画面动起来并生成同步声音。默认下载包含「动漫 v2」，需手动启用。"
      },
      "inputs": {
        "en": "Upload one first frame. Match the output aspect ratio to the image. No mask or last frame.",
        "cn": "上传一张首帧，选择接近原图比例的输出尺寸。无需蒙版，不接收尾帧。"
      },
      "steps": [
        {
          "en": "Describe how the shot moves from the uploaded frame and what stays the same.",
          "cn": "描述画面从首帧开始如何运动，明确哪些细节保持不变。"
        },
        {
          "en": "Example: The fox lifts its ears and turns toward the lake. Slowly push in. A distant bird calls.",
          "cn": "示例：狐狸竖起耳朵，慢慢转向湖面。镜头缓缓推进，远处响起一声鸟鸣。"
        },
        {
          "en": "Start at 640×352 and 12.5 fps. Choose DMD v3 (6 steps), or UniPC without a LoRA (8 steps for drafts, 16 for complex motion). Video/audio shifts default to 7/3.",
          "cn": "建议从 640×352、12.5 帧/秒开始。快速档用 DMD v3（6 步）；无 DMD 时，试片选 UniPC 8 步，复杂动作选 16 步。视频、音频偏移默认 7 和 3。"
        },
        {
          "en": "Refiner doubles the base frame rate with synchronized sound. Same size refines at the trained size, then scales back down. For motion, try 896×512 → 1920×1088 (Trained size) at noise 220. Exact 2× can leave trails on moving edges.",
          "cn": "Refiner 将基础帧率翻倍并保留声音。原尺寸输出会先按训练尺寸精修，解码后再缩回。运动镜头建议用 896×512 配合训练尺寸输出 1920×1088，重绘噪声先用 220。严格两倍放大时，运动边缘可能有拖影。"
        },
        {
          "en": "Choose Anime v2 under Expert style below duration and frame interpolation. For an 8-step run, try strength 1 and steps 1–4 in Advanced Parameters. If the first frame dominates the style, try Omni Reference.",
          "cn": "在时长和补帧下方的「专家风格」中选择「动漫 v2」。以 UniPC 8 步为例，在高级参数中将风格强度设为 1，起止步设为 1～4。首帧风格较强时，可改用全能参考。"
        }
      ],
      "keyPoint": {
        "en": "12.5 → 25 fps is the trained setting. Sampling at 25 fps costs more; with Refiner it gives experimental 50 fps. Duration follows the frame grid. Model package 67 includes the INT8 Refiner and its one-step LoRA. Individual presets only require them when interpolation is enabled.",
        "cn": "推荐 12.5 → 25 帧/秒。开启基础 25 帧/秒会增加采样开销，再开补帧则输出 50 帧/秒（实验）。实际时长受帧数取整影响。67 号模型包已含 INT8 Refiner 和配套的单步 LoRA。单独使用预置时，仅开启补帧才需要这两个文件。"
      },
      "notes": [
        {
          "en": "For consecutive runs with the same QTIP model, enable Keep expert weights in RAM between runs in Advanced Parameters. This can hold over 100 GB of system RAM. To release it, run MAGI-2 with the option off or restart the Comfy backend.",
          "cn": "大内存电脑连续使用同一 QTIP 模型时，可在高级参数中开启「生成后在内存中保留专家权重」，减少下次读盘。缓存可能占用超过 100 GB 系统内存。关闭后再运行一次 MAGI-2，或重启 Comfy 后端，即可释放。"
        },
        {
          "en": "Download Realism v2, 3D cartoon, Anime v1 or Realism v1 as needed from the magi2-profiles folder in Alissonerdx/MAGI-2-ComfyUI on ModelScope or Hugging Face. Keep the original filenames and place them in style_models\\magi2-profiles under your model root. Refresh the preset catalog and select the style. Custom profiles appear under Local styles.",
          "cn": "写实 v2、3D 卡通、动漫 v1 和写实 v1 可按需下载。打开魔搭或 Hugging Face 上的 Alissonerdx/MAGI-2-ComfyUI 仓库，进入 magi2-profiles 目录。保留 .safetensors 原文件名，放入模型根目录下的 style_models\\magi2-profiles，刷新预置列表后从「专家风格」选择。自制风格在「本地风格」分组。"
        }
      ]
    },
    "MAGI-2(R2V)": {
      "intro": {
        "en": "Omni Reference combines images, video and sound to guide a new shot. The first frame is free. Anime v2 is included in the default download. Select it to enable the style.",
        "cn": "全能参考可以用图片指定主体和场景，用视频参考动作和镜头，用音频参考声音。首帧由模型生成。默认下载包含「动漫 v2」，需手动启用。"
      },
      "inputs": {
        "en": "Supply at least one reference. Combine up to 9 images, 3 videos and 3 standalone audio clips. Each clip must be 2–30 s; videos and standalone audio each have a separate 60 s total limit.",
        "cn": "至少上传一份素材，可混用最多 9 张图、3 段视频和 3 段独立音频。每段视频或独立音频需为 2～30 秒，视频、独立音频各自累计不超过 60 秒。"
      },
      "steps": [
        {
          "en": "Use the numbers on the occupied slots, even across gaps. Reference video soundtracks are off by default. Enable them in Advanced Parameters to guide the sound without using an @Audio slot.",
          "cn": "按已上传素材的槽位编号引用，空位不用补齐。默认只参考视频画面。如需参考原声，在高级参数中勾选「使用参考视频原声」，原声不占 @Audio 编号。"
        },
        {
          "en": "Example: The fox in @Image1 walks into the forest in @Image2. Follow the low tracking shot in @Video1. The wind in @Audio1 fades as the fox stops.",
          "cn": "示例：@Image1 中的红狐走进 @Image2 的树林。镜头模仿 @Video1 的低机位跟拍。红狐停步时，@Audio1 的风声渐弱。"
        },
        {
          "en": "Start at 640×352 and 12.5 fps. Choose DMD v3 (6 steps), or UniPC without a LoRA (8 steps for drafts, 16 for complex motion). Video/audio shifts default to 7/3.",
          "cn": "建议从 640×352、12.5 帧/秒开始。快速档用 DMD v3（6 步）；无 DMD 时，试片选 UniPC 8 步，复杂动作选 16 步。视频、音频偏移默认 7 和 3。"
        },
        {
          "en": "Refiner doubles the base frame rate with synchronized sound. Same size refines at the trained size, then scales back down. For motion, try 896×512 → 1920×1088 (Trained size) at noise 220. Exact 2× can leave trails on moving edges.",
          "cn": "Refiner 将基础帧率翻倍并保留声音。原尺寸输出会先按训练尺寸精修，解码后再缩回。运动镜头建议用 896×512 配合训练尺寸输出 1920×1088，重绘噪声先用 220。严格两倍放大时，运动边缘可能有拖影。"
        },
        {
          "en": "Choose Anime v2 under Expert style below duration and frame interpolation. For an 8-step run, try strength 1 and steps 1–4 in Advanced Parameters.",
          "cn": "在时长和补帧下方的「专家风格」中选择「动漫 v2」。以 UniPC 8 步为例，在高级参数中将风格强度设为 1，起止步设为 1～4。"
        }
      ],
      "keyPoint": {
        "en": "12.5 → 25 fps is the trained setting. Sampling at 25 fps costs more; with Refiner it gives experimental 50 fps. Duration follows the frame grid. Model package 67 includes the INT8 Refiner and its one-step LoRA. Individual presets only require them when interpolation is enabled.",
        "cn": "推荐 12.5 → 25 帧/秒。开启基础 25 帧/秒会增加采样开销，再开补帧则输出 50 帧/秒（实验）。实际时长受帧数取整影响。67 号模型包已含 INT8 Refiner 和配套的单步 LoRA。单独使用预置时，仅开启补帧才需要这两个文件。"
      },
      "notes": [
        {
          "en": "For consecutive runs with the same QTIP model, enable Keep expert weights in RAM between runs in Advanced Parameters. This can hold over 100 GB of system RAM. To release it, run MAGI-2 with the option off or restart the Comfy backend.",
          "cn": "大内存电脑连续使用同一 QTIP 模型时，可在高级参数中开启「生成后在内存中保留专家权重」，减少下次读盘。缓存可能占用超过 100 GB 系统内存。关闭后再运行一次 MAGI-2，或重启 Comfy 后端，即可释放。"
        },
        {
          "en": "Download Realism v2, 3D cartoon, Anime v1 or Realism v1 as needed from the magi2-profiles folder in Alissonerdx/MAGI-2-ComfyUI on ModelScope or Hugging Face. Keep the original filenames and place them in style_models\\magi2-profiles under your model root. Refresh the preset catalog and select the style. Custom profiles appear under Local styles.",
          "cn": "写实 v2、3D 卡通、动漫 v1 和写实 v1 可按需下载。打开魔搭或 Hugging Face 上的 Alissonerdx/MAGI-2-ComfyUI 仓库，进入 magi2-profiles 目录。保留 .safetensors 原文件名，放入模型根目录下的 style_models\\magi2-profiles，刷新预置列表后从「专家风格」选择。自制风格在「本地风格」分组。"
        }
      ]
    },
    "Anima-RGBA": {
      "intro": {
        "en": "Generate anime illustrations with a real alpha channel, suitable for transparent character art, stickers and standalone objects. This preset uses the Anima RGBA LoRA and four-channel VAE.",
        "cn": "生成带真实透明通道的动漫插画，适合透明角色图、贴纸和独立物体。预置使用 Anima RGBA LoRA 与四通道 VAE。"
      },
      "inputs": {
        "en": "Enter an English Anima prompt describing the subject. The selected Transparent Background style adds the trigger at run time. No input image, mask or extra component is required.",
        "cn": "填写描述主体的 Anima 英文提示词。默认勾选的“透明背景”风格会在运行时自动加入触发词，无需手动填写。无需上传图片、绘制蒙版或安装额外组件。"
      },
      "steps": [
        {
          "en": "Choose Anima-RGBA. The preset selects Anima and Transparent Background styles, the RGBA LoRA at strength 1.0 and the RGBA VAE automatically. The Anima presets share one download package.",
          "cn": "选择 Anima 透明生图。预置自动勾选 Anima 和“透明背景”风格，默认选择权重 1.0 的 RGBA LoRA 和 RGBA VAE。Anima 系列预置共用一个下载包。"
        },
        {
          "en": "Describe the subject, pose and framing without duplicating the transparency trigger. Example: no humans, strawberry shortcake, fruit, still life.",
          "cn": "描述主体、动作与构图，不必重复填写透明背景触发词。例如：no humans, strawberry shortcake, fruit, still life。"
        },
        {
          "en": "Start with 30 steps, CFG 4.5 and er_sde / simple. Generate and save as PNG or WebP to retain transparency; PNG is the preset default.",
          "cn": "建议从 30 步、CFG 4.5、er_sde / simple 开始。生成后使用 PNG 或 WebP 保存透明度，预置默认输出 PNG。"
        }
      ],
      "keyPoint": {
        "en": "If the background remains opaque, deselect Transparent Background and enter (transparent background:1.3) in the prompt, keeping LoRA strength at 1.0. Raising the LoRA strength can add unwanted semi-transparent debris. Fine hair, glass and smoke may need manual review.",
        "cn": "背景仍不透明时，可取消“透明背景”风格，改在提示词中填写 (transparent background:1.3)，LoRA 权重保持 1.0；提高 LoRA 权重可能产生半透明杂点。细发丝、玻璃和烟雾等细节需要检查。"
      }
    },
    "Anima-Pose": {
      "intro": {
        "en": "Draw an anime character from one illustration in the pose and framing of a second image. Original characters work without training a character LoRA or entering a trigger word.",
        "cn": "用一张插画里的角色，按另一张图的姿势和构图重新绘制。原创角色也可以直接使用，无需训练角色 LoRA 或填写触发词。"
      },
      "inputs": {
        "en": "Upload the face and outfit to “Character Reference Image” and the pose to “Pose Reference Image”. The second image can be an illustration or a pose drawing on white. The output follows its aspect ratio by default.",
        "cn": "在“角色参考图”上传提供长相和衣着的插画，在“姿势参考图”上传提供动作和人物位置的图片。第二张可以用完整插画或白底姿势线稿，成图默认沿用它的宽高比。"
      },
      "steps": [
        {
          "en": "The positive prompt starts empty. To change the expression, setting or light, enter English tags or a short English sentence. You can edit the prefilled negative prompt.",
          "cn": "正向提示词默认留空。想指定表情、场景或光线时，可以填写英文标签或简短的英文句子。反向提示词已预填，也可以修改。"
        }
      ],
      "keyPoint": {
        "en": "If the pose illustration also brings across its body shape or clothing, try a white-background pose drawing with the intended framing. The preset loads AnticPan Role Ref KV v3.1 automatically, leaving LoRA slot 1 available for your own LoRAs.",
        "cn": "如果姿势图里的体型、袜子等细节也跟了过来，可以换成构图相同的白底线稿。预置自动加载 AnticPan Role Ref KV v3.1，LoRA 第 1 槽仍可自己使用。"
      }
    },
    "Anima-Reference": {
      "intro": {
        "en": "Generate a new anime picture guided by 1 to 3 reference images. Character & Style Reference follows appearance and visual style; Character Reference guides appearance while the prompt sets the style; Style Reference takes only the art style so you describe both the new character and the scene in the prompt; Dual-Character Mix Reference uses SnapRef v3 to keep two different character references separate, with an optional style image.",
        "cn": "使用 1 至 3 张参考图生成新的二次元画面。“角色与画风参考”同时参考人物外观和画风；“角色参考”参考人物外观，画风由提示词控制；“画风参考”只提取参考图画风，目标角色与场景均由提示词描述；“双角色混合参考”使用 SnapRef v3 分别混合两个不同角色，第三张图可选并只用于画风。"
      },
      "inputs": {
        "en": "Upload the main reference to \"Upload and canvas(1)\". One image is enough; \"Upload prompt image(2)\" and \"Upload prompt image(3)\" are optional. Outside Dual-Character Mix Reference, character modes use the optional slots for more views or details of the same character (for two different characters, put one joint image or side-by-side collage in \"Upload and canvas(1)\"). In Dual-Character Mix Reference, image (1) is character A, image (2) must be a different character B, and image (3) is an optional style-only reference. In Style Reference mode, upload up to 3 artworks in the same style. No mask is needed.",
        "cn": "在“主体图片(1)”上传主参考图，一张就能使用；“参考图片(2)”和“参考图片(3)”可留空。除“双角色混合参考”外，角色模式的可选图位用于同一角色的其他视角或细节（两个不同角色请将合照或左右拼图放在“主体图片(1)”）；双角色模式下，“主体图片(1)”是角色 A，“参考图片(2)”必须是不同的角色 B，“参考图片(3)”可选且只用于画风；画风模式下可上传最多 3 张同一画风／同画师的参考图。无需绘制蒙版。"
      },
      "steps": [
        {
          "en": "Choose Character & Style Reference, Character Reference, Style Reference, or Dual-Character Mix Reference, then upload 1 to 3 references starting from \"Upload and canvas(1)\".",
          "cn": "选择“角色与画风参考”、“角色参考”、“画风参考”或“双角色混合参考”，从“主体图片(1)”起上传 1 至 3 张参考图。"
        },
        {
          "en": "Describe the target picture. In character modes, describe the scene, pose, expression and lighting; in Dual-Character Mix Reference, also state the subject count, each character's position and their interaction; in Style Reference mode, describe BOTH the desired character appearance and the scene. Use Prompt Tools to prepare English tags and short English sentences.",
          "cn": "在提示词框描述目标画面：角色模式写场景、动作、表情与光线；“双角色混合参考”还要写清人数、两人的位置和互动；“画风参考”模式需同时写目标角色外貌和场景。建议使用“提示工具”整理为英文标签和简短英文句子。"
        },
        {
          "en": "Set the output size, keep the other defaults and click Generate. Check the result's appearance, art style, subject count, pose and expression.",
          "cn": "设置成图尺寸，其他参数保持默认，点击“生成”。检查人物外观、画风、人数、动作与表情是否符合要求。"
        }
      ],
      "keyPoint": {
        "en": "Pose, framing and background are generated again. Reference Fidelity defaults to 1; lower it if the reference constrains the prompt too much. Reference Resolution (512–1024) controls input detail only (1024 ≈ 1 MP); set the output size separately.",
        "cn": "动作、构图和背景会重新生成。“参考保真度”默认 1，参考图过度限制提示词时可适当降低。“参考图分辨率”（512–1024）只影响输入细节（1024 约等于 100 万像素），成图尺寸需单独设置。"
      },
      "notes": [
        {
          "en": "Reference Image 1 Weight, Reference Image 2 Weight and Reference Image 3 Weight control the influence of slots (1)–(3); empty slots are automatically ignored. In Style Reference mode, weights above 1.0 can start pulling in the reference's own character—lower a slot's weight (e.g. 0.35–0.8) if it carries over too much.",
          "cn": "“参考图 1 权重”、“参考图 2 权重”与“参考图 3 权重”分别控制图位 (1)–(3) 的影响，空图位会自动忽略。在“画风参考”模式下，权重高于 1.0 容易带入参考图原本的角色，过强时可适当调低权重（如 0.35–0.8）。"
        },
        {
          "en": "One-character nap example: 1girl, solo, sleeping, closed eyes, lying, on bed, pillow, blanket, bedroom. She is taking an afternoon nap on her side, with her eyes closed and her head resting on a pillow. Soft window light fills the bedroom.",
          "cn": "单人午睡示例：1girl, solo, sleeping, closed eyes, lying, on bed, pillow, blanket, bedroom. She is taking an afternoon nap on her side, with her eyes closed and her head resting on a pillow. Soft window light fills the bedroom."
        },
        {
          "en": "Two-character example: 2girls, sleeping, closed eyes, lying, on bed, pillow, blanket, bedroom. Both characters are taking an afternoon nap side by side, with their eyes closed and their heads resting on separate pillows. Soft window light fills the bedroom. Match the subject-count tags to the characters; remove solo for two people.",
          "cn": "双人示例：2girls, sleeping, closed eyes, lying, on bed, pillow, blanket, bedroom. Both characters are taking an afternoon nap side by side, with their eyes closed and their heads resting on separate pillows. Soft window light fills the bedroom. 按实际角色修改人数与性别标签，双人时删除 solo。"
        },
        {
          "en": "Style Reference example: 1girl, solo, short silver hair, blue eyes, maid, apron, holding tray, smile, cowboy shot, cafe interior. A cheerful silver-haired maid stands inside a cozy cafe holding a serving tray. Warm afternoon light falls across the counter.",
          "cn": "画风参考示例：1girl, solo, short silver hair, blue eyes, maid, apron, holding tray, smile, cowboy shot, cafe interior. A cheerful silver-haired maid stands inside a cozy cafe holding a serving tray. Warm afternoon light falls across the counter."
        },
        {
          "en": "Prompt Tools uses the same local tag lookup as Anima text-to-image. Select relevant results; put unmatched concepts such as time or lighting in short English sentences. In character modes describe hair, eyes or clothes only when requesting a change; in Style Reference mode always describe the character you want.",
          "cn": "提示工具沿用 Anima 文生图的本地标签检索。标签从符合需求的结果中选择；时间和光线等查不到的内容写成简短英文句子。角色模式下只有需要改动时才描述发色、眼色或服装；画风参考模式下请完整描述目标角色。"
        }
      ]
    },
    "MOSS-Reference": {
      "intro": {
        "en": "SnapRef Moss v4 supports one to four reference cards across five themes: Character, Character & Style, Style, Separate Characters, and Character + Style Mix. Use comma-separated English scene tags to describe the new pose, framing, setting and people.",
        "cn": "SnapRef Moss v4 支持 1～4 张参考卡和五种模式：角色、角色与画风、画风、多角色分组、角色与画风混合。用逗号分隔的英文场景标签描述新动作、构图、背景和人物。"
      },
      "inputs": {
        "en": "Use Reference 1–4 and leave unused cards empty. Character cards can be several views of one person, or one different person per card in Separate Characters. In Mix, cards 1–2 are characters and cards 3–4 are styles. Style mode describes the target person in the prompt. No mask is needed; set output size separately.",
        "cn": "使用参考 1～4，未用的卡留空。角色模式下多张卡可表示同一人的不同视角；多角色分组模式下每张角色卡对应一个人物。混合模式中参考 1～2 是角色，参考 3～4 是画风；纯画风模式要在提示词里描述目标人物。无需蒙版，成图尺寸单独设置。"
      },
      "keyPoint": {
        "en": "Reference Set Strength and each card weight default to 1.0. Fidelity defaults to 1.0; lower it to allow larger changes to inherited appearance or clothing. Character & Style and Mix expose independent Character Strength and Style Strength controls, both defaulting to 1.0; try Style Strength around 0.6 for a lighter style touch. The workflow loads the v4 adapter without using a LoRA slot.",
        "cn": "整体参考强度和每张卡的权重默认都是 1.0。保真度默认 1.0，调低后允许更明显地改变继承的外观或服装。角色与画风及混合模式提供独立的“角色强度”和“画风强度”，默认均为 1.0；想把画风影响放轻可先试 0.6。工作流自动加载 v4 适配器，不占 LoRA 槽。"
      },
      "notes": [
        {
          "en": "The default output is 672 × 896. Choose a preset size or enter the width and height in 16-pixel increments.",
          "cn": "默认成图为 672 × 896。可选择预设尺寸，也可按 16 像素步长手动设置宽高。"
        },
        {
          "en": "With the optional matting component available, character cards can be separated from their background; style cards keep the background. Otherwise a character reference background can still influence the result. Check identity, hands, accessories and requested positions after generation.",
          "cn": "可选抠图组件可用时，角色卡会与背景分离，画风卡会保留背景；否则角色参考的背景仍可能影响成图。生成后请检查身份、手部、配饰和人物位置。"
        }
      ]
    },
    "Kandinsky-ImageSR": {
      "intro": {
        "en": "Enlarge one image by 2x or 4x. Both themes use the same model.",
        "cn": "将一张图像放大 2 倍或 4 倍。两个主题使用同一套模型。"
      },
      "inputs": {
        "en": "One source image. No mask or prompt is needed.",
        "cn": "只需原图，无需蒙版或提示词。"
      },
      "keyPoint": {
        "en": "Detail strength defaults to 4. Lower it to stay closer to the source. Check small text, line art, and faces after upscaling.",
        "cn": "细节强度默认 4。调低可让结果更接近原图；放大后注意检查小字、线条和人脸。"
      }
    },
    "Kandinsky-VideoSR": {
      "intro": {
        "en": "Experimental 2x video upscaling. Exports MP4 with the source frame count, nominal frame rate, and audio.",
        "cn": "实验性 2 倍视频放大。输出 MP4，保留源视频的帧数、标称帧率和音轨。"
      },
      "inputs": {
        "en": "One source video. No separate audio or prompt is needed.",
        "cn": "只需源视频，无需单独提供音频或提示词。"
      },
      "keyPoint": {
        "en": "The default window is 121 frames. A shorter window can reduce memory use; check motion at joins. Set a duration limit to try the start of a long video. Variable-frame-rate sources are exported at a constant rate.",
        "cn": "默认每段处理 121 帧。缩短分段可减少内存压力，建议检查各段交界处的动作。长视频可设置时长上限，试处理开头一段。可变帧率源视频会按恒定帧率输出。"
      }
    },
    "Qwen2.1-Edit": {
      "intro": {
        "en": "Upload an image and describe how to edit it, or combine several images using clearly assigned references. Without any image, this preset generates a new image from text.",
        "cn": "上传图片后用文字说明要怎样修改，也可以结合多张参考图进行合成；不上传图片时，才会根据文字生成新图。"
      },
      "inputs": {
        "en": "For editing, put the source in Main Image (1), optionally add reference images, and describe both the changes and what should remain. Paint on the main image to limit a local edit; without a painted mask the ordinary edit path stays available. Text-only generation needs only a prompt.",
        "cn": "编辑时把原图放在“主体图片(1)”，需要时再添加参考图；提示词说明要改什么、保留什么。需要局部修改时在主体图片上绘制遮罩；不画遮罩仍可普通编辑。纯文字生图只需填写提示词。"
      },
      "keyPoint": {
        "en": "Reference Resolution affects the input images seen by the model, not the output dimensions: 1024 keeps the aspect ratio and scales each reference to roughly one million pixels; 0 stays near the original size (rounded to multiples of 32). Set the final width and height separately. Higher values may use more memory and time.",
        "cn": "“参考图分辨率”控制模型读取输入图片的尺寸，不决定成图宽高：1024 表示等比缩放到约 100 万像素，并不是最长边 1024；0 尽量保持原图尺寸，但仍按 32 像素对齐。成图宽高请另设输出尺寸；数值越大可能越占显存、耗时越久。"
      }
    },
    "MiniMax-H3(Region)": {
      "intro": {
        "en": "Rework a selected time range in an existing video. Motion Rebuild regenerates motion and can slow it down; Face Refine improves facial detail; Tile Refine enlarges and redraws individual image regions to improve detail across the frame.",
        "cn": "针对已有视频的指定时间片段进行重建与细节优化。动态重建用于重新生成动作或制作慢动作；面部优化用于改善人脸细节；分区优化将画面分区放大重绘，改善全画面细节。"
      },
      "inputs": {
        "en": "A source video, the start and end times, and a prompt describing the desired result. Optionally add up to 3 appearance reference images; no manually prepared mask is required.",
        "cn": "源视频、处理片段的起止时间，以及描述目标效果的提示词。可选添加最多 3 张外观参考图，无需手动制作蒙版。"
      },
      "keyPoint": {
        "en": "Face Refine and Tile Refine merge the refined regions back at the original video dimensions. Tile enlargement is an intermediate refinement step, not an increase in output resolution. Review identity and consistency between frames after generation.",
        "cn": "面部优化和分区优化均将重绘区域合回原尺寸视频，分区放大不改变成片分辨率。生成后需检查人物外观与前后帧细节是否一致。"
      }
    },
    "MiniMax-H3(Edit)": {
      "intro": {
        "en": "Edit or replace the area selected by a SAM3 temporal mask in an existing video. Define the change in text and optionally provide replacement reference images.",
        "cn": "通过 SAM3 时序蒙版指定已有视频中的区域，进行局部修改或替换。用文字说明改动，也可提供替换参考图。"
      },
      "inputs": {
        "en": "Required: a source video in the SAM3 panel and its mask. Optionally add up to 9 replacement reference images. In the prompt, refer to the filled image slots in order and describe what each picture contributes to the selected target.",
        "cn": "必需：SAM3 面板中的源视频及对应蒙版。可选添加最多 9 张替换参考图。按图位顺序给参考图编号，空位不计；提示词可分别说明每张图提供哪些外观特征。"
      }
    },
    "MiniMax-H3(Remover)": {
      "intro": {
        "en": "Remove the object selected by the SAM3 temporal mask without a replacement reference. Point Mode tracks moving targets, Polygon Mask covers fixed regions, and a prepared mask video can be uploaded directly. H3 uses the source clip and an internal marked copy to reconstruct the selected region while keeping the rest of the video and soundtrack.",
        "cn": "通过 SAM3 时序蒙版消除选中的对象，无需上传替换参考图。Point Mode 用于跟踪移动目标，Polygon Mask 用于固定区域，也可以直接上传已有 mask 视频。H3 使用源视频和内部标注副本重建选区，保留其他画面与原音频。"
      },
      "inputs": {
        "en": "Required: the source video and a SAM3 mask video selecting the object to remove. Use Point Mode for a moving target, Polygon Mask for a fixed region, or upload a prepared mask video. Do not upload a replacement image for this preset.",
        "cn": "必需：源视频和选中待消除对象的 SAM3 蒙版视频。移动目标使用 Point Mode，固定区域使用 Polygon Mask，也可以直接上传已有 mask 视频。此预置不需要上传替换参考图。"
      },
      "keyPoint": {
        "en": "The mask should cover the object through its full movement. Unmasked pixels are restored from the source after sampling, while H3 reconstructs only the selected area. Long clips are processed through H3 context windows and the source audio is retained.",
        "cn": "蒙版应覆盖对象的完整运动过程。采样后会从源视频恢复未选区域，H3 只重建选中的部分；长视频使用 H3 上下文窗口处理，并保留源音频。"
      }
    },
    "MiniMax-H3(Outpaint)": {
      "intro": {
        "en": "Expand a video's canvas beyond its original top, bottom, left or right edges while preserving the original rectangle, motion and soundtrack.",
        "cn": "向视频原画面的上、下、左、右边缘扩展画布，保留原始区域、运动过程和源音频。"
      },
      "inputs": {
        "en": "A source video, expansion percentages for the four edges, and a prompt describing the environment that should appear outside the original frame.",
        "cn": "源视频、四个方向的扩展百分比，以及描述原画面外新增环境的提示词。"
      },
      "keyPoint": {
        "en": "H3 keeps the original interior, timing and audio, blending only along expanded edges. Each segment defaults to 12 steps with er_sde and simple. Progress counts steps across all segments.",
        "cn": "仅在扩展的边缘渐变融合，保留原画面内部、时序和音频。每段默认 12 步，采样器 er_sde，调度器 simple。进度按所有分段的累计步数显示。"
      }
    },
    "MiniMax-H3(Swap-SAM3)": {
      "intro": {
        "en": "Replace the face selected by a SAM3 temporal mask using facial references. Select only the intended face, keeping unrelated people and areas outside the mask.",
        "cn": "用人脸参考图替换 SAM3 时序蒙版选中的脸部。蒙版应仅选择目标脸部，将无关人物和区域留在选区之外。"
      },
      "inputs": {
        "en": "Required: the source video, a mask selecting its target face, and 1 to 9 reference images of the same replacement person. Different views can show complementary facial details. Upload the references separately from the mask. Reference numbering skips empty image slots.",
        "cn": "必需：源视频、选中目标脸部的蒙版，以及同一个替换人物的 1 至 9 张人脸参考图。可以用不同角度提供互补的脸部细节。参考图与蒙版分开上传，参考图编号跳过空位。"
      }
    },
    "Wan-Animate": {
      "intro": {
        "en": "Use a SAM3 video mask and a replacement reference to replace an object, face or person. Choose the matching mode before preparing the target selection.",
        "cn": "结合 SAM3 视频蒙版与替换参考图，进行物体替换、换脸或人物替换。制作目标选区前，选择对应模式。"
      },
      "inputs": {
        "en": "A source video in the SAM3 panel, its target mask, and a replacement reference appropriate to the selected mode.",
        "cn": "SAM3 面板中的源视频、目标蒙版，以及与当前模式匹配的替换参考图。"
      }
    },
    "Wan-Remover": {
      "intro": {
        "en": "Remove the object selected by a SAM3 video mask and reconstruct the vacated area. Select the unwanted content, not the area you want to keep.",
        "cn": "移除 SAM3 视频蒙版选中的对象，并重建被移除的区域。蒙版应选择要消除的内容，不要反过来选中希望保留的区域。"
      },
      "inputs": {
        "en": "The source video and a mask selecting the object to remove. The right Mask Video input is for the mask video, not a replacement image.",
        "cn": "源视频，以及选中待移除对象的蒙版。右侧蒙版视频输入用于 mask 视频，不用于替换参考图。"
      }
    },
    "Wan-SCAIL2-SAM3": {
      "intro": {
        "en": "Replace a character using the manually prepared SAM3-panel mask and a character reference. Use tracking, fixed polygons or a supplied mask video according to the target motion.",
        "cn": "使用 SAM3 面板中手动准备的蒙版和角色参考图替换人物。根据目标运动情况，选择点选跟踪、固定多边形或已有 mask 视频。"
      },
      "inputs": {
        "en": "A source video, its target-character mask, and a character reference image in the reference input.",
        "cn": "源视频、对应目标人物蒙版，以及参考图输入区中的角色参考图。"
      }
    },
    "MiniMax-H3(R2C)": {
      "intro": {
        "en": "Continue an existing video with a new segment of picture and sound. Use it to extend a shot or carry an action forward from the previous ending.",
        "cn": "接着已有视频的结尾生成新的画面和声音，适合延长镜头、继续人物动作或推进下一段情节。续写从前段的结束状态出发。"
      },
      "inputs": {
        "en": "Required: the previous video. Optional: 1-9 images for identity or appearance references. No separate audio input is used in this preset.",
        "cn": "必需：前一段视频。可选：1 至 9 张人物或外观参考图。此预置包不使用单独上传的音频。"
      },
      "keyPoint": {
        "en": "Video Duration is the new segment length. Append Original Video includes the previous clip; turn it off to output only the continuation. Guides start at frame 0 of the new segment and have no Picture number. Use pictures 6–9 in the main view or any four pool images per Director shot.",
        "cn": "“视频时长”是新增片段长度。“拼接原视频”开启时输出前段与续写的合成结果，关闭时只输出续写片段。引导图以新增片段第 0 帧为起点，不占用 Picture 编号。主界面可用图 6–9，导演台每个续接分镜可从素材池任选最多 4 张。"
      },
      "steps": [
        {
          "en": "Upload the previous clip to the source-video input. Add identity images only when additional appearance guidance is needed.",
          "cn": "在视频输入位置上传前一段视频；需要更多外观参考时，再添加人物或物体图片。"
        },
        {
          "en": "Start with Basic mode and the default 5-second duration. Describe only what happens after the existing ending.",
          "cn": "首次使用可选择“基础”模式和默认 5 秒时长，提示词只写视频结束之后发生的动作。"
        },
        {
          "en": "Set whether to append the original video, then generate. Review the join for position, direction of motion and sound continuity.",
          "cn": "设置是否“拼接原视频”后生成，重点检查连接处的人物位置、动作方向和声音是否自然。"
        }
      ],
      "notes": [
        {
          "en": "The duration control allows 0.2-30 seconds of new footage, not the total length including the source.",
          "cn": "时长控件允许新增 0.2 至 30 秒内容，不是包含源视频在内的总时长。"
        },
        {
          "en": "Example: The person keeps walking forward; the camera follows, retaining the existing light and ambience.",
          "cn": "提示词示例：人物继续向前走，镜头跟随，保持原有光线与环境声。"
        }
      ]
    },
    "MiniMax-H3(Loop)": {
      "intro": {
        "en": "Add a continuous return passage from one video's ending to its opening, producing a single repeating cycle.",
        "cn": "为一段视频生成从结尾回到开头的连续过渡，直接输出一个可重复播放的循环。"
      },
      "inputs": {
        "en": "Required: one source video. Optional: up to 9 pictures. The source tail and head anchor the return passage. Slots 6–9 can become timeline Guides. They do not receive Picture numbers or replace either endpoint.",
        "cn": "必需：一段源视频；可选：最多 9 张图片。原片结尾和开头分别作为新过渡的两端。图 6–9 可转为时间轴引导图，不占用 Picture 编号，也不会替换两端的关键帧。"
      },
      "keyPoint": {
        "en": "Loop Extension Duration adds new footage; the final duration is the source plus that extension. Sources below 24 FPS are motion-interpolated to 24 FPS before generation. The source appears once. Picture and sound start from the middle of the source together, keeping the file boundary inside the original continuous footage.",
        "cn": "“循环延续时长”是新增内容长度，成片时长为原视频加延续时长。低于 24 FPS 的原片会在生成前进行运动插帧，统一为 24 FPS。原片只保留一份，画面与声音同步从原片中间开始，让文件首尾对应原片中的连续位置。"
      }
    },
    "MiniMax-H3(Transition)": {
      "intro": {
        "en": "Generate a new audiovisual passage between two videos, moving from the end of the first clip to the start of the second.",
        "cn": "在两段视频之间生成新的画面和声音，让前段结尾逐步过渡到后段开头，适合衔接不同动作或镜头状态。"
      },
      "inputs": {
        "en": "Required: the preceding and following videos. Optional pictures and audio guide the middle. Use pictures 6–9 in the main view or any four pool images per Director transition as Guides. They have no Picture number. The timeline includes both context windows; overlapping Guides preserve both endpoint conditions.",
        "cn": "必需：前段视频和后段视频。可选图片与音频可作为中间过渡内容的参考。主界面可将图 6–9 转为引导图，导演台每个转场可从素材池任选最多 4 张。引导图不占用 Picture 编号。时间轴包含两侧上下文；与端点重叠时，两种条件同时保留。"
      },
      "keyPoint": {
        "en": "Inserted Transition Duration controls the new middle, not the full result. Include Both Source Videos controls whether both originals are retained in the output.",
        "cn": "“插入过渡时长”控制新增的中间片段，不是成片总时长；是否包含两段源视频由对应开关决定。"
      }
    },
    "MiniMax-H3(R2V)": {
      "intro": {
        "en": "Generate video from mixed media references, using the prompt to assign the role of each image, audio track or video.",
        "cn": "结合图片、音频或视频参考生成新视频，适合需要同时参考人物外观、声音和运动内容的创作。提示词应说明各素材分别提供什么信息。"
      },
      "inputs": {
        "en": "Add up to nine pictures. Use as Guide (experimental) is available on pictures 6–9 in the main view. In Director, choose up to four pool images independently for each shot using the switches below the thumbnails. Guides start at 50% with strength 0.80. Only ordinary references receive consecutive <Picture N> labels. Check the labels in your prompt.",
        "cn": "最多上传九张图。主界面图 6–9 可分别“转为引导图”（实验）。导演台每个多模态参考分镜可从素材池任选最多 4 张，在缩略图下方打开“引导图”开关。初始位置为 50%、引导强度为 0.80。只有普通参考图按顺序连续编号为 <Picture N>，转换后请核对提示词里的编号。"
      },
      "keyPoint": {
        "en": "Frame numbers start at 0. Percentages follow the aligned length. Lower Guide strength gives motion and transitions more freedom. The effect is non-linear and strength stays constant throughout sampling. At 0 the card is kept but the image is skipped. At 1 it uses native guidance. Two active image Guides cannot share a frame.",
        "cn": "帧号从 0 开始，百分比随对齐后的视频长度变化。引导强度越低，动作和场景衔接越自由。效果非线性，整次采样强度不变，不随时间衰减。0 保留设置但跳过这张图，1 使用原生引导。两张启用的引导图不能落在同一帧。"
      }
    },
    "GeneralAPIImage": {
      "intro": {
        "en": "Generate or edit images through a configured external image API. Available tasks depend on the chosen provider and model.",
        "cn": "通过已配置的外部图像 API 生成或编辑图片，适合使用在线图像模型。实际可用的编辑能力取决于所选服务商和模型。"
      },
      "inputs": {
        "en": "An image API configuration and a prompt; editing also needs the source and relevant reference images.",
        "cn": "图像 API 配置与提示词；编辑任务还需要原图及相应参考图片。"
      },
      "keyPoint": {
        "en": "Configure the image service before submitting a task. Availability of a chat model does not configure this image API.",
        "cn": "提交任务前需要配置图像服务；已有可用的聊天模型不代表这个图像 API 已经配置完成。"
      }
    },
    "Depth Video": {
      "intro": {
        "en": "Extract a depth-reference video from source footage using Depth Anything V2, for use in other video workflows.",
        "cn": "使用 Depth Anything V2 从源视频提取深度参考视频，供其他视频流程作为结构条件使用；不会按文字指令改写视频内容。"
      },
      "inputs": {
        "en": "The video whose depth structure should be extracted.",
        "cn": "需要提取深度结构的源视频。"
      }
    }
  },
  "notices": {
    "files_missing": {
      "en": "The selected model has missing files.",
      "cn": "当前所选模型缺少文件。"
    },
    "api_missing": {
      "en": "The selected API configuration is incomplete.",
      "cn": "当前所选 API 配置不完整。"
    },
    "vision_missing": {
      "en": "Vision files are missing; image understanding is unavailable.",
      "cn": "缺少视觉模型文件，图像理解暂不可用。"
    },
    "unavailable": {
      "en": "The selected model is not ready. Check its configuration and reported error.",
      "cn": "当前所选模型未就绪，请检查配置及错误提示。"
    }
  },
  "h3TwoPassPresets": [
    "MiniMax-H3(I2V)",
    "MiniMax-H3(R2C)",
    "MiniMax-H3(R2I)",
    "MiniMax-H3(R2V)",
    "MiniMax-H3(T2V)"
  ],
  "h3DurationPresets": [
    "MiniMax-H3(Avatar)",
    "MiniMax-H3(I2V)",
    "MiniMax-H3(Loop)",
    "MiniMax-H3(Motion)",
    "MiniMax-H3(R2C)",
    "MiniMax-H3(R2V)",
    "MiniMax-H3(Swap)",
    "MiniMax-H3(Swap-SAM3)",
    "MiniMax-H3(T2V)",
    "MiniMax-H3(Transition)"
  ],
  "h3DurationLimitPresets": [
    "MiniMax-H3(Swap)",
    "MiniMax-H3(Swap-SAM3)"
  ],
  "h3ShiftPresets": [
    "MiniMax-H3(Avatar)",
    "MiniMax-H3(Edit)",
    "MiniMax-H3(I2V)",
    "MiniMax-H3(Loop)",
    "MiniMax-H3(R2C)",
    "MiniMax-H3(R2V)",
    "MiniMax-H3(Remover)",
    "MiniMax-H3(Swap)",
    "MiniMax-H3(Swap-SAM3)",
    "MiniMax-H3(T2V)",
    "MiniMax-H3(Transition)"
  ],
  "sam3Presets": [
    "MiniMax-H3(Edit)",
    "MiniMax-H3(Swap-SAM3)",
    "Wan-Animate",
    "Wan-Remover",
    "Wan-SCAIL2-SAM3"
  ],
  "presetDefaults": {
    "guide": {
      "intro": {
        "en": "This custom preset has no declared task description. Its name alone does not identify its intended result.",
        "cn": "此自定义预置包尚未声明任务用途，仅凭名称无法判断它会生成或处理什么内容。"
      },
      "inputs": {
        "en": "Input requirements have not been declared; check the preset author instructions and the visible input labels.",
        "cn": "尚未声明素材要求，请查看作者提供的说明及当前输入位置的标注。"
      }
    },
    "steps": [
      {
        "en": "Choose the required mode before adding media. When editing, state both the intended change and what must remain unchanged.",
        "cn": "添加素材前选择需要的模式；编辑任务中，同时说明要修改和要保留的内容。"
      },
      {
        "en": "Use the preset defaults for the first result, then inspect it before adjusting quality, size or duration.",
        "cn": "首次生成保留预置默认参数，查看结果后再调整质量、尺寸或时长。"
      }
    ],
    "missingModels": {
      "en": "If model files are missing, use the model check and the installation guide before generation. The help dialog does not install or load models.",
      "cn": "模型文件缺失时，生成前查看模型检查和安装指引。打开帮助不会安装或加载模型。"
    },
    "labels": {
      "inputs": {
        "en": "Input media",
        "cn": "输入素材"
      },
      "firstUse": {
        "en": "First use",
        "cn": "首次使用"
      },
      "details": {
        "en": "Important details",
        "cn": "使用要点"
      },
      "modes": {
        "en": "Sampling modes",
        "cn": "采样模式"
      },
      "otherTasks": {
        "en": "Other declared tasks",
        "cn": "还支持的任务"
      }
    }
  }
}
/* studio-help-data:end */
    ;
    const { titles, cfgSummary, topics, taskNames, taskGuides, h3DurationNote, h3DurationLimitNote, h3ShiftNote, h3TwoPassControlNote, h3SpecificControlNotes, h3SamplingModes, sam3Summary, presetGuides, notices, presetDefaults } = data;
    const h3TwoPassPresets = new Set(data.h3TwoPassPresets);
    const h3DurationPresets = new Set(data.h3DurationPresets);
    const h3DurationLimitPresets = new Set(data.h3DurationLimitPresets);
    const h3ShiftPresets = new Set(data.h3ShiftPresets);
    const sam3Presets = new Set(data.sam3Presets);
    topics.cfg.intro = cfgSummary;

    function presetUsesSam3(state, preset, data) {
        const hidden = [state?.__scene_disvisible, state?.__engine_disvisible].flatMap(value =>
            Array.isArray(value) ? value : String(value || '').split(',')).map(value => String(value).trim());
        if (['sam3_video_mask_accordion', 'sam3_input_video', 'sam3_mask_video'].some(id => hidden.includes(id))) return false;
        if (sam3Presets.has(preset)) return true;
        const ownsScene = !state?.__scene_theme_preset || state.__scene_theme_preset === preset;
        return /sam3(?!d)/i.test(String(data.theme || ''))
            || (ownsScene && /sam3(?!d)/i.test([state?.__scene_theme, state?.__scene_task_method].filter(Boolean).join(' ')));
    }

    function presetTopic(state) {
        const data = state?.__studio_help?.preset || {};
        const preset = data.preset || state?.__preset || '';
        const tasks = Array.isArray(data.tasks) ? data.tasks : [];
        const knownTasks = tasks.filter(key => Object.hasOwn(taskGuides, key));
        const dedicated = Object.hasOwn(presetGuides, preset) ? presetGuides[preset] : null;
        const sam3 = presetUsesSam3(state, preset, data);
        const guide = dedicated || taskGuides[knownTasks[0]] || presetDefaults.guide;
        const durationNote = h3DurationLimitPresets.has(preset)
            ? h3DurationLimitNote : h3DurationPresets.has(preset) ? h3DurationNote : null;
        const modes = h3TwoPassPresets.has(preset) ? h3SamplingModes : [];
        const steps = guide.steps || presetDefaults.steps;
        const sections = [
            [presetDefaults.labels.inputs, [guide.inputs]],
        ];
        if (modes.length) sections.push([presetDefaults.labels.modes, modes]);
        sections.push([presetDefaults.labels.firstUse, steps]);
        if (sam3) sections.push(...topics.sam3.sections);
        const notes = [...(guide.notes || [])];
        if (guide.keyPoint) notes.unshift(guide.keyPoint);
        if (durationNote) notes.push(durationNote);
        if (h3ShiftPresets.has(preset)) notes.push(h3ShiftNote);
        if (h3TwoPassPresets.has(preset)) notes.push(h3TwoPassControlNote);
        if (Object.hasOwn(h3SpecificControlNotes, preset)) notes.push(h3SpecificControlNotes[preset]);
        notes.push(presetDefaults.missingModels);
        sections.push([presetDefaults.labels.details, notes]);
        if (!dedicated && knownTasks.length > 1) {
            sections.push([presetDefaults.labels.otherTasks, knownTasks.slice(1).map(key => taskGuides[key].intro)]);
        }
        return {
            title: preset || text(titles.preset, state),
            intro: text(guide.intro, state),
            inputs: text(guide.inputs, state),
            keyPoint: [guide.keyPoint, durationNote, sam3 ? sam3Summary : null].filter(Boolean).map(value => text(value, state)).join(' '),
            mode: modes.map(mode => text(mode, state)).join(' '),
            sections,
            links: sam3 ? ['sam3', 'media', 'prompt', 'models'] : ['media', 'prompt', 'setup'],
        };
    }

    function availability(status) {
        if (!status || typeof status !== 'object') return '';
        if (status.reason) return status.reason;
        if (status.state === 'missing' || (status.ready === false && Number(status.missing_count) > 0)) return 'files_missing';
        if (status.vision_status === 'missing') return 'vision_missing';
        if (status.state === 'config_missing' || status.state === 'unconfigured' || (status.state === 'custom' && status.ready === false)) return 'api_missing';
        if (status.ready === false || status.ok === false) return 'unavailable';
        return '';
    }
    const api = { text, titles, topics, cfgSummary, taskNames, taskGuides, presetTopic, availability, notices };
    root.SimpAIStudioHelpContent = api;
    if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
