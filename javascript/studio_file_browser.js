(function () {
    'use strict';

    const prefix = new URL(document.currentScript.src).pathname.split('/gradio_api/')[0];
    const apiBase = `${prefix}/simpleai/gallery`;
    const t = label => window.SimpAII18n?.localize(label, label, window.simpleaiTopbarSystemParams) || label;

    const texturePreset = 'TRELLIS.2';
    let pending;
    const identity = () => {
        const state = window.simpleaiTopbarSystemParams || {};
        return JSON.stringify([state.user_did, state.__identity_session_seq]);
    };
    function syncTextureInput() {
        const active = window.simpleaiTopbarSystemParams?.__preset === texturePreset;
        document.documentElement.classList.toggle('trellis-texturing', active);
        if (pending && pending.owner !== identity()) pending = null;
    }
    function transfer(item) {
        const state = window.simpleaiTopbarSystemParams || {};
        if (state.__is_generating || !item?.media_id || item.model_format !== 'glb') return;
        const samePreset = state.__preset === texturePreset;
        const button = document.querySelector(samePreset ? 'button#trellis_bind, #trellis_bind button'
            : 'button#trellis_nav, #trellis_nav button');
        if (!button || button.disabled) return;
        pending = { id: item.media_id, owner: identity(), expires: Date.now() + 60000 };
        window.SimpAIStudioMeshBrowser.close();
        button.click();
    }
    window.addEventListener('simpai:preset-nav-completed', event => {
        syncTextureInput();
        if (event.detail?.preset !== texturePreset) pending = null;
        if (pending) document.querySelector('button#trellis_bind, #trellis_bind button')?.click();
    });
    window.addEventListener('simpai:system-params-updated', syncTextureInput);
    window.addEventListener('simpai:studio-load-completed', syncTextureInput);
    syncTextureInput();

    function createBrowser({ type, hostId, entrySelector, emptyLabel, errorLabel, render }) {
        const host = () => document.getElementById(hostId);
        const dialog = () => host()?.querySelector('dialog');
        const entry = () => host()?.querySelector(entrySelector);
        const find = name => dialog()?.querySelector(`[data-${type}-${name}]`);
        let scope, resultKey = '', request, preview;
        let items = [], cursor = '', selected = -1;

        function setStatus(label) {
            const status = find('status');
            status.textContent = label ? t(label) : '';
            status.hidden = !label;
        }

        function resetView() {
            request?.abort();
            request = null;
            preview?.remove();
            preview = null;
            items = [];
            cursor = '';
            selected = -1;
            find('select')?.replaceChildren();
            if (find('texture')) find('texture').hidden = true;
            const download = find('download');
            if (download) {
                download.hidden = true;
                download.removeAttribute('href');
            }
        }

        function sync() {
            const button = entry();
            if (!button) return;
            const state = window.simpleaiTopbarSystemParams || {};
            const nextScope = JSON.stringify([state.user_did, state.__identity_session_seq, state.__preset, state.__scene_theme]);
            if (nextScope !== scope) {
                if (scope !== undefined) {
                    dialog()?.close();
                    resetView();
                }
                scope = nextScope;
                resultKey = '';
            }
            const hidden = state[`__${type}_output`] !== true && !resultKey;
            if (button.hidden !== hidden) button.hidden = hidden;
            const expanded = String(!!dialog()?.open);
            if (button.getAttribute('aria-expanded') !== expanded) button.setAttribute('aria-expanded', expanded);

            const labelAttr = `data-${type}-label`;
            for (const node of host().querySelectorAll(`[${labelAttr}]`)) {
                const text = t(node.getAttribute(labelAttr));
                if (node.hasAttribute('aria-label') && node.getAttribute('aria-label') !== text) node.setAttribute('aria-label', text);
                if (node.hasAttribute('title') && node.title !== text) node.title = text;
                if (node.matches('span, option') && node.textContent !== text) node.textContent = text;
            }
            const grip = dialog()?.querySelector('.simpleai-popup-resize-handle');
            if (grip && grip.title !== t('Resize window')) {
                grip.title = t('Resize window');
                grip.setAttribute('aria-label', grip.title);
            }
        }

        function updateControls() {
            find('select').disabled = !items.length || !!request;
            find('prev').disabled = selected <= 0 || !!request;
            find('next').disabled = selected < 0 || (selected === items.length - 1 && !cursor) || !!request;
            find('refresh').disabled = !!request;
        }

        function showItem(index) {
            const item = items[index];
            if (!item) return;
            selected = index;
            find('select').selectedIndex = index;
            const texture = find('texture');
            if (texture) texture.hidden = !item.media_id || item.model_format !== 'glb';
            const download = find('download');
            download.href = item.download_url;
            download.download = item.name;
            download.hidden = false;
            preview?.remove();
            setStatus('');
            preview = render(item, setStatus);
            find('stage').append(preview);
            updateControls();
        }

        async function fetchItems({ preferredId, more = false } = {}) {
            const surface = dialog();
            if (!surface?.open) return;
            request?.abort();
            const controller = new AbortController();
            request = controller;
            const timeout = setTimeout(() => controller.abort(), 12000);
            const preferred = preferredId || items[selected]?.media_id;
            if (!preview) setStatus('Loading...');
            updateControls();
            const read = async (path, optional = false) => {
                const response = await fetch(`${apiBase}${path}`, { signal: controller.signal, credentials: 'same-origin' });
                if (optional && response.status === 404) return null;
                if (!response.ok) throw new Error(`Media library HTTP ${response.status}`);
                return response.json();
            };
            try {
                const query = new URLSearchParams({ type, summary: '0', limit: '48' });
                if (more && cursor) query.set('cursor', cursor);
                const page = await read(`/api/items?${query}`);
                const incoming = page.items;
                if (preferredId && !incoming.some(item => item.media_id === preferredId)) {
                    const detail = await read(`/api/items/${encodeURIComponent(preferredId)}?refresh_metadata=0`, true);
                    if (detail?.item?.media_type === type) incoming.unshift(detail.item);
                }
                if (request !== controller || !surface.open || surface !== dialog()) return;
                const byId = new Map((more ? items : []).map(item => [item.media_id, item]));
                const firstNew = incoming.find(item => !byId.has(item.media_id));
                for (const item of incoming) byId.set(item.media_id, item);
                items = Array.from(byId.values());
                cursor = page.next_cursor || '';
                const options = items.map(item => new Option(item.title || item.name, item.media_id));
                if (cursor) {
                    const option = new Option(t('Load more'), '');
                    option.setAttribute(`data-${type}-label`, 'Load more');
                    options.push(option);
                }
                find('select').replaceChildren(...options);
                if (items.length) {
                    const id = more ? firstNew?.media_id || preferred : preferred;
                    showItem(Math.max(0, items.findIndex(item => item.media_id === id)));
                } else {
                    selected = -1;
                    preview?.remove();
                    preview = null;
                    if (find('texture')) find('texture').hidden = true;
                    find('download').hidden = true;
                    setStatus(emptyLabel);
                }
            } catch {
                if (request === controller && surface.open && surface === dialog()) {
                    if (selected >= 0) find('select').selectedIndex = selected;
                    setStatus(errorLabel);
                }
            } finally {
                clearTimeout(timeout);
                if (request === controller) {
                    request = null;
                    if (surface === dialog()) updateControls();
                }
            }
        }

        function open(preferredId) {
            const surface = dialog();
            if (!surface) return;
            if (!surface.open || (preferredId && preferredId !== items[selected]?.media_id)) resetView();
            const popup = window.installResizablePopup?.(surface, {
                dragHandle: find('handle'), isHidden: () => !surface.open,
                minWidth: 376, minHeight: 300, resizeLabel: t('Resize window'),
            });
            if (!surface.open) surface.showModal();
            popup?.ensureWithinViewport();
            sync();
            fetchItems({ preferredId });
        }

        document.addEventListener('click', event => {
            const target = event.target.closest?.('button');
            if (!target || !host()?.contains(target)) return;
            if (target === entry() && !target.hidden) open();
            else if (target === find('close')) dialog().close();
            else if (target === find('refresh')) fetchItems();
            else if (target === find('prev')) showItem(selected - 1);
            else if (target === find('texture')) transfer(items[selected]);
            else if (target === find('next')) {
                if (selected < items.length - 1) showItem(selected + 1);
                else if (cursor) fetchItems({ more: true });
            }
        });
        document.addEventListener('change', event => {
            if (event.target !== find('select')) return;
            if (event.target.value) showItem(event.target.selectedIndex);
            else if (cursor) fetchItems({ more: true });
        });
        document.addEventListener('close', event => {
            if (event.target !== dialog() || event.target.open) return;
            event.target.__simpleaiResizeState?.cancelInteraction();
            resetView();
            sync();
        }, true);
        window.addEventListener('simpai:system-params-updated', sync);
        window.addEventListener('simpai:preset-nav-completed', sync);
        window.addEventListener('simpai:studio-load-completed', sync);
        window.onAfterUiUpdate?.(sync);
        sync();
        return {
            close() { dialog()?.close(); },
            showResults(ids, autoOpen = true) {
                if (!ids?.length || !dialog()) return;
                sync();
                const key = ids.join(',');
                if (key === resultKey) return;
                resultKey = key;
                sync();
                if (autoOpen) open(ids[0]);
            },
        };
    }

    window.SimpAIStudioMeshBrowser = createBrowser({
        type: 'mesh', hostId: 'studio_mesh_browser', entrySelector: '[data-studio-mesh-open]',
        emptyLabel: 'No 3D models', errorLabel: 'Unable to load 3D models.',
        render(item) {
            const viewer = document.createElement('simpai-mesh-viewer');
            viewer.dataset.src = item.media_url;
            viewer.dataset.format = item.model_format;
            return viewer;
        },
    });

    window.SimpAIStudioMeshBrowser.syncFrontView = async () => {
        await new Promise(resolve => requestAnimationFrame(resolve));
        if (window.simpleaiTopbarSystemParams?.__preset !== texturePreset) return;
        window.SimpAISketch?.get?.('scene_canvas')?.syncExternalInput();
    };
    window.SimpAIStudioMeshBrowser.takeTransfer = () => {
        const current = pending;
        pending = null;
        return current && current.owner === identity() && Date.now() < current.expires ? current.id : '';
    };

    const svg = createBrowser({
        type: 'svg', hostId: 'studio_svg_results', entrySelector: '[data-svg-open]',
        emptyLabel: 'No SVG files', errorLabel: 'Unable to load SVG files.',
        render(item, setStatus) {
            const image = new Image();
            image.dataset.svgImage = '';
            image.alt = item.title || item.name;
            image.draggable = false;
            image.hidden = true;
            setStatus('Loading...');
            image.onload = () => {
                if (!image.isConnected) return;
                image.hidden = false;
                setStatus('');
            };
            image.onerror = () => {
                if (image.isConnected) setStatus('Unable to preview SVG.');
            };
            image.src = item.media_url;
            return image;
        },
    });
    window.SimpAIStudioSvgResults = {
        close: svg.close,
        showResults(payload) {
            const results = payload?.__post_generation_svg_items;
            if (!Array.isArray(results)) return;
            const onlySvg = !payload.__post_generation_gallery_output && !payload.__post_generation_video_output
                && !payload.__post_generation_audio_output && !payload.__post_generation_mesh_ids?.length;
            svg.showResults(results.map(item => item.media_id), onlySvg);
        },
    };
})();
