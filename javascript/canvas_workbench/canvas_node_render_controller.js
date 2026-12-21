(function () {
    'use strict';

    function createCanvasNodeRenderController(context) {
        const scope = context || {};
        const sourceObject = (name) => {
            const value = scope[name];
            return value && typeof value === 'object' ? value : {};
        };
        const domSource = sourceObject('domSource');
        const {
            getRoot, getNodesLayer, getGroupsLayer, getEdgesLayer,
            getChainRunOverlay, getDocument
        } = domSource;
        const projectSource = sourceObject('projectSource');
        const { getProject, getNode } = projectSource;
        const selectionSource = sourceObject('selectionSource');
        const { getSelectedNodeId, getSelectedNodeIds } = selectionSource;
        const runtimeSource = sourceObject('runtimeSource');
        const {
            getLanguageState, getPerfStats, performanceNow, getMediaBrowserNodeRuntime,
            getMediaBrowserScrollMemory, getVlmChatScrollMemory,
            getVlmRenderDebugEnabled, requestAnimationFrame, setTimeout
        } = runtimeSource;
        const edgeSource = sourceObject('edgeSource');
        const {
            setEdgeRenderCacheKey, setEdgeIncidentIndex, setActiveInlineTagCartNodeId,
            clearTempEdge, cancelEdgeIncidentIndexWarmup, clearEdgeCanvas,
            invalidateMinimapStaticCache
        } = edgeSource;
        const utilitySource = sourceObject('utilitySource');
        const { cssEscape } = utilitySource;
        const viewportSource = sourceObject('viewportSource');
        const {
            updateCanvasRenderMode, getNodeRenderWorldRect, getVisibleWorldRect, getVisibleNodeRecords,
            rectContainsRect, isPanning, scheduleMinimapRender, renderMinimap, positionCanvasAgentPanel,
            renderEdges
        } = viewportSource;
        const layoutSource = sourceObject('layoutSource');
        const {
            getNodeLayoutSize, ensureVlmNodeModeSize, ensureResultNodeReadableSize,
            ensureMediaBrowserNodeReadableSize, defaultNodeSize,
            supportsCollapsedPromptHeight, collapsedPromptNodeHeight, shouldFixNodeHeight
        } = layoutSource;
        const nodeSource = sourceObject('nodeSource');
        const {
            isNodeCollapsed, isNodeLocked, isNodeIgnored,
            isImageNodeFrameless, isNodeVisuallyRunning, isNodeSchedulerBlocked,
            isNodeSchedulerWaiting, isResultStale, nodeOverviewRenderSignature,
            nodeRenderSignature
        } = nodeSource;
        const renderModeSource = sourceObject('renderModeSource');
        const {
            getCanvasRenderMode, getConnectingFromId, isDraggingNode,
            getNodeResizeNodeId, getActiveInlineTagCartNodeId, isResultRefreshing
        } = renderModeSource;
        const assetSource = sourceObject('assetSource');
        const {
            getSelectedResultAsset, resultPreviewAspectSource, mediaBrowserRuntimeFor,
            refreshMediaBrowserNode, captureVlmChatScroll, captureMediaBrowserScroll,
            restoreVlmChatScroll, refreshVlmChatReadabilityDom, restoreMediaBrowserScroll,
            syncResultPreviewPlayerDom
        } = assetSource;
        const renderSource = sourceObject('renderSource');
        const {
            logVlmRenderKeyChange, applyNodeCustomColorVars, renderNodeHtml,
            ensureWorkbenchFormFieldNames, ensureNodeCollapseButton, ensureNodeResizeHandle,
            bindNodeEvents, restoreInlineTagCartAfterRender, syncOutpaintOverlayPosition, pruneDetachedOverlays
        } = renderSource;
        const { beginNodePresentationRender, syncNodePresentationDom, releaseNodePresentationDom, resetNodePresentation, refreshConnectionTargetHighlights } = renderSource;
        const presetSource = sourceObject('presetSource');
        const {
            getPresetSpecialControllerKind, bindPresetSpecialViewerEvents,
            refreshPresetSpecialNodeDom
        } = presetSource;
        const spatialSource = sourceObject('spatialSource');
        const { refreshNodeSpatialIndexRecord, invalidateNodeSpatialIndex } = spatialSource;
        const renderedNodeElsById = new Map();
        const nodeLayoutRects = new Map();
        const seenProjectNodeIds = new Set();
        const enteringNodeIds = new Set();
        let trackedSpawnProject = null;
        let nodeRenderCoverageRect = null;

        function setNodeStyle(nodeEl, name, value) {
            if (nodeEl.style[name] !== value) nodeEl.style[name] = value;
        }

        function setExpandedMinHeight(nodeEl, height) {
            const name = '--sai-node-expanded-min-height';
            const value = `${height}px`;
            const current = nodeEl.style.getPropertyValue?.(name) ?? nodeEl.style[name];
            if (current !== value) nodeEl.style.setProperty(name, value);
        }

        function renderNodes(options) {
            beginNodePresentationRender?.();
            const startedAt = performanceNow();
            const nodesLayer = getNodesLayer();
            const document = getDocument();
            const mediaBrowserNodeRuntime = getMediaBrowserNodeRuntime();
            const mediaBrowserScrollMemory = getMediaBrowserScrollMemory();
            const renderOptions = options || {};
            updateCanvasRenderMode();
            syncRenderedNodeElementMap();
            const renderWindow = getNodeRenderWorldRect();
            nodeRenderCoverageRect = Object.assign({}, renderWindow);
            const visibleQuery = getVisibleNodeRecords(renderWindow, renderOptions);
            const visibleNodes = visibleQuery.nodes;
            const liveIds = new Set(visibleNodes.map(node => node.id));
            const projectIds = visibleQuery.projectIds;
            const currentProjectRef = getProject();
            const rootElement = getRoot();
            const motionReduced = !!rootElement?.classList?.contains?.('reduced-motion');
            if (trackedSpawnProject !== currentProjectRef) {
                trackedSpawnProject = currentProjectRef;
                seenProjectNodeIds.clear();
                enteringNodeIds.clear();
                projectIds.forEach(id => seenProjectNodeIds.add(id));
            } else {
                const newlyCreatedIds = [];
                projectIds.forEach((id) => {
                    if (!seenProjectNodeIds.has(id)) {
                        seenProjectNodeIds.add(id);
                        newlyCreatedIds.push(id);
                    }
                });
                Array.from(seenProjectNodeIds).forEach((id) => {
                    if (!projectIds.has(id)) {
                        seenProjectNodeIds.delete(id);
                        enteringNodeIds.delete(id);
                    }
                });
                if (!renderOptions.panPreview && !motionReduced && !isPanning() && newlyCreatedIds.length > 0 && newlyCreatedIds.length <= 8) {
                    newlyCreatedIds.forEach(id => enteringNodeIds.add(id));
                }
            }
            Array.from(nodeLayoutRects.keys()).forEach((id) => {
                if (!projectIds.has(id)) nodeLayoutRects.delete(id);
            });
            Array.from(mediaBrowserNodeRuntime.keys()).forEach((id) => {
                if (!projectIds.has(id)) mediaBrowserNodeRuntime.delete(id);
            });
            Array.from(mediaBrowserScrollMemory.keys()).forEach((id) => {
                if (!projectIds.has(id)) mediaBrowserScrollMemory.delete(id);
            });
            Array.from(renderedNodeElsById.entries()).forEach(([nodeId, nodeEl]) => {
                const activeField = document.activeElement;
                const isEditing = !!(activeField?.matches?.('input,textarea,select,[contenteditable="true"]') && nodeEl?.contains?.(activeField));
                const removeForViewport = !renderOptions.panPreview && !liveIds.has(nodeId) && !isEditing;
                const removeForProject = !projectIds.has(nodeId);
                if (!nodeEl || !nodeEl.isConnected || nodeEl.parentElement !== nodesLayer || removeForViewport || removeForProject) {
                    const removedNode = getNode(nodeId);
                    if (getVlmRenderDebugEnabled() && removedNode?.type === 'vlm') {
                        console.warn('[SimpAI Canvas][VLM node removed from DOM by viewport virtualization]', {
                            node_id: nodeId,
                            title: removedNode.title || '',
                            renderWindow,
                            nodeRect: getNodeLayoutSize(removedNode)
                        });
                    }
                    releaseNodePresentationDom?.(nodeEl);
                    if (nodeEl?.parentElement) nodeEl.remove();
                    renderedNodeElsById.delete(nodeId);
                }
            });
            let layoutChanged = false;
            const pendingMeasurements = [];
            for (const node of visibleNodes) {
                if (!renderOptions.panPreview) {
                    if (node.type === 'vlm') {
                        layoutChanged = ensureVlmNodeModeSize(node) || layoutChanged;
                    }
                    if (node.type === 'result') {
                        layoutChanged = ensureResultNodeReadableSize(node, getSelectedResultAsset(node) || node.asset || resultPreviewAspectSource(node) || node.preview) || layoutChanged;
                    }
                    if (node.type === 'media_browser') {
                        layoutChanged = ensureMediaBrowserNodeReadableSize(node) || layoutChanged;
                        const runtime = mediaBrowserRuntimeFor(node.id);
                        if (!runtime.loaded && !runtime.loading) {
                            runtime.loaded = true;
                            refreshMediaBrowserNode(node, { render: false }).catch((err) => console.warn('[SimpAI Canvas] media browser initial refresh failed', err));
                        }
                    }
                }
                const renderMode = getNodeEffectiveRenderMode(node, renderOptions);
                let nodeEl = renderedNodeElsById.get(node.id);
                if (!nodeEl || !nodeEl.isConnected || nodeEl.parentElement !== nodesLayer) {
                    nodeEl = document.createElement('div');
                    nodeEl.dataset.nodeId = node.id;
                    nodesLayer.appendChild(nodeEl);
                    renderedNodeElsById.set(node.id, nodeEl);
                }
                const renderKey = nodeRenderKey(node, renderOptions);
                const needsContentRefresh = nodeEl.__simpaiRenderKey !== renderKey;
                const vlmChatScroll = needsContentRefresh && node.type === 'vlm' && renderMode === 'full' ? captureVlmChatScroll(nodeEl) : null;
                const mediaBrowserScroll = needsContentRefresh && node.type === 'media_browser' && renderMode === 'full' && !mediaBrowserRuntimeFor(node.id).loading
                    ? captureMediaBrowserScroll(nodeEl, node.id)
                    : null;
                const batchGrid = node.type === 'batch_any' && renderMode === 'full'
                    ? nodeEl.querySelector('[data-batch-any-grid]') : null;
                const batchGridScroll = batchGrid ? { top: batchGrid.scrollTop, left: batchGrid.scrollLeft } : null;
                const preservePresetSpecialIframe = shouldPreservePresetSpecialIframe(node, nodeEl, renderMode);
                const hasOverviewBody = renderMode === 'full' && !!nodeEl.querySelector?.(':scope > .sai-node-overview-body');
                if (renderMode === 'full' && hasOverviewBody) nodeEl.__simpaiRenderKey = undefined;
                if (nodeEl.__simpaiRenderKey !== undefined && nodeEl.__simpaiRenderKey !== renderKey && !preservePresetSpecialIframe) {
                    logVlmRenderKeyChange(node, nodeEl.__simpaiRenderKey, renderKey, 'replace');
                    const replacement = document.createElement('div');
                    replacement.dataset.nodeId = node.id;
                    releaseNodePresentationDom?.(nodeEl);
                    nodeEl.replaceWith(replacement);
                    nodeEl = replacement;
                    renderedNodeElsById.set(node.id, nodeEl);
                }
                if (nodeEl.__simpaiNodeType !== node.type) {
                    nodeEl.className = `sai-canvas-node sai-canvas-node-${node.type}`;
                    nodeEl.__simpaiNodeType = node.type;
                }
                if (nodeEl.dataset.renderMode !== renderMode) nodeEl.dataset.renderMode = renderMode;
                nodeEl.classList.toggle('is-selected', node.id === getSelectedNodeId() || getSelectedNodeIds().has(node.id));
                nodeEl.classList.toggle('is-focused', node.id === getSelectedNodeId());
                nodeEl.classList.toggle('is-overview', renderMode === 'overview');
                nodeEl.classList.toggle('is-lod-placeholder', renderMode === 'overview' && !isNodeCollapsed(node));
                nodeEl.classList.toggle('is-locked', isNodeLocked(node));
                nodeEl.classList.toggle('is-ignored', isNodeIgnored(node));
                nodeEl.classList.toggle('is-collapsed', isNodeCollapsed(node));
                nodeEl.classList.toggle('is-image-frameless', node.source?.kind !== 'character_card' && isImageNodeFrameless(node));
                nodeEl.classList.toggle('is-running', isNodeVisuallyRunning(node));
                nodeEl.classList.toggle('is-scheduler-blocked', isNodeSchedulerBlocked(node));
                nodeEl.classList.toggle('is-scheduler-waiting', isNodeSchedulerWaiting(node));
                nodeEl.classList.toggle('is-result-stale', isResultStale(node));
                const isEntering = enteringNodeIds.has(node.id);
                if (isEntering || nodeEl.classList.contains?.('is-node-entering')) {
                    nodeEl.classList.toggle('is-node-entering', isEntering);
                    if (isEntering && !nodeEl.__simpaiEnterBound && typeof nodeEl.addEventListener === 'function') {
                        nodeEl.__simpaiEnterBound = true;
                        const finishEnter = () => {
                            enteringNodeIds.delete(node.id);
                            nodeEl.classList.toggle('is-node-entering', false);
                        };
                        nodeEl.addEventListener('animationend', finishEnter, { once: true });
                    }
                }
                applyNodeCustomColorVars(node, nodeEl);
                setNodeStyle(nodeEl, 'left', `${node.x || 0}px`);
                setNodeStyle(nodeEl, 'top', `${node.y || 0}px`);
                setNodeStyle(nodeEl, 'width', `${node.w || defaultNodeSize(node.type).w}px`);
                const defaultSize = defaultNodeSize(node.type);
                const storedNodeHeight = node.h || defaultSize.h;
                const measuredNodeHeight = Number(getNodeLayoutSize(node)?.h || 0);
                const preserveOverviewLayout = renderMode === 'overview' && !isNodeCollapsed(node);
                const useCollapsedPromptHeight = supportsCollapsedPromptHeight(node);
                const nodeLayoutHeight = useCollapsedPromptHeight
                    ? collapsedPromptNodeHeight(node)
                    : (preserveOverviewLayout ? Math.max(storedNodeHeight, measuredNodeHeight) : storedNodeHeight);
                setExpandedMinHeight(nodeEl, storedNodeHeight);
                setNodeStyle(nodeEl, 'minHeight', isNodeCollapsed(node) ? '' : `${nodeLayoutHeight}px`);
                setNodeStyle(nodeEl, 'height', useCollapsedPromptHeight || preserveOverviewLayout || shouldFixNodeHeight(node) ? `${nodeLayoutHeight}px` : '');
                const didRenderHtml = nodeEl.__simpaiRenderKey !== renderKey;
                if (didRenderHtml) {
                    logVlmRenderKeyChange(node, nodeEl.__simpaiRenderKey, renderKey, nodeEl.__simpaiRenderKey === undefined ? 'first-render' : 'innerHTML');
                    releaseNodePresentationDom?.(nodeEl);
                    setNodeInnerHtml(nodeEl, node, renderNodeHtml(node, renderOptions), { preservePresetSpecialIframe });
                    nodeEl.__simpaiRenderKey = renderKey;
                    ensureWorkbenchFormFieldNames(nodeEl, node.id || node.type || 'node');
                    ensureNodeCollapseButton(nodeEl, node);
                    ensureNodeResizeHandle(nodeEl, node);
                    bindNodeEvents(nodeEl, node);
                } else {
                    ensureNodeCollapseButton(nodeEl, node);
                    ensureNodeResizeHandle(nodeEl, node);
                }
                if (!nodeEl.parentElement) nodesLayer.appendChild(nodeEl);
                const layoutSignature = nodeLayoutMeasureSignature(node, renderMode);
                const shouldMeasureLayout = !renderOptions.panPreview && (
                    didRenderHtml
                    || nodeEl.__simpaiLayoutSignature !== layoutSignature
                    || !nodeLayoutRects.has(node.id)
                );
                if (shouldMeasureLayout) {
                    pendingMeasurements.push({ node, nodeEl, layoutSignature });
                }
                if (didRenderHtml && node.type === 'vlm' && renderMode === 'full') {
                    restoreVlmChatScroll(nodeEl, vlmChatScroll, node);
                    refreshVlmChatReadabilityDom(nodeEl, node);
                }
                if (node.type === 'media_browser' && renderMode === 'full' && mediaBrowserScroll) {
                    restoreMediaBrowserScroll(nodeEl, mediaBrowserScroll, node.id);
                }
                if (batchGridScroll && didRenderHtml) {
                    const grid = nodeEl.querySelector('[data-batch-any-grid]');
                    if (grid) {
                        grid.scrollTop = batchGridScroll.top;
                        grid.scrollLeft = batchGridScroll.left;
                    }
                }
                if (node.type === 'result' && renderMode === 'full') {
                    syncResultPreviewPlayerDom(node, nodeEl);
                }
                if (renderMode === 'full') syncNodePresentationDom?.(node, nodeEl);
            }
            // Read dimensions after the DOM updates, so multi-node renders share a layout pass.
            for (const { node, nodeEl, layoutSignature } of pendingMeasurements) {
                layoutChanged = rememberRenderedNodeLayout(node, nodeEl) || layoutChanged;
                nodeEl.__simpaiLayoutSignature = layoutSignature;
            }
            pruneDetachedOverlays?.();
            refreshConnectionTargetHighlights?.();
            const root = getRoot();
            const project = getProject();
            const perfStats = getPerfStats();
            if (root) {
                const renderedCount = String(visibleNodes.length);
                const totalCount = String(project.nodes.length);
                if (root.dataset.renderedNodes !== renderedCount) root.dataset.renderedNodes = renderedCount;
                if (root.dataset.totalNodes !== totalCount) root.dataset.totalNodes = totalCount;
            }
            perfStats.renderNodesMs = performanceNow() - startedAt;
            perfStats.renderedNodes = visibleNodes.length;
            perfStats.totalNodes = project.nodes.length;
            if (!renderOptions.panPreview) {
                restoreInlineTagCartAfterRender();
                syncOutpaintOverlayPosition();
            }
            if (layoutChanged) {
                if (!renderOptions.skipLayoutMinimap) {
                    if (isPanning()) scheduleMinimapRender();
                    else renderMinimap();
                }
                if (!renderOptions.skipAgentPosition) positionCanvasAgentPanel();
            }
        }

        function shouldPreservePresetSpecialIframe(node, nodeEl, renderMode) {
            return !!(
                node?.type === 'preset'
                && renderMode === 'full'
                && getPresetSpecialControllerKind(node)
                && nodeEl?.dataset?.renderMode === 'full'
                && nodeEl.querySelector?.('[data-preset-special-viewer]')
            );
        }

        function setNodeInnerHtml(nodeEl, node, html, options) {
            if (!options?.preservePresetSpecialIframe || node?.type !== 'preset') {
                nodeEl.innerHTML = html;
                return;
            }
            const oldSpecial = nodeEl.querySelector(':scope > .sai-preset-special-controller');
            if (!oldSpecial) {
                nodeEl.innerHTML = html;
                return;
            }
            const template = getDocument().createElement('template');
            template.innerHTML = html;
            const nextChildren = Array.from(template.content.childNodes);
            const specialIndex = nextChildren.findIndex(child => child.nodeType === 1 && child.matches?.('.sai-preset-special-controller'));
            if (specialIndex < 0) {
                nodeEl.innerHTML = html;
                return;
            }
            while (nodeEl.firstChild && nodeEl.firstChild !== oldSpecial) {
                nodeEl.firstChild.remove();
            }
            nextChildren.slice(0, specialIndex).forEach((child) => {
                nodeEl.insertBefore(child, oldSpecial);
            });
            while (oldSpecial.nextSibling) {
                oldSpecial.nextSibling.remove();
            }
            nextChildren.slice(specialIndex + 1).forEach((child) => {
                nodeEl.appendChild(child);
            });
            bindPresetSpecialViewerEvents(nodeEl, node);
            refreshPresetSpecialNodeDom(node, { syncViewer: false, renderKey: false });
        }

        function syncRenderedNodeElementMap() {
            const nodesLayer = getNodesLayer();
            if (!nodesLayer) return;
            if (renderedNodeElsById.size === nodesLayer.children.length
                && Array.from(renderedNodeElsById.values()).every(nodeEl => nodeEl?.parentElement === nodesLayer && nodeEl.isConnected)) return;
            renderedNodeElsById.clear();
            Array.from(nodesLayer.children || []).forEach((nodeEl) => {
                const nodeId = nodeEl?.getAttribute?.('data-node-id') || '';
                if (!nodeId || renderedNodeElsById.has(nodeId)) nodeEl.remove();
                else renderedNodeElsById.set(nodeId, nodeEl);
            });
        }

        function resetRenderedProjectDomCache() {
            for (const el of renderedNodeElsById.values()) releaseNodePresentationDom?.(el);
            resetNodePresentation?.();
            const nodesLayer = getNodesLayer();
            const groupsLayer = getGroupsLayer();
            const edgesLayer = getEdgesLayer();
            const chainRunOverlay = getChainRunOverlay();
            if (nodesLayer) {
                Array.from(renderedNodeElsById.values()).forEach((nodeEl) => {
                    if (nodeEl?.parentElement) nodeEl.remove();
                });
                Array.from(nodesLayer.children || []).forEach((nodeEl) => nodeEl.remove());
            }
            if (groupsLayer) {
                Array.from(groupsLayer.children || []).forEach((groupEl) => groupEl.remove());
            }
            clearTempEdge();
            if (edgesLayer) edgesLayer.innerHTML = '';
            setEdgeRenderCacheKey('');
            cancelEdgeIncidentIndexWarmup();
            setEdgeIncidentIndex(null);
            clearEdgeCanvas();
            if (chainRunOverlay) chainRunOverlay.hidden = true;
            renderedNodeElsById.clear();
            nodeLayoutRects.clear();
            seenProjectNodeIds.clear();
            enteringNodeIds.clear();
            trackedSpawnProject = null;
            nodeRenderCoverageRect = null;
            getMediaBrowserNodeRuntime().clear();
            getMediaBrowserScrollMemory().clear();
            getVlmChatScrollMemory().clear();
            setActiveInlineTagCartNodeId('');
            invalidateMinimapStaticCache();
            invalidateNodeSpatialIndex();
            pruneDetachedOverlays?.();
        }

        function shouldForceFullNodeRender(node) {
            if (!node) return false;
            const selectedNodeIds = typeof getSelectedNodeIds === 'function' ? getSelectedNodeIds() : null;
            if (node.id === getSelectedNodeId?.()
                || selectedNodeIds?.has?.(node.id)
                || (Array.isArray(selectedNodeIds) && selectedNodeIds.includes(node.id))) return true;
            if (getConnectingFromId?.() === node.id) return true;
            if (isDraggingNode?.(node.id) || getNodeResizeNodeId?.() === node.id) return true;
            const inlineTagCartNodeId = getActiveInlineTagCartNodeId?.();
            if (inlineTagCartNodeId && inlineTagCartNodeId === node.id) return true;
            return !!isNodeVisuallyRunning?.(node) || !!isResultRefreshing?.(node);
        }

        function getNodeEffectiveRenderMode(node, options) {
            const renderMode = typeof getCanvasRenderMode === 'function' ? getCanvasRenderMode() : 'full';
            if (options?.panPreview && renderMode !== 'overview') {
                const nodeEl = renderedNodeElsById.get(node?.id || '');
                const existingMode = nodeEl?.isConnected && nodeEl.parentElement === getNodesLayer()
                    ? nodeEl.dataset?.renderMode
                    : '';
                return existingMode || 'overview';
            }
            return renderMode === 'overview' && !shouldForceFullNodeRender(node) ? 'overview' : 'full';
        }

        function isVisibleWorldRectCoveredByRenderedNodes() {
            return rectContainsRect(nodeRenderCoverageRect, getVisibleWorldRect?.() || getNodeRenderWorldRect(), 16);
        }

        function nodeRenderKey(node, options) {
            const renderMode = getNodeEffectiveRenderMode(node, options);
            const signature = renderMode === 'overview' ? nodeOverviewRenderSignature(node) : nodeRenderSignature(node);
            const language = String(getLanguageState?.()?.__lang || '');
            return `${renderMode}|${signature}|collapsed:${isNodeCollapsed(node) ? '1' : '0'}|language:${language}`;
        }

        function invalidateRenderedNode(nodeId) {
            const id = String(nodeId || '');
            if (!id) return;
            const nodeEl = renderedNodeElsById.get(id) || getNodesLayer()?.querySelector?.(`[data-node-id="${cssEscape(id)}"]`);
            if (nodeEl) nodeEl.__simpaiRenderKey = undefined;
        }

        function updateNodePositionDom(ids) {
            const nodesLayer = getNodesLayer();
            if (!nodesLayer) return;
            const pendingMeasurements = [];
            (ids || []).forEach((id) => {
                const node = getNode(id);
                const escapedId = typeof cssEscape === 'function' ? cssEscape(id) : String(id);
                const cached = renderedNodeElsById.get(id);
                const nodeEl = node ? (cached?.parentElement === nodesLayer ? cached : nodesLayer.querySelector(`[data-node-id="${escapedId}"]`)) : null;
                if (!node || !nodeEl) return;
                setNodeStyle(nodeEl, 'left', `${node.x || 0}px`);
                setNodeStyle(nodeEl, 'top', `${node.y || 0}px`);
                setNodeStyle(nodeEl, 'width', `${node.w || defaultNodeSize(node.type).w}px`);
                const renderMode = nodeEl.dataset.renderMode || getNodeEffectiveRenderMode(node);
                const defaultSize = defaultNodeSize(node.type);
                const storedNodeHeight = node.h || defaultSize.h;
                const measuredNodeHeight = Number(getNodeLayoutSize(node)?.h || 0);
                const preserveOverviewLayout = renderMode === 'overview' && !isNodeCollapsed(node);
                const useCollapsedPromptHeight = supportsCollapsedPromptHeight(node);
                const nodeLayoutHeight = useCollapsedPromptHeight
                    ? collapsedPromptNodeHeight(node)
                    : (preserveOverviewLayout ? Math.max(storedNodeHeight, measuredNodeHeight) : storedNodeHeight);
                applyNodeCustomColorVars(node, nodeEl);
                nodeEl.classList.toggle('is-lod-placeholder', preserveOverviewLayout);
                setExpandedMinHeight(nodeEl, storedNodeHeight);
                setNodeStyle(nodeEl, 'minHeight', isNodeCollapsed(node) ? '' : `${nodeLayoutHeight}px`);
                setNodeStyle(nodeEl, 'height', useCollapsedPromptHeight || preserveOverviewLayout || shouldFixNodeHeight(node) ? `${nodeLayoutHeight}px` : '');
                pendingMeasurements.push({ node, nodeEl });
            });
            pendingMeasurements.forEach(({ node, nodeEl }) => rememberRenderedNodeLayout(node, nodeEl));
            positionCanvasAgentPanel();
        }

        function rememberRenderedNodeLayout(node, nodeEl) {
            if (!node || !nodeEl) return false;
            if (nodeEl.dataset.renderMode === 'overview') return false;
            const measuredW = Math.round(Number(nodeEl.offsetWidth || 0));
            const measuredH = Math.round(Number(nodeEl.offsetHeight || 0));
            if (!measuredW || !measuredH) return false;
            const previous = nodeLayoutRects.get(node.id || '');
            if (previous && Math.abs(previous.w - measuredW) < 1 && Math.abs(previous.h - measuredH) < 1) return false;
            nodeLayoutRects.set(node.id, { w: measuredW, h: measuredH });
            refreshNodeSpatialIndexRecord(node);
            return true;
        }

        function refreshNodeLayoutForAgent(nodeId, delayMs, options) {
            const nodesLayer = getNodesLayer();
            if (!nodeId || !nodesLayer) return;
            const project = getProject();
            const originalNode = getNode(nodeId);
            const run = () => {
                const node = getNode(nodeId);
                if (getProject() !== project || node !== originalNode || getNodesLayer() !== nodesLayer) return;
                const escapedId = typeof cssEscape === 'function'
                    ? cssEscape(nodeId)
                    : String(nodeId);
                const nodeEl = node ? nodesLayer.querySelector(`[data-node-id="${escapedId}"]`) : null;
                if (!node || !nodeEl) return;
                const changed = rememberRenderedNodeLayout(node, nodeEl);
                if (changed) {
                    if (typeof renderMinimap === 'function') renderMinimap();
                }
                if ((changed || options?.portsChanged) && typeof renderEdges === 'function') renderEdges();
                if (typeof positionCanvasAgentPanel === 'function') positionCanvasAgentPanel();
            };
            if (delayMs && delayMs > 0) {
                if (typeof setTimeout === 'function') return setTimeout(run, delayMs);
                return run();
            }
            if (typeof requestAnimationFrame === 'function') return requestAnimationFrame(run);
            return run();
        }

        function nodeLayoutMeasureSignature(node, renderMode) {
            const defaults = defaultNodeSize(node?.type);
            return [
                node?.type || '',
                renderMode || '',
                isNodeCollapsed(node) ? 1 : 0,
                Number(node?.w || defaults.w),
                Number(node?.h || defaults.h),
                supportsCollapsedPromptHeight(node) ? collapsedPromptNodeHeight(node) : Number(node?.collapsed_h || 0)
            ].join(':');
        }

        return {
            renderNodes,
            resetRenderedProjectDomCache,
            nodeRenderKey,
            getNodeEffectiveRenderMode,
            isVisibleWorldRectCoveredByRenderedNodes,
            invalidateRenderedNode,
            updateNodePositionDom,
            rememberRenderedNodeLayout,
            refreshNodeLayoutForAgent,
            getRenderedNodeElement: (id) => renderedNodeElsById.get(id),
            getMeasuredNodeLayout: (id) => nodeLayoutRects.get(id),
            getNodeLayoutCacheSize: () => nodeLayoutRects.size,
            getNodeRenderCoverageRect: () => nodeRenderCoverageRect,
            setNodeRenderCoverageRect: (rect) => { nodeRenderCoverageRect = rect; }
        };
    }

    window.SimpAICanvasWorkbenchNodeRender = Object.assign({}, window.SimpAICanvasWorkbenchNodeRender || {}, {
        createCanvasNodeRenderController
    });
})();
