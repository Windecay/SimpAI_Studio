(function () {
    'use strict';

    const uploadSource = (node, slot) => node?.character_card
        ? window.SimpAICanvasWorkbenchConnectionMedia.resolveUploadSource(node, slot) : node;

    const TERMINAL_STATES = new Set(['finished', 'failed', 'canceled', 'skipped']);

    function createCanvasPresetRunRuntimeController(context) {
        const scope = context?.presetRunRuntimeSource || context || {};
        const projectSource = scope.projectSource || {};
        const nodeSource = scope.nodeSource || {};
        const runSource = scope.runSource || {};
        const resultSource = scope.resultSource || {};
        const stateSource = scope.stateSource || {};
        const assetSource = scope.assetSource || {};
        const directorSource = scope.directorSource || {};
        const lockSource = scope.lockSource || {};
        const preflightSource = scope.preflightSource || {};
        const modelSource = scope.modelSource || {};
        const payloadSource = scope.payloadSource || {};
        const patchSource = scope.patchSource || {};
        const previewSource = scope.previewSource || {};
        const statusSource = scope.statusSource || {};
        const schedulerSource = scope.schedulerSource || {};
        const renderSource = scope.renderSource || {};
        const persistenceSource = scope.persistenceSource || {};
        const layoutSource = scope.layoutSource || {};
        const requestSource = scope.requestSource || {};
        const pollingSource = scope.pollingSource || {};
        const gallerySource = scope.gallerySource || {};
        const selectionSource = scope.selectionSource || {};
        const historySource = scope.historySource || {};
        const fingerprintSource = scope.fingerprintSource || {};
        const workflowSource = scope.workflowSource || {};
        const languageSource = scope.languageSource || {};
        const uiSource = scope.uiSource || {};
        const serializationSource = scope.serializationSource || {};
        const utilitySource = scope.utilitySource || {};
        const identitySource = scope.identitySource || {};
        const timeSource = scope.timeSource || {};
        const directorRunCoordinatorSource = scope.directorRunCoordinatorSource || {};

        const call = (sourceObject, name, fallback, ...args) => typeof sourceObject?.[name] === 'function'
            ? sourceObject[name](...args)
            : fallback;
        const getProject = () => call(projectSource, 'getProject', {}) || {};
        const getProjectId = () => call(projectSource, 'getProjectId', getProject().id || '');
        const getWorkbenchUserContext = (...args) => call(
            projectSource,
            'getWorkbenchUserContext',
            {},
            ...args
        );
        const getNode = (id) => call(nodeSource, 'getNode', null, id);
        const getRunResult = id => nodeSource.getRunResult?.(id) ?? getNode(id);
        const isNodeIgnored = (...args) => !!call(nodeSource, 'isNodeIgnored', false, ...args);
        const directorRunContextForPreset = (...args) => call(directorSource, 'directorRunContextForPreset', null, ...args);
        const runDirectorSegmentedPresetNode = (...args) => call(
            directorSource,
            'runDirectorSegmentedPresetNode',
            Promise.resolve({ ok: false, error: 'Director runtime unavailable' }),
            ...args
        );
        const isPendingPresetRun = (...args) => !!call(lockSource, 'isPendingPresetRun', false, ...args);
        const recoverStalePendingPresetRun = (...args) => !!call(lockSource, 'recoverStalePendingPresetRun', false, ...args);
        const markPendingPresetRun = (...args) => call(lockSource, 'markPendingPresetRun', undefined, ...args);
        const clearPendingPresetRun = (...args) => call(lockSource, 'clearPendingPresetRun', undefined, ...args);
        const schedulerBuildPlan = (...args) => call(schedulerSource, 'buildPlan', null, ...args);
        const refreshResultStaleFlags = (...args) => !!call(
            schedulerSource,
            'refreshResultStaleFlags',
            false,
            ...args
        );
        const refreshingSourceIdsFromPlan = (...args) => call(
            schedulerSource,
            'refreshingSourceIdsFromPlan',
            [],
            ...args
        ) || [];
        const setBlockedSchedulerFromPlan = (...args) => call(
            schedulerSource,
            'setBlockedSchedulerFromPlan',
            undefined,
            ...args
        );
        const waitForRefreshingSources = (...args) => call(
            schedulerSource,
            'waitForRefreshingSources',
            Promise.resolve(false),
            ...args
        );
        const checkPresetModelStatus = (...args) => call(
            modelSource,
            'checkPresetModelStatus',
            Promise.resolve({ ok: false, error: 'Preset model check unavailable' }),
            ...args
        );
        const openMainMissingModelListForPreset = (...args) => call(
            modelSource,
            'openMainMissingModelListForPreset',
            undefined,
            ...args
        );
        const canvasAgentResultForPresetRun = (...args) => call(resultSource, 'canvasAgentResultForPresetRun', null, ...args);
        const computePresetRunFingerprint = (...args) => call(fingerprintSource, 'computePresetRunFingerprint', '', ...args);
        const buildCanvasRunResponsePatch = (...args) => call(
            runSource,
            'buildCanvasRunResponsePatch',
            {},
            ...args
        );
        const buildCanvasDryRunPatch = (...args) => call(
            runSource,
            'buildCanvasDryRunPatch',
            {},
            ...args
        );
        const buildDirectorSegmentRunRecord = (...args) => call(
            runSource,
            'buildDirectorSegmentRunRecord',
            {},
            ...args
        );
        const applyDirectorSegmentToPresetPayload = (...args) => call(
            payloadSource,
            'applyDirectorSegmentToPresetPayload',
            args[0],
            ...args
        );
        const getPresetUploadRunEdges = (...args) => call(
            payloadSource,
            'getPresetUploadRunEdges',
            [],
            ...args
        ) || [];
        const applyDirectorTimelineMediaToPresetPayload = (...args) => call(
            payloadSource,
            'applyDirectorTimelineMediaToPresetPayload',
            undefined,
            ...args
        );
        const serializeClassicNodeForRun = (...args) => call(
            payloadSource,
            'serializeClassicNodeForRun',
            null,
            ...args
        );
        const serializePresetForRun = (...args) => call(
            payloadSource,
            'serializePresetForRun',
            null,
            ...args
        );
        const serializeAssetSourceForRun = (...args) => call(
            assetSource,
            'serializeAssetSourceForRun',
            null,
            ...args
        );
        const canvasAgentPromptTargetFromNode = (...args) => call(
            preflightSource,
            'canvasAgentPromptTargetFromNode',
            null,
            ...args
        );
        const canvasRunPromptParamText = (value) => call(
            preflightSource,
            'canvasRunPromptParamText',
            String(value || ''),
            value
        );
        const buildWildcardPreviewForNode = (...args) => call(
            preflightSource,
            'buildWildcardPreviewForNode',
            Promise.resolve({}),
            ...args
        );
        const ensureCanvasAgentPromptPreflightAllows = (...args) => call(
            preflightSource,
            'ensureCanvasAgentPromptPreflightAllows',
            Promise.resolve({ ok: true }),
            ...args
        );
        const getPresetCatalogEntryForNode = (...args) => call(
            preflightSource,
            'getPresetCatalogEntryForNode',
            null,
            ...args
        );
        const canvasAgentPresetPromptDefaults = (...args) => call(
            preflightSource,
            'canvasAgentPresetPromptDefaults',
            {},
            ...args
        );
        const getPromptTextSourceNode = (...args) => call(
            preflightSource,
            'getPromptTextSourceNode',
            null,
            ...args
        );
        const updateNodeParam = (...args) => call(
            preflightSource,
            'updateNodeParam',
            undefined,
            ...args
        );
        const buildResultProducerPatch = (...args) => call(
            patchSource,
            'buildResultProducerPatch',
            {},
            ...args
        );
        const buildResultSourcePatch = (...args) => call(
            patchSource,
            'buildResultSourcePatch',
            {},
            ...args
        );
        const buildProjectRunAppendPatch = (...args) => call(
            patchSource,
            'buildProjectRunAppendPatch',
            {},
            ...args
        );
        const buildProjectNodeAppendPatch = (...args) => call(
            patchSource,
            'buildProjectNodeAppendPatch',
            {},
            ...args
        );
        const buildPresetRunRecord = (...args) => call(
            patchSource,
            'buildPresetRunRecord',
            {},
            ...args
        );
        const directorSegmentUsesPreviousImage = (...args) => !!call(
            directorSource,
            'directorSegmentUsesPreviousImage',
            false,
            ...args
        );
        const directorSegmentUsesPreviousVideo = (...args) => !!call(
            directorSource,
            'directorSegmentUsesPreviousVideo',
            false,
            ...args
        );
        const directorResultAssetSource = (...args) => call(
            directorSource,
            'directorResultAssetSource',
            null,
            ...args
        );
        const directorSegmentPrompt = (...args) => call(
            directorSource,
            'directorSegmentPrompt',
            '',
            ...args
        );
        const buildQueuedResultNode = (...args) => call(resultSource, 'buildQueuedResultNode', null, ...args);
        const buildResultLayoutPatch = (...args) => call(resultSource, 'buildResultLayoutPatch', {}, ...args);
        const presetGenerationStepValue = (...args) => call(nodeSource, 'presetGenerationStepValue', 1, ...args);
        const uid = (prefix) => call(identitySource, 'uid', '', prefix);
        const buildResultRunMetadataPatch = (...args) => call(resultSource, 'buildResultRunMetadataPatch', {}, ...args);
        const buildResultStatusPatch = (...args) => call(resultSource, 'buildResultStatusPatch', {}, ...args);
        const buildResultAssetPatch = (...args) => call(resultSource, 'buildResultAssetPatch', {}, ...args);
        const buildResultOutputPatch = (...args) => call(resultSource, 'buildResultOutputPatch', {}, ...args);
        const buildResultPreviewPatch = (...args) => call(resultSource, 'buildResultPreviewPatch', {}, ...args);
        const buildResultDryRunSourcePatch = (...args) => call(
            resultSource,
            'buildResultDryRunSourcePatch',
            {},
            ...args
        );
        const buildResultRefreshFailurePatch = (...args) => call(
            resultSource,
            'buildResultRefreshFailurePatch',
            {},
            ...args
        );
        const buildResultRefreshReconciledPatch = (...args) => call(
            resultSource,
            'buildResultRefreshReconciledPatch',
            {},
            ...args
        );
        const buildResultRefreshPreparingPatch = (...args) => call(
            resultSource,
            'buildResultRefreshPreparingPatch',
            {},
            ...args
        );
        const buildResultRefreshClearedPatch = (...args) => call(
            resultSource,
            'buildResultRefreshClearedPatch',
            {},
            ...args
        );
        const nodeStatusState = (...args) => call(stateSource, 'nodeStatusState', '', ...args);
        const isResultRefreshing = (...args) => !!call(stateSource, 'isResultRefreshing', false, ...args);
        const isCanvasRunActiveState = (...args) => !!call(stateSource, 'isCanvasRunActiveState', false, ...args);
        const resultNodeHasOutput = (...args) => !!call(stateSource, 'resultNodeHasOutput', false, ...args);
        const getSelectedResultAsset = (...args) => call(assetSource, 'getSelectedResultAsset', null, ...args);
        const isTerminalRunState = (state) => !!call(
            statusSource,
            'isTerminalRunState',
            TERMINAL_STATES.has(String(state || '').toLowerCase()),
            state
        );
        const buildCanvasRunStatus = (...args) => call(statusSource, 'buildCanvasRunStatus', {}, ...args);
        const mergeCanvasRunStatus = (...args) => call(statusSource, 'mergeCanvasRunStatus', {}, ...args);
        const buildCanvasNodeStatusPatch = (...args) => call(
            statusSource,
            'buildCanvasNodeStatusPatch',
            {},
            ...args
        );
        const resultPreviewFreshFrames = (response) => call(
            previewSource,
            'resultPreviewFreshFrames',
            [],
            response
        ) || [];
        const applyResultPreviewStream = (...args) => call(
            previewSource,
            'applyResultPreviewStream',
            undefined,
            ...args
        );
        const appendResultNodePreviewFrames = (...args) => call(
            previewSource,
            'appendResultNodePreviewFrames',
            undefined,
            ...args
        );
        const resultPreviewLastSerial = (resultNodeId) => call(
            previewSource,
            'resultPreviewLastSerial',
            0,
            resultNodeId
        );
        const stopResultPreviewPlayer = (...args) => call(
            previewSource,
            'stopResultPreviewPlayer',
            undefined,
            ...args
        );
        const clearSchedulerBlockedState = (...args) => call(
            schedulerSource,
            'clearSchedulerBlockedState',
            undefined,
            ...args
        );
        const mutate = (...args) => call(renderSource, 'mutate', undefined, ...args);
        const pollUpdate = (...args) => call(renderSource, 'pollUpdate', undefined, ...args);
        const renderAll = (...args) => call(renderSource, 'renderAll', undefined, ...args);
        const scheduleSave = (...args) => call(persistenceSource, 'scheduleSave', undefined, ...args);
        const ensureResultNodeReadableSize = (...args) => call(
            layoutSource,
            'ensureResultNodeReadableSize',
            false,
            ...args
        );
        const sendCanvasPollRunRequest = (...args) => call(
            requestSource,
            'sendCanvasPollRunRequest',
            Promise.resolve({ ok: false, error: 'poll request unavailable' }),
            ...args
        );
        const sendCanvasRunNodeRequest = (...args) => call(
            requestSource,
            'sendCanvasRunNodeRequest',
            Promise.resolve({ ok: false, error: 'run request unavailable' }),
            ...args
        );
        const pollRunWithController = (...args) => call(
            pollingSource,
            'pollRunWithController',
            Promise.resolve({ ok: false, error: 'run polling controller unavailable' }),
            ...args
        );
        const refreshMainGalleryAfterCanvasRun = (...args) => call(
            gallerySource,
            'refreshMainGalleryAfterCanvasRun',
            undefined,
            ...args
        );
        const syncCanvasProjectAssetRootFromAsset = (...args) => call(
            resultSource,
            'syncCanvasProjectAssetRootFromAsset',
            undefined,
            ...args
        );
        const syncCanvasProjectAssetRootFromAssets = (...args) => call(
            resultSource,
            'syncCanvasProjectAssetRootFromAssets',
            undefined,
            ...args
        );
        const cloneRunValue = (value, fallback) => call(
            serializationSource,
            'cloneRunValue',
            fallback,
            value,
            fallback
        );
        const nowIso = (...args) => call(timeSource, 'nowIso', '', ...args);
        const clampValue = (value, min, max) => call(
            utilitySource,
            'clamp',
            Math.max(min, Math.min(max, value)),
            value,
            min,
            max
        );
        const t = (english, chinese) => call(languageSource, 't', chinese || english, english, chinese);
        const showToast = (...args) => call(uiSource, 'showToast', undefined, ...args);
        const confirmDialog = (...args) => !!call(uiSource, 'confirm', false, ...args);
        const setSelection = (...args) => call(selectionSource, 'setSelection', undefined, ...args);
        const renderNodes = (...args) => call(renderSource, 'renderNodes', undefined, ...args);
        const renderEdges = (...args) => call(renderSource, 'renderEdges', undefined, ...args);
        const pushHistory = (...args) => call(historySource, 'pushHistory', undefined, ...args);
        const getNodeRect = (...args) => call(layoutSource, 'getNodeRect', null, ...args);
        const centerViewportOnWorld = (...args) => call(layoutSource, 'centerViewportOnWorld', undefined, ...args);
        function centerPresetRunViewport(presetNode, resultNode) {
            const sourceNodes = ['prompt', 'negative_prompt']
                .map(slot => getPromptTextSourceNode(presetNode, slot))
                .filter(Boolean);
            const rects = [presetNode, resultNode, ...sourceNodes]
                .map(item => getNodeRect(item))
                .filter(Boolean);
            if (!rects.length) return;
            const left = Math.min(...rects.map(rect => rect.x));
            const top = Math.min(...rects.map(rect => rect.y));
            const right = Math.max(...rects.map(rect => rect.x + rect.w));
            const bottom = Math.max(...rects.map(rect => rect.y + rect.h));
            const cx = (left + right) / 2;
            const cy = (top + bottom) / 2;
            const panelEl = call(uiSource, 'getCanvasAgentPanel', null);
            const panelVisible = !!(panelEl && !panelEl.hidden && Number(panelEl.offsetWidth || 0) > 0);
            const agentOffset = panelVisible
                ? (panelEl.offsetWidth / 2 + 20) / (getProject().viewport.zoom || 1)
                : 0;
            centerViewportOnWorld(cx + agentOffset, cy);
        }
        const presetResultBasePosition = (...args) => call(layoutSource, 'presetResultBasePosition', { x: 0, y: 0 }, ...args);
        const defaultResultNodeSize = (...args) => call(layoutSource, 'defaultResultNodeSize', { w: 240, h: 260 }, ...args);
        const applyNodeLayoutPatch = (...args) => call(layoutSource, 'applyNodeLayoutPatch', undefined, ...args);
        const ensureGenerateEdge = (...args) => call(workflowSource, 'ensureGenerateEdge', null, ...args);
        const syncPresetRunOutput = (...args) => call(workflowSource, 'syncPresetRunOutput', undefined, ...args);
        const dockCanvasAgentPanelBottomLeft = (...args) => call(workflowSource, 'dockCanvasAgentPanelBottomLeft', undefined, ...args);
        const createCanvasAgentWorkflowGroup = (...args) => call(workflowSource, 'createCanvasAgentWorkflowGroup', undefined, ...args);

        const runFailureMessage = (response) => t(
            `Run failed: ${response?.error || 'unknown error'}`,
            `运行失败：${response?.error || '未知错误'}`
        );

        function resultRunIsCurrent(resultNode, runId, run) {
            const currentRunId = resultNode?.producer?.run_id || '';
            const pendingToken = resultNode?.producer?.pending_run_token || resultNode?.source?.pending_run_token || '';
            return !!resultNode && (!currentRunId || currentRunId === runId)
                && (!pendingToken || !run?.run_token || pendingToken === run.run_token);
        }

        function isCurrentResultRun(project, runId, resultNodeId, runToken) {
            if (getProject() !== project) return false;
            const resultNode = getRunResult(resultNodeId);
            return (runToken === undefined || (resultNode?.producer?.run_token || '') === runToken)
                && resultRunIsCurrent(resultNode, runId, (project.runs || []).find(run => run.id === runId));
        }

        function resultNodeRunSortScore(node) {
            if (!node) return 0;
            const project = getProject();
            const run = (Array.isArray(project.runs) ? project.runs : []).find(item => item.id && item.id === node.producer?.run_id);
            const timeText = run?.updated_at || run?.created_at || node.source?.updated_at || node.updated_at || '';
            const time = Date.parse(timeText) || 0;
            const activeBoost = (isResultRefreshing(node) || isCanvasRunActiveState(nodeStatusState(node))) ? 1e15 : 0;
            const tokenBoost = node.source?.pending_run_token || node.producer?.pending_run_token ? 1e12 : 0;
            return activeBoost + tokenBoost + time;
        }

        function generatedResultNodesForPreset(presetNode) {
            if (!presetNode?.id) return [];
            const project = getProject();
            const edgeTargetIds = new Set((Array.isArray(project.edges) ? project.edges : [])
                .filter(edge => edge.type === 'generate' && edge.from === presetNode.id)
                .map(edge => edge.to)
                .filter(Boolean));
            const results = (Array.isArray(project.nodes) ? project.nodes : [])
                .filter(node => node?.type === 'result' && !node.producer?.inline_result_id
                    && (edgeTargetIds.has(node.id) || node.producer?.preset_node_id === presetNode.id || presetNode.detached_result_id === node.id));
            if (presetNode.inline_result?.type === 'result') results.push(presetNode.inline_result);
            return results.sort((a, b) => resultNodeRunSortScore(b) - resultNodeRunSortScore(a));
        }

        function findReusableResultNodeForPreset(presetNode) {
            return generatedResultNodesForPreset(presetNode).find(result => result !== presetNode.inline_result
                && result.id !== presetNode.detached_result_id) || null;
        }

        function findConnectedResultNodeForPreset(presetNode) {
            const edges = getProject().edges || [];
            const targets = edges.filter(edge => edge.type === 'generate' && edge.from === presetNode?.id);
            return targets.map(edge => getNode(edge.to)).filter(result => result?.type === 'result')
                .sort((a, b) => resultNodeRunSortScore(b) - resultNodeRunSortScore(a))[0] || null;
        }

        function findActiveResultNodeForPreset(presetNode) {
            reconcilePresetRunCompletion(presetNode);
            return generatedResultNodesForPreset(presetNode).find(result => {
                return isResultRefreshing(result) || isCanvasRunActiveState(nodeStatusState(result));
            }) || null;
        }

        function reconcilePresetRunCompletion(presetNode) {
            if (!presetNode?.id) return false;
            const project = getProject();
            let changed = false;
            const results = generatedResultNodesForPreset(presetNode);
            for (const result of results) {
                const run = (Array.isArray(project.runs) ? project.runs : []).find(item => item.id && item.id === result.producer?.run_id);
                const resultState = nodeStatusState(result);
                const runState = run?.state || '';
                const terminalState = isTerminalRunState(resultState) ? resultState : (isTerminalRunState(runState) ? runState : '');
                if (!terminalState || !resultNodeHasOutput(result)) continue;
                if (isResultRefreshing(result) || isCanvasRunActiveState(resultState)) {
                    Object.assign(result, buildResultRefreshReconciledPatch(result));
                    if (isCanvasRunActiveState(resultState)) {
                        Object.assign(result, buildResultStatusPatch(result, {
                            status: mergeCanvasRunStatus(
                                result.status,
                                terminalState,
                                terminalState === 'finished' ? t('Finished: output is available.', '已完成：输出已可用。') : (result.status?.message || terminalState),
                                { percent: terminalState === 'finished' ? 1 : Number(result.status?.percent || 0) }
                            )
                        }));
                    }
                    changed = true;
                }
            }
            const stillActiveResult = results.some(result => isResultRefreshing(result) || isCanvasRunActiveState(nodeStatusState(result)));
            if (!stillActiveResult && isCanvasRunActiveState(nodeStatusState(presetNode))) {
                const completed = results.find(result => {
                    const run = (Array.isArray(project.runs) ? project.runs : []).find(item => item.id && item.id === result.producer?.run_id);
                    return resultNodeHasOutput(result) && (isTerminalRunState(nodeStatusState(result)) || isTerminalRunState(run?.state));
                });
                if (completed) {
                    const run = (Array.isArray(project.runs) ? project.runs : []).find(item => item.id && item.id === completed.producer?.run_id);
                    const state = isTerminalRunState(nodeStatusState(completed)) ? nodeStatusState(completed) : (run?.state || 'finished');
                    Object.assign(presetNode, buildCanvasNodeStatusPatch(presetNode, {
                        status: buildCanvasRunStatus(
                            state,
                            state === 'finished' ? t('Finished: output is available.', '已完成：输出已可用。') : (run?.message || state)
                        )
                    }));
                    changed = true;
                }
            }
            return changed;
        }

        function markResultRefreshPreparing(presetNode, resultNode, inputFingerprint, runToken) {
            if (!resultNode) return;
            Object.assign(resultNode, buildResultRefreshPreparingPatch(resultNode, {
                presetNodeId: presetNode.id,
                runToken,
                inputFingerprint
            }));
            Object.assign(resultNode, buildResultStatusPatch(resultNode, {
                status: mergeCanvasRunStatus(
                    resultNode.status,
                    'waiting',
                    t('Preparing refresh; downstream will wait for this run.', '正在准备刷新；下游会等待本次运行结果。'),
                    { percent: 0 }
                )
            }));
            Object.assign(presetNode, buildCanvasNodeStatusPatch(presetNode, {
                status: buildCanvasRunStatus('waiting', t('Preparing run...', '正在准备运行...'))
            }));
            mutate({ inspector: true });
        }

        function clearResultRefreshPreparing(resultNode, currentFingerprint) {
            if (!resultNode) return;
            const hasOldAsset = !!getSelectedResultAsset(resultNode);
            Object.assign(resultNode, buildResultRefreshClearedPatch(resultNode, {
                currentFingerprint,
                hasOldAsset
            }));
            if (isCanvasRunActiveState(nodeStatusState(resultNode))) {
                Object.assign(resultNode, buildResultStatusPatch(resultNode, {
                    status: mergeCanvasRunStatus(
                        resultNode.status,
                        hasOldAsset ? 'finished' : 'idle',
                        hasOldAsset
                            ? t('Refresh was not started; old output is still available.', '刷新未启动；旧输出仍可用。')
                            : t('Refresh was not started.', '刷新未启动。'),
                        { percent: hasOldAsset ? 1 : 0 }
                    )
                }));
            }
            mutate({ inspector: true });
        }

        function shouldUseDirectRunPromptPreflight(options) {
            const opts = options || {};
            if (opts.skipPromptResolve || opts.skipInputPreflight) return false;
            if (opts.strictPromptPreflight || opts.promptPreflight) return true;
            if (opts.agentWorkflowTitle || opts.agentWorkflowId || opts.sourceVlmNodeId) return true;
            return false;
        }

        const pendingPreparations = new Map();
        const staleRun = () => ({ ok: false, error: 'run no longer current' });

        function currentRunGuard(node, options) {
            const project = getProject();
            return () => getProject() === project && getNode(node?.id) === node
                && (typeof options?.shouldContinue !== 'function' || options.shouldContinue());
        }

        function beginPreparation(node, project) {
            const preparation = { node, project };
            pendingPreparations.set(node.id, preparation);
            markPendingPresetRun(node.id);
            return preparation;
        }

        function endPreparation(preparation) {
            if (pendingPreparations.get(preparation.node.id) !== preparation) return;
            pendingPreparations.delete(preparation.node.id);
            clearPendingPresetRun(preparation.node.id);
        }

        async function preflightDirectPresetRun(node, options) {
            if (options?.skipInputPreflight || !node || !['preset', 'classic'].includes(node.type)) {
                return { ok: true };
            }
            if (typeof schedulerSource.buildPlan !== 'function') return { ok: true };
            const project = getProject();
            const isCurrent = currentRunGuard(node, options);
            if (!isCurrent()) return staleRun();
            if (refreshResultStaleFlags()) {
                renderNodes();
                renderEdges();
                scheduleSave();
            }
            const plan = schedulerBuildPlan(project, { mode: 'selected', nodeIds: [node.id] });
            if (Array.isArray(plan?.cycles) && plan.cycles.length) {
                const error = plan.warnings?.find(item => String(item || '').includes('Cycle detected')) || 'Cycle detected in run plan.';
                console.warn('[SimpAI Canvas] direct run cycle blocked', plan.cycles, plan);
                setBlockedSchedulerFromPlan(plan, { message: error, durationMs: 3600 });
                return { ok: false, error, plan };
            }
            const missing = Array.isArray(plan?.steps)
                ? plan.steps.filter(step => Array.isArray(step.missing_inputs) && step.missing_inputs.length)
                : [];
            const refreshingIds = refreshingSourceIdsFromPlan(plan);
            if (refreshingIds.length && !options?.skipRefreshingWait) {
                const waited = await waitForRefreshingSources(refreshingIds, { waitingNodeId: node.id });
                if (!isCurrent()) return staleRun();
                if (!waited) {
                    setBlockedSchedulerFromPlan(plan, {
                        message: t('Timed out waiting for upstream Result refresh.', '等待上游 Result 刷新超时。')
                    });
                    return { ok: false, error: 'upstream refresh timeout', plan };
                }
                return preflightDirectPresetRun(node, Object.assign({}, options || {}, { skipRefreshingWait: true }));
            }
            if (missing.length) {
                console.warn('[SimpAI Canvas] direct run missing inputs', missing, plan);
                setBlockedSchedulerFromPlan(plan);
                return { ok: false, error: 'missing inputs', plan };
            }
            let promptOverride = '';
            const directPurpose = String(node.runtime?.engine_type || node.schema?.engine_type || '')
                .toLowerCase()
                .includes('video')
                ? 'video'
                : 'text_to_image';
            const directPromptTarget = canvasAgentPromptTargetFromNode(node, directPurpose);
            const requiresPromptCompilerPreflight = !!directPromptTarget?.prompt_compiler;
            if ((shouldUseDirectRunPromptPreflight(options) || requiresPromptCompilerPreflight) && directPromptTarget) {
                const serialized = node.type === 'classic'
                    ? serializeClassicNodeForRun(node)
                    : serializePresetForRun(node);
                const promptText = canvasRunPromptParamText(serialized?.params?.prompt);
                const prompt = promptText.trim();
                if (prompt || requiresPromptCompilerPreflight) {
                    const wildcardPreview = await buildWildcardPreviewForNode(node, { shouldContinue: isCurrent });
                    if (!isCurrent()) return staleRun();
                    const result = await ensureCanvasAgentPromptPreflightAllows(
                        promptText,
                        directPromptTarget,
                        directPurpose,
                        {
                            node,
                            entry: getPresetCatalogEntryForNode(node),
                            wildcardPreview,
                            presetDefaults: canvasAgentPresetPromptDefaults(node),
                            allowEditOnBlock: true,
                            shouldContinue: isCurrent
                        }
                    );
                    if (!isCurrent()) return staleRun();
                    if (!result.ok) {
                        return { ok: false, error: result.error || 'prompt preflight blocked', preflight: result.preflight };
                    }
                    if (result.prompt && result.prompt !== prompt) {
                        if (getPromptTextSourceNode(node, 'prompt')) {
                            promptOverride = String(result.prompt).trim();
                        } else {
                            updateNodeParam(node.id, 'prompt', result.prompt, 'textarea');
                        }
                    }
                }
            }
            return { ok: true, plan, promptOverride };
        }

        async function ensurePresetModelsBeforeRun(node, options) {
            const isCurrent = currentRunGuard(node, options);
            if (!isCurrent()) return staleRun();
            const status = await checkPresetModelStatus(node);
            if (!isCurrent()) return staleRun();
            if (status?.stale) return status;
            if (status?.ok && status.ready) return { ok: true };
            if (status?.ok && !status.ready) {
                const count = Number(status.missing_count || 0);
                openMainMissingModelListForPreset(getNode(node.id) || node);
                const current = getNode(node.id);
                if (current) {
                    Object.assign(current, buildCanvasNodeStatusPatch(current, {
                        status: buildCanvasRunStatus(
                            'blocked',
                            t('Missing {count} required model file(s).', '缺少 {count} 个所需模型文件。').replace('{count}', count)
                        )
                    }));
                    renderAll({ inspector: false });
                }
                return { ok: false, error: 'preset models are missing', model_status: status };
            }
            const error = status?.details || status?.error || 'model check failed';
            if (confirmDialog(`Preset model check failed: ${error}\nContinue running anyway?`)) {
                return { ok: true, warning: error };
            }
            return { ok: false, error };
        }

        async function executeDirectorSegmentedRun(node, plan, options) {
            const isCurrent = currentRunGuard(node, options);
            const isOwnerCurrent = currentRunGuard(node, { shouldContinue: options?.isOwnerCurrent });
            if (!isCurrent()) return staleRun();
            const project = getProject();
            const segmentResults = [];
            const segmentRuns = [];
            let segmentIndex = 0;
            const rememberSegment = (resultNode) => ({
                node: resultNode,
                runId: resultNode.producer?.run_id || '',
                runToken: resultNode.producer?.run_token || ''
            });
            const segmentIsCurrent = (operation) => {
                const result = operation.node;
                const pendingToken = result.producer?.pending_run_token || result.source?.pending_run_token || '';
                return getNode(result.id) === result
                    && (result.producer?.run_id || '') === operation.runId
                    && (result.producer?.run_token || '') === operation.runToken
                    && (!pendingToken || pendingToken === operation.runToken);
            };
            const updateStatus = (state, message) => call(
                directorRunCoordinatorSource,
                'updateStatus',
                undefined,
                node,
                state,
                message
            );
            const interrupted = () => {
                if (!isOwnerCurrent()) return staleRun();
                const message = t('Run stopped; completed outputs are retained.', '运行已停止，已完成的输出会保留。');
                for (const operation of segmentRuns.slice(segmentIndex)) {
                    if (!segmentIsCurrent(operation)) continue;
                    const result = operation.node;
                    const run = (project.runs || []).find(item => item.id === operation.runId);
                    if (run || isTerminalRunState(nodeStatusState(result))) continue;
                    Object.assign(result, buildResultRefreshFailurePatch(result));
                    Object.assign(result, buildResultStatusPatch(result, { status: buildCanvasRunStatus('skipped', message) }));
                }
                if (!segmentRuns.some(operation => getNode(operation.node.id) && !segmentIsCurrent(operation))) updateStatus('canceled', message);
                mutate({ inspector: true });
                return { ok: false, state: 'canceled', segmented: true, error: message };
            };
            const failRun = (error) => {
                if (!isCurrent()) return interrupted();
                for (let index = segmentIndex; index < segmentRuns.length; index += 1) {
                    const operation = segmentRuns[index];
                    if (!segmentIsCurrent(operation)) continue;
                    const result = operation.node;
                    if (isTerminalRunState(nodeStatusState(result)) && !isResultRefreshing(result)) continue;
                    const state = index === segmentIndex ? 'failed' : 'skipped';
                    const message = index === segmentIndex ? error
                        : t('Skipped because an earlier Director segment did not finish.', '前面的 Director 分镜未完成，已跳过本段。');
                    Object.assign(result, buildResultRefreshFailurePatch(result));
                    Object.assign(result, buildResultStatusPatch(result, { status: buildCanvasRunStatus(state, message) }));
                    const run = (project.runs || []).find(item => item.id === operation.runId);
                    if (run) Object.assign(run, buildCanvasRunResponsePatch(run, { ok: false, state, error: message }));
                }
                const hasReplacement = segmentRuns.some(operation => getNode(operation.node.id) && !segmentIsCurrent(operation));
                if (!hasReplacement) updateStatus('failed', error);
                mutate({ inspector: true });
                return { ok: false, segmented: true, failed_segment_index: segmentIndex, error };
            };
            try {
                updateStatus('waiting', t('Preparing Director segmented run...', '正在准备 Director 分镜运行...'));
                mutate({ inspector: true });

                const promptGate = await call(
                    directorRunCoordinatorSource,
                    'preflight',
                    Promise.resolve({ ok: false, error: 'Director prompt preflight unavailable' }),
                    node,
                    plan,
                    Object.assign({}, options, { shouldContinue: isCurrent })
                );
                if (!isCurrent()) return interrupted();
                if (!promptGate?.ok) {
                    failRun(promptGate?.error || t('Director prompt preflight failed.', 'Director 提示词预检查失败。'));
                    return promptGate;
                }
                plan = promptGate.plan || plan;

                const modelGate = await ensurePresetModelsBeforeRun(node, { shouldContinue: isCurrent });
                if (!isCurrent()) return interrupted();
                if (!modelGate?.ok) {
                    if (nodeStatusState(node) === 'waiting') failRun(modelGate?.error || 'model check failed');
                    return modelGate;
                }

                call(historySource, 'pushHistory', undefined, 'Run Director segmented preset');
                for (let index = 0; index < plan.segments.length; index += 1) {
                    const result = call(
                        directorRunCoordinatorSource, 'createResult', null,
                        node, plan, plan.segments[index], index, uid('run'), uid('rt')
                    );
                    if (!result) throw new Error(t('Director result placeholder unavailable.', 'Director 结果占位节点不可用。'));
                    segmentResults.push(result);
                    segmentRuns.push(rememberSegment(result));
                }

                if (!options?.keepSelection) call(directorRunCoordinatorSource, 'selectInitialResult', undefined, segmentResults[0]?.id || node.id);
                call(schedulerSource, 'clearSchedulerBlockedState', undefined);
                mutate();

                let previousResultNode = null;
                for (; segmentIndex < plan.segments.length; segmentIndex += 1) {
                    const resultNode = segmentResults[segmentIndex];
                    const message = t(
                        'Running Director segment {index}/{total}...',
                        '正在运行 Director 分镜 {index}/{total}...'
                    ).replace('{index}', String(segmentIndex + 1)).replace('{total}', String(plan.segments.length));
                    updateStatus('running', message);
                    mutate({ inspector: true });

                    const pending = call(
                        directorRunCoordinatorSource, 'submitSegment',
                        Promise.resolve({ ok: false, error: 'Director segment submission unavailable' }),
                        node, resultNode, plan, plan.segments[segmentIndex], segmentIndex, previousResultNode, options
                    );
                    // Submission assigns the actual run identity before its first await.
                    segmentRuns[segmentIndex] = rememberSegment(resultNode);
                    const outcome = await pending;
                    if (!isCurrent()) return interrupted();
                    if (segmentRuns.some(operation => !segmentIsCurrent(operation))) return failRun('run no longer current');
                    if (outcome?.recoverable) return Object.assign({ segmented: true }, outcome);
                    if (!outcome?.ok) {
                        const failure = failRun(outcome?.error || t('Director segment run failed.', 'Director 分镜运行失败。'));
                        return Object.assign(failure, outcome || {});
                    }
                    previousResultNode = resultNode;
                }

                const finalResultNode = segmentResults[segmentResults.length - 1] || null;
                if (call(directorRunCoordinatorSource, 'chainOutput', '', plan.capability) === 'last_result') {
                    updateStatus('finished', t('Director chained video finished.', 'Director 串联视频已完成。'));
                    if (finalResultNode?.id && !options?.keepSelection) call(directorRunCoordinatorSource, 'selectFinalResult', undefined, finalResultNode.id);
                    mutate({ inspector: true });
                    return {
                        ok: true, segmented: true, chain_output: 'last_result',
                        segment_result_node_ids: segmentResults.map(item => item.id),
                        final_result_node_id: finalResultNode?.id || ''
                    };
                }

                const timeline = call(directorRunCoordinatorSource, 'prepareTimeline', null, node, plan, segmentResults);
                updateStatus('running', t('Rendering Director Timeline...', '正在合成 Director Timeline...'));
                mutate({ inspector: true });
                const renderOutcome = await call(
                    directorRunCoordinatorSource, 'renderTimeline',
                    Promise.resolve({ ok: false, error: 'Director timeline render unavailable' }),
                    timeline, options?.allowCurrentRenderToFinish ? { keepSelection: options.keepSelection } : { shouldContinue: isCurrent }
                );
                if (!isCurrent()) return Object.assign(interrupted(), { render_result: renderOutcome });
                if (segmentRuns.some(operation => !segmentIsCurrent(operation))) return failRun('run no longer current');
                updateStatus(
                    renderOutcome?.ok ? 'finished' : 'failed',
                    renderOutcome?.ok
                        ? t('Director segmented video finished.', 'Director 分镜视频已完成。')
                        : (renderOutcome?.error || t('Director timeline render failed.', 'Director 时间轴合成失败。'))
                );
                mutate({ inspector: true });
                return {
                    ok: !!renderOutcome?.ok, segmented: true,
                    segment_result_node_ids: segmentResults.map(item => item.id),
                    timeline_node_id: timeline?.id || '', render_result: renderOutcome
                };
            } catch (err) {
                return failRun(err?.message || String(err));
            }
        }

        function buildPresetAssetSourcesFromUploadEdges(uploadEdges, serializer) {
            const assetSources = {};
            const sourceSerializer = typeof serializer === 'function' ? serializer : serializeAssetSourceForRun;
            (Array.isArray(uploadEdges) ? uploadEdges : []).forEach((edge) => {
                const source = uploadSource(getNode(edge?.from), edge?.slot);
                if (source && edge?.slot) assetSources[edge.slot] = sourceSerializer(source);
            });
            return assetSources;
        }

        function applyPromptPreflightOverrideToRunPayload(payload, promptOverride) {
            const prompt = String(promptOverride || '').trim();
            const params = payload?.preset_node?.params;
            if (!prompt || !params || typeof params !== 'object') return payload;
            params.prompt = prompt;
            params.pe_applied_prompt = prompt;
            if (params.director_timeline && typeof params.director_timeline === 'object') {
                params.prompt_override = prompt;
                params.director_prompt_override = prompt;
            }
            return payload;
        }

        function shouldKeepAnyVlmModelLoadedForRun(presetNode) {
            const project = getProject();
            const ownerId = presetNode?.source?.agent_workflow_owner_node_id || '';
            const owner = ownerId ? getNode(ownerId) : null;
            const candidates = owner?.type === 'vlm'
                ? [owner]
                : (Array.isArray(project.nodes) ? project.nodes : []).filter(item => item?.type === 'vlm');
            return candidates.some((node) => {
                const params = node?.params || {};
                return params.keep_model_loaded !== false && !params.free_after;
            });
        }

        function buildRunDryRunPayload(presetNode, resultNode, runId) {
            const project = getProject();
            const uploadEdges = getPresetUploadRunEdges(presetNode);
            const configEdges = (Array.isArray(project.edges) ? project.edges : [])
                .filter(edge => edge.type === 'config' && edge.to === presetNode.id && !isNodeIgnored(getNode(edge.from)));
            const textEdges = (Array.isArray(project.edges) ? project.edges : [])
                .filter(edge => edge.type === 'text' && edge.to === presetNode.id && !isNodeIgnored(getNode(edge.from)));
            const assetSources = buildPresetAssetSourcesFromUploadEdges(uploadEdges, serializeAssetSourceForRun);
            const isClassic = presetNode.type === 'classic';
            const presetNodePayload = isClassic ? serializeClassicNodeForRun(presetNode) : serializePresetForRun(presetNode);
            presetNodePayload.upload_slot_sources = cloneRunValue(assetSources, {});
            applyDirectorTimelineMediaToPresetPayload(presetNodePayload);
            Object.assign(assetSources, presetNodePayload.upload_slot_sources || {});
            return {
                project_id: getProjectId() || project.id || '',
                run_id: runId,
                placeholder_node_id: resultNode.id,
                created_at: nowIso(),
                preset_node: presetNodePayload,
                upload_edges: cloneRunValue(uploadEdges, []),
                config_edges: cloneRunValue(configEdges, []),
                text_edges: cloneRunValue(textEdges, []),
                user_context: getWorkbenchUserContext(),
                keep_vlm_model_loaded: shouldKeepAnyVlmModelLoadedForRun(presetNode),
                asset_sources: assetSources,
                wildcard_preview: cloneRunValue(presetNode._last_wildcard_preview || {}, {})
            };
        }

        function runIdentityKey(context) {
            return JSON.stringify([context?.user_did || '', context?.owner || '', context?.scope || '']);
        }

        async function submitRunRequest(payload) {
            const run = (getProject().runs || []).find(item => item.id === payload.run_id);
            if (run) run.request_identity = runIdentityKey(payload.user_context);
            try {
                return await sendCanvasRunNodeRequest(payload);
            } catch (err) {
                return Object.assign({ ok: false, error: err?.message || String(err) },
                    err?.name === 'AbortError' ? { aborted: true } : { transport_error: true });
            }
        }

        async function runPresetNode(node, options) {
            const project = getProject();
            if (!node?.id || getNode(node.id) !== node) return staleRun();
            if (isNodeIgnored(node)) {
                showToast(t('This preset is marked as skipped.', '该 preset 已标记为跳过。'));
                return { ok: false, error: 'preset is skipped' };
            }
            const opts = options || {};
            const resumeResult = (opts.resultNode ? [opts.resultNode] : generatedResultNodesForPreset(node))
                .find(result => getRunResult(result.id) === result
                    && (result.producer?.preset_node_id === node.id || node.detached_result_id === result.id)
                    && (project.runs || []).some(run => run.id === result.producer?.run_id && (run.connection_error
                        || typeof pollingSource.trackSubmittedRun === 'function' && !isTerminalRunState(run.state)
                            && (isResultRefreshing(result) || isCanvasRunActiveState(nodeStatusState(result))))));
            if (resumeResult) {
                return pollCanvasRun(resumeResult.producer.run_id, resumeResult.id, node.id, opts);
            }
            const runKey = node?.id || '';
            const previousPreparation = pendingPreparations.get(runKey);
            if (previousPreparation && (previousPreparation.project !== project || previousPreparation.node !== node)) {
                endPreparation(previousPreparation);
            }
            const preparing = pendingPreparations.has(runKey);
            if (runKey && (preparing || isPendingPresetRun(runKey))) {
                if (!preparing && reconcilePresetRunCompletion(node)) {
                    mutate({ inspector: true });
                }
                const activeResultForPending = preparing ? null : findActiveResultNodeForPreset(node);
                if (!preparing && recoverStalePendingPresetRun(runKey, {
                    hasActiveResult: !!activeResultForPending,
                    hasActiveState: isCanvasRunActiveState(nodeStatusState(node))
                })) {
                    showToast(t('Recovered a stale preparing lock; retrying run.', '已恢复一个过期的准备锁，正在重新运行。'), 2200);
                } else {
                    setSelection(node);
                    renderNodes();
                    renderEdges();
                    showToast(t('This node is already preparing a run.', '该节点正在准备运行。'), 2200);
                    return { ok: false, error: 'run already preparing' };
                }
            }
            if (reconcilePresetRunCompletion(node)) {
                mutate({ inspector: true });
            }
            if (!opts.directorSegmentChild) {
                const directorContext = directorRunContextForPreset(node);
                const directorErrors = Array.isArray(directorContext?.validation?.errors) ? directorContext.validation.errors : [];
                if (directorErrors.length) {
                    const message = directorErrors[0];
                    Object.assign(node, buildCanvasNodeStatusPatch(node, {
                        status: buildCanvasRunStatus('failed', message)
                    }));
                    mutate({ inspector: true });
                    showToast(message, 4200);
                    return { ok: false, error: message, validation: directorContext.validation };
                }
                const directorPlan = directorContext && directorContext.segments.length >= 2 ? directorContext : null;
                if (directorPlan) {
                    const preparation = beginPreparation(node, project);
                    const isCurrent = currentRunGuard(node, {
                        shouldContinue: () => pendingPreparations.get(runKey) === preparation
                            && (typeof opts.shouldContinue !== 'function' || opts.shouldContinue())
                    });
                    try {
                        return await runDirectorSegmentedPresetNode(node, directorPlan, Object.assign({}, opts, {
                            shouldContinue: isCurrent,
                            isOwnerCurrent: () => pendingPreparations.get(runKey) === preparation
                        }));
                    } catch (err) {
                        if (!isCurrent()) return staleRun();
                        const error = err?.message || String(err);
                        Object.assign(node, buildCanvasNodeStatusPatch(node, { status: buildCanvasRunStatus('failed', error) }));
                        mutate({ inspector: true });
                        return { ok: false, error };
                    } finally {
                        endPreparation(preparation);
                    }
                }
            }
            const activeResult = findActiveResultNodeForPreset(node);
            if (isCanvasRunActiveState(nodeStatusState(node)) || activeResult) {
                const focusNode = findConnectedResultNodeForPreset(node) || node;
                setSelection(focusNode);
                const rect = getNodeRect(focusNode);
                if (rect) centerViewportOnWorld(rect.x + rect.w / 2, rect.y + rect.h / 2);
                renderNodes();
                renderEdges();
                showToast(t('This node already has an active run; focusing the current task.', '该节点已有运行中的任务，已定位到当前任务。'), 2600);
                return { ok: false, error: 'run already active' };
            }
            const preparation = beginPreparation(node, project);
            const isCurrent = currentRunGuard(node, {
                shouldContinue: () => pendingPreparations.get(runKey) === preparation
                    && (typeof opts.shouldContinue !== 'function' || opts.shouldContinue())
            });
            let existingResultNode = null;
            let resultNode = null;
            let runId = '';
            let inputFingerprint = '';
            let runToken = '';
            const useInlineOutput = opts.inlineOutput && !opts.forceNewResult && !opts.resultNode && !opts.agentWorkflowTitle;
            try {
                const preflight = await preflightDirectPresetRun(node, Object.assign({}, opts, { shouldContinue: isCurrent }));
                if (!isCurrent()) return staleRun();
                if (!preflight.ok) return preflight;
                existingResultNode = opts.forceNewResult || useInlineOutput ? null : opts.resultNode
                    || (opts.reuseExistingResult ? findReusableResultNodeForPreset(node) : canvasAgentResultForPresetRun(node));
                if (existingResultNode && getNode(existingResultNode.id) !== existingResultNode) return staleRun();
                inputFingerprint = computePresetRunFingerprint(node);
                runToken = uid('rt');
                if (existingResultNode) {
                    markResultRefreshPreparing(node, existingResultNode, inputFingerprint, runToken);
                } else {
                    Object.assign(node, buildCanvasNodeStatusPatch(node, {
                        status: buildCanvasRunStatus('waiting', t('Preparing run...', '正在准备运行...'))
                    }));
                    mutate({ inspector: true });
                }
                const modelGate = await ensurePresetModelsBeforeRun(node, { shouldContinue: isCurrent });
                if (!isCurrent()) return staleRun();
                if (existingResultNode && !getNode(existingResultNode.id)) {
                    throw new Error(t('Result was removed before submission.', '运行提交前结果节点已被删除。'));
                }
                if (existingResultNode && (getNode(existingResultNode.id) !== existingResultNode
                    || existingResultNode.producer?.pending_run_token !== runToken)) return staleRun();
                if (!modelGate?.ok) {
                    if (existingResultNode) clearResultRefreshPreparing(existingResultNode, inputFingerprint);
                    if (nodeStatusState(node) === 'waiting') {
                        Object.assign(node, buildCanvasNodeStatusPatch(node, { status: buildCanvasRunStatus('failed', modelGate?.error) }));
                        mutate({ inspector: true });
                    }
                    return modelGate;
                }
                const connectedResultNode = useInlineOutput ? findConnectedResultNodeForPreset(node) : null;
                const inline = useInlineOutput && !connectedResultNode;
                if (useInlineOutput) existingResultNode = connectedResultNode || node.inline_result || null;
                pushHistory('Run preset node');
                runId = uid('run');
                const basePosition = presetResultBasePosition(node);
                const resultSize = defaultResultNodeSize();
                resultNode = existingResultNode || buildQueuedResultNode({
                    position: basePosition,
                    size: resultSize,
                    title: `${node.title || 'Preset'} ${t('Output', '输出')}`,
                    producer: {
                        preset_node_id: node.id,
                        run_id: runId,
                        run_token: runToken,
                        task_id: null,
                        fingerprint: inputFingerprint,
                        pending_fingerprint: inputFingerprint,
                        pending_run_token: runToken,
                        refreshing: true,
                        stale: false
                    },
                    step: 0,
                    totalSteps: presetGenerationStepValue(node),
                    message: t('Submitting run...', '正在提交任务…'),
                    source: {
                        kind: 'generated_placeholder',
                        output_path: null,
                        regen_manifest: null,
                        input_fingerprint: inputFingerprint,
                        current_fingerprint: inputFingerprint,
                        pending_fingerprint: inputFingerprint,
                        current_run_token: '',
                        pending_run_token: runToken,
                        refreshing: true,
                        stale: false,
                        stale_reason: ''
                    },
                    collapsed: false
                });
                if (!resultNode) throw new Error(t('Result placeholder unavailable.', '结果占位节点不可用。'));
                if (existingResultNode) {
                    Object.assign(resultNode, buildResultRefreshPreparingPatch(resultNode, {
                        presetNodeId: node.id,
                        runId,
                        runToken,
                        inputFingerprint,
                        producerPatch: { task_id: null, inline_result_id: null },
                        errorDetails: null
                    }));
                    Object.assign(resultNode, buildResultStatusPatch(resultNode, {
                        status: buildCanvasRunStatus(
                            'queued',
                            t('Submitting run...', '正在提交任务…'),
                            {
                                queuePosition: null,
                                step: 0,
                                totalSteps: presetGenerationStepValue(node),
                                percent: 0
                            }
                        )
                    }));
                    Object.assign(resultNode, buildResultPreviewPatch(resultNode, {
                        preview: null,
                        previewFrames: null
                    }));
                } else {
                    Object.assign(resultNode, buildResultLayoutPatch(resultNode, {
                        x: basePosition.x,
                        y: basePosition.y
                    }));
                    if (inline) node.inline_result = resultNode;
                    else Object.assign(project, buildProjectNodeAppendPatch(project, resultNode));
                }
                if (!inline) {
                    ensureGenerateEdge(node.id, resultNode.id);
                    if (useInlineOutput) delete node.inline_result;
                }
                if (useInlineOutput) delete node.detached_result_id;
                if (!existingResultNode && opts.agentWorkflowTitle) {
                    dockCanvasAgentPanelBottomLeft({ render: false });
                    applyNodeLayoutPatch(node, { collapsed: true });
                    Object.assign(resultNode, buildResultLayoutPatch(resultNode, { collapsed: false }));
                    createCanvasAgentWorkflowGroup([node, resultNode], opts.agentWorkflowTitle);
                }
                Object.assign(project, buildProjectRunAppendPatch(project, buildPresetRunRecord({
                    runId,
                    presetNodeId: node.id,
                    placeholderNodeId: resultNode.id,
                    inputFingerprint,
                    runToken
                })));
                Object.assign(node, buildCanvasNodeStatusPatch(node, { status: 'queued' }));
                notifyRunCallback(opts.onRunCreated, runId, resultNode.id);
                if (!opts.keepSelection) setSelection(inline ? node : resultNode);
                clearSchedulerBlockedState();
                mutate();
                if (!inline && !existingResultNode && !opts.keepViewport) centerPresetRunViewport(node, resultNode);
                showToast(t('Submitting run...', '正在提交任务…'));
                let runResult;
                try {
                    const payload = buildRunDryRunPayload(node, resultNode, runId);
                    applyPromptPreflightOverrideToRunPayload(payload, preflight.promptOverride);
                    runResult = await submitRunRequest(payload);
                } catch (err) {
                    runResult = { ok: false, state: 'failed', error: err?.message || String(err) };
                }
                if (typeof pollingSource.trackSubmittedRun === 'function') {
                    if (isCurrentResultRun(project, runId, resultNode.id, runToken)) notifyRunCallback(opts.onSubmitted, runId, resultNode.id, runResult);
                    const tracked = pollingSource.trackSubmittedRun({ project, runId, resultNodeId: resultNode.id,
                        producerNodeId: node.id, response: runResult, options: opts });
                    if (tracked) return tracked;
                }
                if (!isCurrentResultRun(project, runId, resultNode.id, runToken)) {
                    return { ok: false, error: 'run no longer current', response: runResult };
                }
                notifyRunCallback(opts.onSubmitted, runId, resultNode.id, runResult);
                return applyRunNodeResult(runId, resultNode.id, node.id, runResult, opts);
            } catch (err) {
                if (!isCurrent()) return staleRun();
                const error = err?.message || String(err);
                if (resultNode && getRunResult(resultNode.id) === resultNode
                    && isCurrentResultRun(project, runId, resultNode.id, runToken)) {
                    return applyRunNodeResult(runId, resultNode.id, node.id, { ok: false, state: 'failed', error }, opts);
                }
                if (existingResultNode && getNode(existingResultNode.id) === existingResultNode
                    && existingResultNode.producer?.pending_run_token === runToken) {
                    clearResultRefreshPreparing(existingResultNode, inputFingerprint);
                }
                Object.assign(node, buildCanvasNodeStatusPatch(node, { status: buildCanvasRunStatus('failed', error) }));
                mutate({ inspector: true });
                return { ok: false, error };
            } finally {
                if (!runId && getProject() === project && getNode(node.id) === node
                    && pendingPreparations.get(runKey) === preparation
                    && typeof opts.shouldContinue === 'function' && !opts.shouldContinue()) {
                    if (existingResultNode && getNode(existingResultNode.id) === existingResultNode
                        && existingResultNode.producer?.pending_run_token === runToken) {
                        clearResultRefreshPreparing(existingResultNode, inputFingerprint);
                    }
                    if (nodeStatusState(node) === 'waiting') {
                        Object.assign(node, buildCanvasNodeStatusPatch(node, {
                            status: buildCanvasRunStatus('canceled', t('Run preparation canceled.', '运行准备已取消。'))
                        }));
                        mutate({ inspector: true });
                    }
                }
                endPreparation(preparation);
            }
        }

        function notifyRunCallback(callback, runId, resultNodeId, response, details) {
            if (typeof callback !== 'function') return;
            try {
                callback(Object.assign({ run_id: runId, result_node_id: resultNodeId, response }, details || {}));
            } catch (err) {
                console.warn('[SimpAI Canvas] run submission callback failed', err);
            }
        }

        function applyRunDryRunResult(runId, resultNodeId, presetNodeId, response) {
            const resultNode = getRunResult(resultNodeId);
            const presetNode = getNode(presetNodeId);
            const project = getProject();
            const run = (Array.isArray(project.runs) ? project.runs : []).find(item => item.id === runId);
            const ok = !!(response && response.ok);
            if (run) {
                Object.assign(run, buildCanvasDryRunPatch(run, response));
            }
            if (resultNode) {
                const inputCount = Array.isArray(response?.materialized_inputs) ? response.materialized_inputs.length : 0;
                const taskMethod = response?.task_args_preview?.params_backend_preview?.task_method || response?.task_preview?.task_method || '';
                const warnings = Array.isArray(response?.task_args_preview?.warnings) ? response.task_args_preview.warnings : [];
                const argsReady = !!response?.task_args_preview?.async_args_preview?.ok;
                const taskObjectReady = argsReady && !!response?.task_args_preview?.async_args_preview?.task_object_preview;
                const argsLength = response?.task_args_preview?.async_args_preview?.args_length || 0;
                Object.assign(resultNode, buildResultStatusPatch(resultNode, {
                    status: mergeCanvasRunStatus(
                        resultNode.status,
                        ok && taskObjectReady ? 'task_ready' : (ok && argsReady ? 'args_ready' : (ok ? 'dry_run_ready' : 'failed')),
                        ok
                            ? `${taskObjectReady ? t('Task object ready', 'Task object ready') : (argsReady ? t('Args ready: {count} API parameter(s)', 'Args ready：{count} 个 API 参数').replace('{count}', argsLength) : t('Args preview completed', 'Args preview 完成'))}; ${t('{count} input(s)', '{count} 个输入').replace('{count}', inputCount)}, ${taskMethod || t('task_method pending confirmation', 'task_method 待确认')}${warnings.length ? `; ${warnings.join('; ')}` : ''}`
                            : t('Dry-run failed: {error}', 'Dry-run 失败：{error}').replace('{error}', response?.error || (response?.errors || []).map(item => item.error).join('; ') || 'unknown error'),
                        { percent: ok && taskObjectReady ? 0.24 : (ok && argsReady ? 0.18 : (ok ? 0.12 : 0)) }
                    )
                }));
                Object.assign(resultNode, buildResultDryRunSourcePatch(resultNode, response));
            }
            if (presetNode) {
                const taskObjectReady = ok && !!response?.task_args_preview?.async_args_preview?.task_object_preview;
                Object.assign(presetNode, buildCanvasNodeStatusPatch(presetNode, {
                    status: taskObjectReady ? 'task_ready' : (ok && response?.task_args_preview?.async_args_preview?.ok ? 'args_ready' : (ok ? 'dry_run_ready' : 'failed'))
                }));
            }
            mutate();
            showToast(ok ? t('Run payload dry-run completed.', 'Run payload dry-run 完成') : t('Run payload dry-run failed.', 'Run payload dry-run 失败'));
        }

        function applyCanvasRunStatus(runId, resultNodeId, presetNodeId, response) {
            if (response?.transport_error) {
                if (isCurrentResultRun(getProject(), runId, resultNodeId)) {
                    return applyRunConnectionError(runId, resultNodeId, response, false);
                }
                return;
            }
            const resultNode = getRunResult(resultNodeId);
            const presetNode = getNode(presetNodeId);
            const project = getProject();
            const run = (Array.isArray(project.runs) ? project.runs : []).find(item => item.id === runId);
            const ok = !!(response && response.ok);
            const state = response?.state || (ok ? 'queued' : 'failed');
            const hasPreviewStream = !!(response?.preview_stream && typeof response.preview_stream === 'object');
            const hasFreshPreviewFrames = resultPreviewFreshFrames(response).length > 0;
            if (run) {
                if (ok) delete run.connection_error;
                Object.assign(run, buildCanvasRunResponsePatch(run, response));
            }
            if (resultNode && !resultRunIsCurrent(resultNode, runId, run)) {
                if (run) scheduleSave();
                return;
            }
            if (resultNode) {
                Object.assign(resultNode, buildResultRunMetadataPatch(resultNode, {
                    response,
                    ok,
                    runId
                }));
                Object.assign(resultNode, buildResultStatusPatch(resultNode, {
                    status: mergeCanvasRunStatus(
                        resultNode.status,
                        state,
                        ok ? (response?.message || state) : runFailureMessage(response),
                        {
                            queuePosition: response?.queue_size ?? null,
                            percent: clampValue(Number(response?.percent || 0), 0, 1)
                        }
                    )
                }));
                applyResultPreviewStream(resultNode, response, state);
                if (response?.preview && (!hasPreviewStream || hasFreshPreviewFrames)) {
                    Object.assign(resultNode, buildResultPreviewPatch(resultNode, {
                        preview: cloneRunValue(response.preview, null)
                    }));
                }
                appendResultNodePreviewFrames(resultNode, response, state);
                if (response?.asset) {
                    const completedFingerprint = resultNode.producer?.pending_fingerprint
                        || resultNode.source?.pending_fingerprint
                        || resultNode.producer?.fingerprint
                        || resultNode.source?.input_fingerprint
                        || '';
                    clearSchedulerBlockedState();
                    const assetPatch = { asset: cloneRunValue(response.asset, null) };
                    if (Array.isArray(response.assets) && response.assets.length) {
                        assetPatch.assets = cloneRunValue(response.assets, []);
                        if (resultNode.selected_asset_index === undefined || resultNode.selected_asset_index === null) {
                            assetPatch.selectedAssetIndex = assetPatch.assets.length - 1;
                        }
                    }
                    Object.assign(resultNode, buildResultAssetPatch(resultNode, assetPatch));
                    syncCanvasProjectAssetRootFromAsset(resultNode.asset);
                    if (assetPatch.assets) syncCanvasProjectAssetRootFromAssets(resultNode.assets);
                    Object.assign(resultNode, buildResultOutputPatch(resultNode, {
                        kind: resultNode.source?.director_node_id ? 'director_segment_result' : 'generated_output',
                        outputPath: response.asset.output_path || response.asset.path || '',
                        completedFingerprint
                    }));
                    ensureResultNodeReadableSize(resultNode, resultNode.asset);
                    stopResultPreviewPlayer(resultNode.id);
                    Object.assign(resultNode, buildResultPreviewPatch(resultNode, {
                        preview: null,
                        previewFrames: null,
                        previewStepKey: ''
                    }));
                }
                if (isTerminalRunState(state) && !response?.asset && resultNode.source?.refreshing) {
                    Object.assign(resultNode, buildResultRefreshFailurePatch(resultNode));
                    stopResultPreviewPlayer(resultNode.id);
                    Object.assign(resultNode, buildResultPreviewPatch(resultNode, {
                        preview: null,
                        previewFrames: null,
                        previewStepKey: ''
                    }));
                } else if (isTerminalRunState(state) && !response?.asset) {
                    stopResultPreviewPlayer(resultNode.id);
                }
                syncPresetRunOutput(presetNode, resultNode);
            }
            const anotherActiveResult = presetNode && (project.nodes || []).some(node =>
                node?.type === 'result' && node.id !== resultNodeId && !node.producer?.inline_result_id
                && (isResultRefreshing(node) || isCanvasRunActiveState(nodeStatusState(node)))
                && (node.producer?.preset_node_id === presetNodeId || (project.edges || []).some(edge =>
                    edge.type === 'generate' && edge.from === presetNodeId && edge.to === node.id
                ))
            );
            let producerRunId = '';
            const runs = project.runs || [];
            for (let index = runs.length - 1; index >= 0; index -= 1) {
                if (runs[index]?.preset_node_id !== presetNodeId) continue;
                producerRunId = runs[index].id || '';
                break;
            }
            if (presetNode && !anotherActiveResult && (!producerRunId || producerRunId === runId)) {
                Object.assign(presetNode, buildCanvasNodeStatusPatch(presetNode, { status: state }));
            }
            if (isTerminalRunState(state)) {
                mutate();
            } else {
                pollUpdate(presetNodeId);
                scheduleSave();
            }
        }

        function applyRunConnectionError(runId, resultNodeId, response, exhausted) {
            const resultNode = getRunResult(resultNodeId);
            const run = (getProject().runs || []).find(item => item.id === runId);
            const message = exhausted
                ? t('Task status is unconfirmed. Retry checks the existing task.', '暂时无法确认任务状态，点击重试将查询原任务。')
                : t('Connection interrupted. Checking the existing task.', '连接中断，正在查询原任务。');
            if (run) {
                run.connection_error = String(response?.error?.message || response?.error || 'connection interrupted');
                run.message = message;
            }
            if (resultNode && !isTerminalRunState(nodeStatusState(resultNode))) {
                Object.assign(resultNode, buildResultStatusPatch(resultNode, {
                    status: mergeCanvasRunStatus(resultNode.status, nodeStatusState(resultNode) || 'queued', message, {
                        queuePosition: resultNode.status?.queue_position ?? null,
                        percent: Number(resultNode.status?.percent || 0)
                    })
                }));
            }
            const presetNodeId = resultNode?.producer?.preset_node_id || run?.preset_node_id;
            if (resultNode) syncPresetRunOutput(getNode(presetNodeId), resultNode);
            pollUpdate(presetNodeId);
            scheduleSave();
            return { ok: false, state: 'unknown', recoverable: true, error: message,
                run_id: runId, result_node_id: resultNodeId, result: response };
        }

        function applyRunNodeResult(runId, resultNodeId, presetNodeId, response, options) {
            if (!isCurrentResultRun(getProject(), runId, resultNodeId)) {
                return Promise.resolve({ ok: false, error: 'run no longer current', response });
            }
            if (response?.transport_error) {
                applyRunConnectionError(runId, resultNodeId, response, false);
                return pollCanvasRun(runId, resultNodeId, presetNodeId, options);
            }
            applyCanvasRunStatus(runId, resultNodeId, presetNodeId, response);
            if (response && response.ok) {
                const state = String(response.state || ((response.asset || (Array.isArray(response.assets) && response.assets.length)) ? 'finished' : '')).trim();
                if (isTerminalRunState(state)) {
                    if (state === 'finished') {
                        refreshMainGalleryAfterCanvasRun(response);
                        showToast(t('Canvas task finished.', '画布任务已完成。'));
                        return Promise.resolve({ ok: true, state, result: response, result_node_id: resultNodeId,
                            preset_node_id: presetNodeId, run_id: runId, run_token: getRunResult(resultNodeId)?.producer?.run_token || '' });
                    }
                    showToast(t(`Canvas task ${state}.`, `画布任务${state}。`));
                    return Promise.resolve({ ok: false, state, error: response.message || response.error || `Canvas task ${state}.`, result: response });
                }
                showToast(t('AsyncTask queued.', 'AsyncTask 已排队。'));
                return pollCanvasRun(runId, resultNodeId, presetNodeId, options);
            }
            const error = response?.error || 'unknown error';
            showToast(t(`AsyncTask enqueue failed: ${error}`, `AsyncTask 提交失败：${error}`));
            return Promise.resolve({ ok: false, error: response?.error || 'AsyncTask enqueue failed', response });
        }

        function pollCanvasRun(runId, resultNodeId, presetNodeId, options) {
            const opts = options || {};
            const project = getProject();
            const tracked = pollingSource.trackSubmittedRun?.({ project, runId, resultNodeId,
                producerNodeId: presetNodeId, options: opts });
            if (tracked) return tracked;
            const runToken = getRunResult(resultNodeId)?.producer?.run_token || '';
            const run = (project.runs || []).find(item => item.id === runId);
            const identity = run?.request_identity || runIdentityKey(getWorkbenchUserContext());
            if (run && !run.request_identity) run.request_identity = identity;
            return pollRunWithController(runId, {
                shouldContinue: () => isCurrentResultRun(project, runId, resultNodeId, runToken)
                    && runIdentityKey(getWorkbenchUserContext()) === identity
                    && (typeof opts.shouldContinue !== 'function' || opts.shouldContinue()),
                initialDelayMs: opts.initialDelayMs ?? 900,
                intervalMs: opts.intervalMs ?? 1200,
                maxRequestErrors: opts.maxRequestErrors ?? 3,
                poll: async () => {
                    const result = await sendCanvasPollRunRequest(runId, {
                        after_preview_serial: resultPreviewLastSerial(resultNodeId)
                    });
                    return result?.ok === false && result.error === 'run not found'
                        ? Object.assign({}, result, { transport_error: true }) : result;
                },
                onRequestError: (result, exhausted) => applyRunConnectionError(runId, resultNodeId, result, exhausted),
                onResult: (result) => applyCanvasRunStatus(runId, resultNodeId, presetNodeId, result),
                getState: (result) => result?.state || 'failed',
                onFinished: (result, state) => {
                    refreshMainGalleryAfterCanvasRun(result);
                    showToast(t('Canvas task finished.', '画布任务已完成。'));
                    return { ok: true, state, result, result_node_id: resultNodeId,
                        preset_node_id: presetNodeId, run_id: runId, run_token: runToken };
                },
                onCanceled: (result, state) => {
                    showToast(t(`Canvas task ${state}.`, `画布任务${state}。`));
                    return { ok: false, state, error: `Canvas task ${state}.`, result };
                },
                onFailed: (result, state) => {
                    const error = result?.message || result?.error || 'unknown error';
                    showToast(t(`Canvas task failed: ${error}`, `画布任务失败：${error}`));
                    return { ok: false, state, error, result };
                },
                onStopped: (result, state) => ({ ok: false, state, error: 'Canvas task stopped polling.', result })
            });
        }

        async function submitDirectorSegmentRun(presetNode, resultNode, plan, segment, index, previousResultNode, options) {
            if (directorSegmentUsesPreviousImage(segment) && !directorResultAssetSource(previousResultNode)) {
                const message = t(
                    `Director shot ${index + 1} needs the previous shot last frame, but the previous run has no usable video yet.`,
                    `分镜 ${index + 1} 需要继承上一段尾帧，但上一段还没有可用视频。`
                );
                Object.assign(resultNode, buildResultStatusPatch(resultNode, {
                    status: buildCanvasRunStatus('failed', message)
                }));
                return { ok: false, error: message };
            }
            if (directorSegmentUsesPreviousVideo(segment) && !directorResultAssetSource(previousResultNode)) {
                const message = t(
                    `Director shot ${index + 1} needs the previous shot result video, but the previous run has no usable video yet.`,
                    `分镜 ${index + 1} 需要上一段结果视频，但上一段还没有可用视频。`
                );
                Object.assign(resultNode, buildResultStatusPatch(resultNode, {
                    status: buildCanvasRunStatus('failed', message)
                }));
                return { ok: false, error: message };
            }
            const runId = uid('run');
            const runToken = uid('rt');
            Object.assign(resultNode, buildResultProducerPatch(resultNode, {
                run_id: runId,
                run_token: runToken,
                pending_run_token: runToken,
                refreshing: true
            }));
            const project = getProject();
            Object.assign(project, buildProjectRunAppendPatch(project, buildDirectorSegmentRunRecord({
                runId,
                presetNodeId: presetNode.id,
                placeholderNodeId: resultNode.id,
                runToken,
                segmentIndex: index
            })));
            notifyRunCallback(options?.onRunCreated, runId, resultNode.id, undefined, { director_segment_index: index });
            let runResult;
            try {
                const payload = buildRunDryRunPayload(presetNode, resultNode, runId);
                payload.director_segmented_run = true;
                payload.director_segment_index = index;
                payload.preset_node = applyDirectorSegmentToPresetPayload(
                    payload.preset_node, plan, segment, index, previousResultNode
                );
                payload.asset_sources = Object.assign({}, payload.asset_sources || {}, payload.preset_node?.upload_slot_sources || {});
                runResult = await submitRunRequest(payload);
            } catch (err) {
                runResult = { ok: false, state: 'failed', error: err?.message || String(err) };
            }
            const tracked = pollingSource.trackSubmittedRun?.({ project, runId, resultNodeId: resultNode.id,
                producerNodeId: presetNode.id, response: runResult, options });
            if (!tracked && !isCurrentResultRun(project, runId, resultNode.id, runToken)) {
                return { ok: false, error: 'run no longer current', response: runResult };
            }
            if (isCurrentResultRun(project, runId, resultNode.id, runToken)) {
                notifyRunCallback(options?.onSubmitted, runId, resultNode.id, runResult, { director_segment_index: index });
            }
            const outcome = await (tracked || applyRunNodeResult(runId, resultNode.id, presetNode.id, runResult, Object.assign({ initialDelayMs: 900 }, options || {})));
            if (!isCurrentResultRun(project, runId, resultNode.id, runToken)) {
                return { ok: false, error: 'run no longer current', result: outcome };
            }
            const current = getNode(resultNode.id);
            if (current) {
                Object.assign(current, buildResultSourcePatch(current, {
                    kind: 'director_segment_result',
                    director_node_id: plan.director.id,
                    preset_node_id: presetNode.id,
                    segment_index: index,
                    segment_id: segment?.id || `shot_${index + 1}`,
                    prompt: directorSegmentPrompt(segment, '')
                }));
            }
            return outcome;
        }

        return {
            getPendingPresetRunsForProject: () => new Set(Array.from(pendingPreparations.values())
                .filter(item => item.project === getProject()).map(item => item.node.id)),
            runPresetNode,
            runDirectorSegmentedPresetNode: executeDirectorSegmentedRun,
            preflightDirectPresetRun,
            ensurePresetModelsBeforeRun,
            applyRunDryRunResult,
            applyCanvasRunStatus,
            applyRunNodeResult,
            pollCanvasRun,
            submitDirectorSegmentRun,
            findReusableResultNodeForPreset,
            findConnectedResultNodeForPreset,
            findActiveResultNodeForPreset,
            reconcilePresetRunCompletion,
            generatedResultNodesForPreset,
            resultNodeRunSortScore,
            markResultRefreshPreparing,
            clearResultRefreshPreparing
        };
    }

    window.SimpAICanvasWorkbenchPresetRunRuntime = Object.assign(
        {},
        window.SimpAICanvasWorkbenchPresetRunRuntime || {},
        { createCanvasPresetRunRuntimeController }
    );
})();
