(function (root) {
    'use strict';
    const slots = ['scene_canvas_image', ...Array.from({ length: 8 }, (_, i) => `scene_input_image${i + 1}`)];
    const tail = slots.slice(5);
    const supported = method => /^(scene_)?minimax_h3_((r2v|r2c)(_2_pass)?|(transition|loop)_r2v)_cn$/.test(method);
    const has = (spec, slot) => Array.isArray(spec?.guides) && spec.guides.some(item => item?.slot === slot);
    const inDirector = owner => owner === 'director' || owner === 'transition';
    // Old Director drafts stored only the workflow slot. New ones bind a
    // pool reference explicitly and keep the slot stable across other edits.
    const sourceRef = item => 'source_ref' in item ? item.source_ref : `image_${slots.indexOf(item.slot) + 1}`;
    const bySource = (spec, ref) => spec?.guides?.find(item => sourceRef(item) === ref);
    const escape = value => String(value).replaceAll('&', '&amp;').replaceAll('"', '&quot;').replaceAll('<', '&lt;');
    // H3 uses Python round (ties to even) for both duration and percentages.
    const round = value => value % 1 === .5 ? 2 * Math.round(value / 2) : Math.round(value);

    function frameCount(duration, method, overlap = .75, sourceDurations = []) {
        const frames = round(duration * 24);
        let n = Math.max(5, frames);
        if (method.includes('h3_r2c_')) return Math.max(1, frames);
        if (method.includes('h3_transition_') || method.includes('h3_loop_')) {
            const context = Math.max(2, round(overlap * 24));
            const available = seconds => Number.isFinite(seconds) && seconds > 0
                ? Math.max(1, round(seconds * 24)) : Infinity;
            const [left, right] = sourceDurations;
            n = Math.max(1, frames) + (method.includes('h3_loop_')
                ? 2 * Math.min(context, Math.max(1, Math.floor((available(left) - 2) / 2)))
                : Math.min(context, available(left)) + Math.min(context, available(right)));
        }
        return n + (5 - n % 17 + 17) % 17;
    }

    const timelineLength = options => frameCount(options.duration, options.method, options.overlap, options.sourceDurations);

    function statuses(options) {
        const { spec, available, cn, method } = options;
        const count = timelineLength(options);
        const occupied = new Map();
        const results = {};
        for (const item of spec?.guides || []) {
            const value = item.position_value;
            const percent = item.position_mode === 'percent';
            const frame = percent ? round(value / 100 * (count - 1)) : value;
            let error = '';
            if (!Number.isFinite(value) || !Number.isInteger(frame) || frame < 0 || frame >= count ||
                (percent && (value < 0 || value > 100))) {
                error = percent ? '0–100%' : (cn ? `帧号须为 0–${count - 1} 的整数` : `Use an integer frame from 0–${count - 1}`);
            } else if (item.strength !== undefined && (!Number.isFinite(item.strength) || item.strength < 0 || item.strength > 1)) {
                error = cn ? '引导强度须为 0–1' : 'Strength must be between 0 and 1';
            } else if (item.strength === 0) {
                results[item.slot] = { label: cn ? `第 ${frame} 帧 · 已跳过` : `Frame ${frame} · skipped` };
                continue;
            } else if (!available.includes(inDirector(options.owner) ? sourceRef(item) : item.slot)) {
                error = cn ? '请先绑定图片' : 'Bind an image';
            } else if (occupied.has(frame)) {
                error = cn ? `第 ${frame} 帧有多张引导图` : `Duplicate Guide at frame ${frame}`;
                results[occupied.get(frame)] = { label: error, error: true };
            } else occupied.set(frame, item.slot);
            const endpoint = /h3_(transition|loop)_/.test(method) && (frame === 0 || frame === count - 1);
            const label = (cn ? `第 ${frame} 帧` : `Frame ${frame}`) + ` · ${(frame / 24).toFixed(2)} s`
                + (endpoint ? (cn ? ' · 与首尾帧重叠' : ' · overlaps endpoint') : '');
            results[item.slot] = { frame, label: error || label, error: !!error };
        }
        return results;
    }

    function slotControls({ cn, spec, owner, disabled }, slot, status, ref) {
        const t = (en, zh) => cn ? zh : en;
        const canvas = owner === 'node' || owner === 'inspector';
        const item = slot && spec?.guides?.find(g => g.slot === slot);
        const number = ref ? Number(ref.slice(6)) : slots.indexOf(slot) + 1;
        const title = `${t('Image', '图')} ${number}`;
        const role = ref || canvas ? t('Guide', '引导图') : t('Use as Guide', '转为引导图');
        const full = ref && !item && spec?.guides?.length >= tail.length;
        const toggle = `<label class="h3-guide-toggle">
            <input type="checkbox" data-guide-toggle="${ref || slot}" role="switch" aria-label="${title} · ${role}" ${item ? 'checked' : ''} ${full || disabled ? 'disabled' : ''}>
            <span>${role}</span></label>`;
        if (!item) return { toggle, editor: '' };
        const percent = item.position_mode === 'percent';
        const strength = t('Strength', '引导强度');
        const editor = `<div class="h3-guide-line" data-guide-slot="${slot}">
            <div class="h3-guide-pos">${canvas ? `<span>${t('Position', '位置')}</span>` : ''}
                <select data-guide-field="position_mode" aria-label="${t('Position unit', '位置单位')} ${number}" ${disabled ? 'disabled' : ''}>
                    <option value="percent" ${percent ? 'selected' : ''}>%</option>
                    <option value="frame" ${percent ? '' : 'selected'}>${t('Frame', '帧')}</option>
                </select>
                <input type="number" min="0" ${percent ? 'max="100" step="any"' : 'step="1"'} required ${disabled ? 'disabled' : ''}
                    data-guide-field="position_value" aria-label="${t('Position', '位置')} ${number}" value="${escape(item.position_value ?? '')}">
            </div>
            <label class="h3-guide-strength">${strength}
                <input type="range" min="0" max="1" step=".05" data-guide-field="strength" aria-label="${strength} ${number}" value="${escape(item.strength ?? 1)}" ${disabled ? 'disabled' : ''}>
                <output>${Number(item.strength ?? 1).toFixed(2)}</output>
            </label>
            <span role="status" class="h3-guide-status" data-error="${status.error || false}">${status.label}</span>
        </div>`;
        return { toggle, editor };
    }

    function guideSummary({ cn, available, references, spec, owner }) {
        const t = (en, zh) => cn ? zh : en;
        const director = inDirector(owner);
        const refs = director ? references.filter(ref => !bySource(spec, ref))
            : available.filter(slot => slots.includes(slot) && !has(spec, slot));
        const inventory = refs.map((s, i) => `${t('Image', '图')} ${director ? Number(s.slice(6)) : slots.indexOf(s) + 1} → &lt;Picture ${i + 1}&gt;`).join(' · ');
        const summary = director
            ? `${t('Guides', '引导图')} ${spec?.guides?.length || 0}/${tail.length} · ${t('How to use', '使用说明')}`
            : t('Timeline guides · experimental', '时间轴引导图 · 实验功能');
        return `${spec?.guides?.length ? `<div class="h3-guide-inventory">${inventory || t('No numbered reference pictures', '没有参与编号的参考图')}</div>` : ''}
            <details class="h3-guide-help"><summary>${summary}</summary>
                ${director ? t('Choose up to four pool images here. Turning a switch off restores the picture as a reference. Click its thumbnail to remove it.',
                    '可从素材池任选最多 4 张图，仅对当前分镜或转场生效。关闭开关可恢复为参考图，点击缩略图可取消引用。') : ''}
                ${t('Prompt expansion reads guides in time order to plan motion without assigning Picture labels. Lower strength allows freer motion and transitions. Strength is non-linear and stays constant throughout sampling. Zero skips this guide for both expansion and generation; 1 uses native guidance. Frames start at 0; percentages follow the aligned video length.',
                    '扩写时会按时间顺序看引导图，补充动作与镜头衔接，不占用 Picture 编号。引导强度越低，动作和场景衔接越自由。强度非线性，整次采样保持不变。0 表示扩写和生成都跳过该图，1 使用原生引导。帧号从 0 开始，百分比随对齐后的时长移动。')}
            </details>`;
    }

    function canvasBridge(options) {
        return `<input type="hidden" data-${options.owner}-param="h3_guide_spec" value="${escape(JSON.stringify(options.spec || null))}">`;
    }

    function canvasFooter(options, slot, computed) {
        if (!tail.includes(slot) || (!options.available.includes(slot) && !has(options.spec, slot))) return '';
        const { toggle, editor } = slotControls(options, slot, (computed || statuses(options))[slot]);
        return toggle + editor;
    }

    function canvasRole({ spec, cn, available }, slot) {
        if (has(spec, slot)) return cn ? '引导图' : 'Guide';
        const index = available.filter(key => !has(spec, key)).indexOf(slot);
        return index < 0 ? '' : `${cn ? '参考' : 'Ref'} #${index + 1}`;
    }

    function updateCanvasCount(panel, options, computed) {
        const badge = panel.querySelector('[data-guide-count]');
        if (!badge) return;
        const count = options.spec?.guides?.length || 0;
        const error = Object.values(computed).some(item => item.error);
        badge.textContent = count ? `${options.cn ? '引导图' : 'Guides'} ${count}${error ? ' !' : ''}` : '';
        badge.dataset.error = String(error);
    }

    function refreshPanel(current, options) {
        if (options.owner === 'main') return refreshMainCards(current, options);
        if (inDirector(options.owner)) return refreshDirector(current, options);
        const encoded = JSON.stringify(options);
        if (current.dataset.guideOptions === encoded) return;
        current.dataset.guideOptions = encoded;
        const computed = statuses(options);
        for (const entry of current.querySelectorAll('[data-guide-port]')) {
            const slot = entry.dataset.guidePort;
            const hint = entry.querySelector('em');
            hint.textContent = canvasRole(options, slot);
            hint.hidden = !hint.textContent;
            entry.toggleAttribute('data-h3-guide-image', has(options.spec, slot));
            entry.querySelector('.h3-guide-footer').innerHTML = canvasFooter(options, slot, computed);
        }
        updateCanvasCount(current, options, computed);
        current.querySelector('input[type=hidden]').value = JSON.stringify(options.spec || null);
    }

    function directorCard(ref, preview, active) {
        if (!/^image_[1-9]$/.test(ref)) return preview;
        return `<div class="h3-guide-card" data-guide-source="${ref}" ${active ? 'data-h3-guide-image' : ''}>
            ${preview}<div class="h3-guide-panel h3-guide-footer"></div></div>`;
    }

    function refreshDirector(picker, options) {
        const encoded = JSON.stringify(options);
        let summary = picker.querySelector('.h3-guide-summary');
        if (summary && picker.dataset.guideOptions === encoded) return;
        picker.dataset.guideOptions = encoded;
        const computed = statuses(options);
        for (const card of picker.querySelectorAll('[data-guide-source]')) {
            const ref = card.dataset.guideSource;
            const slot = bySource(options.spec, ref)?.slot;
            const { toggle, editor } = slotControls(options, slot, computed[slot], ref);
            const footer = card.querySelector('.h3-guide-footer');
            footer.innerHTML = toggle + editor;
            if (options.disabled) footer.querySelectorAll('input, select').forEach(el => el.disabled = true);
        }
        if (!summary) {
            summary = document.createElement('div');
            summary.className = 'h3-guide-panel h3-guide-summary';
            picker.append(summary);
        }
        const open = summary.querySelector('details')?.open;
        summary.innerHTML = guideSummary(options);
        if (open) summary.querySelector('details').open = true;
    }

    function edit(panelNode, field) {
        const options = JSON.parse(panelNode.dataset.guideOptions);
        const guides = options.spec?.guides || [];
        const toggle = field.dataset.guideToggle;
        if (toggle) {
            const director = inDirector(options.owner);
            if (field.checked) {
                const slot = director ? tail.find(s => !has(options.spec, s)) : toggle;
                if (!slot) { field.checked = false; return; }
                guides.push({ slot, ...(director ? { source_ref: toggle } : {}),
                    position_mode: 'percent', position_value: 50, strength: .8 });
            } else {
                const index = guides.findIndex(item => (director ? sourceRef(item) : item.slot) === toggle);
                if (index !== -1) guides.splice(index, 1);
            }
        } else {
            const slot = field.closest('[data-guide-slot]').dataset.guideSlot;
            const item = guides.find(g => g.slot === slot);
            const key = field.dataset.guideField;
            if (key === 'position_mode') {
                const last = timelineLength(options) - 1;
                if (Number.isFinite(item.position_value)) {
                    item.position_value = field.value === 'frame' ? round(item.position_value / 100 * last)
                        : Number((item.position_value * 100 / Math.max(1, last)).toFixed(4));
                }
                item.position_mode = field.value;
            } else item[key] = field.value === '' ? null : Number(field.value);
        }
        options.spec = options.owner === 'main' && !guides.length ? null : { schema_version: 1, guides };
        if (toggle && inDirector(options.owner)) {
            // Changing a role also changes selection and all reference badges.
            panelNode.dispatchEvent(new CustomEvent('h3-guide-edit', { bubbles: true, detail: { ...options, toggle } }));
            return;
        }
        if (toggle || field.tagName === 'SELECT') {
            refreshPanel(panelNode, options);
            const target = toggle ? `[data-guide-toggle="${toggle}"]` : `[data-guide-slot="${field.closest('[data-guide-slot]').dataset.guideSlot}"] select`;
            panelNode.querySelector(target)?.focus({ preventScroll: true });
        } else {
            panelNode.dataset.guideOptions = JSON.stringify(options);
            const computed = statuses(options);
            if (panelNode.hasAttribute('data-canvas-guides')) updateCanvasCount(panelNode, options, computed);
            panelNode.querySelectorAll('[data-guide-slot]').forEach(line => {
                const status = computed[line.dataset.guideSlot];
                const label = line.querySelector('.h3-guide-status');
                label.textContent = status.label;
                label.dataset.error = status.error || false;
                line.querySelector('output').textContent = Number(line.querySelector('[type=range]').value).toFixed(2);
            });
        }
        if (options.owner === 'main') {
            writeMain(options.spec);
            root.SimpAIParameterProfiles?.invalidate();
        } else if (inDirector(options.owner)) {
            panelNode.dispatchEvent(new CustomEvent('h3-guide-edit', { bubbles: true, detail: options }));
        } else {
            const input = panelNode.querySelector('input[type=hidden]');
            input.value = JSON.stringify(options.spec);
            input.dispatchEvent(new Event('change', { bubbles: true }));
        }
    }

    let mainSpec = null;
    let invalidRestore = false;
    let mainContext;
    let observer;

    // The four footers share one timeline, but each belongs to its own Gradio image.
    // Leave the upload widgets in place so other presets can reuse the same grid.
    function refreshMainCards(grid, options) {
        const encoded = JSON.stringify(options);
        const changed = grid.dataset.guideOptions !== encoded;
        const host = grid.querySelector('[data-h3-guides="main"]');
        if (changed || !host.querySelector('details')) {
            grid.dataset.guideOptions = encoded;
            const open = host.querySelector('details')?.open;
            host.innerHTML = `<div class="h3-guide-panel"><div class="h3-guide-body">${guideSummary(options)}</div></div>`;
            if (open) host.querySelector('details').open = true;
        }
        let computed;
        for (const slot of tail) {
            const image = document.getElementById(slot);
            if (!image) continue;
            let footer = image.querySelector(':scope > .h3-guide-footer');
            if (footer && !changed) continue;
            if (!footer) {
                footer = document.createElement('div');
                footer.className = 'h3-guide-panel h3-guide-footer';
                image.append(footer);
            }
            computed ||= statuses(options);
            const { toggle, editor } = slotControls(options, slot, computed[slot]);
            footer.innerHTML = toggle + editor;
            if (editor) image.dataset.h3GuideImage = `${options.cn ? '引导图' : 'Guide'} ${slots.indexOf(slot) + 1}`;
            else delete image.dataset.h3GuideImage;
        }
    }

    function clearMainCards(grid) {
        delete grid.dataset.guideOptions;
        for (const slot of tail) {
            const image = document.getElementById(slot);
            if (!image) continue;
            image.querySelector(':scope > .h3-guide-footer')?.remove();
            delete image.dataset.h3GuideImage;
        }
    }

    function writeMain(spec, invalid = false) {
        invalidRestore = invalid;
        mainSpec = !invalid && spec?.guides?.length ? spec : null;
        const input = root.document?.querySelector('#h3_guide_spec textarea, #h3_guide_spec input');
        if (input) {
            const value = invalid ? spec : mainSpec;
            input.value = typeof value === 'string' ? value : value == null ? '' : JSON.stringify(value);
            input.dispatchEvent(new Event('input', { bubbles: true }));
        }
    }
    function updateMain() {
        if (!mainContext) return;
        const { method, cn } = mainContext;
        const host = document.querySelector('[data-h3-guides="main"]');
        if (!host) return;
        const grid = host.closest('#scene_input_images');
        if (invalidRestore) {
            clearMainCards(grid);
            host.innerHTML = `<div class="h3-guide-status" data-error="true" role="alert">${
                cn ? '无法读取保存的引导图设置，请重置后重新选择。' : 'Could not read saved Guide settings. Reset and select them again.'
            } <button type="button">${cn ? '重置引导图' : 'Reset Guides'}</button></div>`;
            host.querySelector('button').onclick = () => {
                writeMain(null);
                updateMain();
                root.SimpAIParameterProfiles?.invalidate();
            };
            return;
        }
        const number = (name, fallback) => Number(document.querySelector(`#${name} input[type=number], #${name} input[type=range]`)?.value || fallback);
        const available = slots.filter(slot => {
            const element = document.getElementById(slot === slots[0] ? 'scene_canvas' : slot);
            return !!element && (root.SimpAISketch?.get?.(element)?.hasImage?.() || !!element.querySelector('img[src]:not([src=""])'));
        });
        const sourceDurations = /h3_(transition|loop)_/.test(method)
            ? ['scene_video', 'scene_reference_video'].map(id => document.querySelector(`#${id} video`)?.duration) : [];
        refreshMainCards(grid, { owner: 'main', method, cn, available, sourceDurations, duration: number('scene_video_duration', 5),
            overlap: number('scene_var_number5', .75), spec: mainSpec });
    }
    function syncMain(state, method) {
        const host = document.getElementById('h3_guide_controls');
        if (!host) return;
        const active = supported(method);
        const preset = state?.__preset || state?.preset || String(method || '').replace('_2_pass_', '_');
        const owner = state?.user_did || state?.__did || mainContext?.owner;
        if (mainContext && (!active || preset !== mainContext.preset || (mainContext.owner && owner !== mainContext.owner))) {
            writeMain(null);
        }
        mainContext = active ? { method, preset, owner, cn: /^(cn|zh)/i.test(state?.__lang || 'cn') } : null;
        host.toggleAttribute('data-guide-active', active);
        observer?.disconnect();
        if (!active) {
            clearMainCards(host.closest('#scene_input_images'));
            return;
        }
        observer ||= new MutationObserver(updateMain);
        for (const id of ['scene_canvas', 'scene_input_images_row_1', 'scene_input_images_row_2']) {
            const el = document.getElementById(id);
            if (el) observer.observe(el, { subtree: true, childList: true, attributes: true, attributeFilter: ['src'] });
        }
        updateMain();
    }
    root.document?.addEventListener('input', event => {
        const field = event.target;
        if (field.matches?.('[data-guide-field], [data-guide-toggle]')) edit(field.closest('[data-guide-options]'), field);
        else if (mainContext && field.closest?.('#scene_video_duration, #scene_var_number5, #scene_canvas')) updateMain();
    }, true);
    for (const type of ['loadedmetadata', 'emptied']) {
        root.document?.addEventListener(type, event => {
            if (mainContext && event.target.closest?.('#scene_video, #scene_reference_video')) updateMain();
        }, true);
    }

    root.SimpAIH3Guides = { canvasBridge, canvasFooter, canvasRole, refreshPanel, supported, has, slots, syncMain, frameCount, statuses,
        directorCard, refreshDirector, bySource, sourceRef,
        isMainGuide: slot => !!mainContext && has(mainSpec, slot),
        restoreMain(spec) {
            // A corrupt workspace field must not cancel restoration of the other controls.
            let saved = spec;
            if (typeof saved === 'string' && saved) {
                try { saved = JSON.parse(saved); } catch { saved = {}; }
            }
            if (spec != null && spec !== '' && (!saved || (saved.schema_version !== undefined && saved.schema_version !== 1)
                || !Array.isArray(saved.guides) || saved.guides.length > tail.length
                || saved.guides.some(item => !tail.includes(item?.slot) || !['percent', 'frame'].includes(item.position_mode))
                || new Set(saved.guides.map(item => item.slot)).size !== saved.guides.length)) {
                // Keep invalid data blocked by the backend until the user explicitly resets it.
                writeMain(spec, true);
            } else writeMain(saved);
            updateMain();
        } };
})(typeof window === 'undefined' ? globalThis : window);
