(function () {
    'use strict';

    function createCanvasProjectPersistenceController(context) {
        const scope = context?.projectPersistenceSource || context || {};
        const languageSource = scope.languageSource || {};
        const projectSource = scope.projectSource || {};
        const storageSource = scope.storageSource || {};
        const patchSource = scope.patchSource || {};
        const serializationSource = scope.serializationSource || {};
        const backendSource = scope.backendSource || {};
        const assetSource = scope.assetSource || {};
        const selectionSource = scope.selectionSource || {};
        const historySource = scope.historySource || {};
        const renderSource = scope.renderSource || {};
        const domSource = scope.domSource || {};
        const modelSource = scope.modelSource || {};
        const uiSource = scope.uiSource || {};
        const timeSource = scope.timeSource || {};
        const interactionSource = scope.interactionSource || {};
        const runtimeSource = scope.runtimeSource || {};
        const callbackSources = {
            getProject: projectSource,
            isProjectOpen: projectSource,
            setProject: projectSource,
            getDefaultProjectId: projectSource,
            getBackendLoadedStorageKey: projectSource,
            setBackendLoadedStorageKey: projectSource,
            isProjectEmpty: projectSource,
            sanitizeProject: projectSource,
            createDefaultProject: projectSource,
            loadProject: projectSource,
            getStorage: storageSource,
            getStorageScope: storageSource,
            getCurrentStorageScope: storageSource,
            getStorageKey: storageSource,
            getStorageBaseKey: storageSource,
            setStorageScope: storageSource,
            setStorageBaseKey: storageSource,
            setStorageKey: storageSource,
            sanitizeStoragePart: storageSource,
            buildProjectStorageInfoPatch: patchSource,
            buildProjectUpdatedAtPatch: patchSource,
            buildProjectStoragePatch: patchSource,
            projectStoreBuildProjectStorageInfo: patchSource,
            projectStoreCompactProjectForStorage: serializationSource,
            cloneRunValue: serializationSource,
            buildVlmChatStoragePatch: serializationSource,
            sendCanvasProjectSaveRequest: backendSource,
            sendCanvasProjectLoadRequest: backendSource,
            materializeInlineProjectAssets: assetSource,
            syncCanvasProjectAssetRoot: assetSource,
            setCanvasProjectAssetRoot: assetSource,
            resetSelectionState: selectionSource,
            resetHistory: historySource,
            resetRenderedProjectDomCache: renderSource,
            renderAll: renderSource,
            resetGalleryFrostReveals: renderSource,
            invalidateMinimapStaticCache: renderSource,
            invalidateNodeSpatialIndex: renderSource,
            getRoot: domSource,
            scheduleAutoPresetModelChecks: modelSource,
            renderStatus: uiSource,
            setProjectSaveState: uiSource,
            showToast: uiSource,
            warn: uiSource,
            nowIso: timeSource,
            parseDate: timeSource,
            performanceNow: timeSource,
            hasActivePointerInteraction: interactionSource,
            getSuppressWheelUntil: interactionSource
        };
        const t = typeof languageSource.t === 'function' ? languageSource.t : ((en, cn) => cn || en);
        const call = (name, fallback, ...args) => {
            const sourceObject = callbackSources[name] || {};
            return typeof sourceObject[name] === 'function' ? sourceObject[name](...args) : fallback;
        };
        const warn = typeof uiSource.warn === 'function'
            ? uiSource.warn
            : (...args) => {
                if (typeof console !== 'undefined' && console.warn) console.warn(...args);
            };
        let saveTimer = 0;
        let viewportSaveTimer = 0;
        let backendLoadSequence = 0;
        const diskSaves = new WeakMap();
        const diskSaveCounts = new Map();
        const conflicts = new WeakSet();
        let saveSequence = 0;

        function browserCacheBaseKey(scope) {
            const targetScope = scope || call('getCurrentStorageScope', null, []) || call('getStorageScope', {}, []);
            return call('getStorageKey', call('getStorageBaseKey', '', []), targetScope);
        }

        function browserCacheProjectId(value) {
            const source = String(value || call('getDefaultProjectId', 'default', []) || 'default');
            const id = call('sanitizeStoragePart', source, source);
            return String(id || 'default').replace(/[:]/g, '_') || 'default';
        }

        function browserCacheActiveProjectIdKey(scope) {
            return `${browserCacheBaseKey(scope)}:active_project_id`;
        }

        function browserCacheProjectIndexKey(scope) {
            return `${browserCacheBaseKey(scope)}:project_index`;
        }

        function browserCacheProjectKey(projectIdValue, scope) {
            return `${browserCacheBaseKey(scope)}:project:${browserCacheProjectId(projectIdValue)}`;
        }

        function browserCacheProjectScope(scope) {
            const targetScope = scope || call('getCurrentStorageScope', null, []) || call('getStorageScope', {}, []);
            return Object.assign({}, targetScope, { allowLegacyFallback: false });
        }

        function browserCacheActiveProjectId(scope) {
            try {
                const raw = String(call('getStorage', null, [])?.getItem(browserCacheActiveProjectIdKey(scope)) || '').trim();
                return raw ? browserCacheProjectId(raw) : '';
            } catch (err) {
                return '';
            }
        }

        function browserCacheProjectIndex(scope) {
            try {
                const parsed = JSON.parse(call('getStorage', null, [])?.getItem(browserCacheProjectIndexKey(scope)) || '{}');
                return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : {};
            } catch (err) {
                return {};
            }
        }

        function cachedProjectEntries() {
            const scope = call('getStorageScope', {}, []);
            const storage = call('getStorage', null, []);
            return Object.entries(browserCacheProjectIndex(scope)).flatMap(([id, item]) => {
                try {
                    if (!storage?.getItem(browserCacheProjectKey(id, scope))) return [];
                    return [{ project_id: id, updated_at: item?.updated_at || '', cached: true }];
                } catch { return []; }
            });
        }

        function rememberBrowserCacheProject(projectIdValue, key, scope) {
            const id = browserCacheProjectId(projectIdValue);
            if (!id || !key) return;
            try {
                const index = browserCacheProjectIndex(scope);
                index[id] = { key, updated_at: call('nowIso', '', []) };
                call('getStorage', null, [])?.setItem(browserCacheProjectIndexKey(scope), JSON.stringify(index));
            } catch (err) {
                warn('[SimpAI Canvas] failed to update browser cache project index:', err);
            }
        }

        function setActiveBrowserCacheProject(projectIdValue, scope) {
            const targetScope = scope || call('getCurrentStorageScope', null, []) || call('getStorageScope', {}, []);
            const id = browserCacheProjectId(projectIdValue);
            const baseKey = browserCacheBaseKey(targetScope);
            const projectKey = browserCacheProjectKey(id, targetScope);
            call('setStorageBaseKey', null, baseKey);
            call('setStorageKey', null, projectKey);
            try {
                call('getStorage', null, [])?.setItem(browserCacheActiveProjectIdKey(targetScope), id);
            } catch (err) {
                warn('[SimpAI Canvas] failed to update active browser cache project:', err);
            }
            rememberBrowserCacheProject(id, projectKey, targetScope);
            return projectKey;
        }

        function initialBrowserStorageKey(scope) {
            const baseKey = browserCacheBaseKey(scope);
            const activeId = browserCacheActiveProjectId(scope);
            if (activeId) {
                const activeKey = browserCacheProjectKey(activeId, scope);
                try {
                    if (call('getStorage', null, [])?.getItem(activeKey)) return activeKey;
                } catch (err) {}
            }
            return baseKey;
        }

        function scheduleSave() {
            const candidate = getProject();
            const scopeKey = browserCacheBaseKey(call('getStorageScope', {}, []));
            const sequence = ++saveSequence;
            call('setProjectSaveState', null, getProject(), conflicts.has(getProject()) ? 'conflict' : 'pending');
            if (saveTimer && typeof runtimeSource.clearTimeout === 'function') {
                runtimeSource.clearTimeout(saveTimer);
            }
            if (typeof runtimeSource.setTimeout !== 'function') {
                saveTimer = 0;
                return saveTimer;
            }
            saveTimer = runtimeSource.setTimeout(() => {
                if (sequence !== saveSequence) return;
                if (!isCurrentProjectRequest(candidate, scopeKey)) { saveTimer = 0; return; }
                const activePointerInteraction = !!call('hasActivePointerInteraction', false, []);
                const suppressUntil = Number(call('getSuppressWheelUntil', 0, [])) || 0;
                const currentTime = Number(call('performanceNow', 0, [])) || 0;
                if (activePointerInteraction || currentTime < suppressUntil) {
                    scheduleSave();
                    return;
                }
                saveTimer = 0;
                return Promise.resolve(saveProject(true)).catch((err) => {
                    warn('[SimpAI Canvas] autosave failed:', err);
                });
            }, 320);
            return saveTimer;
        }

        function scheduleViewportSave() {
            const candidate = getProject();
            const scopeKey = browserCacheBaseKey(call('getStorageScope', {}, []));
            if (viewportSaveTimer && typeof runtimeSource.clearTimeout === 'function') {
                runtimeSource.clearTimeout(viewportSaveTimer);
            }
            if (typeof runtimeSource.setTimeout !== 'function') {
                viewportSaveTimer = 0;
                return viewportSaveTimer;
            }
            viewportSaveTimer = runtimeSource.setTimeout(() => {
                viewportSaveTimer = 0;
                if (!isCurrentProjectRequest(candidate, scopeKey)) return;
                scheduleSave();
            }, 1500);
            return viewportSaveTimer;
        }

        function getProject() {
            return call('getProject', {}, []) || {};
        }

        function isCurrentProjectRequest(candidate, scopeKey) {
            return getProject() === candidate
                && browserCacheBaseKey(call('getStorageScope', {}, [])) === scopeKey;
        }

        function touchProject(project) {
            const timestamp = call('nowIso', '', []);
            const patch = call('buildProjectUpdatedAtPatch', { updated_at: timestamp }, project, {
                nowIso: () => timestamp
            });
            Object.assign(project, patch && typeof patch === 'object' && Object.keys(patch).length
                ? patch : { updated_at: timestamp });
            return project;
        }

        function mutate(options) {
            touchProject(getProject());
            call('invalidateMinimapStaticCache', null, []);
            call('invalidateNodeSpatialIndex', null, []);
            scheduleSave();
            call('renderAll', null, options || {});
        }

        function applyProjectStorage(project, storage, options) {
            const fallback = {
                storage: storage && typeof storage === 'object' && !Array.isArray(storage) ? storage : {}
            };
            const patch = call('buildProjectStoragePatch', null, project, storage, options || {});
            const usablePatch = patch
                && typeof patch === 'object'
                && Object.prototype.hasOwnProperty.call(patch, 'storage')
                && patch.storage
                && typeof patch.storage === 'object'
                && !Array.isArray(patch.storage)
                ? patch
                : fallback;
            Object.assign(project, usablePatch);
            return project;
        }

        function projectId() {
            return getProject().id || call('getDefaultProjectId', 'default', []) || 'default';
        }

        function projectContentWeight(candidate) {
            const project = candidate || {};
            return (Array.isArray(project.nodes) ? project.nodes.length : 0)
                + (Array.isArray(project.edges) ? project.edges.length : 0)
                + (Array.isArray(project.groups) ? project.groups.length : 0)
                + (Array.isArray(project.runs) ? project.runs.length : 0);
        }

        function projectTimestamp(candidate) {
            const project = candidate || {};
            const values = [project.updated_at, project.modified_at, project.created_at];
            for (const value of values) {
                const time = call('parseDate', NaN, value || '');
                if (Number.isFinite(time) && time > 0) return time;
            }
            return 0;
        }

        function projectIsEmpty(candidate) {
            const project = candidate || getProject() || {};
            return !(Array.isArray(project.nodes) && project.nodes.length)
                && !(Array.isArray(project.edges) && project.edges.length)
                && !(Array.isArray(project.groups) && project.groups.length)
                && !(Array.isArray(project.runs) && project.runs.length);
        }

        function browserBackendProjectDecision(incoming, options) {
            const opts = options || {};
            const local = getProject();
            const base = {
                force: !!opts.force,
                keepBrowser: false,
                reason: ''
            };
            if (opts.force) return Object.assign(base, { reason: 'force_load' });
            const emptyCheck = typeof projectSource.isProjectEmpty === 'function' ? projectSource.isProjectEmpty : projectIsEmpty;
            const storageKey = call('getStorageKey', '', []);
            if (emptyCheck(local)) {
                let cachedProject = null;
                try {
                    const storage = call('getStorage', null, []);
                    const cacheKey = local.storage?.key || browserCacheProjectKey(local.id);
                    cachedProject = JSON.parse(storage?.getItem(cacheKey) || 'null');
                } catch (err) {}
                if (!local.id || cachedProject?.id !== local.id || !Array.isArray(cachedProject.nodes)) {
                    return Object.assign(base, { reason: 'local_empty' });
                }
            }
            const localWeight = projectContentWeight(local);
            const incomingWeight = projectContentWeight(incoming);
            const localIsDemo = localWeight > 0 && !!local.settings?.__demo_initialized;
            const incomingIsDemo = !!incoming?.settings?.__demo_initialized;
            if (opts.backendFound === false) {
                return Object.assign(base, { keepBrowser: true, reason: localIsDemo ? 'backend_missing_keep_demo' : 'backend_missing_keep_browser' });
            }
            if (localIsDemo && !incomingIsDemo && incomingWeight > 0) {
                return Object.assign(base, { reason: 'local_demo_backend_has_content' });
            }
            const storage = local.storage || {};
            const localIsBrowserCache = storage.kind === 'browser_local_storage_cache' || storage.key === storageKey;
            const localTime = projectTimestamp(local);
            const incomingTime = projectTimestamp(incoming);
            if (localTime && incomingTime) {
                if (localTime > incomingTime + 1000) return Object.assign(base, { keepBrowser: true, reason: 'browser_newer' });
                if (localIsBrowserCache && !localIsDemo && localTime >= incomingTime - 1000) {
                    return Object.assign(base, { keepBrowser: true, reason: 'browser_cache_not_older' });
                }
                return Object.assign(base, { reason: 'backend_newer' });
            }
            if (localTime && !incomingTime) return Object.assign(base, { keepBrowser: true, reason: 'backend_missing_timestamp' });
            if (localWeight > 0 && incomingWeight === 0) return Object.assign(base, { keepBrowser: true, reason: 'backend_empty' });
            return Object.assign(base, { reason: 'backend_preferred_by_default' });
        }

        function buildProjectStorageInfo(key, storageScope, migrated) {
            const nextScope = storageScope || call('getStorageScope', {}, []);
            const factoryPatch = call('buildProjectStorageInfoPatch', null, key, nextScope, {
                t,
                migrated: !!migrated
            });
            if (factoryPatch && typeof factoryPatch === 'object') return factoryPatch;
            const projectStorePatch = call('projectStoreBuildProjectStorageInfo', null, key, nextScope, migrated);
            if (projectStorePatch && typeof projectStorePatch === 'object') return projectStorePatch;
            return {
                kind: 'browser_local_storage_cache',
                key,
                scope: nextScope?.mode || 'local',
                owner: nextScope?.owner || 'local',
                label: nextScope?.label || '',
                location: nextScope?.cacheLocation || t('Browser localStorage cache', '浏览器 localStorage 缓存'),
                migrated_from_legacy: !!migrated
            };
        }

        function storageDisplayLocation() {
            const storage = getProject().storage || {};
            const storageScope = call('getStorageScope', {}, []);
            if (storage.kind === 'user_directory') return storage.location || storageScope.location;
            return t('Browser localStorage cache', '浏览器 localStorage 缓存');
        }

        function storageDisplayPath() {
            const project = getProject();
            const storage = project.storage || {};
            if (storage.path) return storage.path;
            return storage.key || call('getStorageKey', '', []);
        }

        function compactProjectForStorage(source, options) {
            const cloneValue = (...args) => call('cloneRunValue', args[0], ...args);
            const compactOptions = Object.assign({}, options || {}, {
                cloneValue,
                projectId: call('getDefaultProjectId', 'default', []),
                buildVlmChatStoragePatch: (...args) => call('buildVlmChatStoragePatch', undefined, ...args)
            });
            if (typeof serializationSource.projectStoreCompactProjectForStorage === 'function') {
                return call('projectStoreCompactProjectForStorage', null, source, compactOptions);
            }
            const createDefaultProject = () => call('createDefaultProject', {}, []);
            return cloneValue(source || createDefaultProject(), createDefaultProject());
        }

        function saveProjectToBrowserCache(context) {
            const currentProject = getProject();
            if (!call('isProjectOpen', true, currentProject.id)) return true;
            const storageScope = call('getStorageScope', {}, []);
            const cacheKey = setActiveBrowserCacheProject(projectId(), storageScope);
            applyProjectStorage(currentProject, Object.assign(
                {},
                currentProject.storage || {},
                buildProjectStorageInfo(cacheKey, storageScope, currentProject.storage?.migrated_from_legacy)
            ));
            const attempts = [
                { stripAllMaterializedDataUrls: true, maxInlineDataUrlChars: 1800000 },
                { stripAllMaterializedDataUrls: true, maxInlineDataUrlChars: 260000, runHistoryLimit: 4 },
                { stripAllMaterializedDataUrls: true, maxInlineDataUrlChars: 0, runHistoryLimit: 0 }
            ];
            let lastError = null;
            try {
                const storage = call('getStorage', null, []);
                if (!storage || typeof storage.setItem !== 'function') throw new Error('browser cache storage is unavailable');
                for (const options of attempts) {
                    try {
                        const compact = compactProjectForStorage(currentProject, Object.assign({}, options, { stripStorage: false }));
                        storage.setItem(cacheKey, JSON.stringify(compact));
                        call('setProjectSaveState', null, currentProject, conflicts.has(currentProject) ? 'conflict' : 'cached');
                        return true;
                    } catch (err) {
                        lastError = err;
                    }
                }
            } catch (err) {
                lastError = err;
            }
            warn('[SimpAI Canvas] browser cache save failed after compaction:', lastError);
            call('setProjectSaveState', null, currentProject, 'error');
            return false;
        }

        function cacheBackgroundRunResponse(job, response) {
            const scope = call('getStorageScope', {}, []);
            if (browserCacheBaseKey(scope) !== job.scope) return false;
            const key = browserCacheProjectKey(job.projectId, scope);
            const storage = call('getStorage', null, []);
            const receipt = { ...response };
            delete receipt.preview_stream;
            delete receipt.preview_frames;
            const attach = project => {
                const run = (project?.runs || []).find(item => item.id === job.runId);
                const result = window.SimpAICanvasWorkbenchRunPolling?.getProjectRunResult?.(project, job.resultNodeId)
                    || (project?.nodes || []).find(item => item.id === job.resultNodeId);
                const recoveredIdentity = job.legacyIdentityConfirmed && run?.request_identity === job.legacyRequestIdentity;
                if (!run || !result || result.producer?.run_id !== job.runId
                    || (run.run_token || '') !== job.runToken || (result.producer?.run_token || '') !== job.runToken
                    || (run.request_identity && run.request_identity !== job.identity && !recoveredIdentity)) return false;
                if (recoveredIdentity) run.request_identity = job.identity;
                run.background_response = receipt;
                touchProject(project);
                return true;
            };
            attach(job.project);
            try {
                const cached = JSON.parse(storage?.getItem(key) || 'null');
                if (!attach(cached)) return false;
                storage.setItem(key, JSON.stringify(cached));
                return true;
            } catch (err) {
                warn('[SimpAI Canvas] background task receipt cache failed:', err);
                return false;
            }
        }

        async function saveProject(silent, options) {
            const settings = options || {};
            const diskRequested = settings.persist === true || (!silent && settings.persist !== false);
            if (!call('isProjectOpen', true, getProject().id)) return !diskRequested;
            if (diskRequested && !settings.queuedSave) {
                const candidate = getProject();
                const diskKey = JSON.stringify([browserCacheBaseKey(call('getStorageScope', {}, [])), candidate.id]);
                diskSaveCounts.set(diskKey, (diskSaveCounts.get(diskKey) || 0) + 1);
                const previous = diskSaves.get(candidate);
                const perform = () => getProject() === candidate ? saveProject(silent, { ...settings, queuedSave: true }) : false;
                const operation = previous ? previous.catch(() => {}).then(perform) : perform();
                diskSaves.set(candidate, operation);
                try { return await operation; }
                finally {
                    if (diskSaves.get(candidate) === operation) diskSaves.delete(candidate);
                    const remaining = (diskSaveCounts.get(diskKey) || 1) - 1;
                    if (remaining) diskSaveCounts.set(diskKey, remaining); else diskSaveCounts.delete(diskKey);
                }
            }
            let savingProject = null;
            try {
                const opts = options || {};
                const persistToDisk = opts.persist === true || (!silent && opts.persist !== false);
                syncStorageScope({ silent: true });
                const currentProject = getProject();
                savingProject = currentProject;
                touchProject(currentProject);
                const storageScope = call('getStorageScope', {}, []);
                const scopeKey = browserCacheBaseKey(storageScope);
                const storageKey = call('getStorageKey', '', []);
                applyProjectStorage(currentProject, buildProjectStorageInfo(storageKey, storageScope));
                call('setProjectSaveState', null, currentProject, 'saving');
                await call('materializeInlineProjectAssets', null, []);
                if (!isCurrentProjectRequest(currentProject, scopeKey)) return false;
                const cached = saveProjectToBrowserCache({ reason: 'save_project_start', persistToDisk });
                if (!persistToDisk) {
                    if (!cached) {
                        if (!silent) call('showToast', null, t('Browser cache save failed; project is too large for localStorage.', '浏览器缓存保存失败：项目内容超过 localStorage 容量。'));
                        call('renderStatus', null, []);
                        return false;
                    }
                    if (!silent) {
                        call('showToast', null, t('Cached to {location} · {scope}', '已暂存到 {location} · {scope}')
                            .replace('{location}', storageScope.cacheLocation)
                            .replace('{scope}', storageScope.label));
                    }
                    call('renderStatus', null, []);
                    return true;
                }
                const projectPayload = {
                    project_id: currentProject.id || projectId(),
                    project: compactProjectForStorage(currentProject, { stripAllMaterializedDataUrls: true }),
                    backup_existing: !!opts.backupExisting,
                    expected_revision: currentProject.storage_revision ?? ''
                };
                const submittedTimestamp = currentProject.updated_at;
                call('setProjectSaveState', null, currentProject, 'saving');
                let directResult = null;
                try {
                    directResult = await call('sendCanvasProjectSaveRequest', null, projectPayload);
                } catch (err) {
                    warn('[SimpAI Canvas] backend save failed; browser cache result retained:', err);
                }
                if (directResult?.ok && typeof directResult.project?.storage_revision === 'string'
                    && browserCacheBaseKey(call('getStorageScope', {}, [])) === scopeKey) {
                    const previousRevision = currentProject.storage_revision;
                    currentProject.storage_revision = directResult.project.storage_revision;
                    // Update only the receipt metadata if this project was left while saving.
                    if (getProject() !== currentProject) {
                        const storage = call('getStorage', null, []);
                        const key = browserCacheProjectKey(currentProject.id, storageScope);
                        try {
                            const draft = JSON.parse(storage?.getItem(key) || 'null');
                            if (draft?.id === currentProject.id && draft.storage_revision === previousRevision) {
                                draft.storage_revision = currentProject.storage_revision;
                                storage.setItem(key, JSON.stringify(draft));
                            }
                        } catch (err) { warn('[SimpAI Canvas] saved revision cache update failed:', err); }
                    }
                }
                if (!isCurrentProjectRequest(currentProject, scopeKey)) return !!directResult?.ok;
                if (directResult && directResult.ok) {
                    if (typeof directResult.project?.storage_revision === 'string') currentProject.storage_revision = directResult.project.storage_revision;
                    conflicts.delete(currentProject);
                    const snapshotStillCurrent = submittedTimestamp === currentProject.updated_at;
                    // The response describes the submitted snapshot, not edits made while saving.
                    const savedStorage = directResult.storage || directResult.project?.storage;
                    if (savedStorage && typeof savedStorage === 'object') applyProjectStorage(currentProject, savedStorage);
                    call('syncCanvasProjectAssetRoot', null, currentProject);
                    touchProject(currentProject);
                    const latestCached = saveProjectToBrowserCache({ reason: 'direct_backend_save_ok' });
                    call('setProjectSaveState', null, currentProject, snapshotStillCurrent ? 'saved' : (latestCached ? 'cached' : 'error'));
                    if (!silent) {
                        call('showToast', null, t('Canvas saved: {target}', '画布已保存：{target}')
                            .replace('{target}', currentProject.storage?.path || currentProject.storage?.location || storageScope.label));
                    }
                    call('renderStatus', null, []);
                    return true;
                }
                if (directResult?.error === 'project_conflict') {
                    conflicts.add(currentProject);
                    saveProjectToBrowserCache({ reason: 'project_conflict' });
                    call('setProjectSaveState', null, currentProject, 'conflict');
                    call('showToast', null, t('This project changed in another window. Your draft is kept here. Use Export draft in the workbench menu before reloading the project file.'));
                    call('renderStatus', null, []);
                    return false;
                }
                if (!silent) {
                    if (cached) {
                        call('showToast', null, t('Backend save unavailable; cached to {location} · {scope}', '后端保存不可用，已暂存到 {location} · {scope}')
                            .replace('{location}', storageScope.cacheLocation)
                            .replace('{scope}', storageScope.label));
                    } else {
                        call('showToast', null, t('Save failed: neither directory nor browser cache was confirmed.', '保存失败：目录和浏览器缓存都未确认成功'));
                    }
                }
                call('setProjectSaveState', null, currentProject, cached ? 'cached' : 'error');
                call('renderStatus', null, []);
                return cached;
            } catch (err) {
                warn('[SimpAI Canvas] save failed:', err);
                if (savingProject) call('setProjectSaveState', null, savingProject, 'error');
                if (!silent) call('showToast', null, t('Save failed: neither directory nor browser cache was confirmed.', '保存失败：目录和浏览器缓存都未确认成功'));
                return false;
            }
        }

        function removeBrowserDraft(projectIdValue) {
            const id = browserCacheProjectId(projectIdValue);
            const storage = call('getStorage', null, []);
            const scope = call('getStorageScope', {}, []);
            if (!storage) return { ok: false, error: 'browser storage unavailable' };
            if (browserCacheBaseKey(scope) !== browserCacheBaseKey(call('getCurrentStorageScope', scope, []))) return { ok: false, error: 'storage scope changed' };
            if (diskSaveCounts.has(JSON.stringify([browserCacheBaseKey(scope), id]))) return { ok: false, error: 'draft save in progress' };
            const key = browserCacheProjectKey(id, scope);
            const indexKey = browserCacheProjectIndexKey(scope);
            const activeKey = browserCacheActiveProjectIdKey(scope);
            const baseKey = browserCacheBaseKey(scope);
            const originals = new Map();
            try {
                for (const target of [key, indexKey, activeKey, baseKey]) originals.set(target, storage.getItem(target));
                const index = browserCacheProjectIndex(scope);
                delete index[id];
                storage.setItem(indexKey, JSON.stringify(index));
                storage.removeItem(key);
                if (storage.getItem(activeKey) === id) storage.removeItem(activeKey);
                try {
                    const legacy = JSON.parse(storage.getItem(baseKey) || 'null');
                    if (legacy?.id === id && Array.isArray(legacy.nodes)) storage.removeItem(baseKey);
                } catch {}
                if (getProject().id === id) {
                    if (saveTimer) runtimeSource.clearTimeout?.(saveTimer);
                    if (viewportSaveTimer) runtimeSource.clearTimeout?.(viewportSaveTimer);
                    saveTimer = 0;
                    viewportSaveTimer = 0;
                    backendLoadSequence += 1;
                }
                return { ok: true, project_id: id };
            } catch (err) {
                for (const [target, value] of originals) {
                    try { if (value === null) storage.removeItem(target); else storage.setItem(target, value); } catch {}
                }
                warn('[SimpAI Canvas] browser draft removal failed:', err);
                return { ok: false, error: 'browser draft removal failed' };
            }
        }

        function syncStorageScope(options) {
            const opts = options || {};
            const nextScope = call('getStorageScope', {}, []);
            const nextBaseKey = call('getStorageKey', '', nextScope);
            const currentBaseKey = call('getStorageBaseKey', '', []);
            if (nextBaseKey === currentBaseKey) return false;

            const currentProject = getProject();
            const currentStorageKey = call('getStorageKey', '', []);
            const currentStorageScope = call('getCurrentStorageScope', nextScope, []);
            if (opts.saveCurrent !== false && currentProject && currentProject.nodes) {
                try {
                    touchProject(currentProject);
                    applyProjectStorage(currentProject, buildProjectStorageInfo(currentStorageKey, currentStorageScope));
                    saveProjectToBrowserCache({ reason: 'storage_scope_switch_save_current' });
                } catch (err) {
                    warn('[SimpAI Canvas] failed to save before scope switch:', err);
                }
            }

            call('setStorageScope', null, nextScope);
            call('setStorageBaseKey', null, nextBaseKey);
            const nextStorageKey = initialBrowserStorageKey(nextScope);
            call('setStorageKey', null, nextStorageKey);
            call('setBackendLoadedStorageKey', null, '');
            const loaded = call('loadProject', {}, nextStorageKey, browserCacheProjectScope(nextScope)) || {};
            call('setProject', null, loaded);
            call('setCanvasProjectAssetRoot', null, '');
            call('resetRenderedProjectDomCache', null, []);
            call('resetSelectionState', null, []);
            call('resetHistory', null, []);
            if (call('getRoot', null, [])) call('renderAll', null, []);
            if (!opts.silent) {
                call('showToast', null, t('Canvas storage switched: {scope}', '已切换画布存储：{scope}').replace('{scope}', nextScope.label));
            }
            return true;
        }

        function applyBackendProject(incoming, options, backendFound, scheduleModelChecks) {
            const opts = options || {};
            const decision = browserBackendProjectDecision(incoming, Object.assign({}, opts, { backendFound }));
            const storageScope = call('getStorageScope', {}, []);
            const storageKey = call('getStorageKey', '', []);
            if (decision.keepBrowser) {
                if (getProject().storage_revision === undefined && incoming.storage_revision !== undefined) {
                    getProject().storage_revision = incoming.storage_revision;
                }
                call('syncCanvasProjectAssetRoot', null, getProject());
                call('resetRenderedProjectDomCache', null, []);
                call('setBackendLoadedStorageKey', null, storageKey);
                call('renderAll', null, []);
                if (scheduleModelChecks) call('scheduleAutoPresetModelChecks', null, []);
                if (!opts.silent) call('showToast', null, t('Browser cache is newer; keeping local canvas.', '浏览器缓存更新，保留本地画布。'));
                return true;
            }
            call('setProject', null, incoming);
            setActiveBrowserCacheProject(incoming.id || projectId(), storageScope);
            call('syncCanvasProjectAssetRoot', null, incoming);
            call('resetRenderedProjectDomCache', null, []);
            const cached = saveProjectToBrowserCache({ reason: 'backend_project_load_apply' });
            call('setProjectSaveState', null, incoming, backendFound && incoming.storage?.kind === 'user_directory' ? 'saved' : (cached ? 'cached' : 'error'));
            call('setBackendLoadedStorageKey', null, storageKey);
            call('resetSelectionState', null, []);
            call('resetHistory', null, []);
            call('renderAll', null, []);
            call('resetGalleryFrostReveals', null, []);
            if (scheduleModelChecks) call('scheduleAutoPresetModelChecks', null, []);
            if (!opts.silent) {
                call('showToast', null, t('Loaded canvas from {location}', '已从 {location} 读取画布').replace('{location}', incoming.storage?.location || storageScope.location));
            }
            return true;
        }

        async function loadProjectFromBackend(options) {
            const opts = options || {};
            const storageKey = call('getStorageKey', '', []);
            if (call('getBackendLoadedStorageKey', '', []) === storageKey && !opts.force) return true;

            const currentProject = getProject();
            const scopeKey = browserCacheBaseKey(call('getStorageScope', {}, []));
            const loadSequence = ++backendLoadSequence;
            const projectLoadPayload = { project_id: currentProject.id || projectId() };
            const directLoad = await call('sendCanvasProjectLoadRequest', null, projectLoadPayload);
            if (loadSequence !== backendLoadSequence || !isCurrentProjectRequest(currentProject, scopeKey)) return false;
            if (directLoad && directLoad.ok) {
                const fallback = call('createDefaultProject', {}, []);
                const incoming = call('sanitizeProject', fallback, directLoad.project || fallback) || fallback;
                if (directLoad.storage && typeof directLoad.storage === 'object') applyProjectStorage(incoming, directLoad.storage);
                return applyBackendProject(incoming, opts, directLoad.found !== false, true);
            }
            if (!opts.silent) {
                call('showToast', null, t('Backend project load unavailable; using {location}', '后端项目读取不可用，正在使用 {location}')
                    .replace('{location}', call('getStorageScope', {}, []).cacheLocation));
            }
            return false;
        }

        return {
            browserBackendProjectDecision,
            browserCacheActiveProjectIdKey,
            browserCacheProjectIndexKey,
            browserCacheProjectScope,
            browserCacheProjectIndex,
            cachedProjectEntries,
            setActiveBrowserCacheProject,
            initialBrowserStorageKey,
            scheduleSave,
            scheduleViewportSave,
            mutate,
            saveProject,
            saveProjectToBrowserCache,
            cacheBackgroundRunResponse,
            removeBrowserDraft,
            buildProjectStorageInfo,
            storageDisplayLocation,
            storageDisplayPath,
            compactProjectForStorage,
            syncStorageScope,
            loadProjectFromBackend
        };
    }

    window.SimpAICanvasWorkbenchProjectPersistence = Object.assign({}, window.SimpAICanvasWorkbenchProjectPersistence || {}, {
        createCanvasProjectPersistenceController
    });
})();
