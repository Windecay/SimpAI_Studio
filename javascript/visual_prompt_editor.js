(function (root) {
    'use strict';
    if (root.SimpAIVisualPromptEditor) return;
    const scriptSource = typeof document !== 'undefined' ? document.currentScript?.src : '';
    let waveformHelperTask = null;
    async function loadWaveformHelper() {
        if (root.SimpAICanvasWorkbenchMediaHelpers?.createAudioWaveformPeaks) return root.SimpAICanvasWorkbenchMediaHelpers.createAudioWaveformPeaks;
        if (!waveformHelperTask && scriptSource && root.SimpAILazyAssetLoader?.loadScriptOnce) {
            const url = new URL(scriptSource);
            url.pathname = url.pathname.replace(/visual_prompt_editor\.js$/, 'canvas_workbench/media_helpers.js');
            waveformHelperTask = root.SimpAILazyAssetLoader.loadScriptOnce(url.href).catch(() => { waveformHelperTask = null; });
        }
        await waveformHelperTask;
        return root.SimpAICanvasWorkbenchMediaHelpers?.createAudioWaveformPeaks;
    }
    const clone = value => JSON.parse(JSON.stringify(value));
    const escape = value => String(value ?? '').replace(/[&<>"']/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char]));
    const tokenPattern = /<(Picture|Video|Audio)\s+(\d+)>/g;
    const language = state => String(state?.__lang || '').toLowerCase().startsWith('en');
    const text = (state, en, cn) => language(state) ? en : cn;
    const studioEndpointUrl = url => root.SimpAICanvasWorkbenchUtils?.studioEndpointUrl(url) ?? url;
    const safeUrl = value => {
        const url = String(value || '').replace(/^\/file=/, '/gradio_api/file=');
        return /^(?:\/(?!\/)|https?:\/\/|blob:|data:image\/(?:png|jpeg|webp);base64,)/i.test(url) ? studioEndpointUrl(url) : '';
    };
    function mediaFilename(value) {
        try {
            return decodeURIComponent(String(value || '')).replace(/\\/g, '/').split('/').pop().split('?')[0];
        } catch { return ''; }
    }
    function matchingAsset(ref, asset) {
        if (ref.asset_id === asset.asset_id) return true;
        // Gradio copies media to its cache but preserves the stored filename.
        const filename = mediaFilename(asset.preview_url || asset.path);
        return !!filename && filename === mediaFilename(ref.preview_url || ref.preview);
    }
    function addUploadedMedia(card, asset, replaceIndex = null) {
        const kind = String(asset?.mime || '').split('/')[0];
        if (!asset?.asset_id || !['image', 'audio'].includes(kind)) throw new Error('unsupported_media_type');
        const media = card.media || [];
        if (replaceIndex !== null && (!Number.isInteger(replaceIndex) || !media[replaceIndex])) throw new Error('asset_not_found');
        const previous = replaceIndex === null ? null : media[replaceIndex];
        if (previous && String(previous.mime || '').split('/')[0] !== kind) throw new Error('media_kind_mismatch');
        const next = media.slice(), ref = { ...clone(asset), unavailable: false };
        const index = replaceIndex ?? next.findIndex(item => item.asset_id === ref.asset_id);
        if (index >= 0) next[index] = ref;
        else next.push(ref);
        const seen = new Set(), unique = next.filter(item => {
            if (seen.has(item.asset_id)) return false;
            seen.add(item.asset_id); return true;
        });
        if (unique.filter(item => item.mime?.startsWith('image/')).length > 9) throw new Error('too_many_images');
        if (unique.filter(item => item.mime?.startsWith('audio/')).length > 3) throw new Error('too_many_audios');
        card.media = unique; card.media_ids = unique.map(item => item.asset_id);
        if (kind === 'image' && (!card.image_source_asset_id || card.image_source_asset_id === previous?.asset_id)) {
            card.image_mode = 'reference'; card.image_source_asset_id = asset.asset_id;
        }
        return !!previous;
    }
    function sourceIdentity(item) {
        if (String(item.preview || '').startsWith('waveform:')) return '';
        if (item.asset_id) return String(item.asset_id);
        if (item.source_identity) return String(item.source_identity);
        if (!item.preview) return String(item.source_id || item.slot || '');
        let hash = 2166136261;
        for (const char of String(item.preview)) hash = Math.imul(hash ^ char.charCodeAt(0), 16777619);
        return `source:${(hash >>> 0).toString(16)}`;
    }
    function references(inventory = {}) {
        return ['image', 'video', 'audio'].flatMap(kind => (inventory[`${kind}_refs`] || []).map((item, index) => ({
            ...item, kind, token: `<${{ image: 'Picture', video: 'Video', audio: 'Audio' }[kind]} ${index + 1}>`,
            identity: sourceIdentity(item),
        })));
    }
    function characterInsertionRange(value, selection) {
        const range = { start: selection.start, end: selection.end };
        if (range.start !== range.end) return range;
        const headings = Array.from(String(value).matchAll(
            /^(subject_definitions|retention_analysis|summary|detailed_description|integrated_multimodal_description|overall_soundscape|non_diegetic_music):[ \t]*/gm));
        if (!headings.some(match => range.start >= match.index && range.start <= match.index + match[0].length)) return range;
        const description = headings.find(match => match[1] === 'integrated_multimodal_description')
            || headings.find(match => match[1] === 'detailed_description');
        if (!description) return range;
        let position = description.index + description[0].length;
        const marker = String(value).slice(position).match(/^\s*\[Shot\s+\d+\](?:\s+At\s+[^,\n]+,)?\s*/);
        if (marker) position += marker[0].length;
        return { start: position, end: position };
    }
    function normalizeBindings(value) {
        if (!Array.isArray(value)) return [];
        return value.slice(0, 100).filter(item => item && typeof item === 'object' && item.card?.id).map((item, index) => ({
            speaker_id: /^S[1-9]\d*$/.test(item.speaker_id || '') ? item.speaker_id : `S${index + 1}`,
            card: {
                id: String(item.card.id), revision: Number(item.card.revision) || 1,
                name: String(item.card.name || ''), appearance: String(item.card.appearance || ''),
                voice_description: String(item.card.voice_description || ''),
            },
            references: (Array.isArray(item.references) ? item.references : []).slice(0, 12).map(ref => ({
                asset_id: String(ref.asset_id || ''), token: String(ref.token || ''),
                slot: String(ref.slot || ''), identity: String(ref.identity || ''),
            })),
        }));
    }
    function planMediaAttachments(media, inventory, slots) {
        const current = references(inventory);
        const ordered = Array.isArray(slots) ? slots : [];
        const assignments = [], reused = [], skipped = [], seen = new Set();
        for (const asset of media || []) {
            if (!asset.asset_id || seen.has(asset.asset_id)) continue;
            seen.add(asset.asset_id);
            const kind = String(asset.mime || '').startsWith('image/') ? 'image'
                : String(asset.mime || '').startsWith('audio/') ? 'audio' : '';
            if (!kind) throw new Error('unsupported_media_type');
            const candidates = ordered.filter(slot => slot.kind === kind);
            if (!candidates.length) {
                skipped.push({ asset_id: asset.asset_id, kind, reason: 'unsupported_media_kind' });
                continue;
            }
            const existing = current.find(ref => matchingAsset(ref, asset) && ref.kind === kind);
            if (existing) { reused.push({ asset_id: asset.asset_id, slot: existing.slot }); continue; }
            // Append only: filling an earlier gap would renumber existing prompt tokens.
            const occupied = current.filter(ref => ref.kind === kind).map(ref => ref.slot);
            const last = Math.max(-1, ...occupied.map(slot => candidates.findIndex(item => item.key === slot)),
                ...candidates.map((slot, index) => slot.occupied ? index : -1));
            const target = candidates.find((slot, index) => index > last
                && !slot.occupied && !occupied.includes(slot.key)
                && !assignments.some(item => item.slot === slot.key));
            if (!target) throw new Error('reference_capacity');
            assignments.push({ asset_id: asset.asset_id, slot: target.key });
        }
        if (!assignments.length && !reused.length && skipped.length) throw new Error('reference_media_unsupported');
        return { assignments, reused, skipped };
    }
    function validateBindings(bindings, inventory) {
        const refs = references(inventory);
        return normalizeBindings(bindings).flatMap(binding => binding.references.flatMap(saved => {
            const current = refs.find(ref => ref.slot === saved.slot && ref.identity === saved.identity);
            return current?.identity && current.token === saved.token ? [] : [{ name: binding.card.name, token: saved.token }];
        }));
    }
    function serializeDom(node) {
        if (node.nodeType === 3) return node.textContent;
        if (node.nodeType === 1 && node.hasAttribute('data-vpe-raw')) return node.getAttribute('data-vpe-raw');
        if (node.nodeName === 'BR') return '\n';
        return Array.from(node.childNodes || []).map((child, index) => {
            const prefix = index && /^(DIV|P)$/.test(child.nodeName) ? '\n' : '';
            return prefix + serializeDom(child);
        }).join('');
    }
    function renderPrompt(value, refs, characters = [], state = {}) {
        const names = characters.map(card => card.name).filter(Boolean).sort((a, b) => b.length - a.length);
        const escapedNames = names.map(name => name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
        const pattern = new RegExp('<(?:Picture|Video|Audio|Subject)\\s+\\d+>|\\[Shot\\s+\\d+\\]|<\\/?d>|\\[(?:Chinese|English)\\]|^(?:subject_definitions|retention_analysis|summary|detailed_description|integrated_multimodal_description|overall_soundscape|non_diegetic_music):' + (escapedNames.length ? `|${escapedNames.join('|')}` : ''), 'gm');
        let output = '', offset = 0;
        for (const match of String(value).matchAll(pattern)) {
            output += escape(value.slice(offset, match.index));
            const ref = refs.find(item => item.token === match[0]);
            const card = characters.find(item => item.name === match[0]);
            const portrait = card?.media?.find(item => item.mime?.startsWith('image/'));
            const preview = safeUrl(portrait?.preview_url || (ref?.kind === 'image' ? ref.preview_url || ref.preview : ''));
            const kind = card ? 'character' : /^<d>|^<\/d>|^\[(Chinese|English)\]/.test(match[0]) ? 'dialogue' : (ref ? 'media' : 'marker');
            const icon = card ? 'user' : ref?.kind === 'audio' ? 'volume-high' : ref?.kind === 'video' ? 'film' : 'image';
            const label = ref ? text(state, `${ref.kind} ${match[0].match(/\d+/)[0]}`, `${{image: '图片', audio: '声音', video: '视频'}[ref.kind]} ${match[0].match(/\d+/)[0]}`) : match[0];
            output += `<span class="sai-vpe-token is-${kind}" contenteditable="false" data-vpe-raw="${escape(match[0])}" title="${escape(match[0])}">${preview ? `<img src="${escape(preview)}" alt="">` : (card || ref ? `<i class="fa-solid fa-${icon}"></i> ` : '')}${escape(label)}</span>`;
            offset = match.index + match[0].length;
        }
        return output + escape(value.slice(offset));
    }
    async function request(action, payload, state) {
        const controller = new AbortController();
        const timer = root.setTimeout(() => controller.abort(),
            action === 'resolve' || /-(poll|stop)$/.test(action) ? 15000
                : /^(voice|image|backup)-/.test(action) || ['import', 'import-preview', 'export', 'recover', 'recovery-preview'].includes(action) ? 120000 : 30000);
        try {
            const response = await fetch(studioEndpointUrl(`/describe-image/visual-characters/${action}`), {
                method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ ...payload, user_did: state?.user_did || state?.__user_did || '', __lang: state?.__lang }),
                ...(controller ? { signal: controller.signal } : {}),
            });
            const result = await response.json();
            if (!response.ok || !result.ok) {
                const code = action.startsWith('image-') && result.error === 'unknown_character_action'
                    ? 'character_image_service_outdated' : result.error || `HTTP ${response.status}`;
                const error = new Error(code);
                error.status = response.status;
                error.missing_media = result.missing_media;
                throw error;
            }
            return result;
        } catch (error) {
            if (error.name === 'AbortError') throw new Error(action === 'resolve' ? 'media_request_timeout'
                : action.startsWith('image-') ? 'image_request_timeout'
                    : action.startsWith('voice-') ? 'voice_request_timeout' : 'character_request_timeout');
            throw error;
        } finally {
            if (timer) root.clearTimeout(timer);
        }
    }
    function voiceDefaults(voice, state) {
        return {
            instruction: '', sample_text: text(state,
                'Hello. It is good to meet you. Let us begin our story.',
                '你好，很高兴见到你。让我们从这里开始，讲述一段新的故事。'),
            language: language(state) ? 'English' : 'Chinese', seed: 0, ...(voice || {}),
        };
    }
    function addGeneratedVoice(card, result) {
        if (result.character_id !== card.id || !result.asset?.mime?.startsWith('audio/')) throw new Error('voice_result_missing');
        if (card.media.some(ref => ref.asset_id === result.asset.asset_id)) return;
        if (card.media.filter(ref => ref.mime?.startsWith('audio/')).length >= 3) throw new Error('too_many_audios');
        card.media.push(clone(result.asset));
    }
    function characterImageMode(card) {
        return ['text', 'reference'].includes(card?.image_mode) ? card.image_mode
            : card?.media?.some(ref => ref.mime?.startsWith('image/')) ? 'reference' : 'text';
    }
    function characterImageSource(card) {
        const images = (card?.media || []).filter(ref => ref.mime?.startsWith('image/'));
        return images.find(ref => ref.asset_id === card.image_source_asset_id)
            || images.find(ref => !ref.character_sheet) || images[0];
    }
    function imagePresetRoute(entry, mode = 'text') {
        if (!entry || ['video', 'audio'].includes(entry.engine_type || entry.default_engine?.engine_type)
                || ['video', 'audio'].includes(entry.media_capability?.output_type)
                || entry.media_capability?.interaction_requirements?.length) return null;
        const themes = entry.schema?.themes || [];
        if (mode === 'reference') {
            if (entry.name !== 'Qwen2.1-Edit') return null;
            const theme = themes.find(key => entry.schema?.per_theme?.[key]?.task_method === 'qwen_image21_edit_cn');
            return { theme: theme || entry.schema?.default_theme || themes[0] || '' };
        }
        const theme = themes.find(key => entry.schema?.per_theme?.[key]?.supported_tasks?.includes('text_to_image'));
        if (theme) return { theme };
        const tasks = entry.media_capability?.supported_tasks;
        if (tasks?.length && !tasks.includes('text_to_image')) return null;
        if (!tasks?.length && /edit|kontext|inpaint|outpaint|repair|pose|a2r/i.test(`${entry.name} ${entry.task_method || ''}`)) return null;
        return { theme: entry.schema?.default_theme || themes[0] || '' };
    }
    function characterImagePreset(card, presets) {
        const mode = characterImageMode(card);
        const compatible = presets.filter(entry => imagePresetRoute(entry, mode));
        const saved = mode === 'reference' ? card.image_edit_preset : card.image_preset;
        return compatible.find(entry => entry.name === saved)
            || compatible.find(entry => entry.name === (mode === 'reference' ? 'Qwen2.1-Edit' : 'Krea2-Turbo'))
            || compatible.find(entry => !entry.missing) || compatible[0];
    }
    function addGeneratedImage(card, result) {
        if (result.character_id !== card.id || !result.asset?.mime?.startsWith('image/')) throw new Error('character_image_result_missing');
        if (card.media.some(ref => ref.asset_id === result.asset.asset_id)) return;
        if (card.media.filter(ref => ref.mime?.startsWith('image/')).length >= 9) throw new Error('too_many_images');
        card.media.unshift(clone(result.asset));
    }
    function audioTime(value) {
        const seconds = Number.isFinite(Number(value)) ? Math.max(0, Math.floor(Number(value))) : 0;
        return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
    }
    function waveformBars(values) {
        return (Array.isArray(values) ? values : []).slice(0, 160)
            .filter(value => Number.isFinite(Number(value))).map(value =>
                `<i style="height:${Math.max(2, Math.min(100, Math.abs(Number(value)) * 100)).toFixed(2)}%"></i>`).join('');
    }
    function audioPlayerHtml(ref, state) {
        const url = safeUrl(ref.preview_url || ref.preview);
        if (!url) return '';
        const bars = waveformBars(ref.waveform);
        const label = ref.name || text(state, 'Character voice', '角色声音');
        return `<div class="sai-vpe-audio" data-vpe-audio>
<audio src="${escape(url)}" preload="metadata" hidden></audio>
<button type="button" data-vpe-audio-toggle title="${escape(text(state, 'Play', '播放'))}" aria-label="${escape(text(state, `Play ${label}`, `播放 ${label}`))}" data-vpe-audio-label="${escape(label)}"><i class="fa-solid fa-play"></i></button>
<div class="sai-vpe-wave-track"><div class="sai-vpe-wave-bars" data-vpe-waveform${bars ? ' data-ready="true"' : ''} aria-hidden="true">${bars}</div><div class="sai-vpe-wave-bars is-played" data-vpe-waveform-played aria-hidden="true">${bars}</div><b class="sai-vpe-wave-cursor" aria-hidden="true"></b>
<input type="range" data-vpe-audio-seek min="0" max="1000" step="1" value="0" disabled aria-label="${escape(text(state, `Seek ${label}`, `试听位置 ${label}`))}"></div>
<output data-vpe-audio-time>0:00 / ${audioTime(ref.duration)}</output>
<span data-vpe-audio-error role="status" hidden></span></div>`;
    }
    function previewPlacement(anchor, viewport, image = {}) {
        const margin = 12, gap = 10;
        const maxWidth = Math.max(1, Math.min(480, viewport.width - margin * 2));
        const maxHeight = Math.max(1, Math.min(360, viewport.height - margin * 2 - 36));
        const naturalWidth = Number(image.width) || 480, naturalHeight = Number(image.height) || 320;
        const scale = Math.min(1, maxWidth / naturalWidth, maxHeight / naturalHeight);
        const width = Math.max(1, naturalWidth * scale);
        const imageHeight = Math.max(1, naturalHeight * scale), height = imageHeight + 36;
        const left = Math.max(margin, Math.min(anchor.left, viewport.width - width - margin));
        const below = anchor.bottom + gap;
        const top = below + height <= viewport.height - margin ? below
            : Math.max(margin, Math.min(anchor.top - height - gap, viewport.height - height - margin));
        return { left, top, width, imageHeight };
    }
    function createMediaPreviewController(host, state) {
        const t = (en, cn) => text(state, en, cn);
        const players = new Set(), peaks = new Map(), controllers = new Set();
        let disposed = false, previewAnchor = null;
        const preview = document.createElement('div');
        preview.className = 'sai-vpe-image-preview';
        preview.hidden = true;
        preview.setAttribute('role', 'tooltip');
        preview.innerHTML = '<img alt=""><span></span>';
        // This is a sibling of the dialog, outside every scrolling/editor container.
        host.appendChild(preview);
        const hidePreview = () => { preview.hidden = true; previewAnchor = null; };
        const positionPreview = () => {
            if (!previewAnchor?.isConnected) { hidePreview(); return; }
            const image = preview.querySelector('img');
            const box = previewPlacement(previewAnchor.getBoundingClientRect(),
                { width: root.innerWidth, height: root.innerHeight },
                { width: image.naturalWidth, height: image.naturalHeight });
            Object.assign(preview.style, { left: `${box.left}px`, top: `${box.top}px`, width: `${box.width}px` });
            image.style.height = `${box.imageHeight}px`;
        };
        preview.querySelector('img').addEventListener('load', positionPreview);
        preview.querySelector('img').addEventListener('error', hidePreview);
        host.addEventListener('pointerover', event => {
            const token = event.target.closest?.('.sai-vpe-token');
            const image = token?.querySelector('img') || (event.target.matches?.('img') ? event.target : null);
            if (!image || preview.contains(image)) return;
            const anchor = token || image;
            if (previewAnchor === anchor) return;
            const url = safeUrl(image.currentSrc || image.src);
            if (!url) return;
            previewAnchor = anchor;
            const label = token?.getAttribute('data-vpe-raw')
                || image.closest('.sai-vpe-character')?.querySelector('strong')?.textContent
                || t('Character reference', '角色参考图');
            preview.querySelector('img').src = url;
            preview.querySelector('img').alt = label;
            preview.querySelector('span').textContent = label;
            preview.hidden = false; positionPreview();
        });
        host.addEventListener('pointerout', event => {
            if (previewAnchor && !previewAnchor.contains(event.relatedTarget)) hidePreview();
        });
        host.addEventListener('scroll', hidePreview, true);
        host.addEventListener('pointerdown', hidePreview);
        root.addEventListener('resize', hidePreview);

        async function loadWaveform(audio, bars, played, error) {
            if (bars.dataset.ready || disposed) return;
            const url = audio.currentSrc || audio.src;
            const helper = await loadWaveformHelper();
            if (disposed || !bars.isConnected) return;
            if (!helper) {
                error.textContent = t('Waveform unavailable; audio playback is still available.', '波形暂不可用，仍可试听音频。');
                error.hidden = false; return;
            }
            if (!peaks.has(url)) {
                const controller = new AbortController();
                controllers.add(controller);
                peaks.set(url, (async () => {
                    try {
                        const response = await fetch(url, { signal: controller.signal });
                        if (!response.ok || Number(response.headers.get('content-length')) > 20 * 1024 * 1024) return [];
                        const blob = await response.blob();
                        return !disposed && blob.size <= 20 * 1024 * 1024 ? await helper(blob, 96) : [];
                    } catch { return []; }
                    finally { controllers.delete(controller); }
                })());
            }
            const values = await peaks.get(url);
            if (!disposed && bars.isConnected) {
                const html = waveformBars(values);
                bars.innerHTML = html; played.innerHTML = html;
                if (html) bars.dataset.ready = 'true';
                else {
                    peaks.delete(url);
                    error.textContent = t('Waveform unavailable; audio playback is still available.', '波形暂不可用，仍可试听音频。');
                    error.hidden = false;
                }
            }
        }
        function release(audio) {
            audio.pause(); audio.removeAttribute('src'); audio.load();
            players.delete(audio);
        }
        function sync() {
            hidePreview();
            for (const audio of players) if (!host.contains(audio)) release(audio);
            host.querySelectorAll('[data-vpe-audio]').forEach(player => {
                const audio = player.querySelector('audio');
                if (players.has(audio)) return;
                players.add(audio);
                const toggle = player.querySelector('[data-vpe-audio-toggle]');
                const seek = player.querySelector('[data-vpe-audio-seek]');
                const output = player.querySelector('[data-vpe-audio-time]');
                const error = player.querySelector('[data-vpe-audio-error]');
                const bars = player.querySelector('[data-vpe-waveform]');
                const played = player.querySelector('[data-vpe-waveform-played]');
                let scrubbing = false;
                const update = () => {
                    const duration = Number.isFinite(audio.duration) ? audio.duration : 0;
                    const ratio = duration > 0 ? Math.max(0, Math.min(1, audio.currentTime / duration)) : 0;
                    player.style.setProperty('--vpe-playhead', `${(ratio * 100).toFixed(3)}%`);
                    if (!scrubbing) seek.value = String(Math.round(ratio * 1000));
                    seek.disabled = duration <= 0 || !!audio.error;
                    seek.setAttribute('aria-valuetext', `${audioTime(audio.currentTime)} / ${audioTime(duration)}`);
                    output.textContent = `${audioTime(audio.currentTime)} / ${audioTime(duration)}`;
                    toggle.title = audio.paused ? t('Play', '播放') : t('Pause', '暂停');
                    toggle.setAttribute('aria-label', `${toggle.title} ${toggle.dataset.vpeAudioLabel}`);
                    toggle.querySelector('i').className = `fa-solid fa-${audio.paused ? 'play' : 'pause'}`;
                };
                const play = async () => {
                    for (const other of players) if (other !== audio) other.pause();
                    error.hidden = true;
                    try { await audio.play(); }
                    catch (failure) {
                        if (failure.name !== 'AbortError' && !disposed && host.contains(audio)) {
                            error.textContent = t('Audio could not be played.', '音频无法播放。'); error.hidden = false;
                        }
                    }
                    if (disposed || !host.contains(audio)) audio.pause();
                    else update();
                };
                toggle.addEventListener('click', event => {
                    event.stopPropagation();
                    if (audio.paused) { audio.ontimeupdate = null; if (audio.error) audio.load(); play(); loadWaveform(audio, bars, played, error); }
                    else audio.pause();
                });
                seek.addEventListener('pointerdown', () => { scrubbing = true; audio.ontimeupdate = null; });
                const endScrub = () => { scrubbing = false; update(); };
                seek.addEventListener('pointerup', endScrub);
                seek.addEventListener('pointercancel', endScrub);
                seek.addEventListener('lostpointercapture', endScrub);
                seek.addEventListener('input', () => {
                    if (!Number.isFinite(audio.duration) || audio.duration <= 0) return;
                    audio.ontimeupdate = null;
                    audio.currentTime = Math.min(audio.duration, audio.duration * Number(seek.value) / 1000);
                    update();
                    if (audio.paused && audio.currentTime < audio.duration) play();
                });
                for (const event of ['timeupdate', 'durationchange', 'pause', 'ended', 'seeking', 'seeked']) audio.addEventListener(event, update);
                audio.addEventListener('play', () => {
                    for (const other of players) if (other !== audio) other.pause();
                    update();
                });
                audio.addEventListener('loadedmetadata', () => { update(); loadWaveform(audio, bars, played, error); });
                audio.addEventListener('error', () => {
                    if (disposed || !host.contains(audio)) return;
                    error.textContent = t('Audio could not be loaded.', '音频无法加载。'); error.hidden = false; update();
                });
                if (audio.readyState >= 1) { update(); loadWaveform(audio, bars, played, error); }
            });
        }
        return {
            sync, hidePreview,
            pauseAll() { for (const audio of players) audio.pause(); },
            dispose() {
                disposed = true; hidePreview();
                root.removeEventListener('resize', hidePreview);
                for (const controller of controllers) controller.abort();
                for (const audio of players) release(audio);
                peaks.clear(); preview.remove();
            },
        };
    }
    let active = null;
    function open(options = {}) {
        if (typeof document === 'undefined') return null;
        active?.close();
        if (active) return active.host;
        const state = options.langState || root.simpleaiTopbarSystemParams || {};
        const t = (en, cn) => text(state, en, cn);
        const tr = key => language(state) ? key : root.localization?.[key] || key;
        let inventory = options.inventory || {};
        let refs = references(inventory);
        let value = String(options.value || '');
        const targets = options.targets || [];
        let targetId = options.activeTarget || targets[0]?.id || '';
        const targetValues = Object.fromEntries(targets.map(target => [target.id, String(target.value || '')]));
        if (targets.length) value = targetValues[targetId] || '';
        let bindings = normalizeBindings(options.bindings);
        let cards = [], draft = null, dirty = false, busy = false, composing = false;
        let folders = [], selectedFolder = 'all', editingFolderId = null;
        let storage = null, pendingImport = null;
        let listRequestVersion = 0, saveRequestVersion = 0, librarySaving = false;
        let usingCard = '';
        let rawMode = false, savedSelection = { start: value.length, end: value.length }, mentionStart = null;
        let history = [], redo = [], lastSnapshot = { value, bindings: clone(bindings), targets: clone(targetValues) };
        let voiceJob = null, voiceTimer = null, pollingVoice = false;
        let imageJob = null, imageTimer = null, pollingImage = false;
        let voiceRequestSeq = 0, imageRequestSeq = 0;
        let stoppingVoice = false, stoppingImage = false;
        let imageMessage = '';
        let imagePresets = [], imagePresetsLoading = false, imagePresetsLoaded = false;
        let imagePresetsTask = null;
        let pendingUpload = null;
        const previousFocus = document.activeElement;
        const host = document.createElement('div');
        host.className = `sai-vpe-backdrop${options.canvasMode ? ' is-canvas-character-library' : ''}`;
        const button = (action, icon, label) => `<button type="button" data-vpe-action="${action}" title="${escape(label)}" aria-label="${escape(label)}"><i class="fa-solid fa-${icon}"></i></button>`;
        const dialogTitle = options.canvasMode ? t('Audiovisual character library', '视听角色卡库')
            : t('Characters & prompts', '角色与提示词');
        host.innerHTML = `<section class="sai-vpe-dialog" role="dialog" aria-modal="true" aria-label="${escape(dialogTitle)}">
<header><strong>${escape(dialogTitle)}</strong><div class="sai-vpe-actions">${options.canvasMode ? '' : root.SimpAIStudioHelp?.button('character_cards') || ''}${options.canvasMode ? '' : button('undo', 'rotate-left', t('Undo', '撤销'))}${options.canvasMode ? '' : button('redo', 'rotate-right', t('Redo', '重做'))}${button('close', 'xmark', t('Close', '关闭'))}</div></header>
<div class="sai-vpe-body"><aside class="sai-vpe-library">
<div class="sai-vpe-actions"><strong>${escape(t('Character library', '角色库'))}</strong>${button('new', 'plus', t('New audiovisual character', '新建视听角色'))}${button('refresh', 'arrows-rotate', t('Refresh', '刷新'))}</div>
<div class="sai-vpe-actions"><button type="button" data-vpe-action="import-card">${escape(tr('Import character'))}</button><button type="button" data-vpe-action="recovery">${escape(t('Backups & recovery', '备份与恢复'))}</button></div>
<input type="file" data-vpe-import accept=".json,application/json" hidden>
<div data-vpe-storage class="sai-vpe-storage" hidden></div>
<select data-vpe-category aria-label="${escape(t('Category', '分类'))}"><option value="audiovisual">${escape(t('Audiovisual', '视听创作'))}</option><option value="roleplay">${escape(t('Roleplay', '角色扮演'))}</option><option value="all">${escape(t('All', '全部'))}</option></select>
<section class="sai-vpe-folders" aria-label="${escape(tr('Character folders'))}">
<div class="sai-vpe-actions"><strong>${escape(tr('Character folders'))}</strong>${button('folder-new', 'folder-plus', tr('New folder'))}${button('folder-rename', 'pen', tr('Rename folder'))}${button('folder-delete', 'trash', tr('Delete folder'))}</div>
<select data-vpe-folder aria-label="${escape(tr('Character folder'))}"><option value="all">${escape(tr('All characters'))}</option><option value="">${escape(tr('Ungrouped'))}</option></select>
<div data-vpe-folder-form hidden><label>${escape(tr('Folder name'))}<input data-vpe-folder-name maxlength="100" autocomplete="off"></label><div class="sai-vpe-actions"><button type="button" data-vpe-action="folder-save">${escape(tr('Save folder'))}</button><button type="button" data-vpe-action="folder-cancel">${escape(t('Cancel', '取消'))}</button></div></div>
</section>
<input type="search" data-vpe-search aria-label="${escape(t('Search characters', '搜索角色'))}" placeholder="${escape(t('Search characters', '搜索角色'))}">
<div data-vpe-cards class="sai-vpe-cards"></div>
${options.canvasMode ? '' : `
<strong>${escape(t('Current references', '当前参考素材'))}</strong><div data-vpe-refs class="sai-vpe-refs"></div>
`}
</aside><main class="sai-vpe-main">${targets.length ? `<label class="sai-vpe-target">${escape(t('Editing', '编辑位置'))}<select data-vpe-target>${targets.map(target => `<option value="${escape(target.id)}"${target.id === targetId ? ' selected' : ''}>${escape(target.label)}</option>`).join('')}</select></label>` : ''}<div class="sai-vpe-mode" role="group" aria-label="${escape(t('Editing mode', '编辑模式'))}"><button type="button" data-vpe-mode="visual" aria-pressed="true">${escape(t('Visual', '可视化'))}</button><button type="button" data-vpe-mode="raw" aria-pressed="false">${escape(t('Source', '原文'))}</button></div>
<section data-vpe-import-review class="sai-vpe-import-review" hidden></section>
<div class="sai-vpe-rich" data-vpe-rich contenteditable="true" role="textbox" aria-multiline="true" aria-label="${escape(t('Prompt', '提示词'))}" spellcheck="false"></div>
<textarea data-vpe-raw-editor class="sai-vpe-raw" aria-label="${escape(t('Prompt source', '提示词原文'))}" hidden spellcheck="false"></textarea>
<div data-vpe-mentions class="sai-vpe-mentions" role="listbox" hidden></div>
<div data-vpe-bindings class="sai-vpe-bindings"></div>
</main><aside class="sai-vpe-detail" data-vpe-detail hidden></aside></div>
<footer><span data-vpe-status role="status" aria-live="polite"></span><div class="sai-vpe-actions">${options.canvasMode ? '' : `<button type="button" data-vpe-action="close">${escape(t('Cancel', '取消'))}</button>`}${options.onCanvasApply ? `<button type="button" data-vpe-action="canvas-apply" class="is-primary" disabled><i class="fa-solid fa-panorama"></i> ${escape(t('Add to canvas', '添加到画布'))}</button>` : ''}${options.canvasMode ? '' : `<button type="button" data-vpe-action="apply" class="is-primary"><i class="fa-solid fa-check"></i> ${escape(targets.length ? t('Apply to storyboard', '写回分镜表') : t('Apply', '应用'))}</button>`}</div></footer></section>`;
        const query = selector => host.querySelector(selector);
        const mediaPreviews = createMediaPreviewController(host, state);
        const rich = query('[data-vpe-rich]'), raw = query('[data-vpe-raw-editor]');
        const status = message => { query('[data-vpe-status]').textContent = message; };
        const imageStatus = message => {
            imageMessage = message;
            status(message);
            const output = query('[data-vpe-image-status]');
            if (output) { output.textContent = message; output.hidden = !message; }
        };
        const errorText = error => {
            const code = error?.message || String(error);
            if (error?.missing_media?.length) {
                return t('These older references are unavailable: ', '以下旧素材引用失效：')
                    + error.missing_media.map(item => item.name || item.asset_id).join(', ')
                    + t('. A new upload does not replace older references. Use Re-upload and replace on these rows, or explicitly remove them.',
                        '。上传新文件不会自动替换旧引用，请在这些项上“重新上传替换”，或明确移除该项。');
            }
            const messages = {
                invalid_character_archive: tr('Choose a SimpAI audiovisual character JSON or an exported character backup.'),
                character_archive_too_large: tr('A character backup supports up to 80 MB, with each media file up to 20 MB.'),
                character_archive_media_missing: tr('Some character media is missing. Review the import preview or upload the missing media before exporting.'),
                character_archive_media_mismatch: tr('The media does not match this character backup. Choose an intact backup.'),
                character_backup_not_found: tr('This character backup is unavailable. Refresh the library.'),
                character_id_conflict: tr('A file already exists for this character. Import its backup as a new card instead.'),
                character_storage_error: tr('Character files could not be read or saved. Check the user directory and its permissions.'),
                character_library_unreadable: tr('Character files could not be read or saved. Check the user directory and its permissions.'),
                character_folders_unreadable: tr('Character folders could not be read. Check the user directory before retrying.'),
                invalid_character_folder_name: tr('Enter a folder name of 1 to 100 characters without line breaks.'),
                character_folder_name_exists: tr('A folder with this name already exists.'),
                character_folder_not_found: tr('This character folder no longer exists. Refresh the library and choose another folder.'),
                character_request_timeout: tr('The character request timed out. Refresh to check the library before retrying a save or import.'),
                generation_not_allowed: t('Current identity is not allowed to generate.', '当前身份没有生成权限。'),
                character_image_prompt_required: t('Enter an appearance or image prompt.', '请填写外观描述或生图提示词。'),
                character_image_service_outdated: t('Studio has not loaded character image generation yet. Restart Studio, then refresh this page.', '当前 Studio 尚未加载角色生图接口。请重启 Studio，再刷新页面。'),
                character_image_preset_required: t('Select an image preset.', '请选择生图预设。'),
                character_image_reference_preset_required: t('Select Qwen2.1 Edit for portrait conversion.', '图片转换请选择 Qwen2.1 编辑预设。'),
                character_image_source_required: t('Upload or select a character portrait.', '请上传或选择一张角色照。'),
                character_image_mode_invalid: t('Select a character image mode.', '请选择角色生图方式。'),
                character_image_models_missing: t('The selected preset has missing models. Choose an installed preset.', '所选预设缺少模型，请选择已安装模型的预设。'),
                character_image_run_not_found: t('This image task is unavailable.', '生图任务已不可用。'),
                character_image_result_missing: t('The task did not return one character sheet.', '任务未返回一张有效的角色设定图。'),
                character_image_save_failed: t('The generated sheet could not be saved. Check progress to retry.', '生成图片保存失败，可检查进度重试。'),
                image_request_timeout: t('Image request timed out. Check progress to retry.', '生图请求超时，可检查进度重试。'),
                image_api_unavailable: t('Image generation is unavailable. Reload the page.', '生图模块未加载，请刷新页面。'),
                character_name_required: t('Enter a character name.', '请填写角色名称。'),
                character_revision_conflict: t('This card changed elsewhere. Refresh before saving.', '角色卡已在其他位置修改，请刷新后重新编辑。'),
                unsupported_or_oversized_media: t('Unsupported media, or file exceeds 20 MB.', '媒体格式不支持，或文件超过 20 MB。'),
                asset_not_found: t('Reference asset is unavailable.', '参考素材已不可用。'),
                asset_file_missing: t('The reference file is missing. Upload it again.', '参考文件已不存在，请重新上传。'),
                media_kind_mismatch: t('Choose the same media type when replacing a reference.', '替换时请选择相同类型的图片或声音。'),
                reference_capacity: t('Not enough appendable reference slots. Existing inputs were not replaced.', '可追加的参考槽位不足，未替换现有输入。'),
                reference_media_unsupported: options.directorSegmentId
                    ? t('This shot mode does not accept the reference types on this card. Use compatible media or insert the character description.', '\u5f53\u524d\u5206\u955c\u6a21\u5f0f\u4e0d\u652f\u6301\u8fd9\u5f20\u89d2\u8272\u5361\u7684\u7d20\u6750\u7c7b\u578b\uff0c\u53ef\u9009\u62e9\u9002\u7528\u7d20\u6750\u6216\u4f7f\u7528\u89d2\u8272\u63cf\u8ff0\u3002')
                    : t('This preset does not accept the reference types on this card. Use a character with compatible media or insert its description.', '当前预设不接收这张卡片的素材类型，可选择含适用素材的角色或使用角色描述。'),
                media_slot_occupied: t('A reference slot is now occupied. Refresh and retry.', '参考槽位已被占用，请刷新后重试。'),
                invalid_trim_range: t('Enter a valid audio time range.', '请输入有效的音频起止时间。'),
                audio_trim_unavailable: t('Audio trimming requires ffmpeg.', '当前音频裁剪需要 ffmpeg。'),
                audio_trim_failed: t('Audio trimming failed. The original is unchanged.', '音频裁剪失败，原音频未改变。'),
                media_apply_timeout: t('Input update timed out. Check the input slots before retrying.', '输入更新超时，请检查素材槽位后重试。'),
                director_prompt_target_changed: t('This shot changed or was removed. Reopen its prompt editor.', '\u5f53\u524d\u5206\u955c\u5df2\u6539\u53d8\u6216\u5220\u9664\uff0c\u8bf7\u91cd\u65b0\u6253\u5f00\u5b83\u7684\u63d0\u793a\u8bcd\u7f16\u8f91\u5668\u3002'),
                media_request_timeout: t('Loading character media timed out. Try again.', '\u89d2\u8272\u7d20\u6750\u52a0\u8f7d\u8d85\u65f6\uff0c\u8bf7\u91cd\u8bd5\u3002'),
                voice_style_model_unavailable: t('Enable and configure the existing VLM before expanding voice style.', '请先启用并配置项目已有的 VLM，再生成声音风格。'),
                voice_style_empty: t('No voice style was returned.', '声音风格生成结果为空。'),
                voice_style_failed: t('Voice style generation failed. Your existing style is unchanged.', '声音风格生成失败，原有风格未改变。'),
                voice_design_fields_required: t('Enter voice style and sample text.', '请填写声音风格和试听文本。'),
                voice_run_not_found: t('This voice task is unavailable or belongs to another user.', '音色任务不存在、已过期或不属于当前用户。'),
                voice_request_timeout: t('Request timed out. The voice task may still be running.', '请求超时，音色任务可能仍在运行。'),
                voice_generation_failed: t('Voice generation failed. Existing media is unchanged.', '音色生成失败，原有素材未改变。'),
                voice_result_missing: t('No valid character audio was returned.', '没有返回有效的角色音频。'),
                too_many_audios: t('A character supports up to three audio references.', '每个角色最多保存三段参考声音。'),
                invalid_voice_seed: t('Seed must be an integer from 0 to 2147483647.', '种子需为 0 到 2147483647 之间的整数。'),
                invalid_voice_language: t('Select a supported voice language.', '请选择支持的语音语言。'),
            };
            return messages[code] || `${t('Operation failed', '操作失败')}: ${code}`;
        };
        function selection() {
            if (rawMode) return { start: raw.selectionStart, end: raw.selectionEnd };
            const selected = root.getSelection();
            if (!selected?.rangeCount || !rich.contains(selected.anchorNode) || !rich.contains(selected.focusNode)) return savedSelection;
            const range = selected.getRangeAt(0);
            const before = range.cloneRange();
            before.selectNodeContents(rich);
            before.setEnd(range.startContainer, range.startOffset);
            const start = serializeDom(before.cloneContents()).length;
            return { start, end: start + serializeDom(range.cloneContents()).length };
        }
        function restoreCaret(offset) {
            if (rawMode) { raw.focus(); raw.setSelectionRange(offset, offset); return; }
            rich.focus();
            const range = document.createRange();
            let remaining = offset, placed = false;
            for (const child of rich.childNodes) {
                const length = serializeDom(child).length;
                if (remaining <= length) {
                    if (child.nodeType === 3) range.setStart(child, remaining);
                    else if (remaining === 0) range.setStartBefore(child);
                    else range.setStartAfter(child);
                    placed = true; break;
                }
                remaining -= length;
            }
            if (!placed) { range.selectNodeContents(rich); range.collapse(false); }
            range.collapse(true);
            const selected = root.getSelection();
            selected.removeAllRanges(); selected.addRange(range);
            savedSelection = { start: offset, end: offset };
        }
        function record() {
            const next = { value, bindings: clone(bindings), targets: { ...targetValues, ...(targetId ? { [targetId]: value } : {}) } };
            if (JSON.stringify(next) === JSON.stringify(lastSnapshot)) return;
            history.push(lastSnapshot);
            if (history.length > 100) history.shift();
            redo = []; lastSnapshot = next;
        }
        function renderText(caret) {
            mediaPreviews.hidePreview();
            rich.innerHTML = renderPrompt(value, refs, bindings.map(binding => cards.find(card => card.id === binding.card.id) || binding.card), state);
            raw.value = value;
            if (caret !== undefined) restoreCaret(caret);
            const undoButton = query('[data-vpe-action="undo"]');
            const redoButton = query('[data-vpe-action="redo"]');
            if (undoButton) undoButton.disabled = !history.length;
            if (redoButton) redoButton.disabled = !redo.length;
            query('[data-vpe-bindings]').innerHTML = bindings.map((binding, index) =>
                `<div class="sai-vpe-binding"><div class="sai-vpe-binding-title"><strong>${escape(binding.card.name)}</strong><small>${escape(binding.speaker_id)}</small><button type="button" data-vpe-unbind="${index}" title="${escape(t('Remove binding', '移除绑定'))}" aria-label="${escape(t('Remove binding', '移除绑定'))}"><i class="fa-solid fa-xmark"></i></button></div>${['Picture', 'Audio'].map(kind => {
                    const assigned = binding.references.filter(ref => ref.token.startsWith(`<${kind} `));
                    const label = kind === 'Picture' ? t('Appearance', '外观参考') : t('Voice', '声音参考');
                    return `<div class="sai-vpe-binding-media"><span>${escape(label)}</span>${assigned.length ? assigned.map(saved => {
                        const current = refs.find(ref => ref.slot === saved.slot && ref.identity === saved.identity);
                        const preview = kind === 'Picture' ? safeUrl(current?.preview_url || current?.preview) : '';
                        return `<button type="button" data-vpe-insert="${escape(saved.token)}" title="${escape(saved.token)}">${preview ? `<img src="${escape(preview)}" alt="">` : `<i class="fa-solid fa-${kind === 'Picture' ? 'image' : 'volume-high'}"></i>`}<span>${escape(saved.token)}</span></button>`;
                    }).join('') : `<small>${escape(t('Not assigned', '未关联'))}</small>`}</div>`;
                }).join('')}${options.warnReferenceChanges && binding.references.some(saved => !refs.some(ref => ref.slot === saved.slot && ref.identity === saved.identity && ref.token === saved.token))
                    ? `<small role="status">${escape(t('Character references changed. Reassign or remove the binding.', '\u89d2\u8272\u53c2\u8003\u5df2\u6539\u53d8\uff0c\u8bf7\u91cd\u65b0\u5173\u8054\u6216\u79fb\u9664\u7ed1\u5b9a\u3002'))}</small>` : ''}</div>`).join('');
        }
        function insert(inserted, character, keepText = false) {
            const definitionTarget = options.definitionTarget;
            const { start, end } = character && definitionTarget === 'prompt' && mentionStart === null
                ? characterInsertionRange(value, savedSelection) : savedSelection;
            const from = mentionStart ?? start;
            const atDefinitions = character?.references?.length && definitionTarget && targetId === definitionTarget;
            if (!atDefinitions && !keepText) value = value.slice(0, from) + inserted + value.slice(end);
            let caret = keepText ? end : from + inserted.length;
            if (character && definitionTarget) {
                const api = root.SimpAIH3StoryboardEditor;
                if (definitionTarget === 'prompt' && api) {
                    value = api.definePromptCharacters(value, [character], state, true);
                    caret = value.length;
                } else if (Object.hasOwn(targetValues, definitionTarget) && api) {
                    targetValues[targetId] = value;
                    targetValues[definitionTarget] = api.characterSubjectDefinitions(targetValues[definitionTarget], [character], state, true);
                    if (atDefinitions) { value = targetValues[definitionTarget]; caret = value.length; }
                }
            }
            mentionStart = null; query('[data-vpe-mentions]').hidden = true;
            record(); renderText(caret);
        }
        function mediaHtml(ref) {
            const url = safeUrl(ref.preview_url || ref.preview);
            if (!url) return '<i class="fa-solid fa-file"></i>';
            if (String(ref.mime || ref.kind).startsWith('image')) return `<img src="${escape(url)}" alt="" loading="lazy">`;
            if (String(ref.mime || ref.kind).startsWith('audio')) return audioPlayerHtml(ref, state);
            return `<video src="${escape(url)}" controls preload="none"></video>`;
        }
        function folderOptions(selected, includeAll = false) {
            return (includeAll ? `<option value="all"${selected === 'all' ? ' selected' : ''}>${escape(tr('All characters'))}</option>` : '')
                + `<option value=""${selected === '' ? ' selected' : ''}>${escape(tr('Ungrouped'))}</option>`
                + folders.map(folder => `<option value="${escape(folder.id)}"${selected === folder.id ? ' selected' : ''}>${escape(folder.name)}</option>`).join('');
        }
        function renderFolders() {
            if (selectedFolder !== 'all' && !folders.some(folder => folder.id === selectedFolder)) selectedFolder = '';
            query('[data-vpe-folder]').innerHTML = folderOptions(selectedFolder, true);
            if (draft) {
                const folder = folders.find(item => item.id === draft.folder_id);
                draft.folder_id = folder?.id || ''; draft.folder_name = folder?.name || '';
                const field = query('[data-vpe-draft-folder]');
                if (field) field.innerHTML = folderOptions(draft.folder_id);
            }
            lockFolderControls();
        }
        function lockFolderControls() {
            const locked = busy || !!usingCard || !!voiceJob || !!imageJob;
            const managed = folders.some(folder => folder.id === selectedFolder);
            host.querySelectorAll('.sai-vpe-folders button,.sai-vpe-folders input,.sai-vpe-folders select,[data-vpe-draft-folder]').forEach(element => {
                element.disabled = locked || (!managed && ['folder-rename', 'folder-delete'].includes(element.dataset.vpeAction));
            });
        }
        function renderCards() {
            const filter = query('[data-vpe-search]').value.toLowerCase();
            query('[data-vpe-cards]').innerHTML = cards.filter(card => (selectedFolder === 'all' || (card.folder_id || '') === selectedFolder)
                && `${card.name} ${card.appearance}`.toLowerCase().includes(filter)).map(card => {
                const image = card.media?.find(ref => ref.mime?.startsWith('image/'));
                const voice = card.media?.find(ref => ref.mime?.startsWith('audio/'));
                return `<article class="sai-vpe-character${bindings.some(binding => binding.card.id === card.id) ? ' is-used' : ''}">
<button type="button" data-vpe-card="${escape(card.id)}" class="sai-vpe-portrait" aria-label="${escape(t(`Use ${card.name}`, `使用 ${card.name}`))}">${image ? mediaHtml(image) : `<span class="sai-vpe-monogram">${escape(Array.from(card.name || '?').slice(0, 2).join(''))}</span>`}</button>
<div class="sai-vpe-card-heading"><strong>${escape(card.name)}</strong><button type="button" data-vpe-edit="${escape(card.id)}" aria-label="${escape(t(`Edit ${card.name}`, `编辑 ${card.name}`))}" title="${escape(t('Edit character', '编辑角色'))}"><i class="fa-solid fa-pen"></i></button></div>
<small>${escape(card.category === 'roleplay' ? t('Roleplay', '角色扮演') : t('Audiovisual', '视听创作'))} · ${escape(card.folder_name || tr('Ungrouped'))}${voice ? ` · ${escape(t('Voice ready', '已有音色'))}` : ''}</small>
<p class="sai-vpe-card-description">${escape(card.appearance || card.voice_description || t('No description', '暂无描述'))}</p>
${voice ? mediaHtml(voice) : ''}
<button type="button" class="sai-vpe-use" data-vpe-card="${escape(card.id)}"><i class="fa-solid fa-${options.canvasMode ? 'pen' : 'plus'}"></i> ${escape(options.canvasMode ? t('Edit character', '编辑角色') : t('Use character', '使用角色'))}</button></article>`;
            }).join('') || `<p>${escape(tr(filter ? 'No characters match this search.' : 'No characters in this folder and category.'))}</p><button type="button" data-vpe-action="show-all">${escape(tr('Show all characters'))}</button>`;
            updateUseControls();
            mediaPreviews.sync();
        }
        function renderStorage() {
            const panel = query('[data-vpe-storage]');
            if (!storage) return;
            const groups = new Map();
            for (const entry of storage.backups || []) {
                if (!groups.has(entry.id)) groups.set(entry.id, []);
                groups.get(entry.id).push(entry);
            }
            panel.innerHTML = `<strong>${escape(t('Restore from automatic backups', '从自动备份恢复角色'))}</strong>
<p>${escape(t('Choose a character and version below. No folders or hash files need to be selected.', '直接选择下面的角色和版本，不需要查找文件夹或哈希文件。'))}</p>
${[...groups].map(([id, versions]) => `<div class="sai-vpe-backup-row"><strong>${escape(versions[0].name)}</strong>
<small>${escape(versions[0].deleted ? t('Deleted character: restore as a new card', '已删除角色：恢复为新卡')
    : versions[0].live ? t('Existing card is kept; recovery creates a copy', '已有角色保留，恢复会新建副本')
        : t('Missing character: restore from backup', '角色已缺失，可从备份恢复'))}</small>
<select data-vpe-backup="${escape(id)}" aria-label="${escape(t('Backup version', '备份版本'))}">${versions.map(entry => `<option value="${escape(entry.backup_id)}">${escape(`v${entry.revision} · ${entry.updated_at ? new Date(entry.updated_at).toLocaleString(language(state) ? 'en' : 'zh-CN') : ''} · ${entry.media_count} ${t('media', '份素材')}`)}</option>`).join('')}</select>
<div class="sai-vpe-actions"><button type="button" data-vpe-action="backup-preview:${escape(id)}">${escape(t('Preview and restore', '预览并恢复'))}</button><button type="button" data-vpe-action="backup-export:${escape(id)}">${escape(t('Download complete backup', '下载完整备份'))}</button></div></div>`).join('') || `<p>${escape(t('No automatic audiovisual backups found in this workspace.', '当前工作区尚无视听角色自动备份。'))}</p>`}
<details><summary>${escape(t('Storage diagnostics', '存储诊断'))}</summary><p>${escape(tr('Characters belong to the current identity. Check the identity and user directory if the list changed.'))}</p>
<strong>${escape(tr('Character descriptions and settings'))}</strong><code>${escape(storage.directory)}</code>
<strong>${escape(tr('Automatic character backups'))}</strong><code>${escape(storage.backup_directory)}</code>
<strong>${escape(t('Character version history', '角色历史版本备份'))}</strong><code>${escape(storage.history_directory || '')}</code>
<p>${escape(tr('Images and audio alone cannot restore the original written descriptions. Import the original character JSON or a complete backup.'))}</p>
${storage.migration_conflicts?.length || storage.migration_unreadable?.length ? `<p role="alert">${escape(t('Legacy migration needs attention. Original files were kept; conflicting files were not overwritten.', '旧库迁移需要核对。原文件已保留，同名冲突没有覆盖。'))}</p><ul>${[...(storage.migration_conflicts || []), ...(storage.migration_unreadable || [])].map(name => `<li>${escape(name)}</li>`).join('')}</ul>` : ''}
${storage.unreadable_files?.length ? `<p role="alert">${escape(tr('These character files could not be read:'))}</p><ul>${storage.unreadable_files.map(name => `<li>${escape(name)}</li>`).join('')}</ul>` : ''}
${storage.recoverable?.length ? storage.recoverable.map(card => `<button type="button" data-vpe-action="recover:${escape(card.id)}">${escape(tr('Preview recovery'))}: ${escape(card.name)}</button>`).join('') : `<p>${escape(tr('No missing cards have an automatic backup here.'))}</p>`}</details>`;
        }
        function renderImportPreview(preview) {
            const panel = query('[data-vpe-import-review]');
            panel.hidden = false;
            panel.innerHTML = `<strong>${escape(preview.character.name)}</strong><p>${escape(preview.character.appearance || preview.character.image_prompt || '')}</p>
<p>${escape(preview.character.voice_description || '')}</p><p>${escape(tr('Available media'))}: ${preview.media_count - preview.missing_media.length} / ${preview.media_count}</p>
${preview.missing_media.length ? `<p role="alert">${escape(tr('Missing media will not be imported. Descriptions and available media will be kept.'))}</p><ul>${preview.missing_media.map(item => `<li>${escape(item.name)}</li>`).join('')}</ul>` : ''}
<p>${escape(tr((pendingImport?.recoveryId || pendingImport?.backupId) && preview.restore_mode !== 'copy' ? 'Restore this missing card from its backup.' : 'Import creates a new card and keeps existing cards.'))}</p>
<label>${escape(tr('Import into folder'))}<select data-vpe-import-folder><option value="__saved__">${escape(tr('Use saved folder'))}: ${escape(preview.character.folder_name || tr('Ungrouped'))}</option>${folderOptions('')}</select></label>
<div class="sai-vpe-actions"><button type="button" data-vpe-action="confirm-import">${escape(tr(preview.missing_media.length ? 'Import available content' : 'Confirm character import'))}</button><button type="button" data-vpe-action="cancel-import">${escape(t('Cancel', '取消'))}</button></div>`;
            query('[data-vpe-import-folder]').value = pendingImport?.recoveryId || selectedFolder === 'all' ? '__saved__' : selectedFolder;
        }
        function updateUseControls() {
            host.querySelectorAll('button,input,textarea,select').forEach(element => {
                if (usingCard) {
                    if (!element.hasAttribute('data-vpe-use-disabled')) element.dataset.vpeUseDisabled = String(element.disabled);
                    element.disabled = true;
                } else if (element.hasAttribute('data-vpe-use-disabled')) {
                    element.disabled = element.dataset.vpeUseDisabled === 'true';
                    delete element.dataset.vpeUseDisabled;
                }
                if (element.matches('.sai-vpe-use[data-vpe-card]')) {
                    const pending = element.dataset.vpeCard === usingCard;
                    const icon = pending ? 'spinner fa-spin' : options.canvasMode ? 'pen' : 'plus';
                    const label = pending ? t('Adding...', '正在打开...')
                        : options.canvasMode ? t('Edit character', '编辑角色') : t('Use character', '使用角色');
                    element.innerHTML = `<i class="fa-solid fa-${icon}"></i> ${escape(label)}`;
                }
            });
            rich.contentEditable = usingCard || voiceJob || imageJob ? 'false' : 'true';
            if (!usingCard && !voiceJob && !imageJob) {
                const undoButton = query('[data-vpe-action="undo"]');
                const redoButton = query('[data-vpe-action="redo"]');
                if (undoButton) undoButton.disabled = !history.length;
                if (redoButton) redoButton.disabled = !redo.length;
            }
        }
        const editorIsCurrent = () => host.isConnected && active?.host === host;
        async function refresh() {
            const category = query('[data-vpe-category]').value;
            const version = ++listRequestVersion;
            const isCurrent = () => editorIsCurrent() && listRequestVersion === version
                && query('[data-vpe-category]').value === category;
            let result;
            try {
                result = await request('list', { category }, state);
            } catch (error) {
                if (isCurrent()) throw error;
                return false;
            }
            if (!isCurrent()) return false;
            cards = result.characters; storage = result.storage || null; folders = result.folders || [];
            if (options.canvasMode && !draft && cards.length) {
                draft = clone(cards[0]);
                dirty = false;
            }
            renderFolders();
            renderCards(); renderStorage(); renderReferences(); renderText();
            if (options.canvasMode) renderDetail();
            if (storage?.unreadable_files?.length || storage?.recoverable?.length
                    || storage?.migration_conflicts?.length || storage?.migration_unreadable?.length) query('[data-vpe-storage]').hidden = false;
            return true;
        }
        function refreshLibrary() {
            refresh().catch(error => { if (editorIsCurrent()) status(errorText(error)); });
        }
        function discardDraft() {
            return !dirty || root.confirm(t('Discard unsaved character changes?', '放弃尚未保存的角色卡修改？'));
        }
        async function saveDraft() {
            if (!draft) return false;
            if (!dirty && draft.id && draft.category !== 'roleplay') return true;
            if (!draft.name?.trim()) throw new Error('character_name_required');
            const owner = draft, submitted = clone(draft), version = ++saveRequestVersion;
            const isCurrent = () => editorIsCurrent() && draft === owner && saveRequestVersion === version;
            const card = { ...submitted, media_ids: (submitted.media || []).map(ref => ref.asset_id) };
            if (card.category === 'roleplay') { card.source_roleplay_id = card.id; delete card.id; delete card.revision; }
            let result;
            try {
                result = await request('save', { character: card }, state);
            } catch (error) {
                if (isCurrent()) {
                    for (const missing of error.missing_media || []) {
                        const ref = draft.media.find(item => item.asset_id === missing.asset_id);
                        if (ref) { ref.unavailable = true; ref.unavailable_reason = missing.reason; }
                    }
                    if (error.missing_media?.length) renderDetail();
                    throw error;
                }
                return false;
            }
            if (!isCurrent()) return false;
            const changed = JSON.stringify(draft) !== JSON.stringify(submitted);
            if (changed) {
                Object.entries(result.character).forEach(([key, value]) => {
                    if (JSON.stringify(draft[key]) === JSON.stringify(submitted[key])) draft[key] = clone(value);
                });
            } else {
                draft = result.character;
            }
            dirty = changed;
            await refresh();
            return editorIsCurrent() && saveRequestVersion === version;
        }
        function draftMediaHtml() {
            return `<div class="sai-vpe-media">${(draft.media || []).map((ref, index) => `
<div class="sai-vpe-media-row" data-vpe-media-index="${index}">
${mediaHtml(ref)}<span>${escape(ref.name || ref.asset_id)}</span>
${ref.unavailable ? `<p role="alert">${escape(t('This older reference is unavailable. Uploading another file does not replace it.', '这份旧引用已失效，上传其他文件不会自动替换它。'))}</p>` : ''}
<div class="sai-vpe-actions sai-vpe-media-actions">${ref.mime?.startsWith('image/') ? button(`image-convert:${ref.asset_id}`, 'images', t('Convert this image to four views', '将这张图片转为四视图')) : ''}
<button type="button" data-vpe-action="replace-upload:${index}">${escape(t('Re-upload and replace', '重新上传替换'))}</button>
<button type="button" data-vpe-remove-media="${index}" title="${escape(t('Remove media', '移除素材'))}" aria-label="${escape(t('Remove media', '移除素材'))}"><i class="fa-solid fa-xmark"></i></button></div>
${ref.mime?.startsWith('audio/') ? `<details class="sai-vpe-audio-tools"><summary>${escape(t('Trim audio', '裁剪声音'))}</summary><div class="sai-vpe-trim">
<label>${escape(t('Start (s)', '开始（秒）'))}<input type="number" min="0" step="0.01" data-vpe-trim-start value="0"></label>
<label>${escape(t('End (s)', '结束（秒）'))}<input type="number" min="0" step="0.01" data-vpe-trim-end value="${escape(ref.duration || '')}"></label>
${button(`preview-trim:${index}`, 'play', t('Preview range', '试听区间'))}${button(`trim:${index}`, 'scissors', t('Trim to new audio', '裁剪为新音频'))}
${ref.trim_source_asset_id ? button(`restore-audio:${index}`, 'rotate-left', t('Restore original audio', '恢复原音频')) : ''}</div></details>` : ''}</div>`).join('')}</div>`;
        }
        function renderImagePresets() {
            const select = query('[data-vpe-image-preset]');
            if (!select || !draft) return;
            const mode = characterImageMode(draft);
            const compatible = imagePresets.filter(entry => imagePresetRoute(entry, mode));
            const selected = characterImagePreset(draft, imagePresets)?.name || '';
            select.innerHTML = `<option value="">${escape(imagePresetsLoading ? t('Loading presets...', '正在读取预设…') : t('Select image preset', '选择生图预设'))}</option>`
                + compatible.map(entry => `<option value="${escape(entry.name)}"${entry.name === selected ? ' selected' : ''}>${escape(entry.display_name || entry.name)}${entry.missing ? escape(t(' (models missing)', '（缺少模型）')) : ''}</option>`).join('');
        }
        async function loadImagePresets() {
            if (imagePresetsLoading) return imagePresetsTask;
            imagePresetsLoading = true; renderImagePresets();
            imagePresetsTask = (async () => {
                try {
                    const api = root.SimpAICanvasWorkbenchApi;
                    if (!api?.presetCatalog) throw new Error('image_api_unavailable');
                    const result = await api.presetCatalog({ user_context: state });
                    if (!result?.ok) throw new Error(result?.error || 'image_api_unavailable');
                    imagePresets = (result.presets || []).filter(entry => imagePresetRoute(entry) || imagePresetRoute(entry, 'reference'));
                } catch (error) { status(errorText(error)); }
                finally {
                    imagePresetsLoading = false; imagePresetsLoaded = true;
                    if (host.isConnected) renderImagePresets();
                }
            })();
            await imagePresetsTask;
            imagePresetsTask = null;
        }
        function renderDetail() {
            const detail = query('[data-vpe-detail]');
            const voiceExpanded = detail.querySelector('[data-vpe-voice-section]')?.open;
            detail.hidden = !draft && !options.canvasMode;
            if (!draft) {
                detail.innerHTML = options.canvasMode
                    ? `<div class="sai-vpe-library-empty"><i class="fa-regular fa-address-card" aria-hidden="true"></i><button type="button" data-vpe-action="new" class="is-primary">${escape(t('New audiovisual character', '新建视听角色'))}</button></div>`
                    : '';
                mediaPreviews.sync();
                return;
            }
            const imported = draft.category === 'roleplay';
            const imageMode = characterImageMode(draft);
            const sourceImage = characterImageSource(draft);
            const imageRefs = (draft.media || []).filter(ref => ref.mime?.startsWith('image/'));
            draft.voice = voiceDefaults(draft.voice, state);
            detail.innerHTML = `<div class="sai-vpe-actions"><strong>${escape(t('Edit character', '编辑角色'))}</strong>${button('save-card', 'floppy-disk', imported ? t('Save audiovisual copy', '保存为视听副本') : t('Save character', '保存角色'))}${!imported && draft.id ? button('export-card', 'download', t('Export complete backup', '导出完整备份')) + button('delete-card', 'trash', t('Delete character', '删除角色')) : ''}${button('close-detail', 'xmark', t('Close character settings', '收起角色设置'))}</div>
${options.canvasMode ? '' : `<button type="button" class="is-primary sai-vpe-use" data-vpe-action="insert-character"><i class="fa-solid fa-plus"></i> ${escape(t('Use character', '使用角色'))}</button>`}
<div class="sai-vpe-actions"><strong>${escape(t('Portrait & voice', '角色图片与声音'))}</strong>${button('upload', 'file-arrow-up', t('Upload image or audio', '上传图片或音频'))}<input type="file" data-vpe-upload accept="image/png,image/jpeg,image/webp,audio/wav,audio/mpeg,audio/ogg,audio/flac,audio/mp4" hidden></div>
${draftMediaHtml()}
<label>${escape(t('Name', '名称'))}<input data-vpe-field="name" value="${escape(draft.name)}" maxlength="200"></label>
<label>${escape(tr('Character folder'))}<select data-vpe-draft-folder>${folderOptions(draft.folder_id || '')}</select></label>
<label>${escape(t('Appearance', '外观描述'))}<textarea data-vpe-field="appearance" rows="5">${escape(draft.appearance)}</textarea></label>
<section class="sai-vpe-sheet" aria-label="${escape(t('Character sheet', '角色设定图'))}">
<div class="sai-vpe-actions"><strong>${escape(t('Four-view sheet · 1 image', '标准四视图 · 单张'))}</strong>${button('image-presets', 'arrows-rotate', t('Refresh image presets', '刷新生图预设'))}</div>
<div class="sai-vpe-mode sai-vpe-sheet-mode" role="group" aria-label="${escape(t('Image source', '生图来源'))}"><button type="button" data-vpe-action="image-mode:reference" aria-pressed="${imageMode === 'reference'}"${sourceImage ? '' : ' disabled'}>${escape(t('Current image', '当前图片'))}</button><button type="button" data-vpe-action="image-mode:text" aria-pressed="${imageMode === 'text'}">${escape(t('Generate directly', '直接生成'))}</button></div>
${imageMode === 'reference' ? `<label>${escape(t('Character portrait', '角色参考图'))}<select data-vpe-field="image_source_asset_id">${imageRefs.map(ref => `<option value="${escape(ref.asset_id)}"${ref.asset_id === sourceImage?.asset_id ? ' selected' : ''}>${escape(ref.name || ref.asset_id)}</option>`).join('')}</select></label>` : ''}
<label>${escape(t('Image preset', '生图预设'))}<select data-vpe-image-preset data-vpe-field="${imageMode === 'reference' ? 'image_edit_preset' : 'image_preset'}"></select></label>
<label>${escape(t('Additional image prompt', '额外生图提示词'))}<textarea data-vpe-field="image_prompt" rows="3" maxlength="12000">${escape(draft.image_prompt || '')}</textarea></label>
<div class="sai-vpe-sheet-layout"><span>${escape(t('White background', '白底'))}</span><span>${escape(t('Close-up + front / side / back', '特写 + 正面 / 侧面 / 背面'))}</span></div>
<div class="sai-vpe-voice-actions"><button type="button" class="is-primary" data-vpe-action="image-start"><i class="fa-solid fa-wand-magic-sparkles"></i> ${escape(imageMode === 'reference' ? t('Convert to four views', '当前图片转四视图') : t('Generate character sheet', '生成角色设定图'))}</button>
${imageJob ? `${button('image-stop', 'stop', t('Stop image generation', '停止生图'))}${button('image-poll', 'arrows-rotate', t('Check image progress', '检查生图进度'))}<progress data-vpe-image-progress max="1" value="0" aria-label="${escape(t('Image progress', '生图进度'))}"></progress>` : ''}</div>
<p data-vpe-image-status role="status" aria-live="polite"${imageMessage ? '' : ' hidden'}>${escape(imageMessage)}</p></section>
<label>${escape(t('Personality', '性格描述'))}<textarea data-vpe-field="personality" rows="2" maxlength="4000">${escape(draft.personality)}</textarea></label>
<label>${escape(t('Voice', '声音描述'))}<textarea data-vpe-field="voice_description" rows="3">${escape(draft.voice_description)}</textarea></label>
<details data-vpe-voice-section${voiceExpanded || voiceJob ? ' open' : ''}><summary>${escape(t('Voice design', '声音设计'))} · QwenTTS</summary><fieldset class="sai-vpe-voice">
<label>${escape(t('Voice style', '声音风格'))}<textarea data-vpe-voice-field="instruction" rows="3" maxlength="4000">${escape(draft.voice.instruction)}</textarea></label>
<button type="button" data-vpe-action="voice-style"><i class="fa-solid fa-wand-magic-sparkles"></i> ${escape(t('Design voice style', '生成声音风格'))}</button>
<label>${escape(t('Sample text', '试听文本'))}<textarea data-vpe-voice-field="sample_text" rows="3" maxlength="1000">${escape(draft.voice.sample_text)}</textarea></label>
<details><summary>${escape(t('Voice settings', '音色设置'))}</summary><label>${escape(t('Voice language', '语音语言'))}<select data-vpe-voice-field="language">${[
                ['Auto', t('Auto', '自动')], ['Chinese', t('Chinese', '中文')], ['English', t('English', '英文')],
                ['Japanese', t('Japanese', '日语')], ['Korean', t('Korean', '韩语')]
            ].map(([key, label]) => `<option value="${key}"${draft.voice.language === key ? ' selected' : ''}>${escape(label)}</option>`).join('')}</select></label>
<label>${escape(t('Voice seed', '音色种子'))}<input type="number" data-vpe-voice-field="seed" min="0" max="2147483647" step="1" value="${escape(draft.voice.seed)}"></label></details>
<div class="sai-vpe-voice-actions"><button type="button" data-vpe-action="voice-start"><i class="fa-solid fa-microphone"></i> ${escape(t('Generate character voice', '生成角色音色'))}</button>
${voiceJob ? `${button('voice-stop', 'stop', t('Stop voice generation', '停止音色生成'))}${button('voice-poll', 'arrows-rotate', t('Check voice progress', '检查音色进度'))}<progress data-vpe-voice-progress max="1" value="0" aria-label="${escape(t('Voice progress', '音色生成进度'))}"></progress>` : ''}</div></fieldset></details>
<details><summary>${escape(t('Reference settings', '参考素材设置'))}</summary>
${options.onAttachMedia ? `<button type="button" data-vpe-action="attach-media"><i class="fa-solid fa-arrow-right-to-bracket"></i> ${escape(t('Add references only', '仅添加参考素材'))}</button>` : ''}
<div data-vpe-mappings>${(draft.media || []).map(ref => {
                const kind = ref.mime.startsWith('image/') ? 'image' : 'audio';
                return `<label>${escape(ref.name || ref.asset_id)}<select data-vpe-map="${escape(ref.asset_id)}"><option value="">${escape(t('Automatic', '自动选择'))}</option>${refs.filter(item => item.kind === kind).map(item => `<option value="${escape(item.token)}"${matchingAsset(item, ref) ? ' selected' : ''}>${escape(item.token)} ${escape(language(state) ? item.label_en : item.label_cn)}</option>`).join('')}</select></label>`;
            }).join('')}</div>
<button type="button" data-vpe-action="insert-description">${escape(t('Use description only', '仅使用描述'))}</button></details>`;
            lockVoiceControls();
            renderImagePresets();
            if (!imagePresetsLoaded) loadImagePresets();
            mediaPreviews.sync();
            const canvasApply = query('[data-vpe-action="canvas-apply"]');
            if (canvasApply) canvasApply.disabled = !draft.name?.trim();
        }
        function lockVoiceControls() {
            host.querySelectorAll('button,input,textarea,select').forEach(element => {
                if (element.dataset.vpeAction === 'voice-stop') { element.disabled = stoppingVoice; return; }
                if (element.dataset.vpeAction === 'image-stop') { element.disabled = stoppingImage; return; }
                if (['voice-poll', 'image-poll'].includes(element.dataset.vpeAction)) return;
                if (imageJob?.finished && element.dataset.vpeAction === 'close') {
                    element.disabled = false; return;
                }
                if (voiceJob || imageJob) {
                    if (!element.hasAttribute('data-vpe-voice-disabled')) element.dataset.vpeVoiceDisabled = String(element.disabled);
                    element.disabled = true;
                } else if (element.hasAttribute('data-vpe-voice-disabled')) {
                    element.disabled = element.dataset.vpeVoiceDisabled === 'true';
                    delete element.dataset.vpeVoiceDisabled;
                }
            });
            rich.contentEditable = voiceJob || imageJob ? 'false' : 'true';
            lockFolderControls();
        }
        async function pollImage(stop = false) {
            if (!imageJob || (stop ? stoppingImage : pollingImage)) return;
            const job = imageJob;
            const requestId = ++imageRequestSeq;
            const ownsRequest = () => active?.host === host && host.isConnected && imageRequestSeq === requestId;
            if (stop) {
                stoppingImage = true;
                lockVoiceControls();
                imageStatus(t('Stopping image generation...', '正在停止生图...'));
            }
            root.clearTimeout(imageTimer); pollingImage = true;
            try {
                const result = await request(stop ? 'image-stop' : 'image-poll', { run_id: job.run_id }, state);
                if (!ownsRequest() || imageJob !== job) return;
                const progress = query('[data-vpe-image-progress]');
                if (progress) progress.value = Number(result.percent) || 0;
                if (['finished', 'failed', 'canceled', 'skipped', 'cancelled', 'stopped'].includes(result.state)) {
                    stoppingImage = false;
                    if (result.state === 'finished') {
                        addGeneratedImage(draft, result); dirty = true;
                        imageJob = null; lockVoiceControls();
                        await saveDraft();
                        if (!ownsRequest() || imageJob) return;
                        imageStatus(t('Character sheet saved as one image.', '单张角色设定图已保存到角色卡。'));
                    } else {
                        imageJob = null; lockVoiceControls();
                        imageStatus(result.state === 'failed' ? t('Image generation failed. ', '生图失败。') + (result.message || '')
                            : result.state === 'skipped' ? t('Image generation skipped.', '已跳过生图。')
                                : t('Image generation stopped.', '生图已停止。'));
                    }
                    renderDetail();
                } else {
                    imageStatus(stoppingImage ? t('Stopping image generation...', '正在停止生图...')
                        : t('Generating character sheet', '正在生成角色设定图') + ` ${Math.round((Number(result.percent) || 0) * 100)}%`);
                    imageTimer = root.setTimeout(() => pollImage(), 1500);
                }
            } catch (error) {
                if (!ownsRequest()) return;
                if (stop) stoppingImage = false;
                if (['character_image_run_not_found', 'character_image_result_missing'].includes(error.message)
                        || [401, 403, 404].includes(error.status)) imageJob = null;
                else if (error.message === 'character_image_save_failed' && imageJob) imageJob.finished = true;
                if (!imageJob) stoppingImage = false;
                lockVoiceControls(); renderDetail();
                imageStatus(errorText(error));
            } finally { if (ownsRequest()) pollingImage = false; }
        }
        async function pollVoice(stop = false) {
            if (!voiceJob || (stop ? stoppingVoice : pollingVoice)) return;
            const job = voiceJob;
            const requestId = ++voiceRequestSeq;
            const ownsRequest = () => active?.host === host && host.isConnected && voiceRequestSeq === requestId;
            if (stop) {
                stoppingVoice = true;
                lockVoiceControls();
                status(t('Stopping voice generation...', '正在停止音色生成...'));
            }
            root.clearTimeout(voiceTimer);
            pollingVoice = true;
            try {
                const result = await request(stop ? 'voice-stop' : 'voice-poll', { run_id: job.run_id }, state);
                if (!ownsRequest() || voiceJob !== job) return;
                const progress = query('[data-vpe-voice-progress]');
                if (progress) progress.value = Number(result.percent) || 0;
                if (['finished', 'failed', 'canceled'].includes(result.state)) {
                    voiceJob = null;
                    stoppingVoice = false;
                    lockVoiceControls();
                    if (result.state === 'finished') {
                        addGeneratedVoice(draft, result); dirty = true;
                        await saveDraft();
                        if (!ownsRequest() || voiceJob) return;
                        status(t('Voice saved to character.', '音色已保存到角色卡。'));
                    } else {
                        status(result.state === 'canceled' ? t('Voice generation stopped.', '音色生成已停止。')
                            : `${errorText(new Error('voice_generation_failed'))} ${result.details || ''}`);
                    }
                    renderDetail();
                } else {
                    status(stoppingVoice ? t('Stopping voice generation...', '正在停止音色生成...')
                        : t('QwenTTS voice generation', 'QwenTTS 音色生成中') + ` ${Math.round((Number(result.percent) || 0) * 100)}%`);
                    voiceTimer = root.setTimeout(() => pollVoice(), 1500);
                }
            } catch (error) {
                if (!ownsRequest()) return;
                if (stop) stoppingVoice = false;
                if (error?.message === 'voice_run_not_found' || (error.status >= 400 && error.status < 500) || !voiceJob) {
                    voiceJob = null; stoppingVoice = false; lockVoiceControls(); renderDetail();
                    status(errorText(error));
                } else {
                    lockVoiceControls();
                    status(`${errorText(error)} ${t('Use Check voice progress to retry.', '可点击“检查音色进度”重试。')}`);
                }
            } finally { if (ownsRequest()) pollingVoice = false; }
        }
        function updateMentions() {
            const menu = query('[data-vpe-mentions]');
            savedSelection = selection();
            const match = value.slice(0, savedSelection.start).match(/@([^\s@<>]*)$/);
            if (!match || savedSelection.start !== savedSelection.end) { menu.hidden = true; mentionStart = null; return; }
            mentionStart = savedSelection.start - match[0].length;
            const needle = match[1].toLowerCase();
            menu.innerHTML = refs.filter(ref => `${ref.token} ${ref.label_cn} ${ref.label_en}`.toLowerCase().includes(needle)).map(ref =>
                `<button type="button" role="option" data-vpe-insert="${escape(ref.token)}">${escape(ref.token)} ${escape(language(state) ? ref.label_en : ref.label_cn)}</button>`).join('') +
                cards.filter(card => card.name.toLowerCase().includes(needle)).map(card =>
                    `<button type="button" role="option" data-vpe-card="${escape(card.id)}"><i class="fa-solid fa-user"></i> ${escape(card.name)}</button>`).join('');
            menu.hidden = !menu.childElementCount;
        }
        function close(force = false) {
            if (imageJob && !imageJob.finished) { status(t('Stop image generation before closing.', '请停止生图后再关闭。')); return; }
            if (voiceJob) { status(t('Stop voice generation before closing.', '请停止音色生成后再关闭。')); return; }
            if ((busy && !librarySaving) || (!force && !discardDraft())) return;
            listRequestVersion += 1;
            saveRequestVersion += 1;
            root.clearTimeout(voiceTimer);
            root.clearTimeout(imageTimer);
            mediaPreviews.dispose();
            host.remove(); if (active?.host === host) active = null;
            previousFocus?.isConnected && previousFocus.focus();
        }
        function downloadArchive(archive, name) {
            const url = root.URL.createObjectURL(new Blob([JSON.stringify(archive, null, 2)], { type: 'application/json' }));
            const link = document.createElement('a');
            link.href = url; link.download = `${name.replace(/[<>:"/\\|?*]/g, '_')}.character.json`;
            document.body.appendChild(link); link.click(); link.remove();
            root.setTimeout(() => root.URL.revokeObjectURL(url), 1000);
        }
        async function handleAction(action) {
            if (action === 'folder-new' || action === 'folder-rename') {
                const folder = folders.find(item => item.id === selectedFolder);
                if (action === 'folder-rename' && !folder) return;
                editingFolderId = action === 'folder-rename' ? folder.id : null;
                query('[data-vpe-folder-form]').hidden = false;
                const field = query('[data-vpe-folder-name]');
                field.value = editingFolderId ? folder.name : '';
                root.requestAnimationFrame(() => {
                    if (editorIsCurrent() && !query('[data-vpe-folder-form]').hidden && !busy) { field.focus(); field.select(); }
                });
                return;
            }
            if (action === 'folder-cancel') { query('[data-vpe-folder-form]').hidden = true; return; }
            if (action === 'folder-save') {
                const result = await request(editingFolderId ? 'folder-rename' : 'folder-create', {
                    name: query('[data-vpe-folder-name]').value, ...(editingFolderId ? { folder_id: editingFolderId } : {})
                }, state);
                if (!editorIsCurrent()) return;
                selectedFolder = result.folder.id;
                query('[data-vpe-folder-form]').hidden = true;
                await refresh(); status(tr('Folder saved.')); return;
            }
            if (action === 'folder-delete') {
                const folder = folders.find(item => item.id === selectedFolder);
                if (!folder || !root.confirm(tr('Delete folder "{name}"? Its characters will move to Ungrouped.').replace('{name}', folder.name))) return;
                await request('folder-delete', { folder_id: folder.id }, state);
                if (!editorIsCurrent()) return;
                selectedFolder = ''; query('[data-vpe-folder-form]').hidden = true;
                await refresh(); status(tr('Folder deleted. Its characters are now Ungrouped.')); return;
            }
            if (action === 'show-all') {
                selectedFolder = 'all';
                query('[data-vpe-category]').value = 'all';
                query('[data-vpe-search]').value = '';
                await refresh(); return;
            }
            if (action === 'recovery') {
                await refresh(); query('[data-vpe-storage]').hidden = false; return;
            }
            if (action === 'import-card') { query('[data-vpe-import]').click(); return; }
            if (action === 'cancel-import') {
                pendingImport = null; query('[data-vpe-import-review]').hidden = true; return;
            }
            if (action.startsWith('backup-preview:') || action.startsWith('backup-export:')) {
                const [operation, recoveryId] = action.split(':');
                const backupId = query(`[data-vpe-backup="${recoveryId}"]`).value;
                if (operation === 'backup-export') {
                    const result = await request('backup-export', { character_id: recoveryId, backup_id: backupId }, state);
                    downloadArchive(result.archive, result.archive.character.name); return;
                }
                const preview = await request('backup-preview', { character_id: recoveryId, backup_id: backupId }, state);
                pendingImport = { recoveryId, backupId, preview }; renderImportPreview(preview); return;
            }
            if (action.startsWith('recover:')) {
                const recoveryId = action.slice('recover:'.length);
                const preview = await request('recovery-preview', { character_id: recoveryId }, state);
                pendingImport = { recoveryId, preview }; renderImportPreview(preview); return;
            }
            if (action === 'confirm-import') {
                if (!pendingImport) return;
                if (dirty && !await saveDraft()) return;
                const pending = pendingImport;
                const destination = query('[data-vpe-import-folder]').value;
                const result = await request(pending.backupId ? 'backup-import' : pending.recoveryId ? 'recover' : 'import', {
                    ...(pending.recoveryId ? { character_id: pending.recoveryId } : { archive: pending.archive }),
                    ...(pending.backupId ? { backup_id: pending.backupId } : {}),
                    ...(destination !== '__saved__' ? { folder_id: destination } : {}),
                    allow_missing_media: pending.preview.missing_media.length > 0
                }, state);
                pendingImport = null; query('[data-vpe-import-review]').hidden = true;
                draft = result.character; dirty = false; selectedFolder = draft.folder_id || '';
                query('[data-vpe-category]').value = 'audiovisual';
                await refresh(); renderDetail();
                status(t('Character restored/imported. Existing cards were kept.', '角色已恢复或导入，已有角色卡已保留。')); return;
            }
            if (action === 'export-card') {
                if (!await saveDraft()) return;
                const result = await request('export', { character_id: draft.id }, state);
                downloadArchive(result.archive, draft.name); return;
            }
            const skippedNotice = skipped => {
                if (!skipped?.length) return '';
                const kinds = [...new Set(skipped.map(item => item.kind))].map(kind =>
                    kind === 'audio' ? t('audio', '声音') : t('images', '图片')).join(t(', ', '、'));
                return options.directorSegmentId
                    ? t(` · Skipped ${kinds}: not supported by this shot mode.`,
                        ` \u00b7 \u5df2\u8df3\u8fc7${kinds}\uff1a\u5f53\u524d\u5206\u955c\u6a21\u5f0f\u4e0d\u652f\u6301\u6b64\u7c7b\u53c2\u8003\u7d20\u6750\u3002`)
                    : t(` · Skipped ${kinds}: not supported by this preset.`,
                        ` · 已跳过${kinds}：当前预设不接收此类参考素材。`);
            };
            if (action === 'image-presets') { await loadImagePresets(); return; }
            if (action === 'image-poll' || action === 'image-stop') { await pollImage(action === 'image-stop'); return; }
            if (action.startsWith('image-mode:')) {
                draft.image_mode = action.split(':')[1]; dirty = true;
                imageMessage = ''; renderDetail(); return;
            }
            if (action.startsWith('image-convert:')) {
                draft.image_source_asset_id = action.slice('image-convert:'.length);
                draft.image_mode = 'reference'; dirty = true;
                renderDetail();
                action = 'image-start';
            }
            if (action === 'image-start') {
                imageRequestSeq += 1;
                stoppingImage = false;
                pollingImage = false;
                if (!imagePresetsLoaded || imagePresetsLoading) await loadImagePresets();
                const mode = characterImageMode(draft);
                const sourceImage = mode === 'reference' ? characterImageSource(draft) : null;
                if (mode === 'reference' && !sourceImage) throw new Error('character_image_source_required');
                if (mode === 'text' && !draft.appearance?.trim() && !draft.image_prompt?.trim()) throw new Error('character_image_prompt_required');
                const selected = query('[data-vpe-image-preset]')?.value;
                const entry = imagePresets.find(item => item.name === selected);
                if (!entry || !imagePresetRoute(entry, mode)) throw new Error('character_image_preset_required');
                if (entry.missing) throw new Error('character_image_models_missing');
                const api = root.SimpAICanvasWorkbenchApi;
                if (!api?.buildPresetRunNode) throw new Error('image_api_unavailable');
                imageStatus(t('Saving character and submitting image task...', '正在保存角色并提交生图任务…'));
                const presetField = mode === 'reference' ? 'image_edit_preset' : 'image_preset';
                if (draft[presetField] !== selected) { draft[presetField] = selected; dirty = true; }
                if (mode === 'reference' && draft.image_source_asset_id !== sourceImage.asset_id) {
                    draft.image_source_asset_id = sourceImage.asset_id; dirty = true;
                }
                if (draft.image_mode !== mode) { draft.image_mode = mode; dirty = true; }
                // Unnamed drafts can generate immediately; the editable card gets a meaningful default name.
                if (!draft.name?.trim()) { draft.name = t('New character', '新角色'); dirty = true; }
                await saveDraft();
                const presetNode = api.buildPresetRunNode(entry, {
                    prompt: draft.appearance, imageNumber: 1, aspectRatio: '3:2',
                    sceneTheme: imagePresetRoute(entry, mode).theme,
                });
                imageJob = await request('image-start', {
                    character_id: draft.id, revision: draft.revision, preset_node: presetNode,
                    mode, ...(sourceImage ? { source_asset_id: sourceImage.asset_id } : {}),
                }, state);
                renderDetail(); imageStatus(t('Character sheet queued.', '角色设定图任务已排队。'));
                imageTimer = root.setTimeout(() => pollImage(), 500);
                return;
            }
            if (action === 'voice-poll' || action === 'voice-stop') { await pollVoice(action === 'voice-stop'); return; }
            if (action === 'voice-style') {
                const result = await request('voice-style', { character: draft }, state);
                draft.voice.instruction = result.instruction; dirty = true; renderDetail();
                status(t('Voice style is ready.', '声音风格已生成。'));
                return;
            }
            if (action === 'voice-start') {
                voiceRequestSeq += 1;
                stoppingVoice = false;
                pollingVoice = false;
                await saveDraft();
                voiceJob = await request('voice-start', { character_id: draft.id, revision: draft.revision }, state);
                renderDetail();
                status(t('QwenTTS voice task queued.', 'QwenTTS 音色任务已排队。'));
                voiceTimer = root.setTimeout(() => pollVoice(), 500);
                return;
            }
            if (action === 'close') { close(); return; }
            if (action === 'close-detail') {
                if (dirty && (!await saveDraft() || dirty)) return;
                draft = null; renderDetail(); return;
            }
            if (action === 'undo' || action === 'redo') {
                const source = action === 'undo' ? history : redo;
                const target = action === 'undo' ? redo : history;
                if (!source.length) return;
                target.push({ value, bindings: clone(bindings), targets: { ...targetValues, ...(targetId ? { [targetId]: value } : {}) } });
                const snapshot = source.pop(); value = snapshot.value; bindings = clone(snapshot.bindings);
                Object.assign(targetValues, snapshot.targets || {});
                lastSnapshot = clone(snapshot); renderText(value.length); return;
            }
            if (action === 'refresh') { if (discardDraft()) { draft = null; dirty = false; renderDetail(); await refresh(); } return; }
            if (action === 'new') {
                if (dirty) await saveDraft();
                mediaPreviews.pauseAll();
                draft = { name: '', appearance: '', voice_description: '', category: 'audiovisual', media: [], media_ids: [],
                    folder_id: selectedFolder === 'all' ? '' : selectedFolder };
                dirty = false; imageMessage = ''; renderDetail(); query('[data-vpe-field="name"]').focus(); return;
            }
            if (action === 'upload') { pendingUpload = null; query('[data-vpe-upload]')?.click(); return; }
            if (action.startsWith('replace-upload:')) {
                const index = Number(action.split(':')[1]);
                if (!draft.media[index]) return;
                pendingUpload = { owner: draft, index, assetId: draft.media[index].asset_id };
                query('[data-vpe-upload]')?.click(); return;
            }
            if (action === 'attach-media') {
                await saveDraft();
                if (!draft.media?.length) {
                    status(t('This character has no reference media.', '该角色尚无参考素材。')); return;
                }
                const result = await options.onAttachMedia(clone(draft));
                inventory = result.inventory;
                refs = references(inventory);
                renderReferences(); renderDetail(); renderText();
                status(t('Character references added.', '角色参考素材已添加。') + skippedNotice(result.skipped));
                return;
            }
            if (/^(trim|preview-trim|restore-audio):/.test(action)) {
                const [operation, rawIndex] = action.split(':');
                const index = Number(rawIndex), ref = draft.media[index];
                const row = query(`[data-vpe-media-index="${index}"]`);
                if (operation === 'restore-audio') {
                    const result = await request('resolve', { asset_ids: [ref.trim_source_asset_id] }, state);
                    draft.media[index] = result.assets[0]; dirty = true; renderDetail(); return;
                }
                const start = Number(row.querySelector('[data-vpe-trim-start]').value);
                const end = Number(row.querySelector('[data-vpe-trim-end]').value);
                if (!Number.isFinite(start) || !Number.isFinite(end) || start < 0 || end <= start
                        || (ref.duration && end > Number(ref.duration) + 0.001)) throw new Error('invalid_trim_range');
                if (operation === 'preview-trim') {
                    const audio = row.querySelector('audio');
                    if (!audio) throw new Error('asset_not_found');
                    audio.currentTime = start;
                    audio.ontimeupdate = () => { if (audio.currentTime >= end) audio.pause(); };
                    await audio.play();
                } else {
                    const result = await request('trim', { asset_id: ref.asset_id, start, end }, state);
                    draft.media[index] = result.asset; dirty = true; renderDetail();
                    status(t('Trimmed audio is ready. Card changes are not saved yet.', '裁剪音频已就绪，角色卡修改尚未保存。'));
                }
                return;
            }
            if (action === 'save-card') {
                librarySaving = true;
                try {
                    if (!await saveDraft() || !editorIsCurrent()) return;
                    if (!dirty) renderDetail();
                    status(dirty
                        ? t('Submitted changes saved. Newer edits are not saved yet.', '已保存提交的修改，后续编辑尚未保存。')
                        : t('Character saved.', '角色卡已保存。'));
                } finally {
                    librarySaving = false;
                }
                return;
            }
            if (action === 'delete-card') {
                if (!root.confirm(t(`Delete ${draft.name}?`, `删除 ${draft.name}？`))) return;
                await request('delete', { character_id: draft.id }, state);
                draft = null; dirty = false; renderDetail(); await refresh(); return;
            }
            if (action === 'insert-description' || action === 'insert-character') {
                if (!draft?.name?.trim()) throw new Error('character_name_required');
                if (action === 'insert-character' && draft.media?.some(ref => ref.unavailable)) {
                    const error = new Error('asset_not_found');
                    error.missing_media = draft.media.filter(ref => ref.unavailable).map(ref => ({
                        asset_id: ref.asset_id, name: ref.name, reason: ref.unavailable_reason,
                    }));
                    renderDetail(); throw error;
                }
                await saveDraft();
                const mapped = [];
                let skipped = [];
                if (action === 'insert-character') {
                    refs = references(options.getInventory?.() || inventory);
                    if (options.onAttachMedia && draft.media?.some(asset => !refs.some(ref => matchingAsset(ref, asset)))) {
                        const result = await options.onAttachMedia(clone(draft));
                        inventory = result.inventory; refs = references(inventory);
                        skipped = result.skipped || [];
                        renderReferences();
                    }
                    for (const ref of draft.media || []) {
                        if (skipped.some(item => item.asset_id === ref.asset_id && item.reason === 'unsupported_media_kind')) continue;
                        const token = Array.from(host.querySelectorAll('[data-vpe-map]')).find(el => el.dataset.vpeMap === ref.asset_id)?.value;
                        const current = refs.find(item => item.token === token) || refs.find(item => matchingAsset(item, ref));
                        if (!current?.identity) {
                            throw new Error('reference_capacity');
                        }
                        mapped.push({ asset_id: ref.asset_id, token: current.token, slot: current.slot, identity: current.identity });
                    }
                }
                const existingBinding = bindings.find(binding => binding.card.id === draft.id);
                const existingSpeaker = existingBinding?.speaker_id;
                const nextSpeaker = `S${Math.max(0, ...bindings.map(binding => Number(binding.speaker_id?.slice(1)) || 0)) + 1}`;
                const snapshot = normalizeBindings([{ card: draft, references: mapped, speaker_id: existingSpeaker || nextSpeaker }])[0];
                bindings = bindings.filter(binding => binding.card.id !== draft.id).concat(snapshot);
                const alreadyUsed = !!existingBinding && value.includes(draft.name)
                    && mentionStart === null && savedSelection.start === savedSelection.end;
                const inserted = action === 'insert-description'
                    ? [draft.name, draft.appearance, draft.voice_description].filter(Boolean).join(' ') : draft.name;
                insert(inserted + ' ', snapshot, alreadyUsed);
                renderCards();
                mediaPreviews.pauseAll();
                query('[data-vpe-detail]').hidden = true;
                const images = mapped.filter(ref => ref.token.startsWith('<Picture ')).length;
                const audios = mapped.filter(ref => ref.token.startsWith('<Audio ')).length;
                status(t(`${draft.name} added · ${images} images · ${audios} audio references`,
                    `${draft.name} 已使用 · 图片 ${images} · 声音 ${audios}`) + skippedNotice(skipped)); return;
            }
            if (action === 'apply') {
                if (dirty) await saveDraft();
                if (targetId) targetValues[targetId] = value;
                const result = await options.onApply?.({ value, bindings: clone(bindings), targets: targetValues });
                if (result === false) return;
                dirty = false;
                // The outer action runner temporarily sets busy; closing here is intentional.
                busy = false; close(true);
            }
            if (action === 'canvas-apply') {
                if (!draft?.name?.trim()) {
                    status(t('Select or create a character first.', '请先选择或创建角色。'));
                    return;
                }
                if (dirty && !await saveDraft()) return;
                const result = await options.onCanvasApply?.(clone(draft));
                if (result === false) return;
                dirty = false;
                busy = false;
                close(true);
            }
        }
        async function run(action, reportImage = false, cardId = '') {
            if (busy) return;
            busy = true; host.setAttribute('aria-busy', 'true');
            usingCard = cardId;
            lockFolderControls();
            if (usingCard) {
                status(t('Adding character and references...', '正在使用角色并关联素材...'));
                updateUseControls();
            }
            try { await action(); } catch (error) {
                if (reportImage) imageStatus(errorText(error));
                else status(errorText(error) + (usingCard ? t(' Prompt unchanged.', ' 提示词未改变。') : ''));
            }
            finally {
                usingCard = ''; updateUseControls();
                busy = false; host.removeAttribute('aria-busy');
                lockFolderControls();
            }
        }
        async function selectCharacter(cardId, edit = false) {
            if (dirty) await saveDraft();
            mediaPreviews.pauseAll();
            draft = clone(cards.find(card => card.id === cardId));
            dirty = false; imageMessage = '';
            query('[data-vpe-mentions]').hidden = true;
            if (edit) {
                renderDetail();
            } else {
                const detail = query('[data-vpe-detail]');
                detail.hidden = true;
                detail.innerHTML = '';
                await handleAction('insert-character');
            }
        }
        host.addEventListener('wheel', event => event.stopPropagation(), { passive: true });
        host.addEventListener('pointerdown', event => {
            event.stopPropagation();
            if (rich.contains(document.activeElement) || document.activeElement === raw) savedSelection = selection();
            if (event.target.closest('[data-vpe-insert],[data-vpe-card],[data-vpe-edit]')) event.preventDefault();
        });
        host.addEventListener('click', event => {
            event.stopPropagation();
            const target = event.target.closest('button');
            if (!target) return;
            const action = target.dataset.vpeAction;
            if (action === 'image-poll' || action === 'image-stop') {
                pollImage(action === 'image-stop');
                return;
            }
            if (action === 'voice-poll' || action === 'voice-stop') {
                pollVoice(action === 'voice-stop');
                return;
            }
            if (busy && action !== 'close') return;
            if ((voiceJob || imageJob) && !['voice-stop', 'voice-poll', 'image-stop', 'image-poll'].includes(target.dataset.vpeAction)
                    && !(imageJob?.finished && target.dataset.vpeAction === 'close')) return;
            if (target.dataset.vpeAction === 'close') { close(); return; }
            if (target.dataset.vpeInsert) { insert(target.dataset.vpeInsert + ' '); return; }
            if (target.dataset.vpeCard) {
                run(() => selectCharacter(target.dataset.vpeCard, !!options.canvasMode), false, target.dataset.vpeCard);
                return;
            }
            if (target.dataset.vpeEdit) {
                run(() => selectCharacter(target.dataset.vpeEdit, true));
                return;
            }
            if (target.dataset.vpeMode) {
                savedSelection = selection(); rawMode = target.dataset.vpeMode === 'raw';
                raw.hidden = !rawMode; rich.hidden = rawMode;
                host.querySelectorAll('[data-vpe-mode]').forEach(el => el.setAttribute('aria-pressed', String(el === target)));
                renderText(savedSelection.start); return;
            }
            if (target.hasAttribute('data-vpe-remove-media')) {
                const [removed] = draft.media.splice(Number(target.dataset.vpeRemoveMedia), 1);
                draft.media_ids = draft.media.map(ref => ref.asset_id);
                if (removed?.asset_id === draft.image_source_asset_id) draft.image_source_asset_id = '';
                if (!characterImageSource(draft)) draft.image_mode = 'text';
                dirty = true; renderDetail(); return;
            }
            if (target.hasAttribute('data-vpe-unbind')) {
                bindings.splice(Number(target.dataset.vpeUnbind), 1); record(); renderText(); return;
            }
            if (target.dataset.vpeAction) run(() => handleAction(target.dataset.vpeAction), target.dataset.vpeAction.startsWith('image-'),
                target.dataset.vpeAction === 'insert-character' ? draft?.id || 'draft' : '');
        });
        host.addEventListener('input', event => {
            if (event.target.dataset.vpeField) { draft[event.target.dataset.vpeField] = event.target.value; dirty = true; }
            if (event.target.dataset.vpeField === 'name') {
                const canvasApply = query('[data-vpe-action="canvas-apply"]');
                if (canvasApply) canvasApply.disabled = !event.target.value.trim();
            }
            if (event.target.dataset.vpeVoiceField) {
                const key = event.target.dataset.vpeVoiceField;
                draft.voice[key] = key === 'seed' ? Number(event.target.value) : event.target.value;
                dirty = true;
            }
            if (event.target.matches('[data-vpe-search]')) renderCards();
            if (event.target === raw || event.target === rich) {
                value = event.target === raw ? raw.value : serializeDom(rich);
                if (!composing) { savedSelection = selection(); record(); updateMentions(); }
                const undoButton = query('[data-vpe-action="undo"]');
                const redoButton = query('[data-vpe-action="redo"]');
                if (undoButton) undoButton.disabled = !history.length;
                if (redoButton) redoButton.disabled = !redo.length;
            }
        });
        rich.addEventListener('compositionstart', () => { composing = true; });
        rich.addEventListener('compositionend', () => {
            composing = false; value = serializeDom(rich); savedSelection = selection();
            record(); renderText(savedSelection.start); updateMentions();
        });
        rich.addEventListener('blur', () => { if (!composing) renderText(); });
        rich.addEventListener('paste', event => {
            event.preventDefault(); savedSelection = selection(); insert(event.clipboardData.getData('text/plain'));
        });
        rich.addEventListener('beforeinput', event => {
            if (event.inputType === 'insertParagraph' || event.inputType === 'insertLineBreak') {
                event.preventDefault(); savedSelection = selection(); insert('\n');
            }
        });
        host.addEventListener('change', event => {
            if (event.target.matches('[data-vpe-folder]')) {
                if (busy || voiceJob || imageJob) { event.target.value = selectedFolder; return; }
                selectedFolder = event.target.value;
                query('[data-vpe-folder-form]').hidden = true;
                renderFolders(); renderCards(); return;
            }
            if (event.target.matches('[data-vpe-draft-folder]')) {
                const owner = draft, destination = event.target.value;
                if (!owner || busy || voiceJob || imageJob) {
                    event.target.value = owner?.folder_id || ''; return;
                }
                if (!owner.id) { owner.folder_id = destination; dirty = true; return; }
                run(async () => {
                    const field = event.target; field.disabled = true;
                    try {
                        const result = await request('move', { character_id: owner.id, revision: owner.revision,
                            category: owner.category, folder_id: destination }, state);
                        if (!editorIsCurrent() || draft !== owner) return;
                        for (const key of ['revision', 'folder_id', 'folder_name', 'updated_at']) owner[key] = result.character[key];
                        await refresh(); status(tr('Character moved.'));
                    } finally {
                        if (editorIsCurrent() && draft === owner) { field.disabled = false; field.value = owner.folder_id || ''; }
                    }
                });
                return;
            }
            if (event.target.matches('[data-vpe-import]')) {
                const file = event.target.files?.[0];
                event.target.value = '';
                if (file) run(async () => {
                    if (file.size > 80 * 1024 * 1024) throw new Error('character_archive_too_large');
                    const archive = await file.text();
                    const preview = await request('import-preview', { archive }, state);
                    pendingImport = { archive, preview }; renderImportPreview(preview);
                });
                return;
            }
            if (event.target.matches('[data-vpe-target]')) {
                targetValues[targetId] = value; targetId = event.target.value;
                value = targetValues[targetId] || '';
                history = []; redo = []; lastSnapshot = { value, bindings: clone(bindings), targets: clone(targetValues) };
                savedSelection = { start: value.length, end: value.length };
                renderText(value.length);
            }
            if (event.target.matches('[data-vpe-category]')) refreshLibrary();
            if (event.target.matches('[data-vpe-upload]')) {
                const file = event.target.files?.[0];
                event.target.value = '';
                const replacement = pendingUpload, owner = draft;
                pendingUpload = null;
                if (!file || !owner) return;
                run(async () => {
                    if (file.size > 20 * 1024 * 1024) throw new Error('unsupported_or_oversized_media');
                    if (replacement && String(file.type || '').split('/')[0] !== owner.media[replacement.index]?.mime?.split('/')[0]) {
                        throw new Error('media_kind_mismatch');
                    }
                    const dataUrl = await new Promise((resolve, reject) => {
                        const reader = new FileReader(); reader.onload = () => resolve(reader.result);
                        reader.onerror = () => reject(reader.error); reader.readAsDataURL(file);
                    });
                    const result = await request('upload', { name: file.name, data_url: dataUrl }, state);
                    if (!editorIsCurrent() || draft !== owner || (replacement
                            && (replacement.owner !== owner || owner.media[replacement.index]?.asset_id !== replacement.assetId))) return;
                    const replaced = addUploadedMedia(draft, result.asset, replacement?.index ?? null);
                    dirty = true; renderDetail();
                    status(replaced
                        ? t('Reference replaced. Save the card or use it to save automatically.', '已替换这份引用，保存角色卡或使用角色即可自动保存。')
                        : t('Upload succeeded. Other unavailable references still need to be replaced or removed.', '上传成功。其他失效的旧引用仍需逐项替换或移除。'));
                });
            }
        });
        host.addEventListener('keydown', event => {
            event.stopPropagation();
            if (composing || event.isComposing) return;
            if (event.key === 'Enter' && event.target.matches('[data-vpe-folder-name]')) {
                event.preventDefault(); run(() => handleAction('folder-save')); return;
            }
            if (event.key === 'Escape') {
                event.preventDefault();
                mediaPreviews.hidePreview();
                if (!query('[data-vpe-mentions]').hidden) { query('[data-vpe-mentions]').hidden = true; mentionStart = null; }
                else close();
            }
            if (event.key === 'Tab') {
                const focusable = Array.from(host.querySelectorAll('button,input,select,textarea,[contenteditable="true"]')).filter(el => !el.disabled && el.getClientRects().length);
                const index = focusable.indexOf(document.activeElement);
                if ((event.shiftKey && index <= 0) || (!event.shiftKey && index === focusable.length - 1)) {
                    event.preventDefault(); focusable[event.shiftKey ? focusable.length - 1 : 0]?.focus();
                }
            }
            if ((event.ctrlKey || event.metaKey) && ['z', 'y'].includes(event.key.toLowerCase()) && (event.target === raw || event.target === rich)) {
                event.preventDefault(); handleAction(event.key.toLowerCase() === 'y' || event.shiftKey ? 'redo' : 'undo');
            }
            if (['ArrowDown', 'ArrowUp', 'Enter'].includes(event.key) && !query('[data-vpe-mentions]').hidden) {
                const items = Array.from(query('[data-vpe-mentions]').querySelectorAll('button'));
                if (items.length) {
                    event.preventDefault();
                    const index = items.indexOf(document.activeElement);
                    if (event.key === 'Enter') (items[index] || items[0]).click();
                    else items[index < 0
                        ? (event.key === 'ArrowUp' ? items.length - 1 : 0)
                        : (index + (event.key === 'ArrowUp' ? -1 : 1) + items.length) % items.length].focus();
                }
            }
        });
        function renderReferences() {
            const mount = query('[data-vpe-refs]');
            if (!mount) return;
            mount.innerHTML = refs.map(ref => {
                const asset = cards.flatMap(card => card.media || []).find(asset => matchingAsset(ref, asset));
                const preview = { ...ref, waveform: asset?.waveform || ref.waveform,
                    duration: asset?.duration || ref.duration, name: asset?.name || ref.name };
                return `<div class="sai-vpe-ref-row">${mediaHtml(preview)}<button type="button" data-vpe-insert="${escape(ref.token)}">${escape(ref.token)}</button></div>`;
            }).join('') || `<p>${escape(t('No uploaded references', '暂无已上传参考素材'))}</p>`;
            mediaPreviews.sync();
        }
        const mountRoot = options.mountRoot?.appendChild ? options.mountRoot : document.body;
        mountRoot.appendChild(host);
        active = { host, close };
        renderReferences(); renderText(); restoreCaret(value.length);
        refreshLibrary();
        return host;
    }
    function attach(field, context) {
        if (!field || field.readOnly || field.disabled) return;
        if (field.__visualPromptButton?.isConnected) return;
        const state = root.simpleaiTopbarSystemParams || {};
        const button = document.createElement('button');
        button.type = 'button'; button.className = 'sai-vpe-entry';
        button.title = text(state, 'Visual prompt and characters', '可视化提示词与角色');
        button.setAttribute('aria-label', button.title);
        button.innerHTML = '<i class="fa-solid fa-address-card"></i>';
        button.addEventListener('click', async event => {
            event.preventDefault(); event.stopPropagation();
            button.disabled = true;
            try {
                const config = await context();
                if (!config) throw new Error(text(state, 'Prompt editor is not loaded.', '提示词编辑器尚未加载。'));
                open({ ...config, value: field.value });
            } catch (error) {
                root.alert(error?.message || text(state, 'Prompt editor could not be opened.', '无法打开提示词编辑器。'));
            } finally {
                button.disabled = false;
            }
        });
        field.parentElement.classList.add('sai-vpe-input-host');
        field.insertAdjacentElement('afterend', button);
        field.__visualPromptButton = button;
    }
    const api = { open, attach, references, characterInsertionRange, normalizeBindings, validateBindings, serializeDom, renderPrompt, safeUrl, sourceIdentity, planMediaAttachments, matchingAsset, addUploadedMedia, request, voiceDefaults, addGeneratedVoice, characterImageMode, characterImageSource, characterImagePreset, imagePresetRoute, addGeneratedImage, audioTime, waveformBars, audioPlayerHtml, previewPlacement };
    root.SimpAIVisualPromptEditor = api;
    if (typeof module !== 'undefined' && module.exports) module.exports = api;
    if (typeof document !== 'undefined') {
        let observedPrompt = null;
        let promptLayoutFrame = null;
        function syncPromptTools() {
            promptLayoutFrame = null;
            if (!observedPrompt?.isConnected) return;
            const column = observedPrompt.closest('#prompt_text_column');
            if (!column) return;
            const style = root.getComputedStyle(observedPrompt);
            const borders = (parseFloat(style.borderLeftWidth) || 0) + (parseFloat(style.borderRightWidth) || 0);
            const scrollbar = Math.max(0, Math.round(observedPrompt.offsetWidth - observedPrompt.clientWidth - borders));
            const value = `${scrollbar}px`;
            if (column.style.getPropertyValue('--sai-prompt-scrollbar-space') !== value) {
                column.style.setProperty('--sai-prompt-scrollbar-space', value);
            }
        }
        function schedulePromptLayout() {
            if (promptLayoutFrame === null) promptLayoutFrame = root.requestAnimationFrame(syncPromptTools);
        }
        const promptResizeObserver = typeof root.ResizeObserver === 'function'
            ? new root.ResizeObserver(schedulePromptLayout) : null;
        function observePromptLayout(field) {
            if (field !== observedPrompt) {
                promptResizeObserver?.disconnect();
                observedPrompt?.removeEventListener('input', schedulePromptLayout);
                observedPrompt?.removeEventListener('change', schedulePromptLayout);
                observedPrompt = field;
                field?.addEventListener('input', schedulePromptLayout);
                field?.addEventListener('change', schedulePromptLayout);
                if (field) promptResizeObserver?.observe(field);
            }
            if (field) schedulePromptLayout();
        }
        function mountPromptEntry() {
            const field = document.querySelector('#positive_prompt textarea');
            attach(field, async () => {
                if (!root.SimpAIH3StoryboardEditor) await root.SimpAILazyAssetLoader?.loadGroup('h3StoryboardEditor');
                return root.SimpAIH3StoryboardEditor?.visualPromptContext(field);
            });
            observePromptLayout(field);
        }
        // Gradio 6 mounts and replaces controls after the script has loaded.
        if (typeof onUiLoaded === 'function') onUiLoaded(mountPromptEntry);
        if (typeof onAfterUiUpdate === 'function') onAfterUiUpdate(mountPromptEntry);
        if (document.readyState === 'loading') {
            document.addEventListener('DOMContentLoaded', mountPromptEntry, { once: true });
        }
        mountPromptEntry();
        document.addEventListener('focusin', event => {
            if (event.target.matches?.('#positive_prompt textarea')) mountPromptEntry();
        });
    }
})(typeof window !== 'undefined' ? window : globalThis);
