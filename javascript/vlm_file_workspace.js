(function () {
    'use strict';

    const TEXT_SUFFIX = /\.(?:txt|md|py|html?|json|css|m?js|ts|csv|toml|ya?ml)$/i;
    const IMAGE_SUFFIX = /\.(?:png|jpe?g|jfif|webp|gif|bmp|avif)$/i;
    const avType = name => /\.(?:mp4|webm|mov|mkv)$/i.test(name) ? 'video'
        : /\.(?:wav|mp3|flac|ogg|m4a|weba)$/i.test(name) ? 'audio' : '';
    const MAX_IMAGE_BYTES = 64 * 1024 * 1024;
    const SKIP = new Set(['node_modules', '__pycache__', 'venv', 'dist', 'build']);
    const IO_BLOCK_BYTES = 1024 * 1024;
    const PREVIEW_PAGE_BYTES = 64 * 1024;
    const TOOL_PAGE_CHARS = 1100;
    const MAX_DIRECTORY_ENTRIES = 2048;
    const FILE_BROWSER_ID = 'describe-vlm-file-browser';
    const STORAGE_NAME = 'simpai-vlm-local-workspaces';
    const STORAGE_VERSION = 1;
    const STORAGE_STORE = 'sessions';
    const encoder = new TextEncoder();
    const previewModuleUrl = new URL(document.currentScript?.src || window.location.href, window.location.href);
    previewModuleUrl.pathname = previewModuleUrl.pathname.replace(/[^/]+$/, 'vlm_workspace_preview.js');
    previewModuleUrl.search = '?v=2';
    const previewable = path => /\.html?$/i.test(path);
    let previewModule;
    let storageDatabase;
    const errors = {
        file_workspace_unavailable: 'The local folder is no longer connected.',
        file_workspace_restore: 'Restore access to the selected folder to continue.',
        file_workspace_timeout: 'The local file operation timed out.',
        invalid_path: 'Choose a supported relative file path inside the selected folder.',
        file_not_found: 'The file or parent folder no longer exists.',
        file_conflict: 'The file changed since it was read. Read it again before writing.',
        file_exists: 'That file already exists. Read it before making changes.',
        invalid_text: 'Only UTF-8 text can be read or saved.',
        invalid_edit: 'Each requested replacement must match exactly once.',
        invalid_arguments: 'The file tool arguments are invalid.',
        file_write_busy: 'This file is open for writing elsewhere.',
        file_save_unverified: 'The browser could not verify the saved file. Check it before retrying.',
        no_changes: 'The requested edit would not change the file.',
        permission_denied: 'The browser did not grant access to the folder.',
        write_permission_required: 'The folder write permission expired. Choose the folder again to restore access.',
        file_operation_failed: 'The browser could not complete the file operation.',
    };

    function openStorageDatabase() {
        if (storageDatabase) return storageDatabase;
        storageDatabase = new Promise((resolve, reject) => {
            if (!window.indexedDB) {
                reject(new Error('IndexedDB unavailable'));
                return;
            }
            const request = window.indexedDB.open(STORAGE_NAME, STORAGE_VERSION);
            request.onupgradeneeded = () => {
                const database = request.result;
                if (!database.objectStoreNames.contains(STORAGE_STORE)) {
                    database.createObjectStore(STORAGE_STORE, { keyPath: 'key' });
                }
            };
            request.onsuccess = () => {
                const database = request.result;
                database.onversionchange = () => database.close();
                resolve(database);
            };
            request.onerror = () => reject(request.error || new Error('IndexedDB open failed'));
            request.onblocked = () => reject(new Error('IndexedDB upgrade blocked'));
        }).catch(error => {
            storageDatabase = null;
            throw error;
        });
        return storageDatabase;
    }

    async function readStoredSession(id) {
        const database = await openStorageDatabase();
        return new Promise((resolve, reject) => {
            const transaction = database.transaction(STORAGE_STORE, 'readonly');
            const request = transaction.objectStore(STORAGE_STORE).get(id);
            request.onsuccess = () => resolve(request.result || null);
            request.onerror = () => reject(request.error || new Error('IndexedDB read failed'));
            transaction.onabort = () => reject(transaction.error || new Error('IndexedDB read aborted'));
        });
    }

    async function writeStoredSession(record, project) {
        const database = await openStorageDatabase();
        return new Promise((resolve, reject) => {
            const transaction = database.transaction(STORAGE_STORE, 'readwrite');
            const store = transaction.objectStore(STORAGE_STORE);
            store.put(record);
            if (project) store.put(project);
            transaction.oncomplete = () => resolve();
            transaction.onerror = () => reject(transaction.error || new Error('IndexedDB write failed'));
            transaction.onabort = () => reject(transaction.error || new Error('IndexedDB write aborted'));
        });
    }

    async function deleteStoredSession(id) {
        const database = await openStorageDatabase();
        return new Promise((resolve, reject) => {
            const transaction = database.transaction(STORAGE_STORE, 'readwrite');
            transaction.objectStore(STORAGE_STORE).delete(id);
            transaction.oncomplete = () => resolve();
            transaction.onerror = () => reject(transaction.error || new Error('IndexedDB delete failed'));
            transaction.onabort = () => reject(transaction.error || new Error('IndexedDB delete aborted'));
        });
    }

    function fail(code) {
        throw Object.assign(new Error(errors[code]), { code });
    }

    function errorCode(error) {
        if (Object.hasOwn(errors, error?.code)) return error.code;
        return ({
            NotAllowedError: 'permission_denied',
            SecurityError: 'permission_denied',
            NotFoundError: 'file_not_found',
            TypeMismatchError: 'invalid_path',
            NoModificationAllowedError: 'file_write_busy',
        })[error?.name] || 'file_operation_failed';
    }

    function boundedOffset(text, index) {
        return index < text.length && /[\uDC00-\uDFFF]/.test(text[index]) ? index - 1 : index;
    }

    function allowedName(name) {
        return typeof name === 'string' && name.length > 0 && name.length <= 180
            && !name.startsWith('.') && !/[. ]$|[/\\:*?"<>|\x00-\x1f\x7f]/.test(name)
            && !/^(?:con|prn|aux|nul|com[0-9\u00b9\u00b2\u00b3]|lpt[0-9\u00b9\u00b2\u00b3])(?: *\.|$)/i.test(name)
            && !SKIP.has(name.toLowerCase());
    }

    function blockedFilename(name) {
        return /(?:^|[._-])(?:secret[s]?|credentials?|tokens?|api[_-]?keys?)(?:[._-]|$)/i.test(name)
            || /^(?:id_(?:rsa|ed25519)|env)(?:\.|$)/i.test(name);
    }

    function textFilename(name) {
        return TEXT_SUFFIX.test(name) && !blockedFilename(name);
    }

    function imageFilename(name) {
        return IMAGE_SUFFIX.test(name) && !blockedFilename(name);
    }

    function pathParts(path, file = false) {
        if (typeof path !== 'string' || path.length > 512) fail('invalid_path');
        const parts = path === '' && !file ? [] : path.split('/');
        if (parts.length > 12 || !parts.every(allowedName) || (file && !textFilename(parts.at(-1)))) fail('invalid_path');
        return parts;
    }

    async function directory(root, parts, check, create = false) {
        let current = root;
        for (const name of parts) {
            check();
            current = create
                ? await current.getDirectoryHandle(name, { create: true })
                : await current.getDirectoryHandle(name);
        }
        check();
        return current;
    }

    async function locate(root, path, check, createParents = false) {
        const parts = pathParts(path, true);
        const parent = await directory(root, parts.slice(0, -1), check, createParents);
        const name = parts.at(-1);
        let handle = null;
        try { handle = await parent.getFileHandle(name); }
        catch (error) { if (error.name !== 'NotFoundError') throw error; }
        check();
        return { parent, name, handle };
    }

    const continuationByte = byte => (byte & 0xc0) === 0x80;
    const hasBom = bytes => bytes[0] === 0xef && bytes[1] === 0xbb && bytes[2] === 0xbf;

    async function fileSnapshot(handle, check) {
        check();
        if (!handle) fail('file_not_found');
        const file = await handle.getFile();
        check();
        return file;
    }

    // Keep image snapshots out of locate(), which also authorizes text edits.
    async function imageSnapshot(root, path, check) {
        const parts = pathParts(path);
        if (!imageFilename(parts.at(-1)) || parts.some(blockedFilename)) fail('invalid_path');
        const parent = await directory(root, parts.slice(0, -1), check);
        const file = await fileSnapshot(await parent.getFileHandle(parts.at(-1)), check);
        if (file.size > MAX_IMAGE_BYTES) fail('image_too_large');
        return file;
    }

    async function revision(file, check) {
        const digest = async (bytes) => new Uint8Array(await crypto.subtle.digest('SHA-256', bytes));
        let hash;
        if (file.size <= IO_BLOCK_BYTES) {
            check();
            hash = await digest(await file.arrayBuffer());
        } else {
            // The revision covers every byte, without allocating a whole-file buffer.
            hash = await digest(encoder.encode(`simpai-file-blocks-v1:${file.size}`));
            const chain = new Uint8Array(64);
            for (let offset = 0; offset < file.size; offset += IO_BLOCK_BYTES) {
                check();
                const block = await file.slice(offset, offset + IO_BLOCK_BYTES).arrayBuffer();
                const blockHash = await digest(block);
                chain.set(hash);
                chain.set(blockHash, 32);
                hash = await digest(chain);
            }
        }
        check();
        return Array.from(hash, byte => byte.toString(16).padStart(2, '0')).join('');
    }

    async function textRange(file, offset, length, check, fixedPage = false) {
        check();
        if (!Number.isSafeInteger(offset) || offset < 0 || offset > file.size) fail('invalid_arguments');
        const first = fixedPage ? Math.max(0, offset - 3) : offset;
        const bytes = new Uint8Array(await file.slice(first, offset + length + 3).arrayBuffer());
        check();
        let from = offset - first;
        let end = Math.min(from + length, bytes.length);
        if (fixedPage) {
            while (from > 0 && continuationByte(bytes[from])) from--;
            while (end > from && end < bytes.length && continuationByte(bytes[end])) end--;
        } else {
            if (offset > 0 && continuationByte(bytes[0])) fail('invalid_arguments');
            while (end < bytes.length && continuationByte(bytes[end])) end++;
        }
        const bom = offset === 0 && hasBom(bytes);
        let text;
        try {
            text = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes.subarray(from + (bom ? 3 : 0), end));
        }
        catch { fail('invalid_text'); }
        if (text.includes('\0')) fail('invalid_text');
        return { text, start: first + from + (bom ? 3 : 0), end: first + end, bom };
    }

    async function* textBlocks(file, check) {
        for (let offset = 0; offset < file.size;) {
            const block = await textRange(file, offset, IO_BLOCK_BYTES, check);
            yield block;
            offset = block.end;
        }
    }

    async function readToolPage(file, args, check, pageBytes) {
        const offset = args.offset ?? 0;
        // Standalone Agent budgets its own pages. Studio's embedded chat keeps its original limit.
        const extended = Number.isInteger(pageBytes) && pageBytes >= 1024 && pageBytes <= 12288;
        const block = await textRange(file, offset, extended ? pageBytes : TOOL_PAGE_CHARS * 4, check);
        const stamp = await revision(file, check);
        if (args.revision && args.revision !== stamp) fail('file_conflict');
        let text = block.text;
        if (extended) {
            // Include JSON escaping in the 16 KiB relay limit, reserving room for the path and receipt.
            while (encoder.encode(JSON.stringify(text)).length > 12800) {
                text = text.slice(0, boundedOffset(text, Math.floor(text.length * .8)));
            }
            if (block.end < file.size || text.length < block.text.length) {
                const newline = text.lastIndexOf('\n');
                if (newline >= text.length * .75) text = text.slice(0, newline + 1);
            }
        } else {
            text = text.slice(0, boundedOffset(text, Math.min(text.length, TOOL_PAGE_CHARS)));
        }
        const next = block.start + encoder.encode(text).length;
        return { path: args.path, revision: stamp, offset, text, next_offset: next < file.size ? next : null,
            ...(extended ? {size_bytes:file.size} : {}) };
    }

    async function list(root, args, check, limit = 12, showMedia = false) {
        const path = args.directory || '';
        const parts = pathParts(path);
        const handle = await directory(root, parts, check);
        const offset = args.offset || 0;
        const items = [];
        let scanned = 0;
        let eligible = 0;
        let limited = false;
        for await (const entry of handle.values()) {
            check();
            if (++scanned > MAX_DIRECTORY_ENTRIES) { limited = true; break; }
            const media = entry.kind === 'file' && !parts.some(blockedFilename) && !blockedFilename(entry.name)
                && (imageFilename(entry.name) ? 'image' : showMedia && avType(entry.name));
            if (parts.length >= 12 || !allowedName(entry.name)
                || (entry.kind === 'file' && !textFilename(entry.name) && !media)) continue;
            const relative = path ? `${path}/${entry.name}` : entry.name;
            if (relative.length > 512) continue;
            if (eligible++ < offset) continue;
            if (items.length === limit) break;
            items.push({ path: relative, kind: entry.kind, ...(media ? { media_type: media } : {}) });
        }
        return { items, next_offset: eligible > offset + items.length ? offset + items.length : null, limited };
    }

    async function search(root, args, check, showMedia = false) {
        const path = args.directory || '';
        const parts = pathParts(path);
        const handle = await directory(root, parts, check);
        const query = args.query.trim().toLowerCase();
        if (!query) fail('invalid_arguments');
        const pattern = new RegExp(query.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'iu');
        const queue = [{ handle, path, depth: parts.length }];
        const matches = [];
        let entries = 0;
        let files = 0;
        let limited = false;
        while (queue.length) {
            const folder = queue.shift();
            for await (const entry of folder.handle.values()) {
                check();
                if (++entries > 500 || matches.length >= 8) return { matches, limited: true };
                if (!allowedName(entry.name)) continue;
                const relative = folder.path ? `${folder.path}/${entry.name}` : entry.name;
                if (relative.length > 512) continue;
                if (entry.kind === 'directory') {
                    if (folder.depth < 11) queue.push({ handle: entry, path: relative, depth: folder.depth + 1 });
                    else limited = true;
                    continue;
                }
                const mediaType = imageFilename(entry.name) ? 'image' : showMedia && avType(entry.name);
                if (mediaType) {
                    if (!relative.split('/').some(blockedFilename) && relative.toLowerCase().includes(query)) {
                        matches.push({ path: relative, media_type: mediaType });
                    }
                    continue;
                }
                if (!textFilename(entry.name)) continue;
                if (relative.toLowerCase().includes(query)) {
                    matches.push({ path: relative });
                    continue;
                }
                if (++files > 80) { limited = true; continue; }
                try {
                    const match = await findText(await fileSnapshot(entry, check), pattern, query.length, check);
                    if (match) matches.push({ path: relative, ...match });
                } catch (error) {
                    if (error?.code === 'file_workspace_unavailable') throw error;
                    if (error?.code === 'file_workspace_timeout') return { matches, limited: true };
                    limited = true;
                }
            }
        }
        check();
        return { matches, limited };
    }

    async function findText(file, pattern, queryLength, check) {
        let carry = '', line = 1;
        for await (const block of textBlocks(file, check)) {
            const source = carry + block.text;
            const match = pattern.exec(source);
            if (match) {
                const start = match.index;
                const lineStart = start ? source.lastIndexOf('\n', start - 1) + 1 : 0;
                const lineEnd = source.indexOf('\n', start);
                return {
                    line: line + countLf(source, start),
                    offset: block.start + encoder.encode(source.slice(0, start)).length - encoder.encode(carry).length,
                    excerpt: source.slice(
                        boundedOffset(source, Math.max(lineStart, start - 45)),
                        boundedOffset(source, Math.min(lineEnd < 0 ? source.length : lineEnd, start + 90)),
                    ),
                };
            }
            const keepFrom = boundedOffset(source, Math.max(0, source.length - queryLength - 45));
            line += countLf(source, keepFrom);
            carry = source.slice(keepFrom);
        }
        return null;
    }

    function countLf(text, end) {
        let count = 0;
        for (let index = text.indexOf('\n'); index >= 0 && index < end; index = text.indexOf('\n', index + 1)) count++;
        return count;
    }

    function lineCount(text) {
        let count = 0;
        for (let i = 0; i < text.length; i++) {
            const char = text.charCodeAt(i);
            if (char === 13 || (char === 10 && text.charCodeAt(i - 1) !== 13)) count++;
        }
        return count + (/[^\r\n]$/.test(text) ? 1 : 0);
    }

    async function textInfo(file, check, capture = false) {
        let bom = false, lf = false, bareLf = false, last = '', breaks = 0;
        const chunks = capture && file.size <= 2 * 1024 * 1024 ? [] : null;
        for await (const block of textBlocks(file, check)) {
            chunks?.push(block.text);
            bom ||= block.bom;
            if (!block.text) continue;
            lf ||= block.text.includes('\n');
            bareLf ||= /(^|[^\r])\n/.test(last + block.text);
            breaks += lineCount(block.text) - (/[^\r\n]$/.test(block.text) ? 1 : 0);
            if (last === '\r' && block.text[0] === '\n') breaks--;
            last = block.text.at(-1);
        }
        return { bom, eol: lf && !bareLf ? '\r\n' : '\n', lines: breaks + (last && !/[\r\n]/.test(last) ? 1 : 0),
            content: breaks <= 50000 ? chunks?.join('') : undefined };
    }

    async function patchedFile(file, edits, normalize, check) {
        const changes = edits.map(edit => ({ old: normalize(edit.old_text), text: normalize(edit.new_text), start: -1 }));
        if (!changes.length || changes.some(change => !change.old)) fail('invalid_edit');
        const overlap = Math.max(...changes.map(change => change.old.length)) - 1;
        let carry = '';
        // Carry enough text to locate a replacement that crosses a block boundary.
        for await (const block of textBlocks(file, check)) {
            const source = carry + block.text;
            for (const change of changes) {
                const start = source.indexOf(change.old, Math.max(0, carry.length - change.old.length + 1));
                if (start < 0) continue;
                if (change.start >= 0 || source.indexOf(change.old, start + 1) >= 0) fail('invalid_edit');
                const edge = start + change.old.length;
                if (boundedOffset(source, start) !== start || boundedOffset(source, edge) !== edge) fail('invalid_edit');
                change.start = block.start + encoder.encode(source.slice(0, start)).length - encoder.encode(carry).length;
                change.end = change.start + encoder.encode(change.old).length;
            }
            carry = source.slice(boundedOffset(source, Math.max(0, source.length - overlap)));
        }
        const parts = [];
        let offset = 0;
        for (const change of changes.sort((a, b) => a.start - b.start)) {
            if (change.start < offset) fail('invalid_edit');
            parts.push(file.slice(offset, change.start), change.text);
            offset = change.end;
        }
        parts.push(file.slice(offset));
        return new Blob(parts);
    }

    async function inspectWrite(root, args, check, measure) {
        const parts = pathParts(args.path, true);
        let target;
        try {
            target = await locate(root, args.path, check);
        } catch (error) {
            if (error.name !== 'NotFoundError' || args.revision || !Object.hasOwn(args, 'content')) throw error;
            const parent = await directory(root, parts.slice(0, -1), check, true);
            target = { parent, name: parts.at(-1), handle: null };
        }
        if (target.handle && !args.revision) fail('file_exists');
        if (!target.handle && args.revision) fail('file_conflict');
        const original = target.handle ? await fileSnapshot(target.handle, check) : null;
        if (original && await revision(original, check) !== args.revision) fail('file_conflict');
        if (!original && !Object.hasOwn(args, 'content')) fail('invalid_arguments');
        const { bom, eol, content: before } = original ? await textInfo(original, check, !!measure) : {};
        const normalize = value => {
            if (value.includes('\0') || (typeof value.isWellFormed === 'function' && !value.isWellFormed())) fail('invalid_text');
            return eol === '\r\n' ? value.replace(/\r?\n/g, '\r\n') : value;
        };
        const after = typeof args.content === 'string'
            ? new Blob([bom ? '\ufeff' : '', normalize(args.content)])
            : await patchedFile(original, args.edits, normalize, check);
        const expected = await revision(after, check);
        if (original && expected === args.revision) fail('no_changes');
        const { lines, content } = await textInfo(after, check, before !== undefined);
        // Only the initiating UI needs line deltas. Never add snapshots to the tool response.
        if (typeof measure === 'function' && before !== undefined && content !== undefined) {
            try { measure(before, content); } catch { /* Display metrics cannot veto a valid write. */ }
        }
        if (!target.handle && parts.length > 1) {
            target = await locate(root, args.path, check, true);
            if (target.handle) fail('file_conflict');
        }
        check();
        return { path: args.path, original: args.revision, after, expected, lines };
    }

    async function writeFile(root, proposal, check, checkCommitted = check) {
        const { original, path } = proposal;
        const target = await locate(root, path, check);
        if (!!target.handle !== !!original) fail('file_conflict');
        check();
        const handle = target.handle || await target.parent.getFileHandle(target.name, { create: true });
        check();
        const writer = await handle.createWritable({ mode: 'exclusive' });
        let committed = false;
        try {
            const checkRevision = async () => {
                const live = (await locate(root, path, check)).handle;
                if (!live || (typeof live.isSameEntry === 'function' && !await live.isSameEntry(handle))) fail('file_conflict');
                const current = await fileSnapshot(live, check);
                if (original ? await revision(current, check) !== original : current.size !== 0) fail('file_conflict');
                check();
            };
            await checkRevision();
            await writer.write(proposal.after);
            await checkRevision();
            await writer.close();
            committed = true;
            try {
                const live = (await locate(root, path, checkCommitted)).handle;
                const actual = await fileSnapshot(live, checkCommitted);
                if (await revision(actual, checkCommitted) === proposal.expected) {
                    return { lines: proposal.lines, operation: original ? 'updated' : 'created', revision: proposal.expected };
                }
            } catch (error) {
                if (errorCode(error) === 'file_workspace_unavailable') throw error;
            }
            fail('file_save_unverified');
        } finally {
            if (!committed) await writer.abort().catch(() => {});
        }
    }

    async function localStudioEntry() {
        const path = '/api/v1/auth/discovery';
        const address = new URL(window.SimpAICanvasWorkbenchUtils?.studioEndpointUrl?.(path) || path, window.location.href);
        if (address.origin !== window.location.origin || !address.pathname.endsWith(path)) return '';
        const response = await fetch(address, {
            credentials: 'same-origin', cache: 'no-store', redirect: 'error', signal: AbortSignal.timeout(4000),
        });
        if (!response.ok) return '';
        const { data } = await response.json();
        const entry = data?.local_endpoint;
        if (entry?.same_machine_only !== true || !data.service_id || entry.service_id !== data.service_id) return '';
        const url = new URL(entry.base_url);
        const prefix = address.pathname.slice(0, -path.length);
        if (
            url.protocol !== 'http:' || !['127.0.0.1', '[::1]'].includes(url.hostname)
            || url.username || url.password || url.search || url.hash
            || url.pathname.replace(/\/+$/, '') !== prefix
        ) return '';
        url.pathname = `${prefix}/`;
        return url.href;
    }

    function create(opener, { tr, current, switchToFreeChat, onRestore, previewShell, commandReview = false,
                              localCommands, onAccess, browserHost, onBrowser, imageViewer, onFolderSelected, onAttachImage, onAttachMedia }) {
        if (!opener) return null;
        const sessions = new Map();
        // Deliberately never persisted. Re-selecting the folder creates a new binding.
        const approvedChecks = new WeakMap();
        const commandGrants = new WeakSet();
        const commandCards = new Map();
        const commandDirectories = new WeakMap();
        let canExecute = false;
        const dialog = document.createElement('dialog');
        const browser = document.createElement('aside');
        browser.id = FILE_BROWSER_ID;
        browser.className = 'describe-vlm-file-browser';
        browser.setAttribute('aria-labelledby', `${FILE_BROWSER_ID}-title`);
        browser.hidden = true;
        dialog.className = 'describe-vlm-workspace describe-vlm-file-workspace';
        dialog.setAttribute('aria-labelledby', 'describe-vlm-file-workspace-title');
        const panel = opener.closest('.describe-vlm-chat-panel');
        (browserHost || panel).append(browser);
        panel.append(dialog);
        const indicator = panel.querySelector('[data-file-workspace-indicator]');
        const browseButton = indicator?.querySelector('[data-file-workspace-browse]');
        const manageButton = indicator?.querySelector('[data-file-workspace-manage]');
        const receiptNode = indicator?.querySelector('[data-file-workspace-receipt]');
        const unavailableReason = () => !window.isSecureContext
            ? 'Local folders need HTTPS on a network address.'
            : typeof window.showDirectoryPicker !== 'function' || !window.crypto?.subtle
                ? 'This browser cannot open local folders. You can still attach individual documents.'
                : '';
        const key = scope => JSON.stringify([scope.owner, scope.conversation]);
        const projectKey = (owner, project) => JSON.stringify([owner, 'project', project]);
        const sameScope = (a, b) => key(a) === key(b);
        const sessionFor = scope => sessions.get(key(scope));
        const loadedSessions = new Set();
        const loadingSessions = new Set();
        const restores = new Map();
        const persistenceChains = new Map();
        const restoreEpochs = new Map();
        const sessionName = session => session?.name || session?.root?.name || '';
        const attachment = (scope = current()) => {
            const session = scope.chat ? sessionFor(scope) : null;
            return session?.root && session.permission === 'granted' ? session.id : '';
        };
        let viewing = null;
        let browserView = null;
        let browserReturnFocus = null;
        let displayedAttachment = '';
        let previewFrame = null;
        let previewExpanded = false;
        let busy = false;
        let activeWrites = 0;
        let status = '';
        const el = name => dialog.querySelector(`[data-file-workspace="${name}"]`);
        const escape = value => String(value).replace(/[&<>"']/g, char => ({
            '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
        }[char]));
        const text = value => escape(tr(value));
        const format = (label, values) => tr(label).replace(/\{(\w+)\}/g, (part, key) => values[key] ?? part);
        const focusButton = (action, label, icon) => (
            `<button type="button" data-file-workspace="${action}" title="${text(label)}" aria-label="${text(label)}"><i class="fa-solid ${icon}" aria-hidden="true"></i></button>`
        );
        const browserEl = name => browser.querySelector(`[data-file-workspace="${name}"]`);
        const parentPath = path => path.split('/').slice(0, -1).join('/');

        function sessionRecord(session) {
            return {
                key: key(session.scope),
                owner: String(session.scope.owner || ''),
                conversation: String(session.scope.conversation || ''),
                id: session.id,
                outputId: session.outputId || session.id,
                name: sessionName(session),
                root: session.root,
                readOnly: session.readOnly === true,
                lastWrite: session.lastWrite || null,
                receipts: Array.from(session.receipts.entries()),
            };
        }

        async function savedProject(project, owner = current().owner) {
            if (!onFolderSelected || !project) return null;
            const id = projectKey(owner, project);
            const record = await readStoredSession(id).catch(() => null);
            return record?.key === id && record.root?.kind === 'directory' ? record : null;
        }

        // The standalone app may prefill a verified path, never an execution grant.
        // A project label or a restored chat alone does not establish folder identity.
        async function projectDirectory(session, directory = '') {
            const {project, owner} = session.scope;
            if (!onFolderSelected || !project || !session.root || session.readOnly) return '';
            const saved = await savedProject(project, owner);
            if (!saved || (saved.root !== session.root && !await session.root.isSameEntry?.(saved.root))) return '';
            if (directory) {
                if (sessionFor(session.scope) !== session || session.permission !== 'granted') return '';
                await writeStoredSession({...saved, verifiedDirectory: directory});
            }
            return directory || (typeof saved.verifiedDirectory === 'string' ? saved.verifiedDirectory : '');
        }

        function persistSession(session, rememberProject = false) {
            const id = key(session.scope);
            loadedSessions.add(id);
            const previous = persistenceChains.get(id) || Promise.resolve();
            const {owner, project} = session.scope;
            const shared = rememberProject && project ? {
                key: projectKey(owner, project), root: session.root, readOnly: session.readOnly === true,
            } : null;
            const next = previous.catch(() => {}).then(async () => {
                if (shared) shared.verifiedDirectory = await projectDirectory(session).catch(() => '');
                return writeStoredSession({...sessionRecord(session), ...(project ? {project} : {})}, shared);
            });
            persistenceChains.set(id, next);
            next.finally(() => {
                if (persistenceChains.get(id) === next) persistenceChains.delete(id);
            }).catch(() => {});
            return next;
        }

        function restoreEpoch(id) {
            return restoreEpochs.get(id) || 0;
        }

        async function restoreSession(scope) {
            const id = key(scope);
            if (!scope.chat || loadedSessions.has(id) || loadingSessions.has(id)) return;
            loadingSessions.add(id);
            const epoch = restoreEpoch(id);
            let restored = false;
            try {
                let record = await readStoredSession(id);
                if (onFolderSelected && record && record.project !== scope.project) record = null;
                if (onFolderSelected && !record && scope.project) {
                    // Share only the handle. A different chat gets its own binding and receipts.
                    const shared = await savedProject(scope.project, scope.owner);
                    if (shared) record = {key:id, owner:scope.owner, conversation:scope.conversation,
                        id:crypto.randomUUID(), root:shared.root, readOnly:shared.readOnly, inherited:true};
                }
                if (restoreEpoch(id) !== epoch || !sameScope(scope, current()) || !current().chat) return;
                if (!record || record.disconnected) {
                    if (!scope.project || record?.disconnected) loadedSessions.add(id);
                    return;
                }
                if (record.key !== id || String(record.owner || '') !== String(scope.owner || '')
                    || String(record.conversation || '') !== String(scope.conversation || '')) {
                    loadedSessions.add(id);
                    return;
                }
                const root = record.root?.kind === 'directory'
                    && typeof record.root.queryPermission === 'function'
                    ? record.root
                    : null;
                const receipts = new Map();
                for (const row of Array.isArray(record.receipts) ? record.receipts : []) {
                    if (!Array.isArray(row) || typeof row[0] !== 'string' || row[0].length > 320) continue;
                    try {
                        pathParts(row[1], true);
                        receipts.set(row[0], row[1]);
                    } catch (error) {}
                }
                const session = {
                    id: String(record.id || ''),
                    outputId: String(record.outputId || record.id || ''),
                    scope: { ...scope },
                    root,
                    readOnly: record.readOnly === true,
                    name: String(record.name || root?.name || ''),
                    lastWrite: record.lastWrite && typeof record.lastWrite === 'object' ? record.lastWrite : null,
                    receipts,
                    permission: 'prompt',
                };
                if (!session.id) return;
                if (root) {
                    try { session.permission = await root.queryPermission({ mode: session.readOnly ? 'read' : 'readwrite' }); }
                    catch (error) { session.permission = 'prompt'; }
                }
                if (restoreEpoch(id) !== epoch || !sameScope(scope, current()) || !current().chat
                    || scope.project !== current().project) return;
                sessions.set(id, session);
                loadedSessions.add(id);
                if (record.inherited) {
                    // Reconnecting a browser task after reload needs this chat's own stable attachment ID.
                    await persistSession(session).catch(() => { session.persistenceFailed = true; });
                }
                restored = true;
            } catch (error) {
                if (restoreEpoch(id) === epoch && sameScope(scope, current()) && current().chat) {
                    loadedSessions.add(id);
                    if (dialog.open && viewing && sameScope(viewing, scope)) status = 'The selected folder could not be restored.';
                }
            } finally {
                loadingSessions.delete(id);
                if (sameScope(scope, current())) {
                    refresh();
                    controls();
                    if (restored) onRestore?.();
                }
            }
        }

        function discardStoredSession(scope, disconnect = false) {
            const id = key(scope);
            restoreEpochs.set(id, restoreEpoch(id) + 1);
            loadedSessions.add(id);
            const pending = persistenceChains.get(id) || Promise.resolve();
            const deletion = pending.catch(() => {}).then(() => onFolderSelected && disconnect && scope.project
                ? writeStoredSession({key:id, project:scope.project, disconnected:true}) : deleteStoredSession(id));
            persistenceChains.set(id, deletion);
            deletion.finally(() => {
                if (persistenceChains.get(id) === deletion) persistenceChains.delete(id);
            }).catch(() => {});
            return deletion;
        }

        function resizeBrowser() {
            if (browserHost) return;
            panel.classList.toggle('is-file-browser-docked', !browser.hidden && panel.clientWidth >= 840);
        }

        function updatePreviewSize() {
            const button = browserEl('browse-fullscreen');
            if (!button) return;
            const expanded = previewExpanded || document.fullscreenElement === browser;
            const label = tr(expanded ? 'Exit full screen' : 'Full screen');
            browser.classList.toggle('is-preview-expanded', previewExpanded);
            panel.classList.toggle('is-workspace-preview-expanded', previewExpanded);
            button.querySelector('i').className = `fa-solid ${expanded ? 'fa-compress' : 'fa-expand'}`;
            button.title = label;
            button.setAttribute('aria-label', label);
            button.setAttribute('aria-pressed', String(expanded));
        }

        function exitPreviewFullscreen() {
            previewExpanded = false;
            if (document.fullscreenElement === browser) document.exitFullscreen().catch(() => {});
            updatePreviewSize();
        }

        async function togglePreviewFullscreen() {
            if (previewExpanded || document.fullscreenElement === browser) {
                exitPreviewFullscreen();
                return;
            }
            try {
                if (!browser.requestFullscreen) throw new Error('Fullscreen unavailable');
                await browser.requestFullscreen();
            } catch {
                if (browserView?.preview && browserIsCurrent(browserView)) previewExpanded = true;
            }
            updatePreviewSize();
        }

        function unmountPreview() {
            browserView?.releaseZoom?.();
            previewFrame = null;
            browserView?.thumbnails?.disconnect();
            if (browserView?.image) URL.revokeObjectURL(browserView.image.src);
            if (browserView?.player) {
                browserView.player.pause();
                URL.revokeObjectURL(browserView.player.src);
            }
            const display = browserEl('browse-preview-frame');
            display?.replaceChildren();
            display?.classList.remove('is-image');
            if (display) display.hidden = true;
        }

        function showThumbnails(view, entries) {
            const waiting = new Set();
            let active = 0;
            const check = () => {
                if (browserView !== view || !browserIsCurrent(view)) fail('file_workspace_unavailable');
            };
            async function draw(button) {
                const file = await imageSnapshot(view.session.root, button.dataset.fileWorkspaceEntry, check);
                const image = new Image();
                image.src = URL.createObjectURL(file);
                try {
                    await image.decode();
                    check();
                    const canvas = document.createElement('canvas');
                    const scale = Math.min(1, 96 / Math.max(image.naturalWidth, image.naturalHeight));
                    canvas.width = Math.max(1, Math.round(image.naturalWidth * scale));
                    canvas.height = Math.max(1, Math.round(image.naturalHeight * scale));
                    canvas.getContext('2d').drawImage(image, 0, 0, canvas.width, canvas.height);
                    canvas.setAttribute('aria-hidden', 'true');
                    button.firstElementChild.replaceWith(canvas);
                } finally {
                    URL.revokeObjectURL(image.src);
                }
            }
            function pump() {
                while (active < 2 && waiting.size && browserView === view && browserIsCurrent(view)) {
                    const button = waiting.values().next().value;
                    waiting.delete(button);
                    view.thumbnails.unobserve(button);
                    active++;
                    // Leave the image icon for unavailable or unsupported files.
                    draw(button).catch(() => {}).finally(() => { active--; pump(); });
                }
            }
            view.thumbnails = new IntersectionObserver(changes => {
                for (const { target, isIntersecting } of changes) {
                    if (isIntersecting) waiting.add(target);
                    else waiting.delete(target);
                }
                pump();
            }, { root: entries, rootMargin: '100px' });
            entries.querySelectorAll('[data-entry-image]').forEach(button => view.thumbnails.observe(button));
        }

        function closeBrowser(restoreFocus = false) {
            if (browser.hidden) return;
            exitPreviewFullscreen();
            unmountPreview();
            browser.hidden = true;
            onBrowser?.(false);
            browserView = null;
            browser.replaceChildren();
            resizeBrowser();
            refresh();
            if (restoreFocus) {
                const target = browserReturnFocus?.isConnected ? browserReturnFocus : browseButton || opener;
                target.focus();
            }
            browserReturnFocus = null;
        }

        function browserIsCurrent(view) {
            const live = current();
            return view && live.chat && sameScope(view.scope, live) && sessionFor(live) === view.session;
        }

        function initBrowser() {
            browser.innerHTML = `
                <header class="describe-vlm-file-browser-head">
                  <h2 id="${FILE_BROWSER_ID}-title"><i class="fa-solid fa-folder-open" aria-hidden="true"></i>${text('Local files')}</h2>
                  ${focusButton('browse-settings', 'Folder settings', 'fa-gear')}
                  ${focusButton('browse-close', 'Close file browser', 'fa-xmark')}
                </header>
                <div class="describe-vlm-file-browser-bar">
                  ${focusButton('browse-up', 'Back to folder', 'fa-arrow-up')}
                  <strong data-file-workspace="browse-path" dir="auto"></strong>
                  ${focusButton('browse-refresh', 'Refresh', 'fa-rotate')}
                  ${focusButton('browse-copy', 'Copy file contents', 'fa-copy')}
                </div>
                <div class="describe-vlm-file-browser-meta">
                  <div class="describe-vlm-file-browser-info" data-file-workspace="browse-info" role="status"></div>
                  <nav data-file-workspace="browse-pages" aria-label="${text('File preview pages')}" hidden>
                    ${focusButton('browse-prev', 'Previous page', 'fa-chevron-left')}
                    <small data-file-workspace="browse-page-number" role="status"></small>
                    ${focusButton('browse-next', 'Next page', 'fa-chevron-right')}
                  </nav>
                </div>
                <div class="describe-vlm-file-preview-tools" data-file-workspace="browse-preview-tools" hidden>
                  <div class="describe-vlm-file-preview-modes" role="group" aria-label="${text('File view')}">
                    <button type="button" data-file-workspace="browse-show-source" aria-pressed="true">${text('Source code')}</button>
                    <button type="button" data-file-workspace="browse-show-preview" aria-pressed="false">${text('Preview')}</button>
                  </div>
                  <button type="button" data-file-workspace="browse-attach" hidden>${text('Add image to chat')}</button>
                  ${focusButton('browse-fullscreen', 'Full screen', 'fa-expand')}
                </div>
                <div class="describe-vlm-file-browser-entries" data-file-workspace="browse-entries"></div>
                <div class="describe-vlm-file-preview-frame" data-file-workspace="browse-preview-frame" hidden></div>
                <pre class="describe-vlm-file-browser-source" data-file-workspace="browse-source" tabindex="0" aria-label="${text('File contents')}" hidden></pre>`;
        }

        async function browse(path = '', file = false, trigger = null, page = 0, requestedPreview = null) {
            const scope = current();
            const session = scope.chat ? sessionFor(scope) : null;
            if (!session) return;
            if (browser.hidden) {
                initBrowser();
                browserReturnFocus = trigger || opener;
                browser.hidden = false;
                onBrowser?.(true);
                resizeBrowser();
                refresh();
            }
            const sameFile = browserView?.session === session && browserView.path === path && browserView.file === file;
            const html = file && previewable(path);
            const picture = file && imageFilename(path.split('/').at(-1));
            const av = file && onAttachMedia && avType(path);
            const preview = Boolean(picture || av || (html && (requestedPreview ?? (sameFile && browserView.preview))));
            const preserveScroll = !trigger && sameFile && browserView.page === page && browserView.preview === preview;
            if (!preview) exitPreviewFullscreen();
            unmountPreview();
            const view = { scope, session, path, file, page, preview, source: null };
            browserView = view;
            const displayPath = path ? `${session.root.name}/${path}` : session.root.name;
            const pathNode = browserEl('browse-path');
            pathNode.textContent = displayPath;
            pathNode.title = displayPath;
            browserEl('browse-up').disabled = !path;
            const copy = browserEl('browse-copy');
            copy.hidden = !file || preview;
            copy.disabled = true;
            browserEl('browse-preview-tools').hidden = !html && !picture && !av;
            browserEl('browse-show-source').parentElement.hidden = !html;
            const attach = browserEl('browse-attach');
            attach.hidden = !av && (!picture || !onAttachImage);
            attach.textContent = tr(av ? 'Add as reference' : 'Add image to chat');
            attach.disabled = true;
            browserEl('browse-show-source').setAttribute('aria-pressed', String(!preview));
            browserEl('browse-show-preview').setAttribute('aria-pressed', String(preview));
            browserEl('browse-fullscreen').hidden = !preview;
            browserEl('browse-fullscreen').disabled = true;
            updatePreviewSize();
            const entries = browserEl('browse-entries');
            const source = browserEl('browse-source');
            const info = browserEl('browse-info');
            const pages = browserEl('browse-pages');
            const scrollTop = preserveScroll ? (file ? source : entries).scrollTop : 0;
            const scrollLeft = preserveScroll ? source.scrollLeft : 0;
            entries.hidden = file;
            entries.replaceChildren();
            entries.scrollTop = 0;
            if (!file || !sameFile || preview) pages.hidden = true;
            browserEl('browse-prev').disabled = true;
            browserEl('browse-next').disabled = true;
            source.hidden = true;
            source.textContent = '';
            info.textContent = tr(preview ? 'Preparing preview...' : file ? 'Opening file...' : 'Reading folder...');
            if (trigger) browserEl(file ? 'browse-up' : path ? 'browse-up' : 'browse-close').focus();
            const valid = () => browserView === view && browserIsCurrent(view);
            let timedOut = false;
            const timer = window.setTimeout(() => {
                timedOut = true;
                if (valid()) {
                    pages.hidden = true;
                    info.textContent = tr(errors.file_workspace_timeout);
                }
            }, 8000);
            const check = () => {
                if (!valid() || timedOut) fail('file_workspace_unavailable');
            };
            try {
                if (await session.root.queryPermission({ mode: 'read' }) !== 'granted') fail('permission_denied');
                check();
                if (av) {
                    const parts = pathParts(path);
                    if (parts.some(blockedFilename)) fail('invalid_path');
                    const parent = await directory(session.root, parts.slice(0, -1), check);
                    const snapshot = await fileSnapshot(await parent.getFileHandle(parts.at(-1)), check);
                    if (snapshot.size > 80 * 1024 * 1024) fail('media_too_large');
                    const player = view.player = document.createElement(av);
                    player.controls = true;
                    player.preload = 'metadata';
                    player.src = URL.createObjectURL(snapshot);
                    player.onerror = () => {
                        if (valid()) info.textContent = tr('Preview unavailable. You can still add this reference.');
                    };
                    view.snapshot = snapshot;
                    const display = browserEl('browse-preview-frame');
                    display.classList.add('is-image');
                    display.replaceChildren(player);
                    display.hidden = false;
                    attach.disabled = false;
                    browserEl('browse-fullscreen').disabled = false;
                    info.textContent = `${(snapshot.size / 1048576).toFixed(1)} MB`;
                } else if (picture) {
                    const snapshot = await imageSnapshot(session.root, path, check);
                    check();
                    const image = view.image = new Image();
                    image.alt = snapshot.name;
                    image.src = URL.createObjectURL(snapshot);
                    await image.decode();
                    check();
                    view.snapshot = snapshot;
                    const display = browserEl('browse-preview-frame');
                    display.classList.add('is-image');
                    if (imageViewer) view.releaseZoom = imageViewer(display, image);
                    else display.replaceChildren(image);
                    display.hidden = false;
                    attach.disabled = false;
                    browserEl('browse-fullscreen').disabled = false;
                    info.textContent = `${image.naturalWidth} × ${image.naturalHeight} · ${Math.ceil(snapshot.size / 1024)} KB`;
                } else if (preview) {
                    if (!previewModule) previewModule = import(previewModuleUrl).catch(error => { previewModule = null; throw error; });
                    const runner = await previewModule;
                    const read = async relativePath => {
                        check();
                        if (!runner.isPage(relativePath) && !runner.supportsAsset(relativePath)) fail('invalid_path');
                        // Reuse name and directory guards, but allow read-only preview assets such as textures.
                        const parts = pathParts(relativePath);
                        if (!parts.length || parts.some(blockedFilename)) fail('invalid_path');
                        const parent = await directory(session.root, parts.slice(0, -1), check);
                        return fileSnapshot(await parent.getFileHandle(parts.at(-1)), check);
                    };
                    const result = await runner.createPage(path, read, check);
                    check();
                    const display = browserEl('browse-preview-frame');
                    display.hidden = false;
                    previewFrame = runner.mountPage(display, result.document, displayPath, previewShell);
                    browserEl('browse-fullscreen').disabled = false;
                    info.textContent = result.limited ? tr('Some preview resources could not be loaded.') : '';
                } else if (file) {
                    const { handle } = await locate(session.root, path, check);
                    const snapshot = await fileSnapshot(handle, check);
                    const pageCount = Math.max(1, Math.ceil(snapshot.size / PREVIEW_PAGE_BYTES));
                    view.page = Math.min(page, pageCount - 1);
                    const offset = view.page * PREVIEW_PAGE_BYTES;
                    const result = await textRange(snapshot, offset, PREVIEW_PAGE_BYTES, check, true);
                    view.source = result.text;
                    source.textContent = result.text;
                    source.hidden = false;
                    source.scrollTop = scrollTop;
                    source.scrollLeft = scrollLeft;
                    copy.disabled = false;
                    const partial = pageCount > 1;
                    pages.hidden = !partial;
                    browserEl('browse-prev').disabled = view.page === 0;
                    browserEl('browse-next').disabled = view.page + 1 >= pageCount;
                    browserEl('browse-page-number').textContent = `${view.page + 1} / ${pageCount}`;
                    const copyLabel = tr(partial ? 'Copy page contents' : 'Copy file contents');
                    copy.title = copyLabel;
                    copy.setAttribute('aria-label', copyLabel);
                    info.textContent = partial ? '' : result.text
                        ? format('Lines: {lines}', { lines: lineCount(result.text) }) : tr('This file is empty.');
                } else {
                    const result = await list(session.root, { directory: path }, check, MAX_DIRECTORY_ENTRIES, !!onAttachMedia);
                    check();
                    const collator = new Intl.Collator(undefined, { numeric: true });
                    result.items.sort((a, b) => a.kind === b.kind ? collator.compare(a.path, b.path) : a.kind === 'directory' ? -1 : 1);
                    entries.innerHTML = result.items.map(entry => `
                        <button type="button" data-file-workspace-entry="${escape(entry.path)}" data-entry-kind="${entry.kind}" ${entry.media_type === 'image' ? 'data-entry-image' : ''} title="${escape(entry.path)}">
                          <i class="fa-solid ${entry.kind === 'directory' ? 'fa-folder' : entry.media_type ? 'fa-file-' + entry.media_type : 'fa-file-lines'}" aria-hidden="true"></i>
                          <span dir="auto">${escape(entry.path.split('/').at(-1))}</span>
                          ${entry.kind === 'directory' ? '<i class="fa-solid fa-chevron-right" aria-hidden="true"></i>' : ''}
                        </button>`).join('');
                    entries.scrollTop = scrollTop;
                    if (entries.querySelector('[data-entry-image]')) showThumbnails(view, entries);
                    info.textContent = result.limited ? tr('Only the first 2,048 directory entries were checked.')
                        : result.items.length ? '' : tr('No supported files in this folder.');
                }
            } catch (error) {
                if (valid() && !timedOut) {
                    pages.hidden = true;
                    info.textContent = tr(av
                        ? error?.code === 'media_too_large' ? 'Video and audio files must be at most 80 MB each.' : 'Could not open this file. Refresh and try again.'
                        : picture
                        ? error?.code === 'image_too_large' ? 'Image preview supports files up to 64 MB.' : 'Could not open this image.'
                        : preview
                        ? error?.code === 'preview_invalid_text' ? errors.invalid_text : 'Could not open the page preview.'
                        : errors[errorCode(error)]);
                }
            } finally {
                window.clearTimeout(timer);
            }
        }

        function toggleBrowser(trigger) {
            if (!attachment()) { open(); return; }
            if (!browser.hidden) closeBrowser(true);
            else void browse('', false, trigger);
        }

        function renderReceipt(message) {
            const scope = current();
            const path = scope.chat && sessionFor(scope)?.receipts.get(message.id);
            const content = message.content || '';
            const index = path ? content.indexOf(path) : -1;
            if (index < 0) return null;
            return `${escape(content.slice(0, index))}<button type="button" class="describe-vlm-file-receipt-link" data-file-workspace-message="${escape(message.id)}" title="${text('Open workspace file')}"><bdi>${escape(path)}</bdi></button>${escape(content.slice(index + path.length))}`;
        }

        function refresh() {
            for (const [bound, card] of commandCards) {
                card.hidden = !current().chat || sessionFor(current()) !== bound || !commandGrants.has(bound);
            }
            const scope = current();
            const session = scope.chat ? sessionFor(scope) : null;
            const attachmentId = session?.id || '';
            if (displayedAttachment !== attachmentId) {
                displayedAttachment = attachmentId;
                for (const link of panel.querySelectorAll('[data-file-workspace-message]')) {
                    if (!session?.receipts.has(link.dataset.fileWorkspaceMessage)) {
                        link.replaceWith(document.createTextNode(link.textContent));
                    }
                }
            }
            const name = sessionName(session);
            const title = tr(session?.root && session.permission === 'granted' ? 'Browse local files' : 'Local files')
                + (name ? `: ${name}` : '');
            opener.title = title;
            opener.setAttribute('aria-label', title);
            opener.classList.toggle('is-active', !!attachment(scope));
            if (attachment(scope)) {
                opener.removeAttribute('aria-haspopup');
                opener.setAttribute('aria-controls', FILE_BROWSER_ID);
                opener.setAttribute('aria-expanded', String(!browser.hidden));
            } else {
                opener.setAttribute('aria-haspopup', 'dialog');
                opener.removeAttribute('aria-expanded');
                opener.removeAttribute('aria-controls');
            }
            if (indicator) {
                indicator.hidden = !session;
                const label = indicator.querySelector('[data-file-workspace-name]');
                label.textContent = name;
                if (browseButton) {
                    browseButton.title = title;
                    browseButton.setAttribute('aria-expanded', String(!browser.hidden));
                }
                manageButton.title = tr('Folder settings');
                manageButton.setAttribute('aria-label', tr('Folder settings'));
                receiptNode.hidden = !session?.lastWrite;
                receiptNode.textContent = session?.lastWrite?.text || '';
                receiptNode.title = session?.lastWrite ? `${tr('Open workspace file')}: ${session.lastWrite.path}` : '';
            }
            onAccess?.(scope, attachment(scope));
        }

        function controls() {
            if (!dialog.open || !viewing) return;
            const scope = current();
            if (!sameScope(viewing, scope)) {
                dialog.close();
                return;
            }
            const session = scope.chat ? sessionFor(scope) : null;
            el('folder').textContent = sessionName(session) || tr('No folder selected');
            el('select').hidden = !scope.chat || !!unavailableReason();
            el('select').disabled = busy || activeWrites > 0;
            el('restore').hidden = !scope.chat || !session?.root || session.permission === 'granted';
            el('restore').disabled = busy || activeWrites > 0;
            el('browse').hidden = !attachment(scope);
            el('browse').disabled = busy;
            el('switch-mode').hidden = scope.chat || !!unavailableReason();
            el('switch-mode').disabled = busy;
            el('disconnect').hidden = !session;
            el('disconnect').disabled = busy || activeWrites > 0;
            el('access').hidden = !session?.root;
            el('access').disabled = busy || activeWrites > 0;
            el('access').textContent = tr(session?.readOnly ? 'Read only · Enable editing' : 'Read and edit · Make read only');
            el('revoke').hidden = !approvedChecks.get(session)?.size;
            el('revoke').disabled = busy;
            el('commands').hidden = !canExecute || !session?.root || session.readOnly || !attachment(scope);
            el('commands').disabled = busy || activeWrites > 0;
            el('commands').textContent = tr(commandGrants.has(session) ? 'Disable command requests' : 'Allow command requests');
            el('commands').setAttribute('aria-pressed', String(commandGrants.has(session)));
            el('privacy').textContent = tr(session?.readOnly
                ? 'This chat can only browse and read files in this folder.'
                : commandReview || commandGrants.has(session)
                    ? 'The assistant can create and edit supported text files here. Running a local command requires a separate confirmation.'
                    : 'The assistant can immediately create or edit supported text files here. It cannot delete, move, or run files.');
            const notice = status || unavailableReason() || (!scope.chat
                ? 'Local folders are available in Free Chat. You can switch modes without starting a new conversation.'
                : session?.root && session.permission !== 'granted'
                    ? 'Restore access to the selected folder to continue.'
                    : loadingSessions.has(key(scope)) ? 'Restoring the selected folder...'
                : '');
            el('status').textContent = notice ? tr(notice) : session?.lastWrite?.text || '';
            refresh();
        }

        function open() {
            const scope = current();
            if (dialog.open) return;
            viewing = scope;
            status = '';
            dialog.innerHTML = `
                <header class="describe-vlm-workspace-head">
                  <h2 id="describe-vlm-file-workspace-title"><i class="fa-solid fa-folder-open" aria-hidden="true"></i>${text('Local files')}</h2>
                  ${focusButton('close', 'Close', 'fa-xmark')}
                </header>
                <div class="describe-vlm-workspace-body">
                  <div class="describe-vlm-workspace-actions describe-vlm-file-workspace-toolbar">
                    <strong data-file-workspace="folder"></strong>
                    <button type="button" data-file-workspace="select"><i class="fa-solid fa-folder-open" aria-hidden="true"></i>${text('Choose local folder')}</button>
                    <button type="button" data-file-workspace="restore" hidden><i class="fa-solid fa-link" aria-hidden="true"></i>${text('Restore folder access')}</button>
                    <button type="button" data-file-workspace="browse" hidden><i class="fa-solid fa-bars" aria-hidden="true"></i>${text('Browse local files')}</button>
                    <button type="button" data-file-workspace="access" hidden></button>
                    <button type="button" data-file-workspace="revoke" hidden>${text('Forget approved checks')}</button>
                    <button type="button" data-file-workspace="commands" hidden></button>
                    <button type="button" data-file-workspace="switch-mode"><i class="fa-solid fa-comments" aria-hidden="true"></i>${text('Switch to Free Chat')}</button>
                    ${focusButton('disconnect', 'Disconnect folder', 'fa-link-slash')}
                    <a data-file-workspace="local-entry" target="_blank" rel="noopener" hidden>${text('Open Studio at the local address')}</a>
                  </div>
                  <p class="describe-vlm-file-workspace-privacy">${text('File excerpts used in chat are sent to the selected model, including API models.')}</p>
                  <p class="describe-vlm-file-workspace-privacy" data-file-workspace="privacy"></p>
                  <div class="describe-vlm-workspace-status" data-file-workspace="status" role="status" aria-live="polite"></div>
                </div>`;
            dialog.showModal();
            controls();
            if (localCommands && scope.chat && window.isSecureContext) {
                canExecute = false;
                localCommands().then(available => {
                    if (dialog.open && viewing === scope && sameScope(scope, current())) {
                        canExecute = available;
                        controls();
                    }
                }).catch(() => {});
            }
            if (scope.chat && !unavailableReason() && !sessionFor(scope) && !loadingSessions.has(key(scope))) {
                void action('select');
            } else if (loadingSessions.has(key(scope))) {
                status = 'Restoring the selected folder...';
                controls();
            } else if (!window.isSecureContext) {
                localStudioEntry().then(url => {
                    if (!url || !dialog.open || viewing !== scope || !sameScope(scope, current())) return;
                    el('local-entry').href = url;
                    el('local-entry').hidden = false;
                    status = 'This HTTP address cannot open local folders.';
                    controls();
                }).catch(() => {});
            }
        }

        function forget(conversation) {
            const scope = { ...current(), conversation };
            sessions.delete(key(scope));
            void discardStoredSession(scope).catch(() => {});
            sync();
        }

        async function connectRoot(scope, root, readOnly, valid, project) {
            if (root?.kind !== 'directory') fail('file_operation_failed');
            const mode = readOnly ? 'read' : 'readwrite';
            let permission = await root.queryPermission({ mode });
            if (permission !== 'granted' && typeof root.requestPermission === 'function' && valid()) {
                permission = await root.requestPermission({ mode });
            }
            if (permission !== 'granted') fail('permission_denied');
            if (!valid()) return false;
            const previous = sessionFor(scope);
            let sameFolder = previous?.root === root;
            if (!sameFolder && previous?.root && typeof root.isSameEntry === 'function') {
                try { sameFolder = await root.isSameEntry(previous.root); }
                catch (error) {}
            }
            if (!valid() || sessionFor(scope) !== previous) return false;
            const selected = sameFolder
                ? { ...previous, id: crypto.randomUUID(), outputId: previous.outputId || previous.id,
                    scope, root, name: root.name, permission }
                : { id: crypto.randomUUID(), scope, root, name: root.name, permission, readOnly,
                    lastWrite: null, receipts: new Map() };
            if (onFolderSelected && !await onFolderSelected(scope, root, project, sameFolder, valid)) return false;
            if (!valid() || sessionFor(scope) !== previous) return false;
            if (onFolderSelected) selected.scope = {...current()};
            restoreEpochs.set(key(scope), restoreEpoch(key(scope)) + 1);
            sessions.set(key(scope), selected);
            try {
                await persistSession(selected, !!onFolderSelected);
                selected.persistenceFailed = false;
                status = 'Folder connected.';
            } catch (error) {
                selected.persistenceFailed = true;
                status = 'Folder connected, but the browser could not save it for this conversation.';
            }
            return true;
        }

        function sync() {
            const scope = current();
            for (const [id, session] of sessions) {
                if (session.scope.owner !== scope.owner) sessions.delete(id);
            }
            if (browserView && !browserIsCurrent(browserView)) closeBrowser();
            refresh();
            controls();
            if (scope.chat && !sessionFor(scope) && !restores.has(key(scope))) {
                const id = key(scope);
                const restore = restoreSession(scope);
                restores.set(id, restore);
                restore.finally(() => restores.delete(id)).catch(() => {});
            }
        }

        async function action(kind) {
            if (kind === 'close') { dialog.close(); return; }
            const liveScope = current();
            if (!dialog.open || busy || !viewing || !sameScope(viewing, liveScope)) return;
            const scope = viewing;
            if (kind === 'switch-mode') {
                status = switchToFreeChat?.() || '';
                controls();
                if (!status && current().chat && !sessionFor(scope)) await action('select');
                return;
            }
            if (!liveScope.chat) {
                status = '';
                controls();
                return;
            }
            const session = sessionFor(scope);
            if (kind === 'commands' && canExecute && session && !session.readOnly && attachment(scope)) {
                if (commandGrants.has(session)) {
                    commandGrants.delete(session);
                    commandCards.get(session)?.remove();
                    commandCards.delete(session);
                    status = 'Command requests disabled.';
                } else {
                    commandGrants.add(session);
                    status = 'Every command needs your approval. This setting resets when you refresh.';
                }
                controls();
                return;
            }
            if (kind === 'revoke' && session) {
                approvedChecks.delete(session);
                status = 'Approved checks cleared.';
                controls();
                return;
            }
            if (kind === 'browse' && session) {
                dialog.close();
                void browse('', false, browseButton || opener);
                return;
            }
            if (kind === 'disconnect') {
                busy = true;
                controls();
                try {
                    await discardStoredSession(liveScope, true);
                    status = 'Folder disconnected.';
                } catch {
                    status = 'Folder disconnected, but its saved browser entry could not be removed.';
                } finally {
                    if (sessionFor(scope) === session) sessions.delete(key(scope));
                    busy = false;
                    sync();
                }
                return;
            }
            busy = true;
            status = '';
            controls();
            try {
                if (kind === 'access' && session?.root && !activeWrites) {
                    const readOnly = !session.readOnly;
                    const mode = readOnly ? 'read' : 'readwrite';
                    const permission = await session.root.requestPermission({mode});
                    if (permission !== 'granted') fail('permission_denied');
                    if (!dialog.open || !sameScope(scope, current()) || sessionFor(scope) !== session || activeWrites) return;
                    const updated = {...session, readOnly, permission, id:crypto.randomUUID(), outputId:null};
                    sessions.set(key(scope), updated);
                    try { await persistSession(updated, !!onFolderSelected); }
                    catch {
                        updated.persistenceFailed = true;
                        status = 'Folder connected, but the browser could not save it for this conversation.';
                    }
                } else if (kind === 'select') {
                    const root = await window.showDirectoryPicker({ mode: 'readwrite' });
                    if (!dialog.open || viewing !== scope || !sameScope(scope, current())) return;
                    if (!current().chat) {
                        status = 'The chat mode changed before the folder was connected.';
                        return;
                    }
                    await connectRoot(scope, root, false, () => dialog.open && viewing === scope &&
                        sameScope(scope, current()) && current().chat && !activeWrites);
                } else if (kind === 'restore' && session?.root) {
                    if (typeof session.root.requestPermission !== 'function') fail('permission_denied');
                    const permission = await session.root.requestPermission({ mode: session.readOnly ? 'read' : 'readwrite' });
                    if (permission !== 'granted') fail('permission_denied');
                    session.permission = permission;
                    session.persistenceFailed = false;
                    await persistSession(session);
                    status = 'Folder access restored.';
                }
            } catch (error) {
                if (viewing === scope && error.name === 'AbortError' && kind === 'select') {
                    status = 'No accessible folder was selected.';
                } else if (viewing === scope && error.name !== 'AbortError') {
                    status = errors[errorCode(error)];
                }
            } finally {
                busy = false;
                sync();
            }
        }

        dialog.addEventListener('click', event => {
            const kind = event.target.closest('button')?.dataset.fileWorkspace;
            if (kind) void action(kind);
        });
        dialog.addEventListener('close', () => {
            if (!dialog.open) viewing = null;
        });
        opener.addEventListener('click', () => toggleBrowser(opener));
        browseButton?.addEventListener('click', () => toggleBrowser(browseButton));
        manageButton?.addEventListener('click', open);
        receiptNode?.addEventListener('click', () => {
            const scope = current();
            const latest = scope.chat && sessionFor(scope)?.lastWrite;
            if (latest && attachment(scope)) void browse(latest.path, true, receiptNode);
            else if (latest) open();
        });
        panel.addEventListener('click', event => {
            const receipt = event.target.closest('[data-file-workspace-message]');
            if (!receipt) return;
            const scope = current();
            const session = scope.chat ? sessionFor(scope) : null;
            const path = session?.receipts.get(receipt.dataset.fileWorkspaceMessage);
            if (path && attachment(scope)) void browse(path, true, receipt);
            else if (path) open();
        });
        browser.addEventListener('click', async event => {
            const button = event.target.closest('button');
            const view = browserView;
            if (!button || !browserIsCurrent(view)) return;
            const entry = button.dataset.fileWorkspaceEntry;
            if (entry) { void browse(entry, button.dataset.entryKind === 'file', button); return; }
            switch (button.dataset.fileWorkspace) {
                case 'browse-attach': {
                    if (!view.snapshot || !(view.player ? onAttachMedia : onAttachImage) || button.disabled) return;
                    const valid = () => view === browserView && browserIsCurrent(view);
                    button.disabled = true;
                    try {
                        const permission = await view.session.root.queryPermission({ mode: 'read' });
                        if (!valid()) return;
                        if (permission !== 'granted') fail('permission_denied');
                        const issue = view.player ? await onAttachMedia(view.snapshot, valid)
                            : await onAttachImage(view.image, view.snapshot, valid);
                        if (!valid()) return;
                        browserEl('browse-info').textContent = issue || tr(view.player ? 'Reference added.' : 'Image added to the next message.');
                        if (!issue && !browserHost && !panel.classList.contains('is-file-browser-docked')) closeBrowser(true);
                    } catch (error) {
                        if (valid()) browserEl('browse-info').textContent = tr(error?.code === 'permission_denied'
                            ? errors.permission_denied : view.player ? 'Could not add this reference.' : 'Could not attach this image.');
                    } finally {
                        if (valid()) button.disabled = false;
                    }
                    break;
                }
                case 'browse-up': void browse(parentPath(view.path), false, button); break;
                case 'browse-refresh': void browse(view.path, view.file, null, view.page); break;
                case 'browse-show-source':
                    if (view.preview) void browse(view.path, true, null, view.page, false);
                    break;
                case 'browse-show-preview':
                    if (!view.preview) void browse(view.path, true, null, view.page, true);
                    break;
                case 'browse-fullscreen': await togglePreviewFullscreen(); break;
                case 'browse-prev': void browse(view.path, true, null, view.page - 1); break;
                case 'browse-next': void browse(view.path, true, null, view.page + 1); break;
                case 'browse-settings': open(); break;
                case 'browse-close': closeBrowser(true); break;
                case 'browse-copy': {
                    if (view.source === null) return;
                    let notice = browserEl('browse-pages').hidden ? 'File contents copied.' : 'Page contents copied.';
                    try { await navigator.clipboard.writeText(view.source); }
                    catch { notice = 'Could not copy the file contents.'; }
                    if (view === browserView && browserIsCurrent(view)) browserEl('browse-info').textContent = tr(notice);
                    break;
                }
            }
        });
        browser.addEventListener('keydown', event => {
            if (event.key !== 'Escape') return;
            event.preventDefault();
            if (previewExpanded || document.fullscreenElement === browser) exitPreviewFullscreen();
            else closeBrowser(true);
        });
        document.addEventListener('fullscreenchange', updatePreviewSize);
        window.addEventListener('message', event => {
            if (!previewFrame || event.origin !== 'null' || event.data !== 'simpai-workspace-preview-error'
                || event.source !== previewFrame.contentWindow?.frames[0] || !browserIsCurrent(browserView)) return;
            browserEl('browse-info').textContent = tr('The preview page reported a script error.');
        });
        new ResizeObserver(resizeBrowser).observe(panel);
        opener.hidden = false;
        sync();

        function bind(scope, attachmentId, active, signal) {
            const session = sessionFor(scope);
            if (!scope.chat || !session || session.id !== attachmentId || unavailableReason()) return null;
            const seen = new Map();
            let finished = false;
            const writes = [];
            const commands = commandGrants.has(session) && !session.readOnly;
            let currentCard = null;
            const closeCommand = () => {
                if (commandCards.get(session) === currentCard) commandCards.delete(session);
                currentCard?.remove();
                currentCard = null;
            };
            const check = () => {
                if (finished || signal?.aborted || !active() || current().owner !== scope.owner || sessionFor(scope) !== session) {
                    fail('file_workspace_unavailable');
                }
            };
            return {
                // The browser does not disclose the native path. Prove a user-entered
                // directory matches this exact grant without exposing its handle.
                folderName: session.root.name,
                readOnly: !!session.readOnly,
                commands,
                closeCommand,
                reviewCommand(proposal, decide) {
                    if (!commands || !commandGrants.has(session) || !indicator) return;
                    check();
                    if (currentCard?.dataset.review === proposal.id) return;
                    closeCommand();
                    const card = document.createElement('section');
                    card.className = 'describe-vlm-command-review';
                    card.dataset.review = proposal.id;
                    card.setAttribute('aria-label', tr('Review local command'));
                    const add = (tag, label) => {
                        const element = document.createElement(tag);
                        element.textContent = label;
                        card.append(element);
                        return element;
                    };
                    add('strong', proposal.purpose);
                    add('pre', proposal.argv.map(item => item && !/[\s"'`|;&<>]/u.test(item) ? item : JSON.stringify(item)).join(' ')).dir = 'ltr';
                    add('small', tr('Runs as your OS user, outside the browser sandbox. Output goes to the selected model.'));
                    const label = add('label', `${tr('Working directory')} · ${session.root.name}`);
                    const directory = document.createElement('input');
                    directory.placeholder = tr('Absolute path on this computer');
                    directory.value = commandDirectories.get(session) || '';
                    directory.dir = 'ltr';
                    directory.autocomplete = 'off';
                    label.append(directory);
                    const issue = add('small', '');
                    issue.setAttribute('role', 'alert');
                    const actions = add('div', `${proposal.timeout}s`);
                    directory.oninput = () => { issue.textContent = ''; };
                    const reject = add('button', tr('Decline'));
                    const allow = add('button', tr('Run once'));
                    allow.type = reject.type = 'button';
                    actions.append(reject, allow);
                    const valid = () => currentCard === card && commandGrants.has(session) && !card.hidden &&
                        sameScope(scope, current()) && card.isConnected;
                    const submit = async yes => {
                        if (!valid() || directory.disabled) return;
                        const path = directory.value.trim();
                        if (yes && !path) { directory.focus(); return; }
                        allow.disabled = reject.disabled = directory.disabled = true;
                        try {
                            check();
                            const send = () => {
                                if (!valid()) fail('file_workspace_unavailable');
                                return decide(yes, path);
                            };
                            if (yes) await this.confirmDirectory(proposal.id, proposal.proof, send);
                            else await send();
                            if (yes) commandDirectories.set(session, path);
                            if (currentCard === card) closeCommand();
                        } catch (error) {
                            issue.textContent = tr(error.message === 'command_directory'
                                ? 'Enter the absolute path of the selected folder.'
                                : 'Could not confirm this request. Check the folder and try again.');
                            allow.disabled = reject.disabled = directory.disabled = false;
                        }
                    };
                    allow.onclick = () => submit(true);
                    reject.onclick = () => submit(false);
                    currentCard = card;
                    commandCards.set(session, card);
                    indicator.before(card);
                    refresh();
                },
                approved(key) { return !session.readOnly && approvedChecks.get(session)?.has(key); },
                remember(key) {
                    if (session.readOnly || sessionFor(scope) !== session) return;
                    if (!approvedChecks.has(session)) approvedChecks.set(session, new Set());
                    approvedChecks.get(session).add(key);
                    controls();
                },
                async confirmDirectory(id, proof, approve) {
                    if (session.readOnly) fail('permission_denied');
                    if (!/^[a-f0-9]{32}$/.test(id) || !/^[a-f0-9]{32}$/.test(proof)) fail('invalid_arguments');
                    const root = session.root, name = `.simpai-check-${id}`;
                    check();
                    if (await root.queryPermission({mode:'readwrite'}) !== 'granted') fail('write_permission_required');
                    try {
                        await root.getFileHandle(name);
                        fail('file_exists');
                    } catch (error) { if (error.name !== 'NotFoundError') throw error; }
                    check();
                    const handle = await root.getFileHandle(name, {create:true});
                    try {
                        const writer = await handle.createWritable({mode:'exclusive'});
                        try {
                            check();
                            await writer.write(proof);
                            await writer.close();
                        } catch (error) {
                            await writer.abort().catch(() => {});
                            throw error;
                        }
                        check();
                        if (!sameScope(current(), scope)) fail('file_workspace_unavailable');
                        return await approve();
                    } finally {
                        try {
                            const live = await root.getFileHandle(name);
                            const file = await live.getFile();
                            if (await live.isSameEntry(handle) && file.size === 32 && await file.text() === proof) {
                                await root.removeEntry(name);
                            }
                        } catch { /* Never retry the operation because receipt cleanup failed. */ }
                    }
                },
                async run(event, measure, stageMedia) {
                    const id = event.call_id;
                    if (!seen.has(id)) {
                        seen.set(id, (async () => {
                            try {
                                const deadline = performance.now() + (Number.isSafeInteger(event.timeout_ms) ? event.timeout_ms : 20000);
                                const checkRequest = () => {
                                    check();
                                    if (performance.now() >= deadline) fail('file_workspace_timeout');
                                };
                                checkRequest();
                                const args = event.arguments;
                                if (!args || typeof args !== 'object') fail('invalid_arguments');
                                const writing = event.name === 'workspace.files.write';
                                if (writing && session.readOnly) fail('permission_denied');
                                if (await session.root.queryPermission({ mode: writing ? 'readwrite' : 'read' }) !== 'granted') {
                                    fail(writing ? 'write_permission_required' : 'permission_denied');
                                }
                                if (event.name === 'workspace.files.list') return { ok: true, ...await list(session.root, args, checkRequest, 12, !!stageMedia) };
                                if (event.name === 'workspace.files.search') return { ok: true, ...await search(session.root, args, checkRequest, !!stageMedia) };
                                if (event.name === 'workspace_media' && stageMedia) {
                                    const parts = pathParts(args.path);
                                    if (parts.some(blockedFilename)) fail('invalid_path');
                                    const name = parts.at(-1);
                                    const type = imageFilename(name) ? 'image' : avType(name);
                                    if (!type) fail('invalid_media');
                                    const parent = await directory(session.root, parts.slice(0, -1), checkRequest);
                                    const file = await fileSnapshot(await parent.getFileHandle(name), checkRequest);
                                    if (file.size > (type === 'image' ? MAX_IMAGE_BYTES : 80 * 1024 * 1024)) fail('media_too_large');
                                    const staged = await stageMedia(file, type);
                                    checkRequest();
                                    return {ok:true, local:staged.local};
                                }
                                if (event.name === 'workspace.files.read') {
                                    const { handle } = await locate(session.root, args.path, checkRequest);
                                    const file = await fileSnapshot(handle, checkRequest);
                                    return { ok: true, ...await readToolPage(file, args, checkRequest, event.read_bytes) };
                                }
                                if (!writing) fail('invalid_arguments');
                                activeWrites++;
                                controls();
                                try {
                                    const proposal = await inspectWrite(session.root, args, checkRequest, measure);
                                    const checkCommitted = () => {
                                        if (current().owner !== scope.owner || sessionFor(scope) !== session) {
                                            fail('file_workspace_unavailable');
                                        }
                                    };
                                    const result = await writeFile(session.root, proposal, checkRequest, checkCommitted);
                                    writes.push(args.path);
                                    const receipt = format(
                                        result.operation === 'created'
                                            ? 'Created {path} ({lines} lines).'
                                            : 'Updated {path} ({lines} lines total).',
                                        { path: args.path, lines: result.lines },
                                    );
                                    session.lastWrite = { path: args.path, text: receipt };
                                    try {
                                        await persistSession(session);
                                        session.persistenceFailed = false;
                                    } catch (error) {
                                        session.persistenceFailed = true;
                                    }
                                    refresh();
                                    controls();
                                    const view = browserView;
                                    if (view?.session === session && browserIsCurrent(view)
                                        && (view.file ? view.path === args.path || view.preview : !view.path || args.path.startsWith(`${view.path}/`))) {
                                        void browse(view.path, view.file, null, view.page);
                                    }
                                    return {
                                        ok: true, status: 'written', path: args.path,
                                        lines: result.lines, operation: result.operation, revision: result.revision,
                                    };
                                } finally {
                                    activeWrites--;
                                    controls();
                                }
                            } catch (error) {
                                const code = errorCode(error);
                                return { ok: false, code, error: errors[code] };
                            }
                        })());
                    }
                    return seen.get(id);
                },
                recordReceipt(message, id) {
                    // Receipt IDs count successful writes in this request, including on stream replay.
                    const ordinal = /^round-\d+-file-(\d+)$/.exec(message.id);
                    const path = ordinal && writes[Number(ordinal[1]) - 1];
                    if (path && message.text.includes(path) && sessionFor(scope) === session) {
                        session.receipts.set(id, path);
                        return persistSession(session).then(() => {
                            session.persistenceFailed = false;
                        }).catch(() => {
                            session.persistenceFailed = true;
                        });
                    }
                    return Promise.resolve();
                },
                async finish() {
                    finished = true;
                    closeCommand();
                    refresh();
                    controls();
                    await Promise.all(Array.from(persistenceChains.values(), task => task.catch(() => {})));
                }
            };
        }

        return {
            attachment, bind, sync, forget, renderReceipt, savedProject,
            restoring: () => loadingSessions.has(key(current())),
            canRestore: () => {
                const session = sessionFor(current());
                return session?.permission === 'prompt' && typeof session.root?.requestPermission === 'function';
            },
            async restoreAccess() {
                const scope = current(), session = sessionFor(scope);
                if (!session?.root || busy || activeWrites) return false;
                const mode = session.readOnly ? 'read' : 'readwrite';
                const permission = await session.root.requestPermission({mode});
                if (!sameScope(scope, current()) || sessionFor(scope) !== session) return false;
                session.permission = permission;
                sync();
                return permission === 'granted';
            },
            browseFolder: () => attachment() ? browse('') : open(),
            browseOutput: path => attachment() && browse(path, true),
            outputFolder: scope => attachment(scope) && (sessionFor(scope).outputId || sessionFor(scope).id),
            selectedRoot: scope => attachment(scope) ? sessionFor(scope).root : null,
            projectDirectory(scope, folder, directory) {
                if (!folder || attachment(scope) !== folder) return Promise.resolve('');
                return projectDirectory(sessionFor(scope), directory).catch(() => '');
            },
            async connectProject(root, project, readOnly = false) {
                const scope = current();
                if (!onFolderSelected || !scope.chat || busy || activeWrites) return false;
                const valid = () => current().chat && sameScope(scope, current()) && !activeWrites;
                busy = true;
                try {
                    await restores.get(key(scope));
                    return valid() && await connectRoot(scope, root, readOnly, valid, project);
                } finally {
                    busy = false;
                    sync();
                }
            },
            closeBrowser,
            settings: open,
            hasSelection: (scope = current()) => !!sessionFor(scope),
            readOnly: (scope = current()) => !!sessionFor(scope)?.readOnly,
            ready: (scope = current()) => restores.get(key(scope)) || Promise.resolve(),
            close: () => { if (dialog.open) dialog.close(); closeBrowser(); },
        };
    }

    window.SimpAIVlmFileWorkspace = { create, errorMessage: code => Object.hasOwn(errors, code) ? errors[code] : "" };
})();
