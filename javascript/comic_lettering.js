(() => {
    'use strict';

    const languages = {
        'zh-CN': '简体中文', 'zh-TW': '繁體中文', en: 'English', ja: '日本語', ko: '한국어',
        es: 'Español', fr: 'Français', de: 'Deutsch', pt: 'Português', ru: 'Русский', ar: 'العربية',
    };
    const directions = {
        auto: ['跟随原图', 'Follow source'],
        horizontal: ['横排，从左到右', 'Horizontal, left to right'],
        'vertical-rl': ['竖排，从右列开始', 'Vertical, right column first'],
        'vertical-lr': ['竖排，从左列开始', 'Vertical, left column first'],
        'horizontal-rtl': ['横排，从右到左', 'Horizontal, right to left'],
    };
    const compactWindow = window.matchMedia('(max-width: 720px)');
    let panel, activeFamily, identity, isEnglish, draft, pending, selected, entry, drawnBox, boxDrag, drawingMode, applied;
    let popupFrame;
    let mountedCanvas, sourceObserver, opening, sceneRevision = 0;
    let ui = {};

    const tr = (zh, en) => isEnglish ? en : zh;
    const root = () => typeof gradioApp === 'function' ? gradioApp() : document;
    const byId = (id) => root()?.querySelector(`#${id}`) || document.getElementById(id);
    const activeRegion = () => draft?.plan.regions.find((region) => region.id === selected);
    const uniqueId = () => window.crypto?.randomUUID?.() || `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
    const sceneCanvas = () => window.SimpAISketch?.get(byId('scene_canvas'));
    const entryHost = () => byId('comic_lettering_entry_host');
    const entrySlot = (host = entryHost()) => host?.querySelector('[data-lettering-entry-slot]') || host;
    const sourceImage = (canvas) => canvas?.editor.querySelector('.simpai-sketch__image-proxy');
    const sourceUrl = (canvas = sceneCanvas()) => canvas?.hasImage() ? sourceImage(canvas)?.getAttribute('src') || '' : '';

    function node(tag, className, content) {
        const el = document.createElement(tag);
        if (className) el.className = className;
        if (content) el.textContent = content;
        return el;
    }

    function button(name, action, className = '') {
        const el = node('button', className, name);
        el.type = 'button';
        el.addEventListener('click', action);
        return el;
    }

    function icon(path) {
        const ns = 'http://www.w3.org/2000/svg';
        const svg = document.createElementNS(ns, 'svg');
        svg.classList.add('sai-lettering-icon');
        svg.setAttribute('viewBox', '0 0 24 24');
        svg.setAttribute('aria-hidden', 'true');
        svg.setAttribute('fill', 'none');
        svg.setAttribute('stroke', 'currentColor');
        svg.setAttribute('stroke-width', '1.7');
        svg.setAttribute('stroke-linecap', 'round');
        svg.setAttribute('stroke-linejoin', 'round');
        const line = document.createElementNS(ns, 'path');
        line.setAttribute('d', path);
        svg.append(line);
        return svg;
    }

    function select(options, onChange) {
        const el = node('select');
        for (const [key, name] of Object.entries(options)) {
            const option = node('option', '', name);
            option.value = key;
            el.append(option);
        }
        el.addEventListener('change', () => onChange(el.value));
        return el;
    }

    function field(label, input) {
        const el = node('label', 'sai-lettering-field');
        el.append(node('span', '', label), input);
        return el;
    }

    function status(text, error = false) {
        if (!ui.status) return;
        ui.status.textContent = text;
        ui.status.classList.toggle('is-error', error);
    }

    function setTextbox(input, value, change = false) {
        const setter = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(input), 'value')?.set;
        if (setter) setter.call(input, value);
        else input.value = value;
        input.dispatchEvent(new Event('input', {bubbles: true}));
        if (change) input.dispatchEvent(new Event('change', {bubbles: true}));
    }

    function close() {
        clearTimeout(pending?.timer);
        pending = null;
        drawnBox = null;
        boxDrag = null;
        drawingMode = false;
        if (!panel) return;
        if (ui.frameViewport) compactWindow.removeEventListener('change', ui.frameViewport);
        popupFrame?.destroy?.();
        popupFrame = null;
        ui.resize?.disconnect();
        if (panel.open) panel.close();
        panel.remove();
        panel = null;
        ui = {};
        entry?.focus({preventScroll: true});
        entry = null;
    }

    function request(operation) {
        if (pending || (operation !== 'open' && !draft)) return;
        const input = byId('comic_lettering_request')?.querySelector('textarea, input');
        const canvasReferenceInput = byId('comic_lettering_canvas_reference')?.querySelector('textarea, input');
        const trigger = byId('comic_lettering_action');
        const action = trigger?.matches('button') ? trigger : trigger?.querySelector('button');
        if (!input || !canvasReferenceInput || !action) {
            status(tr('嵌字工作台尚未就绪。', 'The lettering editor is not ready.'), true);
            return;
        }
        if (operation !== 'open' && sourceUrl() !== draft.url) {
            status(tr('源图已改变，请重新打开工作台。', 'The source image changed. Reopen the editor.'), true);
            return;
        }
        const payload = {
            request_id: uniqueId(), operation, family: activeFamily,
            ...(operation === 'open' ? {} : {source_digest: draft.digest, plan: draft.plan}),
        };
        const currentCanvas = sceneCanvas()?.getWorkspacePayload?.();
        const imageReference = currentCanvas?.image_ref;
        if (imageReference) {
            payload.canvas_reference = {
                image_ref: imageReference,
                image_sha256: currentCanvas.image_sha256 || '',
                width: currentCanvas.width,
                height: currentCanvas.height,
            };
        }
        setTextbox(canvasReferenceInput, JSON.stringify(imageReference ? {
            image_ref: imageReference,
            image_sha256: currentCanvas.image_sha256 || '',
            width: currentCanvas.width,
            height: currentCanvas.height,
        } : {}), true);
        pending = { id: payload.request_id, operation, family: activeFamily, url: sourceUrl() };
        pending.timer = setTimeout(() => {
            const timedOut = pending?.operation;
            pending = null;
            refreshControls();
            status(timedOut === 'apply'
                ? tr('未收到应用确认。请关闭并重新打开，检查当前计划。', 'No apply confirmation. Reopen the editor to check the current plan.')
                : tr('操作超时，已保留草稿。', 'The request timed out. Your draft is preserved.'), true);
        }, operation === 'recognize' || operation === 'translate' ? 180000 : 30000);
        refreshControls();
        status({
            open: tr('正在读取源图…', 'Opening the source image…'),
            recognize: tr('正在识别文字…', 'Recognizing text…'),
            translate: tr('正在翻译…', 'Translating…'),
            apply: tr('正在应用嵌字计划…', 'Applying the lettering plan…'),
        }[operation]);
        setTextbox(input, JSON.stringify(payload), true);
        action.click();
    }

    function receive(value) {
        let result;
        try { result = JSON.parse(value); } catch { return; }
        if (!panel || !pending || result.request_id !== pending.id || pending.family !== activeFamily) return;
        const job = pending;
        clearTimeout(job.timer);
        pending = null;
        if (!result.ok || sourceUrl() !== job.url) {
            refreshControls();
            status(sourceUrl() !== job.url
                ? tr('源图已改变，请重新打开工作台。', 'The source image changed. Reopen the editor.')
                : result.error || tr('操作失败。', 'The operation failed.'), true);
            return;
        }
        if (job.operation !== 'open' || draft?.digest !== result.source_digest || (applied && result.applied)) {
            draft = {url: job.url, digest: result.source_digest, family: activeFamily, plan: result.plan};
            applied = result.applied === true;
        } else {
            applied = !!(applied && draft.family === activeFamily && result.applied);
            draft.url = job.url;
            draft.family = activeFamily;
        }
        if (!activeRegion()) selected = draft.plan.regions[0]?.id;
        render();
        if (applied) {
            status(tr('计划已应用。关闭窗口后，在 Scene 点「生成」。', 'Plan applied. Close this page and click Generate in Scene.'));
        } else if (job.operation === 'open') {
            status(draft.plan.regions.length ? '' : tr('识别文字，或点「手动补框」开始。', 'Recognize text or draw a box to get started.'));
        } else if (!draft.plan.regions.length) {
            status(tr('未找到文字框，可以手动补框。', 'No text regions found. You can draw boxes manually.'));
        } else {
            status(tr('请核对文字和位置，再应用。', 'Review the text and placement before applying.'));
        }
    }

    function refreshControls() {
        const ready = !!draft && !pending && draft.family === activeFamily && draft.url === sourceUrl();
        const regions = ready ? draft.plan.regions : [];
        ui.recognize.disabled = !ready;
        ui.translate.disabled = !regions.some((r) => r.source.trim());
        ui.add.disabled = !ready || regions.length >= 48;
        ui.language.disabled = !ready;
        for (const [mode, control] of Object.entries(ui.modes)) {
            control.setAttribute('aria-pressed', String(ui.previewMode === mode));
        }
        ui.apply.disabled = !regions.some((r) => r.replacement.trim());
        ui.edit.disabled = !ready || !activeRegion();
        ui.regions.inert = !ready;
        ui.stage.classList.toggle('is-drawing', !!drawingMode && ready);
        ui.add.setAttribute('aria-pressed', String(!!drawingMode && ready));
    }

    function place(el, bbox) {
        const [l, t, r, b] = bbox;
        Object.assign(el.style, {left: `${l / 10}%`, top: `${t / 10}%`, width: `${(r - l) / 10}%`, height: `${(b - t) / 10}%`});
    }

    function renderBoxes() {
        ui.overlay.replaceChildren();
        if (!draft || draft.url !== sourceUrl() || ui.previewMode === 'original') return;
        for (const [index, region] of draft.plan.regions.entries()) {
            const el = button('', () => choose(region.id), 'sai-lettering-box');
            el.setAttribute('aria-label', `${tr('文字框', 'Box')} ${index + 1}`);
            el.dataset.regionId = region.id;
            if (region.id === selected) el.classList.add('is-selected');
            place(el, region.bbox);
            if (region.polygon) {
                const [l, t, r, b] = region.bbox;
                const points = region.polygon.map(([x, y]) => [(x - l) * 100 / (r - l), (y - t) * 100 / (b - t)]);
                const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
                const outline = document.createElementNS(svg.namespaceURI, 'polygon');
                svg.setAttribute('viewBox', '0 0 100 100');
                svg.setAttribute('preserveAspectRatio', 'none');
                svg.setAttribute('aria-hidden', 'true');
                svg.classList.add('sai-lettering-outline');
                outline.setAttribute('points', points.map(([x, y]) => `${x},${y}`).join(' '));
                outline.setAttribute('vector-effect', 'non-scaling-stroke');
                svg.append(outline);
                el.classList.add('has-outline');
                el.append(svg);
                el.style.setProperty('--sai-lettering-clip', `polygon(${points.map(([x, y]) => `${x}% ${y}%`).join(',')})`);
            }
            el.append(node('span', 'sai-lettering-box-number', `${index + 1}`));
            if (ui.previewMode === 'replacement' && region.replacement.trim()) {
                const text = node('span', 'sai-lettering-preview-text', region.replacement);
                text.dataset.direction = region.direction;
                text.lang = draft.plan.target_language;
                el.append(text);
            }
            for (const direction of ['nw', 'ne', 'sw', 'se']) {
                const handle = node('span', `sai-lettering-resize-handle sai-lettering-resize-${direction}`);
                handle.dataset.resize = direction;
                handle.setAttribute('aria-hidden', 'true');
                el.append(handle);
            }
            ui.overlay.append(el);
        }
    }

    function choose(id) {
        if (pending || drawingMode) return;
        selected = id;
        render();
        ui.overlay.querySelector('.is-selected')?.scrollIntoView({block: 'nearest', inline: 'nearest'});
    }

    function render() {
        if (!panel) return;
        const valid = draft && draft.url === sourceUrl();
        const region = valid ? activeRegion() : null;
        const items = valid ? draft.plan.regions : [];
        if (valid) ui.language.value = draft.plan.target_language;
        ui.regions.replaceChildren();
        ui.count.textContent = String(items.length);
        ui.empty.hidden = !!items.length;
        ui.edit.hidden = !region;
        for (const [index, item] of items.entries()) {
            const label = item.replacement || item.source || tr('空白文字框', 'Empty box');
            const el = button('', () => choose(item.id), 'sai-lettering-region');
            el.append(node('span', 'sai-lettering-region-number', `${index + 1}`),
                node('span', 'sai-lettering-region-text', label.replace(/\s+/g, ' ')));
            el.title = label;
            el.setAttribute('aria-pressed', String(item === region));
            ui.regions.append(el);
        }
        ui.source.value = region?.source || '';
        ui.replacement.value = region?.replacement || '';
        ui.direction.value = region?.direction || 'auto';
        ui.coords.forEach((el, i) => { el.value = region?.bbox[i] ?? ''; });
        renderBoxes();
        refreshControls();
    }

    function touch() {
        applied = false;
        status('');
    }

    function changeText(name, value) {
        const region = activeRegion();
        if (!region) return;
        region[name] = value;
        touch();
        const index = draft.plan.regions.indexOf(region);
        const label = region.replacement || region.source || tr('空白文字框', 'Empty box');
        const item = ui.regions.children[index];
        item.querySelector('.sai-lettering-region-text').textContent = label.replace(/\s+/g, ' ');
        item.title = label;
        renderBoxes();
        refreshControls();
    }

    function clamp(value, minimum, maximum) {
        return Math.max(minimum, Math.min(maximum, value));
    }

    function mapPolygonToBox(polygon, oldBox, newBox) {
        if (!polygon) return undefined;
        const [oldLeft, oldTop, oldRight, oldBottom] = oldBox;
        const [newLeft, newTop, newRight, newBottom] = newBox;
        return polygon.map(([x, y]) => [
            Math.round(newLeft + (x - oldLeft) * (newRight - newLeft) / (oldRight - oldLeft)),
            Math.round(newTop + (y - oldTop) * (newBottom - newTop) / (oldBottom - oldTop)),
        ]);
    }

    function updateBoxElement(element, bbox, polygon) {
        place(element, bbox);
        const [left, top, right, bottom] = bbox;
        const points = polygon?.map(([x, y]) => [
            (x - left) * 100 / (right - left),
            (y - top) * 100 / (bottom - top),
        ]);
        const outline = element.querySelector('.sai-lettering-outline');
        const polygonElement = outline?.querySelector('polygon');
        if (polygonElement && points) {
            polygonElement.setAttribute('points', points.map(([x, y]) => `${x},${y}`).join(' '));
            element.style.setProperty('--sai-lettering-clip', `polygon(${points.map(([x, y]) => `${x}% ${y}%`).join(',')})`);
        }
    }

    function setBoxCoordinates() {
        const region = activeRegion();
        if (!region) return;
        const box = ui.coords.map((el) => el.value === '' ? NaN : Number(el.value));
        if (!box.every((v) => Number.isInteger(v) && v >= 0 && v <= 1000)
            || box[2] - box[0] < 2 || box[3] - box[1] < 2) {
            status(tr('框位置须在 0–1000 内，右边和下边须大于左边和上边。', 'Use coordinates from 0 to 1000 with a valid width and height.'), true);
            render();
            return;
        }
        if (region.polygon) {
            const mapped = mapPolygonToBox(region.polygon, region.bbox, box);
            const area = mapped.reduce((sum, [x, y], i) => {
                const [u, v] = mapped[(i + 1) % mapped.length];
                return sum + x * v - y * u;
            }, 0);
            if (new Set(mapped.map((point) => String(point))).size === mapped.length && Math.abs(area) >= 8) {
                region.polygon = mapped;
            } else {
                delete region.polygon;
            }
        }
        region.bbox = box;
        touch();
        render();
    }

    function resizeBox(original, dx, dy, direction) {
        const minimum = 5;
        let [left, top, right, bottom] = original;
        if (direction.includes('w')) left = clamp(original[0] + dx, 0, original[2] - minimum);
        if (direction.includes('e')) right = clamp(original[2] + dx, original[0] + minimum, 1000);
        if (direction.includes('n')) top = clamp(original[1] + dy, 0, original[3] - minimum);
        if (direction.includes('s')) bottom = clamp(original[3] + dy, original[1] + minimum, 1000);
        return [left, top, right, bottom];
    }

    function moveBox(original, dx, dy) {
        const width = original[2] - original[0];
        const height = original[3] - original[1];
        const left = clamp(original[0] + dx, 0, 1000 - width);
        const top = clamp(original[1] + dy, 0, 1000 - height);
        return [left, top, left + width, top + height];
    }

    function beginBoxDrag(event) {
        if (drawingMode || pending || !draft || event.button !== 0) return false;
        const element = event.target.closest?.('.sai-lettering-box');
        if (!element) return false;
        const region = draft.plan.regions.find((item) => item.id === element.dataset.regionId);
        if (!region) return false;
        const [x, y] = point(event);
        const handle = event.target.closest?.('.sai-lettering-resize-handle')?.dataset.resize || '';
        selected = region.id;
        boxDrag = {
            element,
            region,
            handle,
            pointer: event.pointerId,
            start: [x, y],
            originalBox: [...region.bbox],
            originalPolygon: region.polygon ? region.polygon.map((point) => [...point]) : undefined,
            currentBox: [...region.bbox],
            currentPolygon: region.polygon ? region.polygon.map((point) => [...point]) : undefined,
            moved: false,
        };
        element.classList.add('is-dragging');
        ui.stage.classList.add('is-dragging');
        element.setPointerCapture?.(event.pointerId);
        event.preventDefault();
        event.stopPropagation();
        return true;
    }

    function updateBoxDrag(event) {
        if (!boxDrag || event.pointerId !== boxDrag.pointer) return false;
        const [x, y] = point(event);
        const dx = x - boxDrag.start[0];
        const dy = y - boxDrag.start[1];
        const nextBox = boxDrag.handle
            ? resizeBox(boxDrag.originalBox, dx, dy, boxDrag.handle)
            : moveBox(boxDrag.originalBox, dx, dy);
        const nextPolygon = mapPolygonToBox(boxDrag.originalPolygon, boxDrag.originalBox, nextBox);
        boxDrag.currentBox = nextBox;
        boxDrag.currentPolygon = nextPolygon;
        boxDrag.moved = boxDrag.moved || dx !== 0 || dy !== 0;
        updateBoxElement(boxDrag.element, nextBox, nextPolygon);
        event.preventDefault();
        return true;
    }

    function endBoxDrag(event) {
        if (!boxDrag || event.pointerId !== boxDrag.pointer) return false;
        const state = boxDrag;
        boxDrag = null;
        state.element.classList.remove('is-dragging');
        ui.stage.classList.remove('is-dragging');
        state.element.releasePointerCapture?.(event.pointerId);
        if (event.type === 'pointercancel' || !state.moved) {
            render();
            return true;
        }
        state.region.bbox = state.currentBox;
        if (state.region.polygon && state.currentPolygon) state.region.polygon = state.currentPolygon;
        touch();
        render();
        return true;
    }

    function point(event) {
        const rect = ui.image.getBoundingClientRect();
        const toGrid = (v) => Math.max(0, Math.min(1000, Math.round(v * 1000)));
        return [toGrid((event.clientX - rect.left) / rect.width), toGrid((event.clientY - rect.top) / rect.height)];
    }

    function pointerStart(event) {
        if (beginBoxDrag(event)) return;
        if (!drawingMode || !draft || pending || event.button !== 0 || !ui.image.offsetWidth) return;
        event.preventDefault();
        const [x, y] = point(event);
        const outline = node('span', 'sai-lettering-draw');
        drawnBox = {x, y, pointer: event.pointerId, outline};
        ui.stage.append(outline);
        place(outline, [x, y, x, y]);
        ui.stage.setPointerCapture(event.pointerId);
    }

    function boxAt(event) {
        const [x, y] = point(event);
        return [Math.min(x, drawnBox.x), Math.min(y, drawnBox.y), Math.max(x, drawnBox.x), Math.max(y, drawnBox.y)];
    }

    function pointerEnd(event) {
        if (!drawnBox || event.pointerId !== drawnBox.pointer) return;
        const box = boxAt(event);
        drawnBox.outline.remove();
        drawnBox = null;
        if (event.type === 'pointercancel' || box[2] - box[0] < 5 || box[3] - box[1] < 5) return;
        selected = `manual-${uniqueId().replaceAll('-', '').slice(0, 24)}`;
        draft.plan.regions.push({id: selected, bbox: box, source: '', replacement: '', direction: 'auto'});
        drawingMode = false;
        touch();
        render();
        ui.replacement.focus();
    }

    function fitStage() {
        if (!panel) return;
        const {naturalWidth: width, naturalHeight: height} = ui.image;
        if (!width || !height) return;
        // Fit the whole page; coordinates remain percentages of the actual image at either scale.
        const w = Math.max(1, ui.viewport.clientWidth - 28);
        const h = Math.max(1, ui.viewport.clientHeight - 28);
        const target = ui.fullSize ? width : Math.floor(Math.min(width, w, h * width / height));
        ui.stage.style.width = `${Math.max(1, target)}px`;
        ui.zoom.textContent = ui.fullSize ? tr('适合窗口', 'Fit to window') : tr('原始尺寸', 'Actual size');
        ui.dimensions.textContent = `${width} × ${height}`;
    }

    function open(trigger, url) {
        entry = trigger;
        panel = node('dialog', 'sai-lettering-dialog');
        panel.setAttribute('aria-labelledby', 'sai-lettering-title');
        panel.addEventListener('cancel', (event) => { event.preventDefault(); close(); });

        const header = node('header', 'sai-lettering-header simpleai-floating-titlebar');
        const title = node('h2', '', tr('漫画嵌字', 'Comic lettering'));
        title.id = 'sai-lettering-title';
        const heading = node('div', 'sai-lettering-heading');
        heading.append(title, node('span', 'sai-lettering-model', activeFamily === 'moss' ? 'MOSS Edit' : 'Ideogram 4.6'));
        const closeButton = button('×', close, 'sai-lettering-close simpleai-floating-close');
        closeButton.setAttribute('aria-label', tr('关闭工作台', 'Close editor'));
        closeButton.title = tr('关闭工作台', 'Close editor');
        header.append(heading, closeButton);

        ui.language = select(languages, (value) => {
            draft.plan.target_language = value;
            touch();
            renderBoxes();
        });
        ui.recognize = button(tr('LLM 识别', 'Recognize with LLM'), () => request('recognize'));
        ui.add = button('', () => {
            drawingMode = !drawingMode;
            if (drawingMode && ui.previewMode === 'original') {
                ui.previewMode = 'boxes';
                renderBoxes();
            }
            refreshControls();
            status(drawingMode ? tr('在源图上拖动以补框。', 'Drag on the source image to draw a box.') : '');
        }, 'sai-lettering-add');
        ui.add.append(icon('M12 5v14M5 12h14'), node('span', '', tr('补框', 'Draw box')));
        ui.translate = button(tr('翻译', 'Translate'), () => request('translate'));
        const body = node('div', 'sai-lettering-body');
        const preview = node('section', 'sai-lettering-preview');
        const previewBar = node('div', 'sai-lettering-preview-bar');
        const modes = node('div', 'sai-lettering-modes');
        modes.setAttribute('role', 'group');
        modes.setAttribute('aria-label', tr('预览模式', 'Preview mode'));
        ui.previewMode = 'boxes';
        ui.modes = {};
        for (const [mode, label] of Object.entries({
            original: tr('原图', 'Original'), boxes: tr('文字框', 'Regions'), replacement: tr('替换预览', 'Replacement preview'),
        })) {
            ui.modes[mode] = button(label, () => {
                ui.previewMode = mode;
                if (mode === 'original') drawingMode = false;
                renderBoxes();
                refreshControls();
            });
            modes.append(ui.modes[mode]);
        }
        ui.zoom = button(tr('原始尺寸', 'Actual size'), () => {
            ui.fullSize = !ui.fullSize;
            fitStage();
            if (!ui.fullSize) ui.viewport.scrollTo(0, 0);
        }, 'sai-lettering-zoom');
        ui.dimensions = node('span', 'sai-lettering-dimensions');
        const viewTools = node('div', 'sai-lettering-view-tools');
        viewTools.append(ui.dimensions, ui.zoom);
        previewBar.append(modes, viewTools);
        ui.viewport = node('div', 'sai-lettering-viewport');
        ui.stage = node('div', 'sai-lettering-stage');
        ui.image = node('img');
        ui.image.alt = tr('源图', 'Source image');
        ui.image.draggable = false;
        ui.image.addEventListener('load', fitStage);
        ui.overlay = node('div', 'sai-lettering-overlay');
        ui.image.src = url;
        ui.stage.append(ui.image, ui.overlay);
        ui.stage.addEventListener('pointerdown', pointerStart);
        ui.stage.addEventListener('pointermove', (event) => {
            if (boxDrag) updateBoxDrag(event);
            else if (drawnBox && event.pointerId === drawnBox.pointer) place(drawnBox.outline, boxAt(event));
        });
        ui.stage.addEventListener('pointerup', (event) => {
            if (endBoxDrag(event)) return;
            pointerEnd(event);
        });
        ui.stage.addEventListener('pointercancel', (event) => {
            if (endBoxDrag(event)) return;
            pointerEnd(event);
        });
        const frame = node('div', 'sai-lettering-frame');
        frame.append(ui.stage);
        ui.viewport.append(frame);
        preview.append(previewBar, ui.viewport);

        const side = node('aside', 'sai-lettering-side');
        const tools = node('section', 'sai-lettering-tools');
        const actions = node('div', 'sai-lettering-actions');
        actions.append(ui.recognize);
        const translation = node('div', 'sai-lettering-translation');
        translation.append(field(tr('目标语言', 'Target language'), ui.language), ui.translate);
        tools.append(node('h3', '', tr('识别与翻译', 'Recognition & translation')), actions, translation);
        const workspace = node('section', 'sai-lettering-workspace');
        const regionBar = node('div', 'sai-lettering-region-bar');
        const regionHeading = node('div', 'sai-lettering-heading');
        ui.count = node('span', 'sai-lettering-count', '0');
        regionHeading.append(node('h3', '', tr('文字框', 'Text regions')), ui.count);
        regionBar.append(regionHeading, ui.add);
        ui.regions = node('div', 'sai-lettering-regions');
        ui.empty = node('p', 'sai-lettering-empty',
            tr('还没有文字框。识别文字，或在左侧画布手动补框。', 'Recognize text or draw a box directly on the preview.'));
        ui.edit = node('fieldset', 'sai-lettering-edit');
        ui.source = node('textarea');
        ui.replacement = node('textarea');
        for (const name of ['source', 'replacement']) {
            ui[name].maxLength = 280;
            ui[name].rows = 2;
            ui[name].dir = 'auto';
            ui[name].addEventListener('input', () => changeText(name, ui[name].value));
        }
        ui.direction = select(Object.fromEntries(Object.entries(directions).map(([key, [zh, en]]) => [key, tr(zh, en)])),
            (value) => changeText('direction', value));
        const coordinates = node('div', 'sai-lettering-coords');
        ui.coords = [tr('左', 'Left'), tr('上', 'Top'), tr('右', 'Right'), tr('下', 'Bottom')].map((label) => {
            const input = node('input');
            input.type = 'number';
            input.min = 0;
            input.max = 1000;
            input.addEventListener('change', setBoxCoordinates);
            coordinates.append(field(label, input));
            return input;
        });
        const remove = button(tr('删除此框', 'Delete box'), () => {
            draft.plan.regions = draft.plan.regions.filter((r) => r.id !== selected);
            selected = draft.plan.regions[0]?.id;
            touch();
            render();
        }, 'sai-lettering-remove');
        const geometry = node('details', 'sai-lettering-geometry');
        geometry.append(node('summary', '', tr('位置坐标（可拖动和缩放）', 'Box coordinates (drag or resize)')), coordinates);
        ui.edit.append(field(tr('原文', 'Source text'), ui.source), field(tr('替换文字', 'Replacement text'), ui.replacement),
            field(tr('排版方向', 'Writing direction'), ui.direction), geometry, remove);
        workspace.append(regionBar, ui.empty, ui.regions, ui.edit);
        side.append(tools, workspace);
        body.append(preview, side);
        const footer = node('footer', 'sai-lettering-footer');
        const help = node('small', 'sai-lettering-muted', tr('叠加预览供校对，实际字形由模型生成。', 'Use the overlay to proofread; the model renders the final lettering.'));
        ui.translate.title = tr('翻译会覆盖有原文的替换文字。', 'Translation replaces draft text in boxes with source text.');
        ui.status = node('div', 'sai-lettering-status');
        ui.status.setAttribute('role', 'status');
        const messages = node('div');
        messages.append(help, ui.status);
        ui.apply = button(tr('应用到预设', 'Apply to preset'), () => request('apply'), 'sai-lettering-apply');
        footer.append(messages, ui.apply);
        panel.append(header, body, footer);
        document.body.append(panel);
        render();
        panel.showModal();
        if (typeof window.installResizablePopup === 'function') {
            popupFrame = window.installResizablePopup(panel, {
                dragHandle: header,
                minWidth: 720,
                minHeight: 480,
                margin: 16,
                disabled: () => compactWindow.matches,
                resizeLabel: tr('调整窗口大小', 'Resize window'),
                isHidden: () => compactWindow.matches || !panel?.open,
            });
            ui.frameViewport = () => {
                title.title = compactWindow.matches ? '' : tr('拖动窗口', 'Drag window');
                if (!compactWindow.matches) return;
                popupFrame.cancelInteraction();
                for (const name of ['left', 'top', 'right', 'bottom', 'width', 'height', 'transform']) {
                    panel.style.removeProperty(name);
                }
                delete panel.dataset.simpleaiResizeManaged;
            };
            compactWindow.addEventListener('change', ui.frameViewport);
            ui.frameViewport();
        }
        fitStage();
        ui.resize = new ResizeObserver(fitStage);
        ui.resize.observe(ui.viewport);
        closeButton.focus();
        request('open');
    }

    function updateEntry(retry = false) {
        const host = entryHost();
        const trigger = host?.querySelector('.sai-lettering-entry');
        if (!host || !trigger) return;
        const url = sourceUrl(mountedCanvas);
        const label = tr('打开嵌字工作台', 'Open lettering editor');
        const hidden = !activeFamily;
        const disabled = !!opening || !url;
        const title = retry ? tr('画布未就绪，请重试', 'The canvas is not ready. Try again.')
            : url ? label : tr('上传漫画后开始嵌字', 'Upload a comic to start lettering');
        const text = trigger.querySelector('span');
        const caption = tr('打开嵌字工作台', 'Open lettering editor');
        host.hidden = hidden;
        host.classList.toggle('is-active', !hidden);
        if (trigger.hidden !== hidden) trigger.hidden = hidden;
        if (trigger.disabled !== disabled) trigger.disabled = disabled;
        if (trigger.title !== title) trigger.title = title;
        if (trigger.getAttribute('aria-label') !== label) trigger.setAttribute('aria-label', label);
        if (text.textContent !== caption) text.textContent = caption;
    }

    async function openFromCanvas(trigger) {
        const canvas = sceneCanvas();
        const url = sourceUrl(canvas);
        if (panel || opening || !activeFamily || !url || canvas.isCropping()) return;
        const revision = sceneRevision;
        opening = true;
        updateEntry();
        let ready = false;
        try {
            ready = await canvas.flush({cache: true});
        } catch {
            // Keep the action available for retry if publishing the image failed.
        } finally {
            opening = false;
            updateEntry(!ready);
        }
        if (ready && revision === sceneRevision && canvas === sceneCanvas() && url === sourceUrl(canvas)) {
            open(trigger, url);
        }
    }

    function mountEntry() {
        const canvas = sceneCanvas();
        if (canvas !== mountedCanvas) {
            sourceObserver?.disconnect();
            mountedCanvas = canvas;
            sceneRevision++;
        }
        const host = entryHost();
        if (!canvas || !host) return;
        const slot = entrySlot(host);
        if (activeFamily && !host.querySelector('.sai-lettering-entry')) {
            const trigger = button('', () => openFromCanvas(trigger), 'sai-lettering-entry');
            trigger.setAttribute('aria-haspopup', 'dialog');
            trigger.append(icon('M5 4h14a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-8l-5 4v-4H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2zM7 9h10M7 12h6'), node('span'));
            slot.append(trigger);
            sourceObserver = new MutationObserver(() => {
                updateEntry();
                if (panel && ui.image.getAttribute('src') !== sourceUrl(canvas)) {
                    render();
                    status(tr('源图已改变，请重新打开工作台。', 'The source image changed. Reopen the editor.'), true);
                }
            });
            sourceObserver.observe(sourceImage(canvas), {attributes: true, attributeFilter: ['src']});
        }
        updateEntry();
    }

    function syncSceneControl(visible, sceneState) {
        const family = visible ? sceneState?.__scene_comic_lettering ?? sceneState?.scene_frontend?.comic_lettering : null;
        const stamp = sceneState && Object.hasOwn(sceneState, 'user_did')
            ? `${sceneState.user_did ?? ''}:${sceneState.__identity_session_seq ?? ''}` : undefined;
        const ownerChanged = stamp !== undefined && identity !== undefined && stamp !== identity;
        if (stamp !== undefined) identity = stamp;
        if (family !== activeFamily || ownerChanged) {
            sceneRevision++;
            close();
            if (ownerChanged) draft = null;
            applied = false;
            selected = null;
            activeFamily = family;
        }
        const language = String(sceneState?.__lang || sceneState?.language || 'zh').toLowerCase();
        isEnglish = !language.startsWith('zh') && language !== 'cn' && !language.includes('中文');
        mountEntry();
    }

    document.addEventListener('simpai:sketch-mounted', (event) => {
        if (event.target.id === 'scene_canvas') mountEntry();
    });
    window.SimpAIComicLettering = {syncSceneControl, receive};
})();
