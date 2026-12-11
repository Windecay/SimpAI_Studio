(function () {
    'use strict';

    function createCanvasModelConfigCatalogController(context) {
        const scope = context?.modelConfigCatalogSource || context || {};
        const nodeSource = scope.nodeSource || {};
        const requestSource = scope.requestSource || {};
        const catalogSource = scope.catalogSource || {};
        const patchSource = scope.patchSource || {};
        const historySource = scope.historySource || {};
        const persistenceSource = scope.persistenceSource || {};
        const renderSource = scope.renderSource || {};
        const timeSource = scope.timeSource || {};
        const diagnosticSource = scope.diagnosticSource || {};
        const call = (source, name, fallback, ...args) => typeof source[name] === 'function'
            ? source[name](...args) : fallback;
        const scheduleSave = () => call(persistenceSource, 'scheduleSave', undefined);
        const renderAll = () => call(renderSource, 'renderAll', undefined, { inspector: false });
        const warn = (...args) => call(diagnosticSource, 'warn', undefined, ...args);
        const buildConfigStatePatch = (...args) => call(patchSource, 'buildConfigStatePatch', {}, ...args);
        const catalogRequests = new WeakMap();

        function mergeChoices(items) {
            const merged = [];
            (items || []).forEach((item) => {
                const text = String(item || '').trim();
                if (text && !merged.includes(text)) merged.push(text);
            });
            return merged;
        }

        function getPresetDefaultLoraModels(defaults) {
            const loras = Array.isArray(defaults?.loras) ? defaults.loras : [];
            return loras
                .map(item => item && item.model ? item.model : '')
                .filter(item => item && item !== 'None');
        }

        function getModelChoices(node) {
            const defaults = node?.config?.defaults || {};
            const values = node?.config?.values || {};
            const globalCatalog = call(catalogSource, 'getGlobalModelCatalog', {});
            const catalog = node?.config?.catalog || globalCatalog || {};
            const presetLoras = getPresetDefaultLoraModels(defaults);
            const selectedLoras = getPresetDefaultLoraModels(values);
            return {
                base_model: mergeChoices([defaults.base_model || '', ...(catalog.model_filenames || []), values.base_model]),
                refiner_model: mergeChoices(['None', defaults.refiner_model || '', ...(catalog.refiner_filenames || []), values.refiner_model]),
                clip_model: mergeChoices([defaults.clip_model || 'Default (model)', ...(catalog.clip_filenames || []), values.clip_model]),
                pe_model: mergeChoices(['None', ...(catalog.pe_filenames || []), values.pe_model]),
                pe_enabled: !!catalog.pe_enabled,
                ...(catalog.pe_fixed_label ? { pe_fixed_label: catalog.pe_fixed_label } : {}),
                vae: mergeChoices([defaults.vae || 'Default (model)', ...(catalog.vae_filenames || []), values.vae]),
                upscale_model: mergeChoices([defaults.upscale_model || 'default', ...(catalog.upscale_model_filenames || []), values.upscale_model]),
                lora: mergeChoices(['None', ...presetLoras, ...(catalog.lora_filenames || []), ...selectedLoras])
            };
        }

        function modelConfigUsesFilter(node) {
            return !(node?.config && node.config.use_model_filter === false);
        }

        async function refreshModelConfigCatalog(configNode, presetNode) {
            if (!configNode || !presetNode || configNode.config_kind !== 'models') return;
            const useModelFilter = modelConfigUsesFilter(configNode);
            const request = {};
            catalogRequests.set(configNode, request);
            const isCurrentRequest = () => catalogRequests.get(configNode) === request
                && call(nodeSource, 'getNode', null, configNode.id) === configNode
                && call(nodeSource, 'getConfigTargetPreset', null, configNode) === presetNode
                && modelConfigUsesFilter(configNode) === useModelFilter;
            let response;
            try {
                response = await call(requestSource, 'sendCanvasModelCatalogRequest', null,
                    presetNode, { use_model_filter: useModelFilter });
            } catch (err) {
                if (isCurrentRequest()) throw err;
                return;
            }
            if (!isCurrentRequest()) return;
            if (!response?.ok || !response.catalog) {
                warn('[SimpAI Canvas] model catalog refresh failed', response);
                return;
            }
            Object.assign(configNode, buildConfigStatePatch(configNode, {
                configPatch: {
                    catalog: response.catalog,
                    catalog_updated_at: call(timeSource, 'nowIso', '')
                }
            }));
            scheduleSave();
            renderAll();
        }

        function setModelConfigFilter(nodeId, enabled) {
            const node = call(nodeSource, 'getNode', null, nodeId);
            if (!node || node.type !== 'config' || node.config_kind !== 'models') return;
            if (call(nodeSource, 'isNodeLocked', false, node)) return;
            call(historySource, 'pushHistoryBatch', undefined, `config-model-filter:${nodeId}`, 'Edit model filter');
            Object.assign(node, buildConfigStatePatch(node, {
                configPatch: { use_model_filter: !!enabled },
                touchUpdatedAt: true
            }));
            scheduleSave();
            const targetPreset = call(nodeSource, 'getConfigTargetPreset', null, node);
            if (targetPreset) {
                refreshModelConfigCatalog(node, targetPreset).catch((err) => {
                    warn('[SimpAI Canvas] model filter refresh failed', err);
                    renderAll();
                });
            } else {
                renderAll();
            }
        }

        return { getModelChoices, modelConfigUsesFilter, refreshModelConfigCatalog, setModelConfigFilter };
    }

    window.SimpAICanvasWorkbenchModelConfigCatalog = Object.assign(
        {}, window.SimpAICanvasWorkbenchModelConfigCatalog || {}, { createCanvasModelConfigCatalogController }
    );
})();
