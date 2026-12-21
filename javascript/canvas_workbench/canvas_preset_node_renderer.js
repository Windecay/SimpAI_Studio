(function () {
    'use strict';

    const resolveSlotNode = (node, slot) => node?.character_card
        ? window.SimpAICanvasWorkbenchConnectionMedia.resolveUploadSource(node, slot) : node;

    function createCanvasPresetNodeRenderer(context) {
        const scope = context || {};
        const sourceObject = (name) => {
            const value = scope[name];
            return value && typeof value === 'object' ? value : {};
        };
        const languageSource = sourceObject('languageSource');
        const utilitySource = sourceObject('utilitySource');
        const projectSource = sourceObject('projectSource');
        const classicSource = sourceObject('classicSource');
        const promptSource = sourceObject('promptSource');
        const uploadSource = sourceObject('uploadSource');
        const portSource = sourceObject('portSource');
        const presetSource = sourceObject('presetSource');
        const renderSource = sourceObject('renderSource');
        const presentationSource = sourceObject('presentationSource');
        const { t, tOption, localizeCanvasLabel } = languageSource;
        const { clamp, escapeHtml, normalizeCanvasColor } = utilitySource;
        const { getProject, getNode } = projectSource;
        const {
            getClassicModes,
            getClassicOutpaintDirs,
            getClassicInpaintMethods,
            getClassicEnhanceUovProcessingOrder,
            getClassicEnhanceUovPromptTypes,
            getClassicIpMaxImages,
            getClassicIpCount,
            getClassicUovMethods, getClassicIpTypes, getClassicInpaintEngines,
            normalizeClassicInpaintMode, getInpaintModeDefaults,
            getClassicEnhanceRegionValues, getClassicEnhanceRegionDefault,
            detectionSlotForRegion, getDetectionConfigLabel, enhanceRegionKey
        } = classicSource;
        const { getPromptTextSourceNode, getNodeTextOutput, canvasAgentPresetPromptDefaults } = promptSource;
        const {
            danbooruAutocompleteAttrs,
            getVisibleClassicUploadSlots, getVisibleUploadSlots, getUploadSlotMediaKind
        } = uploadSource;
        const {
            portHintText, collapsedKeepClass, slotPortTitle, slotPortButtonTitle,
            slotPortHintText, notConnectedText
        } = portSource;
        const {
            getPresetConfigKinds: getPresetConfigKindsFromContext,
            getSlotLabels: getSlotLabelsFromContext,
            getPresetSchema, getPresetTheme, getPresetThemeInfo, presetSpecialViewerUrl,
            presetModelStatusState,
            isStyleTransferPresetNode, isLivePortraitVideoExpressionPresetNode,
            isLtx23MultiGuidePresetNode, isMiniMaxH3PresetNode
        } = presetSource;
        const {
            renderPresetParamControl,
            renderTranslatableTextarea, getTranslationFieldState,
            renderNodeStateBadges, renderRunnableNodeStatusFoot, renderPresetConfigPortRow,
            renderStyleTransferPresetController, renderLivePortraitVideoExpressionPresetController,
            renderLtx23GuidePresetController, renderMiniMaxH3StoryboardPresetController
        } = renderSource;
        const readArrayConfig = (getter) => {
            const value = typeof getter === 'function' ? getter() : [];
            return Array.isArray(value) ? value : [];
        };
        const readNumberConfig = (getter, fallback) => {
            const value = typeof getter === 'function' ? getter() : fallback;
            return Number(value) || fallback;
        };
        const CLASSIC_MODES = readArrayConfig(getClassicModes);
        const CLASSIC_OUTPAINT_DIRS = readArrayConfig(getClassicOutpaintDirs);
        const CLASSIC_INPAINT_METHODS = readArrayConfig(getClassicInpaintMethods);
        const CLASSIC_ENHANCE_UOV_PROCESSING_ORDER = readArrayConfig(getClassicEnhanceUovProcessingOrder);
        const CLASSIC_ENHANCE_UOV_PROMPT_TYPES = readArrayConfig(getClassicEnhanceUovPromptTypes);
        const getPresetConfigKinds = () => {
            const value = typeof getPresetConfigKindsFromContext === 'function' ? getPresetConfigKindsFromContext() : [];
            return Array.isArray(value) ? value : [];
        };
        const getSlotLabels = () => {
            const value = typeof getSlotLabelsFromContext === 'function' ? getSlotLabelsFromContext() : {};
            return value && typeof value === 'object' ? value : {};
        };

        function themeLabel(schema, theme) {
            const label = schema.theme_labels?.[theme] || theme;
            return localizeCanvasLabel(typeof label === 'object'
                ? t(label.en || theme, label.cn || label.zh || label.en || theme)
                : label);
        }

        function renderPresetModelStatusHtml(node) {
            const status = node?.model_status && typeof node.model_status === 'object' ? node.model_status : {};
            const state = typeof presetModelStatusState === 'function'
                ? presetModelStatusState(node)
                : String(status.state || (status.ready ? 'ready' : 'unknown')).toLowerCase();
            const missingCount = Number(status.missing_count ?? 0);
            const countText = Number.isFinite(missingCount) && missingCount > 0 ? ` ${missingCount}` : '';
            const icons = {
                ready: 'fa-circle-check',
                missing: 'fa-triangle-exclamation',
                checking: 'fa-spinner fa-spin',
                queued: 'fa-cloud-arrow-down',
                error: 'fa-circle-xmark',
                unknown: 'fa-circle-question'
            };
            const labels = {
                ready: t('Models ready', '模型已就绪'),
                missing: `${t('Missing', '缺失')}${countText}`,
                checking: t('Checking', '检查中'),
                queued: `${t('Queued', '已排队')}${countText}`,
                error: t('Check failed', '检查失败'),
                unknown: t('Check models', '检查模型')
            };
            const message = status.message || (state === 'unknown' ? t('Model availability has not been checked.', '尚未检查模型可用性。') : '');
            return `<div class="sai-preset-model-row" data-model-state="${escapeHtml(state)}">
  <button type="button" data-node-action="check-models" title="${escapeHtml(t('Check or queue required preset models', '检查或排队下载所需 preset 模型'))}">
    <i class="fa-solid ${icons[state] || icons.unknown}"></i><span>${escapeHtml(labels[state] || labels.unknown)}</span>
  </button>
  <small>${escapeHtml(message)}</small>
</div>`;
        }

        const PARAM_GROUPS = [
            { id: 'prompt', label: 'Prompts', expanded: true },
            { id: 'output', label: 'Output settings', expanded: true },
            { id: 'seed', label: 'Seed settings', expanded: true },
            { id: 'sampling', label: 'Sampling settings', expanded: false },
            { id: 'advanced', label: 'Advanced settings', expanded: false },
            { id: 'other', label: 'Other parameters', expanded: true }
        ];

        function paramGroupId(param) {
            const key = String(param.key || '').toLowerCase();
            if (key === 'negative_prompt') return 'advanced';
            if (isPromptTextParam(key) || /^(prompt|negative_prompt|positive_prompt)$/.test(key)) return 'prompt';
            if (/(^|_)(seed|seed_random|random_seed|image_seed)$/.test(key)) return 'seed';
            if (/(^|_)(width|height|resolution|aspect_ratio|image_number|batch_size|duration|length|fps|frame_rate|frames|num_frames|megapixels|mp)$/.test(key)) return 'output';
            if (/(^|_)(steps|sampler|sampler_name|scheduler|cfg|cfg_scale|guidance|guidance_scale|denoise|denoising_strength)$/.test(key)) return 'sampling';
            if (param.advanced === true || /^(advanced|expert)(_|$)/.test(key)) return 'advanced';
            return 'other';
        }

        function getPresentationParams(node) {
            if (node.type !== 'classic') return getVisiblePresetParams(node);
            return [
                { key: 'prompt', label: 'Prompt', type: 'textarea' },
                { key: 'negative_prompt', label: 'Negative Prompt', type: 'textarea' },
                { key: 'image_number', label: 'Images', type: 'number', min: 1, max: 16, step: 1 },
                { key: 'seed_random', label: 'Random Seed', type: 'checkbox', default: true },
                ...(node.params?.seed_random === false ? [{ key: 'image_seed', label: 'Seed', type: 'number', min: 0, step: 1, default: 0 }] : [])
            ];
        }

        function renderPresetParamGroup(node, id, suppliedParams) {
            const group = PARAM_GROUPS.find(item => item.id === id);
            if (!group) return '';
            const params = (suppliedParams || getPresentationParams(node)).filter(param => paramGroupId(param) === id);
            if (!params.length) return '';
            const saved = node.ui?.param_groups?.[id];
            const expanded = typeof saved === 'boolean' ? saved : group.expanded;
            const keep = id === 'prompt' ? ' sai-collapsed-keep sai-collapsed-prompt-group' : '';
            const body = expanded
                ? params.map(param => renderPresetParamControl(node, param, 'data-node-param')).join('')
                : params.filter(param => isPromptTextParam(param.key)).map(param => `<div class="sai-folded-prompt-port"><button type="button" class="sai-node-handle sai-node-handle-in" data-text-in="${escapeHtml(param.key)}" title="${escapeHtml(localizeCanvasLabel(param.label || param.key))}"></button><span>${escapeHtml(localizeCanvasLabel(param.label || param.key))}</span></div>`).join('');
            return `<section class="sai-node-param-group${keep}" data-param-group="${id}" data-expanded="${expanded}"><button type="button" class="sai-param-group-toggle" data-node-action="toggle-param-group:${id}" aria-expanded="${expanded}"><i class="fa-solid fa-chevron-${expanded ? 'down' : 'right'}" aria-hidden="true"></i><span>${escapeHtml(localizeCanvasLabel(group.label))}</span><small>${params.length}</small></button><div class="sai-param-group-body${id === 'seed' ? ' sai-seed-group-body' : ''}" data-param-group-body>${body}</div></section>`;
        }

        function renderPresetParamGroups(node, suppliedParams) {
            const params = suppliedParams || getPresentationParams(node);
            return PARAM_GROUPS.map(group => renderPresetParamGroup(node, group.id, params)).join('');
        }

        function renderPresetMoreMenu(node, actions) {
            const more = escapeHtml(localizeCanvasLabel('More node actions'));
            return `<details class="sai-node-more"><summary title="${more}" aria-label="${more}"><i class="fa-solid fa-ellipsis" aria-hidden="true"></i></summary><div class="sai-node-more-menu">${actions || ''}<button type="button" data-node-action="check-models"><i class="fa-solid fa-cubes" aria-hidden="true"></i><span>${escapeHtml(localizeCanvasLabel('Check models'))}</span></button><button type="button" data-node-action="delete"><i class="fa-solid fa-trash" aria-hidden="true"></i><span>${escapeHtml(localizeCanvasLabel('Delete'))}</span></button></div></details>`;
        }

        function renderPresetMenuAction(action, icon, text) {
            return `<button type="button" data-node-action="${action}" title="${escapeHtml(text)}"><i class="fa-solid fa-${icon}" aria-hidden="true"></i><span>${escapeHtml(text)}</span></button>`;
        }

        function renderPresetRunButton(disabled) {
            const run = escapeHtml(localizeCanvasLabel('Run'));
            return `<button type="button" class="sai-node-primary sai-preset-primary-run" data-preset-primary-run data-node-action="run" title="${run}" aria-label="${run}" ${disabled || ''}><i class="fa-solid fa-play" aria-hidden="true"></i></button>`;
        }

        function getSlotOrderHint(slotKey, node) {
            if (getUploadSlotMediaKind(slotKey) === 'video') return 'video';
            if (getUploadSlotMediaKind(slotKey) === 'audio') return 'audio';
            const visible = node?.type === 'classic' ? getVisibleClassicUploadSlots(node) : getVisibleUploadSlots(node);
            const imageSlots = visible.filter(slot => getUploadSlotMediaKind(slot.key) !== 'video' && getUploadSlotMediaKind(slot.key) !== 'audio');
            const idx = imageSlots.findIndex(slot => slot.key === slotKey);
            return idx >= 0 ? `#${idx + 1}` : '';
        }

        function getPresetSpecialControllerKind(node) {
            if (!node || node.type !== 'preset') return '';
            const parts = [
                node.preset?.name,
                node.preset?.display_name,
                node.title,
                node.runtime?.scene_theme,
                node.runtime?.task_method
            ].map(value => String(value || '').toLowerCase());
            const compact = parts.join('|').replace(/[^a-z0-9]+/g, '');
            if (compact.includes('qwenmultiangle') || compact.includes('qwenmultianglecn')) return 'qwen-multiangle';
            if (compact.includes('flux2anglelight') || compact.includes('flux2anglelightcn') || compact.includes('fluxanglelight')) return 'flux-anglelight';
            return '';
        }

        function normalizePresetSpecialState(kind, state) {
            const source = state && typeof state === 'object' ? state : {};
            const horizontal = Math.round((((Number(source.horizontal ?? source.azimuth ?? 0) % 360) + 360) % 360));
            const vertical = Math.round(clamp(Number(source.vertical ?? source.elevation ?? 0) || 0, -90, 90));
            const zoom = Math.round(clamp(Number(source.zoom ?? source.distance ?? 5) || 5, 0, 10) * 10) / 10;
            return {
                kind,
                horizontal,
                vertical,
                zoom,
                lightColor: normalizeCanvasColor(source.lightColor || source.light_color || '#FFFFFF', '#FFFFFF').toUpperCase(),
                cameraView: !!source.cameraView,
                updated_at: source.updated_at || ''
            };
        }

        function parseQwenMultiangleStateFromPrompt(value) {
            const text = String(value || '');
            const match = text.match(/\{[^{}]*"horizontal"[^{}]*\}\s*$/);
            if (!match) return null;
            try {
                const parsed = JSON.parse(match[0]);
                return normalizePresetSpecialState('qwen-multiangle', parsed);
            } catch (err) {
                return null;
            }
        }

        function parseFluxAnglelightStateFromPrompt(value) {
            const text = String(value || '');
            const colorMatch = text.match(/#[0-9a-f]{6}\b/i);
            return normalizePresetSpecialState('flux-anglelight', {
                horizontal: text.includes('from the right') ? 90 : (text.includes('from the left') ? 270 : (text.includes('from behind') ? 180 : 0)),
                vertical: text.includes('overhead') ? 75 : (text.includes('high-angle') ? 45 : (text.includes('below') || text.includes('uplighting') ? -45 : 0)),
                zoom: text.includes('intense') ? 8 : (text.includes('soft') ? 2 : 5),
                lightColor: colorMatch ? colorMatch[0] : '#FFFFFF'
            });
        }

        function presetSpecialControllerState(node, kind) {
            const controllerKind = kind || getPresetSpecialControllerKind(node);
            const stored = node?.special_ui && node.special_ui.kind === controllerKind ? node.special_ui : null;
            if (stored) return normalizePresetSpecialState(controllerKind, stored);
            const prompt2 = node?.params?.scene_additional_prompt_2;
            if (controllerKind === 'qwen-multiangle') return parseQwenMultiangleStateFromPrompt(prompt2) || normalizePresetSpecialState(controllerKind, {});
            if (controllerKind === 'flux-anglelight') return parseFluxAnglelightStateFromPrompt(prompt2) || normalizePresetSpecialState(controllerKind, {});
            return normalizePresetSpecialState(controllerKind, {});
        }

        function qwenMultianglePromptFromState(state) {
            const hAngle = (((Number(state.horizontal || 0) % 360) + 360) % 360);
            let hDirection = 'front view';
            if (hAngle < 22.5 || hAngle >= 337.5) hDirection = 'front view';
            else if (hAngle < 67.5) hDirection = 'front-right quarter view';
            else if (hAngle < 112.5) hDirection = 'right side view';
            else if (hAngle < 157.5) hDirection = 'back-right quarter view';
            else if (hAngle < 202.5) hDirection = 'back view';
            else if (hAngle < 247.5) hDirection = 'back-left quarter view';
            else if (hAngle < 292.5) hDirection = 'left side view';
            else hDirection = 'front-left quarter view';

            const v = Number(state.vertical || 0);
            let vDirection = 'eye-level shot';
            if (v < -60) vDirection = "worm's-eye view camera positioned directly underneath looking straight up,";
            else if (v < -30) vDirection = 'extreme low-angle shot';
            else if (v < -15) vDirection = 'low-angle shot';
            else if (v < 15) vDirection = 'eye-level shot';
            else if (v < 45) vDirection = 'elevated shot';
            else if (v < 75) vDirection = 'high-angle shot';
            else vDirection = "bird's-eye view";

            const zoom = Number(state.zoom || 5);
            const distance = zoom < 2 ? 'wide shot' : (zoom < 6 ? 'medium shot' : 'close-up');
            return `<sks> ${hDirection} ${vDirection} ${distance}`;
        }

        function fluxAnglelightPromptFromState(state) {
            const az = (((Number(state.horizontal || 0) % 360) + 360) % 360);
            let posDesc = 'light source in front';
            if (az >= 337.5 || az < 22.5) posDesc = 'light source in front';
            else if (az < 67.5) posDesc = 'light source from the front-right';
            else if (az < 112.5) posDesc = 'light source from the right';
            else if (az < 157.5) posDesc = 'light source from the back-right';
            else if (az < 202.5) posDesc = 'light source from behind';
            else if (az < 247.5) posDesc = 'light source from the back-left';
            else if (az < 292.5) posDesc = 'light source from the left';
            else posDesc = 'light source from the front-left';

            const e = Number(state.vertical || 0);
            let elevDesc = 'horizontal level light source';
            if (e >= -90 && e < -30) elevDesc = 'uplighting, light source positioned below the character, light shining upwards';
            else if (e >= -30 && e < -10) elevDesc = 'low-angle light source from below, upward illumination';
            else if (e >= -10 && e < 20) elevDesc = 'horizontal level light source';
            else if (e >= 20 && e < 60) elevDesc = 'high-angle light source';
            else elevDesc = 'overhead top-down light source';

            const intensity = Number(state.zoom || 5);
            const intDesc = intensity < 3 ? 'soft' : (intensity < 7 ? 'bright' : 'intense');
            const color = normalizeCanvasColor(state.lightColor || '#FFFFFF', '#FFFFFF').toUpperCase();
            return `SCENE LOCK, FIXED VIEWPOINT, maintaining character consistency and pose. RELIGHTING ONLY: ${posDesc}, ${elevDesc}, ${intDesc} colored light (${color}), cinematic relighting`;
        }

        function presetSpecialPromptFromState(kind, state) {
            const normalized = normalizePresetSpecialState(kind, state);
            if (kind === 'qwen-multiangle') {
                return `${qwenMultianglePromptFromState(normalized)},${JSON.stringify({
                    horizontal: normalized.horizontal,
                    vertical: normalized.vertical,
                    zoom: normalized.zoom
                })}`;
            }
            if (kind === 'flux-anglelight') return fluxAnglelightPromptFromState(normalized);
            return '';
        }

        function renderPresetSpecialController(node) {
            const kind = getPresetSpecialControllerKind(node);
            if (!kind) return '';
            const state = presetSpecialControllerState(node, kind);
            const isFlux = kind === 'flux-anglelight';
            const prompt = presetSpecialPromptFromState(kind, state);
            const label = isFlux ? t('Angle Light', '角度打光') : t('Multi Angle', '多视角');
            return `
<div class="sai-preset-special-controller" data-preset-special-controller="${escapeHtml(kind)}">
  <div class="sai-preset-special-head">
    <span><i class="fa-solid ${isFlux ? 'fa-lightbulb' : 'fa-camera'}"></i>${escapeHtml(label)}</span>
    <b data-preset-special-values>${escapeHtml(`${state.horizontal}° / ${state.vertical}° / ${state.zoom.toFixed(1)}${isFlux ? ` / ${state.lightColor}` : ''}`)}</b>
  </div>
  <iframe data-preset-special-viewer="${escapeHtml(kind)}" src="${escapeHtml(presetSpecialViewerUrl(kind))}" title="${escapeHtml(label)}" loading="lazy"></iframe>
  <code data-preset-special-prompt>${escapeHtml(prompt)}</code>
</div>`;
        }

        function filterVisiblePresetParamsForSpecial(node, params) {
            const kind = getPresetSpecialControllerKind(node);
            if (!kind) return params;
            return params.filter(param => param && param.key !== 'scene_additional_prompt_2');
        }

        function getVisiblePresetParams(node) {
            const schema = getPresetSchema(node);
            const themeHidden = new Set([...(schema.disvisible || []), ...(getPresetThemeInfo(node)?.disvisible || [])]);
            const prepend = [
                { key: 'prompt', label: t('Positive Prompt', '正向提示词'), type: 'textarea', default: '' },
                { key: 'negative_prompt', label: t('Negative Prompt', '负向提示词'), type: 'textarea', default: '' }
            ];
            const seedParams = [
                { key: 'seed_random', label: 'Random Seed', type: 'checkbox', default: true },
                { key: 'image_seed', label: 'Seed', type: 'number', min: 0, max: 1125899906842623, step: 1, default: 0 }
            ];
            if (Array.isArray(schema.params) && schema.params.length) {
                const params = schema.params.filter(param => param && param.visible !== false && param.key && !themeHidden.has(param.key) && !isResolutionOwnedPresetParam(param.key));
                const keys = new Set(params.map(item => item.key));
                return filterVisiblePresetParamsForSpecial(node, [...prepend.filter(item => !keys.has(item.key)), ...seedParams.filter(item => !keys.has(item.key)), ...params]
                    .filter(param => !themeHidden.has(param.key) && shouldShowPresetParam(node, param)));
            }
            return filterVisiblePresetParamsForSpecial(node, [
                ...prepend,
                ...seedParams,
                { key: 'scene_additional_prompt', label: 'Prompt', type: 'textarea', default: '' }
            ].filter(param => !themeHidden.has(param.key) && shouldShowPresetParam(node, param)));
        }

        function shouldShowPresetParam(node, param) {
            if (!param?.key) return false;
            if (param.key !== 'image_seed') return true;
            const randomValue = presetParamValue(node, { key: 'seed_random', default: true });
            return randomValue === false || randomValue === 'false' || randomValue === 0 || randomValue === '0';
        }

        function isResolutionOwnedPresetParam(key) {
            return ['aspect_ratio', 'scene_aspect_ratio', 'aspect_ratios_selection'].includes(String(key || ''));
        }

        function promptTextSourceValue(source) {
            if (!source) return '';
            return typeof getNodeTextOutput === 'function'
                ? String(getNodeTextOutput(source) || '')
                : String(source.text?.value || '');
        }

        function presetParamValue(node, param) {
            if (!node || !param?.key) return param?.default ?? '';
            if (isPromptTextParam(param?.key)) {
                const source = getPromptTextSourceNode(node, param.key);
                if (source) return promptTextSourceValue(source);
            }
            const params = node.params || {};
            if (Object.prototype.hasOwnProperty.call(params, param.key)) {
                const value = params[param.key];
                if (!isPromptTextParam(param.key) || String(value || '').trim()) return value;
            }
            if (isPromptTextParam(param.key)) {
                const defaults = canvasAgentPresetPromptDefaults(node);
                if (param.key === 'prompt' && defaults.prompt) return defaults.prompt;
                if (param.key === 'negative_prompt' && defaults.negative_prompt) return defaults.negative_prompt;
            }
            const themeInfo = getPresetThemeInfo(node);
            if (themeInfo.defaults && Object.prototype.hasOwnProperty.call(themeInfo.defaults, param.key)) {
                return themeInfo.defaults[param.key];
            }
            return param.default ?? '';
        }

        function isPromptTextParam(key) {
            return key === 'prompt' || key === 'negative_prompt';
        }

        function renderClassicInspector(node) {
            const modes = CLASSIC_MODES || [];
            const mode = node.classic_mode || 't2i';
            const modeInfo = modes.find(m => m.key === mode) || modes[0] || { label: 'T2I', icon: '✏️' };
            const params = node.params || {};
            const taskMethod = node.runtime?.task_method || '';
            const imageNumber = clamp(Number(params.image_number ?? 1), 1, 16);
            const R_UOV = getClassicUovMethods(node);
            const R_INPAINT = CLASSIC_INPAINT_METHODS || [];
            const R_OUTPAINT = CLASSIC_OUTPAINT_DIRS || [];
            const R_IP_TYPES = getClassicIpTypes(node);
            const ipCount = getClassicIpCount(node);
            let modeSpecific = '';
            if (mode === 'ip') {
                modeSpecific = `<h3>${escapeHtml(t('Image Prompt Settings', '图像提示设置'))}</h3>
    ${getClassicIpMaxImages(node) > 1 ? `<label class="sai-node-field sai-node-range"><span>${escapeHtml(t('IP Images', 'IP 图像'))}</span><div class="sai-range-pair"><input data-classic-param="ip_count" type="range" min="1" max="${getClassicIpMaxImages(node)}" step="1" value="${escapeHtml(ipCount)}"><input data-classic-param="ip_count" type="number" min="1" max="${getClassicIpMaxImages(node)}" step="1" value="${escapeHtml(ipCount)}"></div></label>` : ''}
    ${Array.from({ length: ipCount }, (_, i) => { const ipStopInsp = params[`ip_stop_${i}`] ?? 0.5; const ipWeightInsp = params[`ip_weight_${i}`] ?? 1.0; return `<div class="sai-inspector-grid2">
      <label><span>${escapeHtml(t('Type', '类型'))} ${i + 1}</span><select data-classic-ip-type="${i}">${R_IP_TYPES.map(t => `<option value="${escapeHtml(t)}" ${t === (params[`ip_type_${i}`] || R_IP_TYPES[0]) ? 'selected' : ''}>${escapeHtml(tOption(t))}</option>`).join('')}</select></label>
      <label class="sai-node-range"><span>${escapeHtml(t('Stop', '停止'))} ${i + 1}</span><div class="sai-range-pair"><input data-classic-ip-stop="${i}" type="range" min="0" max="1" step="0.05" value="${escapeHtml(ipStopInsp)}"><input data-classic-ip-stop="${i}" type="number" min="0" max="1" step="0.05" value="${escapeHtml(ipStopInsp)}"></div></label>
      <label class="sai-node-range"><span>${escapeHtml(t('Weight', '权重'))} ${i + 1}</span><div class="sai-range-pair"><input data-classic-ip-weight="${i}" type="range" min="0" max="2" step="0.05" value="${escapeHtml(ipWeightInsp)}"><input data-classic-ip-weight="${i}" type="number" min="0" max="2" step="0.05" value="${escapeHtml(ipWeightInsp)}"></div></label>
    </div>`; }).join('')}`;
            } else if (mode === 'uov') {
                modeSpecific = `<h3>${escapeHtml(t('Upscale / Vary', '放大 / 变化'))}</h3>
    <label><span>${escapeHtml(t('Method', '方法'))}</span><select data-node-param="uov_method">${R_UOV.map(m => `<option value="${escapeHtml(m)}" ${m === (params.uov_method || 'Upscale (1.5x)') ? 'selected' : ''}>${escapeHtml(tOption(m))}</option>`).join('')}</select></label>`;
                const uovMethodInsp = params.uov_method || 'Upscale (1.5x)';
                if (uovMethodInsp.includes('Vary') || (uovMethodInsp.includes('Upscale') && !uovMethodInsp.includes('Fast'))) {
                    const denoiseVal = params.uov_denoise_strength ?? (uovMethodInsp.includes('Strong') ? 0.85 : uovMethodInsp.includes('Vary') ? 0.5 : 0.2);
                    modeSpecific += `\n<label class="sai-node-range"><span>${escapeHtml(t('Denoise', '重绘幅度'))}</span><div class="sai-range-pair"><input data-inspector-param="uov_denoise_strength" type="range" min="0" max="1" step="0.05" value="${escapeHtml(denoiseVal)}"><input data-inspector-param="uov_denoise_strength" type="number" min="0" max="1" step="0.05" value="${escapeHtml(denoiseVal)}"></div></label>`;
                }
            } else if (mode === 'inpaint') {
                const R_ENGINES = getClassicInpaintEngines(node);
                const normalizedInpaintMode = normalizeClassicInpaintMode(params.inpaint_mode || R_INPAINT[0]);
                const imDefaults = getInpaintModeDefaults(normalizedInpaintMode, node);
                const curEngine = params.inpaint_engine ?? imDefaults.engine;
                const curDenoise = params.inpaint_denoising_strength ?? imDefaults.denoise;
                const curRespective = params.inpaint_respective_field ?? imDefaults.respective;
                const curDisableLatent = params.inpaint_disable_initial_latent ?? imDefaults.disableLatent;
                const curInvertMask = params.invert_mask ?? false;
                const curAdditionalPrompt = params.inpaint_additional_prompt ?? '';
                modeSpecific = `<h3>${escapeHtml(t('Inpaint / Outpaint', '局部重绘 / 扩图'))}</h3>
    <label><span>${escapeHtml(t('Method', '方法'))}</span><select data-inspector-param="inpaint_mode">${R_INPAINT.map(m => `<option value="${escapeHtml(m)}" ${m === normalizedInpaintMode ? 'selected' : ''}>${escapeHtml(tOption(m))}</option>`).join('')}</select></label>
    <label><span>${escapeHtml(t('Inpaint Engine', '重绘引擎'))}</span><select data-inspector-param="inpaint_engine">${R_ENGINES.map(e => `<option value="${escapeHtml(e)}" ${e === curEngine ? 'selected' : ''}>${escapeHtml(e)}</option>`).join('')}</select></label>
    <label class="sai-node-range"><span>${escapeHtml(t('Denoise', '重绘幅度'))}</span><div class="sai-range-pair"><input data-inspector-param="inpaint_denoising_strength" type="range" min="0" max="1" step="0.05" value="${escapeHtml(curDenoise)}"><input data-inspector-param="inpaint_denoising_strength" type="number" min="0" max="1" step="0.05" value="${escapeHtml(curDenoise)}"></div></label>
    <label class="sai-node-range"><span>${escapeHtml(t('Respective Field', '作用范围'))}</span><div class="sai-range-pair"><input data-inspector-param="inpaint_respective_field" type="range" min="0" max="1" step="0.05" value="${escapeHtml(curRespective)}"><input data-inspector-param="inpaint_respective_field" type="number" min="0" max="1" step="0.05" value="${escapeHtml(curRespective)}"></div></label>
    <label class="sai-node-check"><input data-inspector-param="inpaint_disable_initial_latent" type="checkbox" ${curDisableLatent ? 'checked' : ''}><span>${escapeHtml(t('Disable Initial Latent', '禁用初始潜空间'))}</span></label>
    <label class="sai-node-check"><input data-inspector-param="invert_mask" type="checkbox" ${curInvertMask ? 'checked' : ''}><span>${escapeHtml(t('Invert Mask', '反转遮罩'))}</span></label>
    ${imDefaults.showOutpaint ? `<h3>${escapeHtml(t('Outpaint', '扩图'))}</h3>
    ${R_OUTPAINT.map(d => { const isChecked = (() => { if (Array.isArray(params.outpaint_selections) && params.outpaint_selections.includes(d)) return true; return !!params[`outpaint_${d.toLowerCase()}`]; })(); return `<label class="sai-node-check"><input data-inspector-param="outpaint_${d.toLowerCase()}" type="checkbox" ${isChecked ? 'checked' : ''}><span>${escapeHtml(d)}</span></label>`; }).join('')}` : ''}
    ${imDefaults.showAdditionalPrompt ? `<label><span>${escapeHtml(t('Additional Prompt', '附加提示词'))}</span><textarea data-inspector-param="inpaint_additional_prompt" rows="2"${danbooruAutocompleteAttrs('inpaint_additional_prompt')} placeholder="${escapeHtml(t('Additional prompt...', '附加提示词...'))}">${escapeHtml(curAdditionalPrompt)}</textarea></label>` : ''}`;
            } else if (mode === 'enhance') {
                const enhanceUovMethod = params.enhance_uov_method || 'Disabled';
                const enhanceStrength = params.enhance_uov_strength ?? 0.5;
                const enhanceOrder = params.enhance_uov_processing_order || 'Before First Enhancement';
                const enhancePromptType = params.enhance_uov_prompt_type || 'Original Prompts';
                const orderChoices = CLASSIC_ENHANCE_UOV_PROCESSING_ORDER || ['Before First Enhancement', 'After Last Enhancement'];
                const promptTypeChoices = CLASSIC_ENHANCE_UOV_PROMPT_TYPES || ['Original Prompts', 'Last Filled Enhancement Prompts'];
                modeSpecific = `<h3>${escapeHtml(t('Enhance', '增强'))}</h3>
    <label><span>${escapeHtml(t('Upscale / Variation', '放大 / 变化'))}</span><select data-inspector-param="enhance_uov_method">${R_UOV.map(m => `<option value="${escapeHtml(m)}" ${m === enhanceUovMethod ? 'selected' : ''}>${escapeHtml(tOption(m))}</option>`).join('')}</select></label>
    ${enhanceUovMethod !== 'Disabled' ? `<label class="sai-node-range"><span>${escapeHtml(t('Denoise', '重绘幅度'))}</span><div class="sai-range-pair"><input data-inspector-param="enhance_uov_strength" type="range" min="0" max="1" step="0.05" value="${escapeHtml(enhanceStrength)}"><input data-inspector-param="enhance_uov_strength" type="number" min="0" max="1" step="0.05" value="${escapeHtml(enhanceStrength)}"></div></label>
    <label><span>${escapeHtml(t('Order', '顺序'))}</span><select data-inspector-param="enhance_uov_processing_order">${orderChoices.map(item => `<option value="${escapeHtml(item)}" ${item === enhanceOrder ? 'selected' : ''}>${escapeHtml(tOption(item))}</option>`).join('')}</select></label>
    ${enhanceOrder === 'After Last Enhancement' ? `<label><span>${escapeHtml(t('Upscale Prompt', '放大提示词'))}</span><select data-inspector-param="enhance_uov_prompt_type">${promptTypeChoices.map(item => `<option value="${escapeHtml(item)}" ${item === enhancePromptType ? 'selected' : ''}>${escapeHtml(tOption(item))}</option>`).join('')}</select></label>` : ''}` : ''}
    <h3>${escapeHtml(t('Regions', '区域'))}</h3>
    ${[0, 1, 2].map((index) => {
                    const region = getClassicEnhanceRegionValues(node, index);
                    const preset = getClassicEnhanceRegionDefault(index);
                    const prefix = enhanceRegionKey(index);
                    return `<label class="sai-node-check"><input data-inspector-param="${escapeHtml(enhanceRegionKey(index))}_enabled" type="checkbox" ${region.enabled ? 'checked' : ''}><span>${escapeHtml(t('Region', '区域'))} #${index + 1} ${escapeHtml(preset.label || '')} / ${escapeHtml(region.dino_prompt || preset.prompt || '')}</span></label>
    <label class="sai-node-range"><span>${escapeHtml(t('Region', '区域'))} #${index + 1} ${escapeHtml(t('Denoise', '重绘幅度'))}</span><div class="sai-range-pair"><input data-inspector-param="${escapeHtml(prefix)}_inpaint_strength" type="range" min="0" max="1" step="0.05" value="${escapeHtml(region.inpaint_strength ?? 0.5)}"><input data-inspector-param="${escapeHtml(prefix)}_inpaint_strength" type="number" min="0" max="1" step="0.05" value="${escapeHtml(region.inpaint_strength ?? 0.5)}"></div></label>
    <label class="sai-node-range"><span>${escapeHtml(t('Region', '区域'))} #${index + 1} ${escapeHtml(t('Field', '作用范围'))}</span><div class="sai-range-pair"><input data-inspector-param="${escapeHtml(prefix)}_inpaint_respective_field" type="range" min="0" max="1" step="0.05" value="${escapeHtml(region.inpaint_respective_field ?? 0.2)}"><input data-inspector-param="${escapeHtml(prefix)}_inpaint_respective_field" type="number" min="0" max="1" step="0.05" value="${escapeHtml(region.inpaint_respective_field ?? 0.2)}"></div></label>
    <button type="button" class="sai-inline-config-btn" data-inspector-action="detection-config-${index}"><i class="fa-solid fa-crosshairs"></i><span>${escapeHtml(getDetectionConfigLabel(index))}</span></button>`;
                }).join('')}`;
            }
            return `
    <div class="sai-inspector-section">
      <h3>${escapeHtml(t('Classic Preset Node', 'Classic Preset 节点'))}</h3>
      <label>${escapeHtml(t('Title', '标题'))}<input data-inspector-node-field="title" value="${escapeHtml(node.title || '')}"></label>
      <div class="sai-inspector-kv"><span>Preset</span><b>${escapeHtml(node.preset?.name || '')}</b></div>
      <div class="sai-inspector-kv"><span>Backend</span><b>${escapeHtml(node.runtime?.backend_engine || '')}</b></div>
      <div class="sai-inspector-kv"><span>${escapeHtml(t('Task Method', '任务方式'))}</span><b>${escapeHtml(taskMethod)}</b></div>
      ${renderPresetModelStatusHtml(node)}
      <button type="button" class="sai-inline-config-btn" data-inspector-action="check-models"><i class="fa-solid fa-cloud-arrow-down"></i><span>${escapeHtml(t('Check/download models', '检查/下载模型'))}</span></button>
      <label><span>${escapeHtml(t('Mode', '模式'))}</span><select data-classic-mode>${modes.map(m => `<option value="${escapeHtml(m.key)}" ${m.key === mode ? 'selected' : ''}>${escapeHtml(m.icon)} ${escapeHtml(m.label)}</option>`).join('')}</select></label>
    </div>
    <div class="sai-inspector-section">${modeSpecific}</div>
    <div class="sai-inspector-section">
      <h3>${escapeHtml(t('Parameters', '参数'))}</h3>
      ${['prompt', 'negative_prompt'].map(key => {
          const label = key === 'negative_prompt' ? t('Negative Prompt', '负向提示词') : t('Prompt', '提示词');
          const src = getPromptTextSourceNode(node, key);
          const val = presetParamValue(node, { key });
          const dis = src ? 'disabled' : '';
          const srcLabel = src ? `<small>${escapeHtml(t('from {source}', '来自 {source}').replace('{source}', src.title || src.id))}</small>` : '';
          return `<label><span>${label}${srcLabel}</span>${renderTranslatableTextarea(`data-inspector-param="${key}" rows="3" ${dis}`, val || '', { target: 'node-param', key, disabled: !!dis, tagCart: !dis, wildcardInsert: !dis, danbooruAutocomplete: true, autocompleteRole: key, state: getTranslationFieldState(node, 'node-param', key, val || '') })}</label>`;
      }).join('')}
      <label class="sai-node-check"><input data-inspector-param="seed_random" type="checkbox" ${params.seed_random !== false ? 'checked' : ''}><span>${escapeHtml(t('Random Seed', '随机种子'))}</span></label>
      ${params.seed_random === false ? `<label>${escapeHtml(t('Seed', '种子'))}<input data-inspector-param="image_seed" type="number" step="1" value="${escapeHtml(params.image_seed ?? 0)}"></label>` : ''}
      <label class="sai-node-range"><span>${escapeHtml(t('Images', '图片数'))}</span><div class="sai-range-pair"><input data-inspector-param="image_number" type="range" min="1" max="16" step="1" value="${escapeHtml(imageNumber)}"><input data-inspector-param="image_number" type="number" min="1" max="16" step="1" value="${escapeHtml(imageNumber)}"></div></label>
    </div>
    <div class="sai-inspector-section">
      <h3>${escapeHtml(t('Models / Styles / Resolution / Advanced Config', '模型 / 风格 / 分辨率 / 高级配置'))}</h3>
      <button type="button" class="sai-inline-config-btn" data-inspector-action="models-config"><i class="fa-solid fa-cubes"></i><span>${escapeHtml(t('Models Config', '模型配置'))}</span></button>
      <button type="button" class="sai-inline-config-btn" data-inspector-action="styles-config"><i class="fa-solid fa-palette"></i><span>${escapeHtml(t('Styles Config', '风格配置'))}</span></button>
      <button type="button" class="sai-inline-config-btn" data-inspector-action="resolution-config"><i class="fa-solid fa-ruler-combined"></i><span>${escapeHtml(t('Resolution Config', '分辨率配置'))}</span></button>
      <button type="button" class="sai-inline-config-btn" data-inspector-action="advanced-config"><i class="fa-solid fa-sliders"></i><span>${escapeHtml(t('Advanced Config', '高级配置'))}</span></button>
    </div>
    <div class="sai-inspector-actions">
      <button type="button" data-inspector-action="run"><i class="fa-solid fa-play"></i><span>${escapeHtml(t('Run', '运行'))}</span></button>
      <button type="button" data-inspector-action="duplicate"><i class="fa-solid fa-copy"></i><span>${escapeHtml(t('Duplicate', '复制'))}</span></button>
      <button type="button" data-inspector-action="delete" class="danger"><i class="fa-solid fa-trash"></i><span>${escapeHtml(t('Delete', '删除'))}</span></button>
    </div>`;
        }

        function renderPresetInspector(node) {
            const schema = getPresetSchema(node);
            const themes = Array.isArray(schema.themes) ? schema.themes : [];
            const theme = getPresetTheme(node);
            const params = getVisiblePresetParams(node);
            const uploadSlots = getVisibleUploadSlots(node);
            const taskMethod = getPresetThemeInfo(node).task_method || node.runtime?.task_method || '';
            return `
    <div class="sai-inspector-section">
      <h3>${escapeHtml(t('Preset Node', '预设节点'))}</h3>
      <label>${escapeHtml(t('Title', '标题'))}<input data-inspector-node-field="title" value="${escapeHtml(node.title || '')}"></label>
      <div class="sai-inspector-kv"><span>${escapeHtml(t('Preset', '预设'))}</span><b>${escapeHtml(node.preset?.name || '')}</b></div>
      <div class="sai-inspector-kv"><span>${escapeHtml(t('Backend', '后端'))}</span><b>${escapeHtml(node.runtime?.backend_engine || '')}</b></div>
      <div class="sai-inspector-kv"><span>${escapeHtml(t('Task Method', '任务方式'))}</span><b>${escapeHtml(taskMethod || '')}</b></div>
      ${renderPresetModelStatusHtml(node)}
      <button type="button" class="sai-inline-config-btn" data-inspector-action="check-models"><i class="fa-solid fa-cloud-arrow-down"></i><span>${escapeHtml(t('Check/download models', '检查/下载模型'))}</span></button>
      ${themes.length ? `<label>${escapeHtml(localizeCanvasLabel(schema.theme_title || 'Theme'))}<select data-inspector-theme>${themes.map(item => `<option value="${escapeHtml(item)}" ${item === theme ? 'selected' : ''}>${escapeHtml(themeLabel(schema, item))}</option>`).join('')}</select></label>` : ''}
    </div>
    <div class="sai-inspector-section">
      <h3>${escapeHtml(t('Parameters', '参数'))}</h3>
      <div class="sai-preset-param-list">${params.map(param => renderPresetParamControl(node, param, 'data-inspector-param')).join('')}</div>
    </div>
    <div class="sai-inspector-section">
      <h3>${escapeHtml(t('Models Config', '模型配置'))}</h3>
      <div class="sai-inspector-kv"><span>${escapeHtml(t('Mode', '模式'))}</span><b>${escapeHtml(node.models_config?.mode || 'preset_default')}</b></div>
      <button type="button" class="sai-inline-config-btn" data-inspector-action="models-config"><i class="fa-solid fa-cubes"></i><span>${escapeHtml(t('Add/select Models Config', '添加/选择模型配置'))}</span></button>
    </div>
    <div class="sai-inspector-section">
      <h3>${escapeHtml(t('Styles Config', '风格配置'))}</h3>
      <div class="sai-inspector-kv"><span>${escapeHtml(t('Mode', '模式'))}</span><b>${escapeHtml(node.styles_config?.mode || 'preset_default')}</b></div>
      <button type="button" class="sai-inline-config-btn" data-inspector-action="styles-config"><i class="fa-solid fa-palette"></i><span>${escapeHtml(t('Add/select Styles Config', '添加/选择风格配置'))}</span></button>
    </div>
    <div class="sai-inspector-section">
      <h3>${escapeHtml(t('Resolution Config', '分辨率配置'))}</h3>
      <div class="sai-inspector-kv"><span>${escapeHtml(t('Mode', '模式'))}</span><b>${escapeHtml(node.resolution_config?.mode || 'preset_default')}</b></div>
      <button type="button" class="sai-inline-config-btn" data-inspector-action="resolution-config"><i class="fa-solid fa-ruler-combined"></i><span>${escapeHtml(t('Add/select Resolution Config', '添加/选择分辨率配置'))}</span></button>
    </div>
    <div class="sai-inspector-section">
      <h3>${escapeHtml(t('Advanced Config', '高级配置'))}</h3>
      <div class="sai-inspector-kv"><span>${escapeHtml(t('Mode', '模式'))}</span><b>${escapeHtml(node.generation_config?.mode || 'preset_default')}</b></div>
      <button type="button" class="sai-inline-config-btn" data-inspector-action="advanced-config"><i class="fa-solid fa-sliders"></i><span>${escapeHtml(t('Add/select Advanced Config', '添加/选择高级配置'))}</span></button>
    </div>
    <div class="sai-inspector-section">
      <h3>${escapeHtml(t('Input Slots', '输入槽'))}</h3>
      ${uploadSlots.map(slot => `<div class="sai-inspector-kv"><span>${escapeHtml(localizeCanvasLabel(slot.label || getSlotLabels()[slot.key] || slot.key))}</span><b>${escapeHtml(getNode(node.upload_slots?.[slot.key])?.title || notConnectedText())}</b></div>`).join('')}
    </div>
    <div class="sai-inspector-actions">
      <button type="button" data-inspector-action="run"><i class="fa-solid fa-play"></i><span>${escapeHtml(t('Run', '运行'))}</span></button>
      <button type="button" data-inspector-action="duplicate"><i class="fa-solid fa-copy"></i><span>${escapeHtml(t('Duplicate', '复制'))}</span></button>
      <button type="button" data-inspector-action="delete" class="danger"><i class="fa-solid fa-trash"></i><span>${escapeHtml(t('Delete', '删除'))}</span></button>
    </div>`;
        }

        function renderClassicNodeHtml(node) {
            const modes = CLASSIC_MODES || [];
            const mode = node.classic_mode || 't2i';
            const modeInfo = modes.find(m => m.key === mode) || modes[0] || { label: 'T2I', icon: '✏️' };
            const params = node.params || {};
            const ipMax = readNumberConfig(() => getClassicIpMaxImages(node), 4);
            const ipSlots = clamp(Number(node.classic_ip_count || 1), 1, ipMax);
            const uovMethod = params.uov_method || 'Upscale (1.5x)';
            const inpaintMethod = normalizeClassicInpaintMode(params.inpaint_mode || 'Inpaint or Outpaint (default)');
            const outpaintDirs = (() => {
                if (Array.isArray(params.outpaint_selections) && params.outpaint_selections.length) return params.outpaint_selections;
                return (CLASSIC_OUTPAINT_DIRS || []).filter(d => !!params[`outpaint_${d.toLowerCase()}`]);
            })();
            const R_UOV = getClassicUovMethods(node);
            const R_IP_TYPES = getClassicIpTypes(node);
            const R_INPAINT = CLASSIC_INPAINT_METHODS || ['Inpaint or Outpaint (default)', 'Improve Detail (face, hand, eyes, etc.)', 'Modify Content (add objects, change background, etc.)'];
            const R_OUTPAINT = CLASSIC_OUTPAINT_DIRS || ['Left', 'Right', 'Top', 'Bottom'];
            const inputSlotsHtml = (mode === 'ip') ? Array.from({ length: ipSlots }, (_, i) => {
                const slotKey = `ip_image_${i}`;
                const boundNode = node.upload_slots?.[slotKey] ? resolveSlotNode(getNode(node.upload_slots[slotKey]), slotKey) : null;
                const ipType = params[`ip_type_${i}`] || R_IP_TYPES[0];
                const ipStop = params[`ip_stop_${i}`] ?? 0.5;
                const ipWeight = params[`ip_weight_${i}`] ?? 1.0;
                return `<div class="sai-preset-slot${collapsedKeepClass(node, 'upload', slotKey)}" data-slot-row="${slotKey}" title="${escapeHtml(slotPortTitle(slotKey))}">
  <button type="button" class="sai-node-handle sai-node-handle-in" data-handle-in="${slotKey}" data-slot-index="${i}" title="${escapeHtml(slotPortButtonTitle(slotKey))}"></button>
  <span>IP Image ${i + 1}</span>
  <b>${boundNode ? escapeHtml(boundNode.title || boundNode.id) : escapeHtml(notConnectedText())}</b>
  <small>${escapeHtml(slotPortHintText(slotKey))}</small>
</div>
<div class="sai-classic-ip-params">
  <select data-classic-ip-type="${i}">${R_IP_TYPES.map(t => `<option value="${escapeHtml(t)}" ${t === ipType ? 'selected' : ''}>${escapeHtml(tOption(t))}</option>`).join('')}</select>
  <label class="sai-node-field sai-node-range"><span>Stop</span><div class="sai-range-pair"><input data-classic-ip-stop="${i}" type="range" min="0" max="1" step="0.05" value="${escapeHtml(ipStop)}"><input data-classic-ip-stop="${i}" type="number" min="0" max="1" step="0.05" value="${escapeHtml(ipStop)}"></div></label>
  <label class="sai-node-field sai-node-range"><span>Weight</span><div class="sai-range-pair"><input data-classic-ip-weight="${i}" type="range" min="0" max="2" step="0.05" value="${escapeHtml(ipWeight)}"><input data-classic-ip-weight="${i}" type="number" min="0" max="2" step="0.05" value="${escapeHtml(ipWeight)}"></div></label>
</div>`;
            }).join('') : '';
            const uovSlotHtml = (mode === 'uov') ? `<div class="sai-preset-slot${collapsedKeepClass(node, 'upload', 'uov_image')}" data-slot-row="uov_image" title="${escapeHtml(slotPortTitle('uov_image'))}">
  <button type="button" class="sai-node-handle sai-node-handle-in" data-handle-in="uov_image" title="${escapeHtml(slotPortButtonTitle('uov_image'))}"></button>
  <span>${escapeHtml(t('Source Image', '源图像'))}</span>
  <b>${node.upload_slots?.uov_image ? escapeHtml(getNode(node.upload_slots.uov_image)?.title || node.upload_slots.uov_image) : escapeHtml(notConnectedText())}</b>
  <small>${escapeHtml(slotPortHintText('uov_image'))}</small>
</div>
<label class="sai-node-field"><span>${escapeHtml(t('Method', '方法'))}</span><select data-node-param="uov_method">${R_UOV.map(m => `<option value="${escapeHtml(m)}" ${m === uovMethod ? 'selected' : ''}>${escapeHtml(tOption(m))}</option>`).join('')}</select></label>
${uovMethod.includes('Vary') || (uovMethod.includes('Upscale') && !uovMethod.includes('Fast')) ? `<label class="sai-node-field sai-node-range"><span>${escapeHtml(t('Denoise', '降噪'))}</span><div class="sai-range-pair"><input data-node-param="uov_denoise_strength" type="range" min="0" max="1" step="0.05" value="${escapeHtml(params.uov_denoise_strength ?? (uovMethod.includes('Strong') ? 0.85 : uovMethod.includes('Vary') ? 0.5 : 0.2))}"><input data-node-param="uov_denoise_strength" type="number" min="0" max="1" step="0.05" value="${escapeHtml(params.uov_denoise_strength ?? (uovMethod.includes('Strong') ? 0.85 : uovMethod.includes('Vary') ? 0.5 : 0.2))}"></div></label>` : ''}
</div>` : '';
            const inpaintSlotHtml = (mode === 'inpaint') ? (() => {
                const R_ENGINES = getClassicInpaintEngines(node);
                const imDefaults = getInpaintModeDefaults(inpaintMethod, node);
                const curEngine = params.inpaint_engine ?? imDefaults.engine;
                const curDenoise = params.inpaint_denoising_strength ?? imDefaults.denoise;
                const curRespective = params.inpaint_respective_field ?? imDefaults.respective;
                const curDisableLatent = params.inpaint_disable_initial_latent ?? imDefaults.disableLatent;
                const curInvertMask = params.invert_mask ?? false;
                const curAdditionalPrompt = params.inpaint_additional_prompt ?? '';
                return `<div class="sai-preset-slot${collapsedKeepClass(node, 'upload', 'inpaint_image')}" data-slot-row="inpaint_image" title="${escapeHtml(slotPortTitle('inpaint_image'))}">
  <button type="button" class="sai-node-handle sai-node-handle-in" data-handle-in="inpaint_image" title="${escapeHtml(slotPortButtonTitle('inpaint_image'))}"></button>
  <span>${escapeHtml(t('Source Image', '源图像'))}</span>
  <b>${node.upload_slots?.inpaint_image ? escapeHtml(getNode(node.upload_slots.inpaint_image)?.title || node.upload_slots.inpaint_image) : escapeHtml(notConnectedText())}</b>
  <small>${escapeHtml(slotPortHintText('inpaint_image'))}</small>
</div>
<div class="sai-preset-slot${collapsedKeepClass(node, 'upload', 'inpaint_mask')}" data-slot-row="inpaint_mask" title="${escapeHtml(t('Double-click port to add Advanced Masking; right-click port to disconnect', '双击接口添加高级遮罩；右键接口断开'))}">
  <button type="button" class="sai-node-handle sai-node-handle-in" data-handle-in="inpaint_mask" title="${escapeHtml(t('Double-click to add Advanced Masking', '双击添加高级遮罩'))}"></button>
  <span>${escapeHtml(t('Mask', '遮罩'))}</span>
  <b>${node.upload_slots?.inpaint_mask ? escapeHtml(getNode(node.upload_slots.inpaint_mask)?.title || node.upload_slots.inpaint_mask) : escapeHtml(notConnectedText())}</b>
  <small>${escapeHtml(portHintText())}</small>
</div>
<label class="sai-node-field"><span>${escapeHtml(t('Method', '方法'))}</span><select data-node-param="inpaint_mode">${R_INPAINT.map(m => `<option value="${escapeHtml(m)}" ${m === inpaintMethod ? 'selected' : ''}>${escapeHtml(tOption(m))}</option>`).join('')}</select></label>
<label class="sai-node-field"><span>${escapeHtml(t('Inpaint Engine', '重绘引擎'))}</span><select data-node-param="inpaint_engine">${R_ENGINES.map(e => `<option value="${escapeHtml(e)}" ${e === curEngine ? 'selected' : ''}>${escapeHtml(e)}</option>`).join('')}</select></label>
<label class="sai-node-field sai-node-range"><span>${escapeHtml(t('Denoise', '降噪'))}</span><div class="sai-range-pair"><input data-node-param="inpaint_denoising_strength" type="range" min="0" max="1" step="0.05" value="${escapeHtml(curDenoise)}"><input data-node-param="inpaint_denoising_strength" type="number" min="0" max="1" step="0.05" value="${escapeHtml(curDenoise)}"></div></label>
<label class="sai-node-field sai-node-range"><span>${escapeHtml(t('Respective Field', '作用范围'))}</span><div class="sai-range-pair"><input data-node-param="inpaint_respective_field" type="range" min="0" max="1" step="0.05" value="${escapeHtml(curRespective)}"><input data-node-param="inpaint_respective_field" type="number" min="0" max="1" step="0.05" value="${escapeHtml(curRespective)}"></div></label>
<label class="sai-node-check"><input data-node-param="inpaint_disable_initial_latent" type="checkbox" ${curDisableLatent ? 'checked' : ''}><span>${escapeHtml(t('Disable Initial Latent', '禁用初始潜空间'))}</span></label>
<label class="sai-node-check"><input data-node-param="invert_mask" type="checkbox" ${curInvertMask ? 'checked' : ''}><span>${escapeHtml(t('Invert Mask', '反转遮罩'))}</span></label>
${imDefaults.showOutpaint ? `<div class="sai-classic-outpaint">${R_OUTPAINT.map(d => `<label class="sai-node-check"><input data-node-param="outpaint_${d.toLowerCase()}" type="checkbox" ${outpaintDirs.includes(d) ? 'checked' : ''}><span>${escapeHtml(d)}</span></label>`).join('')}</div>` : ''}
${imDefaults.showAdditionalPrompt ? `<label class="sai-node-field"><span>${escapeHtml(t('Additional Prompt', '附加提示词'))}</span><textarea data-node-param="inpaint_additional_prompt" rows="2"${danbooruAutocompleteAttrs('inpaint_additional_prompt')} placeholder="${escapeHtml(t('Additional prompt...', '附加提示词...'))}">${escapeHtml(curAdditionalPrompt)}</textarea></label>` : ''}`;
            })() : '';
            const enhanceSlotHtml = (mode === 'enhance') ? (() => {
                const enhanceUovMethod = params.enhance_uov_method || 'Disabled';
                const enhanceStrength = params.enhance_uov_strength ?? 0.5;
                const enhanceOrder = params.enhance_uov_processing_order || 'Before First Enhancement';
                const enhancePromptType = params.enhance_uov_prompt_type || 'Original Prompts';
                const orderChoices = CLASSIC_ENHANCE_UOV_PROCESSING_ORDER || ['Before First Enhancement', 'After Last Enhancement'];
                const promptTypeChoices = CLASSIC_ENHANCE_UOV_PROMPT_TYPES || ['Original Prompts', 'Last Filled Enhancement Prompts'];
                const regionRows = [0, 1, 2].map((index) => {
                    const region = getClassicEnhanceRegionValues(node, index);
                    const preset = getClassicEnhanceRegionDefault(index);
                    const slot = detectionSlotForRegion(index);
                    const currentProject = getProject() || {};
                    const edge = (currentProject.edges || []).find(item => item.type === 'config' && item.to === node.id && item.slot === slot);
                    const configNode = edge ? getNode(edge.from) : null;
                    const modelLabel = region.mask_model === 'sam'
                        ? `SAM / ${region.dino_prompt || preset.prompt || ''}`
                        : `${region.mask_model || 'mask'} / ${region.dino_prompt || preset.prompt || ''}`;
                    return `<div class="sai-enhance-region-row${collapsedKeepClass(node, 'config', slot)}" data-config-interface="${slot}" title="${escapeHtml(t('Double-click to create {label}', '双击创建 {label}').replace('{label}', getDetectionConfigLabel(index)))}">
  <button type="button" class="sai-node-handle sai-node-handle-in" data-config-in="${slot}" title="${escapeHtml(t('{label} input', '{label} 输入').replace('{label}', getDetectionConfigLabel(index)))}"></button>
  <label class="sai-node-check"><input data-node-param="${escapeHtml(enhanceRegionKey(index))}_enabled" type="checkbox" ${region.enabled ? 'checked' : ''}><span></span></label>
  <i class="fa-solid fa-crosshairs"></i>
  <span>${escapeHtml(`${t('Region', '区域')} #${index + 1} ${preset.label || ''}`)}<em>${escapeHtml(configNode ? `${t('from', '来自')} ${configNode.title || configNode.id}` : modelLabel)}</em></span>
  <small>${escapeHtml(portHintText())}</small>
</div>
<div class="sai-enhance-region-controls">
  <label class="sai-node-field sai-node-range"><span>${escapeHtml(t('Denoise', '降噪'))}</span><div class="sai-range-pair"><input data-node-param="${escapeHtml(enhanceRegionKey(index))}_inpaint_strength" type="range" min="0" max="1" step="0.05" value="${escapeHtml(region.inpaint_strength ?? 0.5)}"><input data-node-param="${escapeHtml(enhanceRegionKey(index))}_inpaint_strength" type="number" min="0" max="1" step="0.05" value="${escapeHtml(region.inpaint_strength ?? 0.5)}"></div></label>
  <label class="sai-node-field sai-node-range"><span>${escapeHtml(t('Field', '作用范围'))}</span><div class="sai-range-pair"><input data-node-param="${escapeHtml(enhanceRegionKey(index))}_inpaint_respective_field" type="range" min="0" max="1" step="0.05" value="${escapeHtml(region.inpaint_respective_field ?? 0.2)}"><input data-node-param="${escapeHtml(enhanceRegionKey(index))}_inpaint_respective_field" type="number" min="0" max="1" step="0.05" value="${escapeHtml(region.inpaint_respective_field ?? 0.2)}"></div></label>
</div>`;
                }).join('');
                return `<div class="sai-preset-slot${collapsedKeepClass(node, 'upload', 'enhance_image')}" data-slot-row="enhance_image" title="${escapeHtml(slotPortTitle('enhance_image'))}">
  <button type="button" class="sai-node-handle sai-node-handle-in" data-handle-in="enhance_image" title="${escapeHtml(slotPortButtonTitle('enhance_image'))}"></button>
  <span>${escapeHtml(t('Source Image', '源图像'))}</span>
  <b>${node.upload_slots?.enhance_image ? escapeHtml(getNode(node.upload_slots.enhance_image)?.title || node.upload_slots.enhance_image) : escapeHtml(notConnectedText())}</b>
  <small>${escapeHtml(slotPortHintText('enhance_image'))}</small>
</div>
<label class="sai-node-field"><span>${escapeHtml(t('Upscale / Variation', '放大 / 变化'))}</span><select data-node-param="enhance_uov_method">${R_UOV.map(m => `<option value="${escapeHtml(m)}" ${m === enhanceUovMethod ? 'selected' : ''}>${escapeHtml(tOption(m))}</option>`).join('')}</select></label>
${enhanceUovMethod !== 'Disabled' ? `<label class="sai-node-field sai-node-range"><span>${escapeHtml(t('Denoise', '降噪'))}</span><div class="sai-range-pair"><input data-node-param="enhance_uov_strength" type="range" min="0" max="1" step="0.05" value="${escapeHtml(enhanceStrength)}"><input data-node-param="enhance_uov_strength" type="number" min="0" max="1" step="0.05" value="${escapeHtml(enhanceStrength)}"></div></label>
<label class="sai-node-field"><span>${escapeHtml(t('Order', '顺序'))}</span><select data-node-param="enhance_uov_processing_order">${orderChoices.map(item => `<option value="${escapeHtml(item)}" ${item === enhanceOrder ? 'selected' : ''}>${escapeHtml(tOption(item))}</option>`).join('')}</select></label>
${enhanceOrder === 'After Last Enhancement' ? `<label class="sai-node-field"><span>${escapeHtml(t('Upscale Prompt', '放大提示词'))}</span><select data-node-param="enhance_uov_prompt_type">${promptTypeChoices.map(item => `<option value="${escapeHtml(item)}" ${item === enhancePromptType ? 'selected' : ''}>${escapeHtml(tOption(item))}</option>`).join('')}</select></label>` : ''}` : ''}
<div class="sai-classic-enhance-params">
  <div class="sai-mini-section-title">${escapeHtml(t('Regions', '区域'))} <small>${escapeHtml(t('Double-click the green dot or region row to open Detection Config', '双击绿点或区域行打开检测配置'))}</small></div>
  ${regionRows}
</div>`;
            })() : '';
            const promptSourceNode = getPromptTextSourceNode(node, 'prompt');
            const effectivePrompt = promptSourceNode ? promptTextSourceValue(promptSourceNode) : params.prompt;
            const runDisabled = (mode === 'ip' && !node.upload_slots?.ip_image_0 && !effectivePrompt) ? 'disabled' : '';
            return `
<div class="sai-node-head">
  <span class="sai-node-kind">${escapeHtml(modeInfo.icon)} Classic</span>
  <span class="sai-node-title">${escapeHtml(node.title || node.preset?.name || 'Classic')}</span>
  ${renderNodeStateBadges(node)}
  ${renderPresetRunButton(runDisabled)}
  ${renderPresetMoreMenu(node)}
</div>
<div class="sai-preset-meta" title="${escapeHtml([node.runtime?.backend_engine, node.runtime?.task_method].filter(Boolean).join(' · '))}">
  <span>${escapeHtml(node.runtime?.backend_engine || 'Backend')}</span>
  <span>${escapeHtml(node.runtime?.task_method || 'workflow')}</span>
</div>
<div data-preset-model-status>${renderPresetModelStatusHtml(node)}</div>
<label class="sai-node-field sai-node-theme"><span>${escapeHtml(t('Mode', '模式'))}</span><select data-classic-mode>${modes.map(m => `<option value="${escapeHtml(m.key)}" ${m.key === mode ? 'selected' : ''}>${escapeHtml(m.icon)} ${escapeHtml(m.label)}</option>`).join('')}</select></label>
<div class="sai-config-strip">
  ${getPresetConfigKinds().map(kind => renderPresetConfigPortRow(node, kind)).join('')}
</div>
<div class="sai-preset-slots">${inputSlotsHtml}${uovSlotHtml}${inpaintSlotHtml}${enhanceSlotHtml}</div>
${(mode === 'ip' && ipMax > 1) ? `<label class="sai-node-field sai-node-range"><span>${escapeHtml(t('IP Images', 'IP 图像'))}</span><div class="sai-range-pair"><input data-classic-param="ip_count" type="range" min="1" max="${ipMax}" step="1" value="${escapeHtml(ipSlots)}"><input data-classic-param="ip_count" type="number" min="1" max="${ipMax}" step="1" value="${escapeHtml(ipSlots)}"></div></label>` : ''}
<div class="sai-preset-param-list">${renderPresetParamGroups(node)}</div>
<div class="sai-node-foot" data-preset-live-status hidden></div>
${presentationSource.renderInlinePreviewHtml?.(node) || ''}
<button type="button" class="sai-node-handle sai-node-handle-out" data-handle-out="preset" title="${escapeHtml(localizeCanvasLabel('Double-click to show result node'))}"></button>`;
        }

        function isClassicRunDisabled(node) {
            if (node?.type !== 'classic' || node.classic_mode !== 'ip') return false;
            const source = getPromptTextSourceNode(node, 'prompt');
            return !node.upload_slots?.ip_image_0 && !(source ? promptTextSourceValue(source) : node.params?.prompt);
        }

        function renderPresetNodeHtml(node) {
            const slots = node.upload_slots || {};
            const schema = getPresetSchema(node);
            const themes = Array.isArray(schema.themes) ? schema.themes : [];
            const theme = getPresetTheme(node);
            const params = getVisiblePresetParams(node);
            const uploadSlots = getVisibleUploadSlots(node);
            const taskMethod = getPresetThemeInfo(node).task_method || node.runtime?.task_method || '';
            return `
<div class="sai-node-head">
  <span class="sai-node-kind">${escapeHtml(t('Scene', '场景'))}</span>
  <span class="sai-node-title">${escapeHtml(node.title || node.preset?.name || t('Scene', '场景'))}</span>
  ${renderNodeStateBadges(node)}
  ${renderPresetRunButton()}
  ${renderPresetMoreMenu(node, `
  ${isStyleTransferPresetNode(node) ? renderPresetMenuAction('add-style-selector', 'palette', t('Add or focus Style Selector', '添加或定位 Style Selector')) : ''}
  ${isLivePortraitVideoExpressionPresetNode(node) ? renderPresetMenuAction('edit-liveportrait-video-expression', 'face-smile', t('Edit LivePortrait Video expression', '编辑 LivePortrait 视频表情')) : ''}
  ${isLtx23MultiGuidePresetNode(node) ? renderPresetMenuAction('edit-ltx23-guides', 'sliders', t('Edit LTX keyframe guides', '编辑 LTX 关键帧引导')) : ''}
  ${isMiniMaxH3PresetNode(node) ? renderPresetMenuAction('edit-h3-storyboard', 'table-list', t('Edit MiniMax H3 storyboard', '编辑 MiniMax H3 分镜表')) : ''}
  `)}
</div>
<div class="sai-preset-meta">
  <span>${escapeHtml(node.runtime?.backend_engine || t('Backend', '后端'))}</span>
  <span>${escapeHtml(localizeCanvasLabel(taskMethod || 'workflow'))}</span>
</div>
${themes.length ? `<label class="sai-node-field sai-node-theme"><span>${escapeHtml(localizeCanvasLabel(schema.theme_title || 'Theme'))}</span><select data-node-theme>${themes.map(item => `<option value="${escapeHtml(item)}" ${item === theme ? 'selected' : ''}>${escapeHtml(themeLabel(schema, item))}</option>`).join('')}</select></label>` : ''}
<div data-preset-model-status>${renderPresetModelStatusHtml(node)}</div>
<div class="sai-config-strip">
  ${getPresetConfigKinds().map(kind => renderPresetConfigPortRow(node, kind)).join('')}
</div>
${renderStyleTransferPresetController(node)}
${renderLivePortraitVideoExpressionPresetController(node)}
${renderLtx23GuidePresetController(node)}
${renderMiniMaxH3StoryboardPresetController(node)}
<div class="sai-preset-slots">
${uploadSlots.map((slotInfo, index) => {
            const slot = slotInfo.key;
            const boundNode = slots[slot] ? resolveSlotNode(getNode(slots[slot]), slot) : null;
            const orderHint = getSlotOrderHint(slot, node);
            return `<div class="sai-preset-slot${collapsedKeepClass(node, 'upload', slot)}" data-slot-row="${slot}" title="${escapeHtml(slotPortTitle(slot))}">
  <button type="button" class="sai-node-handle sai-node-handle-in" data-handle-in="${slot}" data-slot-index="${index}" title="${escapeHtml(slotPortButtonTitle(slot))}"></button>
  <span>${orderHint ? `<em>${escapeHtml(orderHint)}</em> ` : ''}${escapeHtml(localizeCanvasLabel(slotInfo.label || getSlotLabels()[slot] || slot))}</span>
  <b>${boundNode ? escapeHtml(boundNode.title || boundNode.id) : escapeHtml(notConnectedText())}</b>
  <small>${escapeHtml(slotPortHintText(slot))}</small>
</div>`;
        }).join('')}
</div>
${renderPresetSpecialController(node)}
<div class="sai-preset-param-list">${renderPresetParamGroups(node, params)}</div>
<div class="sai-node-foot" data-preset-live-status hidden></div>
${presentationSource.renderInlinePreviewHtml?.(node) || ''}
<button type="button" class="sai-node-handle sai-node-handle-out" data-handle-out="preset" title="${escapeHtml(localizeCanvasLabel('Double-click to show result node'))}"></button>`;
        }

        return {
            renderClassicInspector,
            renderPresetInspector,
            renderClassicNodeHtml,
            renderPresetNodeHtml,
            renderPresetModelStatusHtml,
            renderPresetParamGroup,
            renderPresetParamGroups,
            getPresentationParams,
            isClassicRunDisabled,
            getSlotOrderHint,
            getPresetSpecialControllerKind,
            normalizePresetSpecialState,
            presetSpecialControllerState,
            presetSpecialPromptFromState,
            renderPresetSpecialController,
            filterVisiblePresetParamsForSpecial,
            getVisiblePresetParams,
            shouldShowPresetParam,
            isResolutionOwnedPresetParam,
            presetParamValue,
            isPromptTextParam
        };
    }

    window.SimpAICanvasWorkbenchPresetNodeRenderer = Object.assign({}, window.SimpAICanvasWorkbenchPresetNodeRenderer || {}, {
        createCanvasPresetNodeRenderer
    });
})();
