const base = 'https://workspace-preview.invalid/';
const origin = new URL(base).origin;
const images = { png: 'png', jpg: 'jpeg', jpeg: 'jpeg', webp: 'webp', gif: 'gif', avif: 'avif', svg: 'svg+xml' };
const binary = { glb: 'model/gltf-binary', bin: 'application/octet-stream', woff: 'font/woff', woff2: 'font/woff2', mp4: 'video/mp4', webm: 'video/webm', mp3: 'audio/mpeg', wav: 'audio/wav' };
const kinds = { css: 'text/css', json: 'application/json', gltf: 'model/gltf+json', txt: 'text/plain' };
const scriptTypes = new Set(['', 'text/javascript', 'application/javascript', 'text/ecmascript', 'application/ecmascript']);
let lexer;

export const isPage = path => /\.html?$/i.test(path);
export const supportsAsset = path => [images, binary, kinds].some(group => Object.hasOwn(group, suffix(path))) || modulePath(path);
const suffix = path => path.split('.').at(-1).toLowerCase();
const modulePath = path => /\.(?:m?js)$/i.test(path);
const address = path => new URL(path.split('/').map(encodeURIComponent).join('/'), base).href;
const safeJson = value => JSON.stringify(value).replace(/</g, '\\u003c');

function failure(code) {
    throw Object.assign(new Error(code), { code });
}

function urlFor(value, from) {
    return new URL(value, from);
}

function pathFor(url) {
    if (url.origin !== origin || /%2f|%5c/i.test(url.pathname)) return '';
    try { return url.pathname.slice(1).split('/').map(decodeURIComponent).join('/'); }
    catch { return ''; }
}

function packageBase(url) {
    // Static package CDNs only; never admit a document-supplied Studio or API origin.
    if (url.protocol !== 'https:' || url.username || url.password || url.port) return '';
    const prefix = url.hostname === 'cdn.jsdelivr.net' ? '/npm/' : url.hostname === 'unpkg.com' ? '/' : '';
    if (!prefix || !url.pathname.startsWith(prefix)) return '';
    const match = /^(?:@[a-z0-9_.-]+\/)?[a-z0-9_-][a-z0-9_.-]*(?:@[^/%]+)?\//i.exec(url.pathname.slice(prefix.length));
    return match ? `${url.origin}${prefix}${match[0]}` : '';
}

const remoteFor = url => !!packageBase(url) && /\.(?:m?js|css)$/i.test(url.pathname);

function asData(blob, mime) {
    return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result);
        reader.onerror = () => reject(reader.error);
        reader.readAsDataURL(blob.slice(0, blob.size, mime));
    });
}

async function textOf(file) {
    try { return new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer()); }
    catch { failure('preview_invalid_text'); }
}

function stripNavigation(doc) {
    doc.querySelectorAll('base, iframe, frame, frameset, object, embed, portal, fencedframe, link').forEach(node => {
        if (node.localName !== 'link' || node.rel.toLowerCase() !== 'stylesheet') node.remove();
    });
    doc.querySelectorAll('meta[http-equiv], meta[name="referrer" i]').forEach(node => node.remove());
    for (const node of doc.querySelectorAll('a[href], area[href], a[xlink\\:href]')) {
        if (!node.getAttribute('href')?.startsWith('#')) node.removeAttribute('href');
        node.removeAttribute('xlink:href');
        node.removeAttribute('ping');
    }
}

export async function createPage(path, read, check) {
    const entry = address(path);
    const html = await textOf(await read(path));
    check();
    const doc = new DOMParser().parseFromString(html, 'text/html');
    stripNavigation(doc);
    const flags = new Set();
    const assets = new Map();
    const modules = new Map();
    const aliases = new Map();
    const remote = new Set();
    const imports = Object.create(null);

    function local(value, from) {
        try { return urlFor(value, from); }
        catch { flags.add('unavailable'); return null; }
    }

    function remoteUrl(url) {
        if (!remoteFor(url)) return '';
        remote.add(packageBase(url));
        return url.href;
    }

    function asset(url) {
        const filePath = pathFor(url);
        const ext = suffix(filePath);
        const mime = Object.hasOwn(images, ext) ? `image/${images[ext]}` :
            Object.hasOwn(binary, ext) ? binary[ext] : Object.hasOwn(kinds, ext) ? kinds[ext] : '';
        if (!filePath || !mime || !supportsAsset(filePath)) { flags.add('unavailable'); return Promise.resolve(''); }
        if (!assets.has(filePath)) {
            assets.set(filePath, (async () => {
                try {
                    const result = await asData(await read(filePath), mime);
                    check();
                    return result;
                } catch {
                    check();
                    flags.add('unavailable');
                    return '';
                }
            })());
        }
        return assets.get(filePath);
    }

    async function css(source, from) {
        return replaceAsync(source, /url\(\s*(?:"([^"]*)"|'([^']*)'|([^)'"\s]+))\s*\)/gi, async (all, a, b, c) => {
            const value = a ?? b ?? c;
            if (/^(?:data:|#)/i.test(value)) return all;
            const url = local(value, from);
            const replacement = url && await asset(url);
            return `url("${replacement || 'data:,'}")`;
        });
    }

    for (const node of doc.querySelectorAll('script[type="importmap" i]')) {
        try {
            const map = JSON.parse(node.textContent);
            if (map.scopes) flags.add('unavailable');
            for (const [key, value] of Object.entries(map.imports || {})) {
                const url = typeof value === 'string' && local(value, entry);
                if (!url || (!pathFor(url) && !remoteFor(url) && !(key.endsWith('/') && packageBase(url) && url.pathname.endsWith('/')))) {
                    flags.add('unavailable');
                    continue;
                }
                const spec = /^(?:[./]|https?:)/i.test(key) ? local(key, entry)?.href : key;
                if (spec) aliases.set(spec, url);
            }
        } catch { flags.add('unavailable'); }
        node.remove();
    }

    function resolveModule(specifier, from) {
        const standard = /^(?:[./]|[a-z][a-z0-9+.-]*:)/i.test(specifier) ? local(specifier, from)?.href : specifier;
        if (!standard) return null;
        if (aliases.has(standard)) return aliases.get(standard);
        const prefix = [...aliases.keys()].filter(key => key.endsWith('/') && standard.startsWith(key))
            .sort((a, b) => b.length - a.length)[0];
        if (prefix) {
            const resolved = local(aliases.get(prefix).href + standard.slice(prefix.length), from);
            return resolved?.href.startsWith(aliases.get(prefix).href) ? resolved : null;
        }
        return standard !== specifier || /^[a-z][a-z0-9+.-]*:/i.test(standard) ? local(standard, from) : null;
    }

    function collectModule(specifier, from) {
        const url = resolveModule(specifier, from);
        if (!url) { flags.add('unavailable'); return ''; }
        const filePath = pathFor(url);
        if (!filePath) {
            const cdn = remoteUrl(url);
            if (!cdn) flags.add('unavailable');
            return cdn;
        }
        if (!modulePath(filePath)) { flags.add('unavailable'); return ''; }
        if (!modules.has(url.href)) modules.set(url.href, { url, path: filePath });
        return url.href;
    }

    async function lexerParse(source) {
        if (!lexer) lexer = import('./vendor/es-module-lexer-1.7.0.js').catch(error => { lexer = null; throw error; });
        const { parse } = await lexer;
        return parse(source)[0];
    }

    async function rewriteModule(source, from) {
        const changes = [];
        for (const item of await lexerParse(source)) {
            if (item.d === -2 && /^\s*\.\s*url\b/.test(source.slice(item.e, item.e + 32))) {
                const prefix = source.slice(Math.max(0, item.s - 600), item.s);
                const urlCall = /\bnew\s+URL\(\s*(['"])([^"'\\\r\n]+)\1\s*,\s*$/.exec(prefix);
                const end = /^\s*\.\s*url\s*\)/.exec(source.slice(item.e, item.e + 32));
                const url = urlCall && end && local(urlCall[2], from);
                const replacement = url && pathFor(url) && await asset(url);
                if (replacement) {
                    changes.push([item.s - urlCall[0].length, item.e + end[0].length, `new URL(${JSON.stringify(replacement)})`]);
                } else {
                    changes.push([item.s, item.e, `(Object.assign({},import.meta,{url:${JSON.stringify(from)}}))`]);
                }
            } else if (typeof item.n === 'string') {
                const target = collectModule(item.n, from);
                if (!target) continue;
                const quoted = JSON.stringify(target);
                changes.push([item.s, item.e, item.d === -1 ? quoted.slice(1, -1) : quoted]);
            } else if (item.d >= 0) flags.add('unavailable');
        }
        return changes.sort((a, b) => b[0] - a[0]).reduce((code, [start, end, value]) =>
            code.slice(0, start) + value + code.slice(end), source);
    }

    for (const node of doc.querySelectorAll('[src], [poster], [background], svg image[href], svg image[xlink\\:href]')) {
        if (node.localName === 'script') continue;
        for (const attr of ['src', 'poster', 'background', 'href', 'xlink:href']) {
            if (!node.hasAttribute(attr) || (attr.endsWith('href') && node.localName !== 'image')) continue;
            const value = node.getAttribute(attr);
            if (/^(?:data:|#)/i.test(value)) continue;
            const url = local(value, entry);
            const replacement = url && await asset(url);
            if (replacement) node.setAttribute(attr, replacement);
            else node.removeAttribute(attr);
        }
    }
    doc.querySelectorAll('[srcset]').forEach(node => {
        node.removeAttribute('srcset');
        flags.add('unavailable');
    });
    for (const node of doc.querySelectorAll('link[rel="stylesheet" i]')) {
        const url = local(node.getAttribute('href') || '', entry);
        if (!url) { node.remove(); continue; }
        if (!pathFor(url)) {
            const replacement = remoteUrl(url);
            if (replacement) node.href = replacement;
            else { node.remove(); flags.add('unavailable'); }
            continue;
        }
        try {
            const content = await css(await textOf(await read(pathFor(url))), url.href);
            node.href = await asData(new Blob([content]), 'text/css');
            node.removeAttribute('integrity');
        } catch { check(); node.remove(); flags.add('unavailable'); }
    }
    for (const node of doc.querySelectorAll('style, [style]')) {
        if (node.localName === 'style') node.textContent = await css(node.textContent, entry);
        if (node.hasAttribute('style')) node.setAttribute('style', await css(node.getAttribute('style'), entry));
    }
    for (const node of doc.querySelectorAll('script')) {
        const kind = (node.getAttribute('type') || '').trim().toLowerCase();
        if (!scriptTypes.has(kind) && kind !== 'module') continue;
        const src = node.getAttribute('src');
        if (!src && kind !== 'module') continue;
        let target;
        if (kind === 'module' && src) target = collectModule(src, entry);
        else if (kind === 'module') {
            try { node.textContent = await rewriteModule(node.textContent, entry); }
            catch { check(); node.remove(); flags.add('unavailable'); }
            continue;
        } else {
            const url = local(src, entry);
            if (url && pathFor(url) && modulePath(pathFor(url))) {
                try { target = await asData(await read(pathFor(url)), 'text/javascript'); }
                catch { check(); }
            } else if (url) target = remoteUrl(url);
        }
        if (!target) { node.remove(); flags.add('unavailable'); continue; }
        node.textContent = '';
        node.setAttribute('src', target);
        if (target.startsWith('data:') || target.startsWith(base)) node.removeAttribute('integrity');
    }

    for (const [key, url] of aliases) {
        if (packageBase(url)) {
            remote.add(packageBase(url));
            imports[key] = url.href;
        } else if (modulePath(pathFor(url)) && !modules.has(url.href)) {
            modules.set(url.href, { url, path: pathFor(url) });
        }
    }

    for (const [key, node] of modules) {
        check();
        try {
            const code = node.source ?? await textOf(await read(node.path));
            const rewritten = await rewriteModule(code, node.url.href);
            imports[key] = await asData(new Blob([rewritten]), 'text/javascript');
        } catch {
            check();
            flags.add('unavailable');
            imports[key] = 'data:text/javascript,throw%20new%20Error(%22Preview%20module%20unavailable%22)';
        }
    }
    for (const [key, url] of aliases) {
        if (pathFor(url) && Object.hasOwn(imports, url.href)) imports[key] = imports[url.href];
    }
    for (const node of doc.querySelectorAll('script[type="module" i][src]')) {
        const target = node.getAttribute('src');
        if (Object.hasOwn(imports, target)) node.setAttribute('src', imports[target]);
    }

    // The allowlist is built from the referenced package paths, never from page policy.
    const network = [...remote].sort().join(' ');
    const policy = "default-src 'none'; "
        + `script-src 'unsafe-inline' 'wasm-unsafe-eval' data: ${network}; style-src 'unsafe-inline' data: ${network}; `
        + "img-src data: blob:; font-src data:; media-src data: blob:; connect-src data: blob:; "
        + `frame-src 'none'; object-src 'none'; base-uri ${origin}; form-action 'none'`;
    const csp = doc.createElement('meta');
    csp.httpEquiv = 'Content-Security-Policy';
    csp.content = policy;
    const referrer = doc.createElement('meta');
    referrer.name = 'referrer';
    referrer.content = 'no-referrer';
    const location = doc.createElement('base');
    location.href = entry;
    const mapping = doc.createElement('script');
    mapping.type = 'importmap';
    mapping.textContent = safeJson({ imports });
    const reporter = doc.createElement('script');
    reporter.textContent = `addEventListener('error', event => {
        if (event.message || event.target?.tagName === 'SCRIPT') top.postMessage('simpai-workspace-preview-error', '*');
    }, true);
    addEventListener('unhandledrejection', () => top.postMessage('simpai-workspace-preview-error', '*'));`;
    // A detached document inherits the host's base-uri restriction. Add the
    // virtual base to the serialized sandbox only.
    doc.head.prepend(csp, referrer, doc.createComment('simpai-preview-base'), mapping, reporter);
    check();
    const source = doc.documentElement.outerHTML.replace('<!--simpai-preview-base-->', () => location.outerHTML);
    return { document: '<!doctype html>\n' + source, limited: flags.has('unavailable') };
}

async function replaceAsync(source, pattern, replace) {
    let output = '', offset = 0;
    for (const match of source.matchAll(pattern)) {
        output += source.slice(offset, match.index) + await replace(...match);
        offset = match.index + match[0].length;
    }
    return output + source.slice(offset);
}

export function mountPage(container, source, title, previewShell) {
    const frame = document.createElement('iframe');
    frame.setAttribute('sandbox', 'allow-scripts allow-pointer-lock');
    frame.setAttribute('referrerpolicy', 'no-referrer');
    if (previewShell) {
        frame.title = title;
        frame.addEventListener('load', () => frame.contentWindow?.postMessage(source, '*'), { once: true });
        frame.src = previewShell;
        container.replaceChildren(frame);
        return frame;
    }
    const content = document.createElement('iframe');
    content.setAttribute('sandbox', 'allow-scripts allow-pointer-lock');
    content.setAttribute('referrerpolicy', 'no-referrer');
    content.title = title;
    content.srcdoc = source;
    // The outer frame also blocks self-navigation by scripts in the result page.
    frame.title = title;
    frame.srcdoc = '<!doctype html><meta http-equiv="Content-Security-Policy" content="frame-src \'none\'">'
        + '<meta name="referrer" content="no-referrer">'
        + '<style>html,body,iframe{width:100%;height:100%;margin:0;border:0;display:block;overflow:hidden}</style>'
        + content.outerHTML;
    container.replaceChildren(frame);
    return frame;
}
