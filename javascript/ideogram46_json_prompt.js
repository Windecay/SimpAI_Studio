(function (root) {
    'use strict';
    if (root.SimpAIIdeogram46JsonPrompt) return;

    const regional = root.SimpAIRegionalJsonPrompt
        || (typeof require === 'function' ? require('./regional_json_prompt.js') : null);
    if (!regional) throw new Error('Regional JSON prompt editor is unavailable');

    const clone = value => JSON.parse(JSON.stringify(value));
    const has = (value, key) => Object.prototype.hasOwnProperty.call(value, key);
    const requireValue = (ok, message, field = '') => {
        if (ok) return;
        const error = new Error(message);
        error.field = field;
        throw error;
    };
    const text = (value, field, allowEmpty = false) => {
        requireValue(typeof value === 'string', 'Expected text', field);
        requireValue(allowEmpty || value.trim(), 'Enter a description or literal text', field);
    };
    const nativeColors = (value, field, max) => {
        if (value === undefined) return undefined;
        requireValue(Array.isArray(value) && value.length <= max, 'Expected a color array', field);
        return value.map((color, index) => {
            const normalized = String(color || '').toUpperCase();
            requireValue(/^#[0-9A-F]{6}$/.test(normalized), 'Colors must use #RRGGBB', `${field}[${index}]`);
            return normalized;
        });
    };
    const nativeStyle = value => {
        if (value === undefined) return null;
        requireValue(value && typeof value === 'object' && !Array.isArray(value),
            'Expected a style object', 'style_description');
        const allowed = ['aesthetics', 'lighting', 'photo', 'medium', 'art_style', 'color_palette'];
        requireValue(Object.keys(value).every(key => allowed.includes(key)),
            'Unknown style field', 'style_description');
        const style = clone(value);
        for (const key of ['aesthetics', 'lighting', 'photo', 'medium', 'art_style']) {
            if (has(style, key)) text(style[key], `style_description.${key}`);
        }
        const styleTypes = ['photo', 'art_style'].filter(key => has(style, key));
        requireValue(styleTypes.length === 1, 'Style must contain photo or art_style', 'style_description');
        for (const key of ['aesthetics', 'lighting', 'medium']) {
            requireValue(has(style, key), `style_description.${key} is required`, 'style_description');
        }
        if (styleTypes[0] === 'photo') {
            requireValue(has(style, 'photo'), 'style_description.photo is required', 'style_description');
        } else {
            requireValue(has(style, 'art_style'), 'style_description.art_style is required', 'style_description');
        }
        const normalized = {};
        for (const key of styleTypes[0] === 'photo'
            ? ['aesthetics', 'lighting', 'photo', 'medium']
            : ['aesthetics', 'lighting', 'medium', 'art_style']) normalized[key] = style[key];
        if (has(style, 'color_palette')) {
            normalized.color_palette = nativeColors(style.color_palette, 'style_description.color_palette', 16);
        }
        return normalized;
    };
    const finiteBox = (box, field = 'bbox') => {
        requireValue(Array.isArray(box) && box.length === 4
            && box.every(value => Number.isInteger(Number(value))), 'Bounding boxes must use integer coordinates', field);
        const result = box.map(Number);
        requireValue(result[0] >= 0 && result[0] < result[2]
            && result[2] <= 1000 && result[1] >= 0 && result[1] < result[3]
            && result[3] <= 1000, 'Bounding box must be inside 0-1000 canvas coordinates', field);
        return result;
    };
    const nativeBoxToPixels = (box, width, height, field) => {
        const [y0, x0, y1, x1] = finiteBox(box, field);
        const result = [
            x0 * width / 1000, y0 * height / 1000,
            x1 * width / 1000, y1 * height / 1000,
        ];
        requireValue(result[0] < result[2] && result[1] < result[3], 'Bounding box is empty', field);
        return result;
    };
    const pixelsToNativeBox = (box, width, height) => {
        const [x0, y0, x1, y1] = box;
        const result = [
            Math.max(0, Math.min(1000, Math.round(y0 * 1000 / height))),
            Math.max(0, Math.min(1000, Math.round(x0 * 1000 / width))),
            Math.max(0, Math.min(1000, Math.round(y1 * 1000 / height))),
            Math.max(0, Math.min(1000, Math.round(x1 * 1000 / width))),
        ];
        if (result[2] <= result[0]) result[2] = Math.min(1000, result[0] + 1);
        if (result[3] <= result[1]) result[3] = Math.min(1000, result[1] + 1);
        if (result[2] <= result[0]) result[0] = Math.max(0, result[2] - 1);
        if (result[3] <= result[1]) result[1] = Math.max(0, result[3] - 1);
        requireValue(result[0] < result[2] && result[1] < result[3],
            'Bounding box is too small for Ideogram coordinates', 'bbox');
        return result;
    };
    function autoBox(index, count, width, height) {
        const columns = Math.max(1, Math.ceil(Math.sqrt(count)));
        const rows = Math.max(1, Math.ceil(count / columns));
        const column = index % columns;
        const row = Math.floor(index / columns);
        return [
            width * column / columns,
            height * row / rows,
            width * (column + 1) / columns,
            height * (row + 1) / rows,
        ];
    }
    function nativeCaption(value) {
        let input = value;
        if (typeof input === 'string') {
            const fenced = input.trim().match(/^```(?:json)?[ \t]*\r?\n([\s\S]*)\r?\n```$/i);
            if (fenced) input = fenced[1];
            input = input.trim();
            if (!input.startsWith('{')) return null;
            try { input = JSON.parse(input); }
            catch (error) { error.message = `Invalid Ideogram JSON: ${error.message}`; throw error; }
        }
        if (!input || typeof input !== 'object' || Array.isArray(input)) return null;
        return has(input, 'compositional_deconstruction') ? input : null;
    }
    function parseNative(value, width, height, { editing = false } = {}) {
        const data = nativeCaption(value);
        requireValue(data, 'Expected an Ideogram structured caption');
        text(data.high_level_description ?? '', 'high_level_description', true);
        const style = nativeStyle(data.style_description);
        const composition = data.compositional_deconstruction;
        requireValue(composition && typeof composition === 'object' && !Array.isArray(composition),
            'Expected compositional_deconstruction', 'compositional_deconstruction');
        text(composition.background, 'compositional_deconstruction.background', editing);
        requireValue(Array.isArray(composition.elements), 'Expected an elements array', 'compositional_deconstruction.elements');
        requireValue(composition.elements.length <= 200, 'Too many elements', 'compositional_deconstruction.elements');
        const elements = composition.elements.map((element, index) => {
            const field = `compositional_deconstruction.elements[${index}]`;
            requireValue(element && typeof element === 'object' && !Array.isArray(element),
                'Expected an element object', field);
            requireValue(element.type === 'obj' || element.type === 'text', 'Element type must be obj or text', `${field}.type`);
            text(element.desc, `${field}.desc`, editing);
            if (element.type === 'text') text(element.text, `${field}.text`, editing);
            const bbox = has(element, 'bbox')
                ? nativeBoxToPixels(element.bbox, width, height, `${field}.bbox`)
                : autoBox(index, Math.max(1, composition.elements.length), width, height);
            const palette = nativeColors(element.color_palette, `${field}.color_palette`, 5);
            return {
                label: element.type === 'text' ? 'text' : 'object',
                caption: element.desc,
                ...(element.type === 'text' ? { text: element.text } : {}),
                ...(palette ? { palette } : {}),
                bbox,
            };
        });
        const highLevel = typeof data.high_level_description === 'string' ? data.high_level_description : '';
        return {
            draft: {
            width, height, bbox_coord_space: 'abs', bbox_format: 'xyxy',
            summary: { caption: highLevel },
            items: elements,
            },
            codecState: {
                highLevel,
                background: composition.background,
                ...(style ? { styleDescription: style } : {}),
            },
        };
    }
    function parse(value, width, height, options = {}) {
        if (nativeCaption(value)) return parseNative(value, width, height, options).draft;
        return regional.parse(value, width, height, options);
    }
    function importLayout(value, width, height, options = {}) {
        const data = nativeCaption(value);
        if (data) {
            const result = parseNative(data, width, height, options);
            return {
                draft: regional.validateDraft(result.draft, true, !!options.editing),
                estimatedCanvas: false,
                canvasChanged: false,
                codecState: result.codecState,
            };
        }
        const result = regional.importLayout(value, width, height, options);
        return result;
    }
    function compile(draft, { allowIncomplete = false, state = null } = {}) {
        regional.validateDraft(draft, true, !!allowIncomplete);
        const sourceState = state && typeof state === 'object' ? state : {};
        const highLevel = String(draft.summary.caption || '');
        const previousHighLevel = typeof sourceState.highLevel === 'string' ? sourceState.highLevel : null;
        const background = previousHighLevel !== null && highLevel === previousHighLevel
            ? String(sourceState.background || highLevel) : highLevel;
        const elements = draft.items.map(item => {
            const output = {
                type: item.label === 'text' ? 'text' : 'obj',
                bbox: pixelsToNativeBox(item.bbox, draft.width, draft.height),
            };
            if (output.type === 'text') output.text = String(item.text || '');
            output.desc = String(item.caption || '');
            const palette = nativeColors(item.palette, 'palette', 5);
            if (palette?.length) output.color_palette = palette;
            return output;
        });
        const result = { high_level_description: highLevel };
        const style = sourceState.styleDescription;
        if (style) result.style_description = clone(style);
        result.compositional_deconstruction = { background, elements };
        return JSON.stringify(result, null, 0);
    }
    function exportPrompt(draft, { state = null } = {}) {
        return JSON.parse(compile(draft, { state }));
    }
    const api = {
        name: 'ideogram46',
        parse,
        importLayout,
        compile,
        export: exportPrompt,
        isNative: value => !!nativeCaption(value),
    };
    root.SimpAIIdeogram46JsonPrompt = api;
    if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
