// The Gradio control owns the saved model. Browsing engines never changes it.
(() => {
    'use strict';
    if (window.SimpAIVlmPicker || !window.HTMLDialogElement?.prototype.showModal) return;
    const byId = id => document.getElementById(id);
    const tr = (en, cn = window.localization?.[en] || en) => {
        const lang = window.simpleaiTopbarSystemParams?.__lang || window.SimpAICanvasWorkbenchUtils?.getUiLang?.()
            || document.documentElement.lang;
        return /^(cn|zh)/i.test(lang) ? cn : en;
    };
    const names = {strata: 'Strata', llamacpp: 'llama.cpp', comfy_textgen: 'Comfy', custom_api: 'API'};
    const current = () => byId('describe_vlm_model_status')?.querySelector('[data-vlm-version]')?.dataset.vlmVersion;
    const bridge = () => byId('describe_vlm_model_select_bridge')?.querySelector('textarea,input');
    const button = id => {
        const host = byId(id);
        return host?.matches('button') ? host : host?.querySelector('button');
    };
    const element = (tag, text, cls) => {
        const node = document.createElement(tag);
        if (cls) node.className = cls;
        if (text) node.textContent = text;
        return node;
    };
    const action = (label, run, cls) => {
        const node = element('button', label, cls);
        node.type = 'button';
        node.onclick = run;
        return node;
    };
    const title = () => tr('Choose an engine and model', '选择引擎和模型');
    let dialog, request, pending, lastVersion;
    const identity = () => {
        const params = window.simpleaiTopbarSystemParams || {};
        return JSON.stringify([params.access_mode, params.user_role, params.user_did]);
    };
    let owner = identity();
    let catalog = new Map();
    let watchedStatus;
    const statusChanges = new MutationObserver(() => sync());

    // The picker, main UI and chat header share one status request for the selected model.
    let powerVersion = '', powerState = '', powerTimer, powerRequest, powerIssue = '';
    function paintPower() {
        const asleep = powerState === 'asleep';
        const caption = ({sleeping: 'Sleeping…', waking: 'Waking…', asleep: 'Wake model'})[powerState] || 'Sleep GPU';
        const hint = powerIssue || ({
            idle: 'Model not loaded', busy: 'The model is busy. Try again shortly.',
            generating: 'The model is busy. Try again shortly.', unavailable: 'Cannot read the model status.',
            unsupported: 'GPU sleep is unavailable for this model.',
            loaded: 'Release VRAM and keep the model in RAM. The next request wakes it automatically.',
            asleep: 'The model is asleep. Restore it to VRAM.',
        })[powerState] || caption;
        for (const btn of document.querySelectorAll('.sai-vlm-power')) {
            btn.hidden = !powerVersion || powerState === 'denied';
            btn.disabled = !['loaded', 'asleep'].includes(powerState);
            btn.title = tr(hint);
            btn.dataset.state = powerState;
            btn.firstChild.className = `fa-solid fa-${asleep ? 'sun' : 'moon'}`;
            if (btn.lastChild.nodeValue !== tr(caption)) btn.lastChild.nodeValue = tr(caption);
            const issue = btn.nextElementSibling;
            if (issue?.classList.contains('sai-vlm-power-error')) {
                issue.hidden = !powerIssue || btn.hidden;
                if (issue.textContent !== tr(powerIssue)) issue.textContent = tr(powerIssue);
            }
        }
    }
    async function checkPower(operation = 'status') {
        clearTimeout(powerTimer);
        const version = powerVersion;
        if (!version || powerState === 'denied' || document.hidden || powerRequest) return;
        const controller = powerRequest = new AbortController();
        const timeout = setTimeout(() => controller.abort(), operation === 'status' ? 10000 : 330000);
        if (operation !== 'status') {
            powerState = operation === 'sleep' ? 'sleeping' : 'waking';
            powerIssue = '';
            paintPower();
        }
        try {
            const res = await fetch('/vlm-strata/memory', {
                method: 'POST', headers: {'Content-Type': 'application/json'}, cache: 'no-store',
                signal: controller.signal, body: JSON.stringify({version, action: operation}),
            });
            const data = await res.json();
            if (powerRequest !== controller) return;
            if (res.status === 403) powerState = 'denied';
            else if (res.ok && data.ok) powerState = data.state;
            else if (data.error === 'runtime_busy') {
                powerState = 'busy';
                powerIssue = 'The model is busy. Try again shortly.';
            } else throw new Error();
        } catch {
            if (powerRequest !== controller) return;
            powerState = 'unavailable';
            if (operation !== 'status') powerIssue = 'Could not change GPU sleep state. Check available memory and retry.';
        } finally {
            clearTimeout(timeout);
            if (powerRequest === controller) {
                powerRequest = null;
                paintPower();
                if (operation === 'status') powerIssue = '';
                if (powerState !== 'denied') powerTimer = setTimeout(checkPower, 3500);
            }
        }
    }
    function addPower(host) {
        if (host.querySelector('.sai-vlm-power')) return;
        const btn = action('', event => {
            event.stopPropagation();
            if (powerVersion === current()) checkPower(powerState === 'asleep' ? 'wake' : 'sleep');
        }, 'sai-vlm-power');
        const icon = element('i');
        icon.setAttribute('aria-hidden', 'true');
        btn.append(icon, document.createTextNode(''));
        const issue = element('small', '', 'sai-vlm-power-error');
        issue.setAttribute('role', 'status');
        host.append(btn, issue);
        paintPower();
    }
    function syncPower(version) {
        const next = version?.startsWith('strata:LLM:') ? version : '';
        if (next === powerVersion) return;
        clearTimeout(powerTimer);
        powerRequest?.abort();
        powerRequest = null;
        powerVersion = next;
        powerState = powerIssue = '';
        paintPower();
        if (next) checkPower();
    }
    document.addEventListener('visibilitychange', () => {
        if (!document.hidden && powerVersion && !powerRequest) checkPower();
    });

    // Mounted only while browsing Strata. Closing the picker stops polling, not the server job.
    function strataInstaller(host, hasRuntime, installedNow) {
        const active = ['download', 'retry', 'verify', 'cancelling', 'installing'];
        const mib = bytes => Math.round(bytes / 1048576) + ' MiB';
        let data, timer, controller, expanded = false, selection = '';
        const message = code => ({
            admin_required: tr('Only the Studio administrator can install this engine.', '请联系 Studio 管理员安装或更新推理组件。'),
            unsupported_platform: tr('No Strata package for this server platform. Use an API instead.',
                '暂未提供适用于当前服务器平台的 Strata 安装包，可使用 API 模型。'),
            linux_pending: tr('The Linux x86_64 package is not published yet. Use llama.cpp or connect to an existing Strata service in API settings.',
                'Linux x86_64 版尚未发布。可先用 llama.cpp，或在「API 设置」接入已有的 Strata 服务。'),
            invalid_manifest: tr('Update Studio to get the current packages.', '安装清单不可用，请先更新 Studio。'),
            invalid_origin: tr('Open this page from the Studio address and retry.', '请从 Studio 本身的地址打开页面后重试。'),
            install_busy: tr('Another installation is running. Retry later.', '其他窗口正在安装 Strata，请稍后重试。'),
            runtime_busy: tr('Wait for running tasks and stop other local Agents. If using shared inference, restart Studio before loading a model and retry.',
                '请等待任务完成，并停止占用组件的其他本地 Agent。使用共享推理时，请重启 Studio，在加载模型前重试。'),
            permission_changed: tr('Sign in again and retry.', '安装权限发生变化，请重新登录后重试。'),
            download_failed: tr('Download interrupted. Retry to resume.', '魔搭下载中断，请检查网络后重试，可续传。'),
            download_timeout: tr('Download timed out. Retry to resume.', '下载超时，请重试续传。'),
            download_range: tr('Unexpected download response. Check the connection and retry.', '魔搭返回的文件分段不正确，请检查网络后重试。'),
            checksum_failed: tr('Checksum mismatch. Nothing was installed. Download again.', '校验失败，未执行安装。请重新下载。'),
            no_space: tr('Free disk space on the Studio machine and retry.', '请在 Studio 所在电脑上腾出磁盘空间后重试。'),
            install_failed: tr('Installation failed. Check Studio’s Python environment and retry.', '安装失败，请检查 Studio 的 Python 环境后重试。'),
            no_device: tr('No GPU detected. Choose a package manually.', '未检测到显卡，请手动选包。'),
            driver: tr('Check your NVIDIA driver.', '请检查 NVIDIA 驱动是否支持 CUDA 12 或更高版本。'),
            driver13: tr('The standard package requires a CUDA 13 driver.', '标准版需要支持 CUDA 13 的驱动。'),
            mixed: tr('Mixed GPUs: select the package for the inference GPU.', '显卡架构不同，请按实际推理显卡手动选择。'),
            unsupported_device: tr('No matching prebuilt package.', '未找到匹配这张显卡的预编译版本。'),
        }[code] || tr('Could not confirm installation status.', '暂时无法确认安装状态。'));

        function draw() {
            const {job, installed, packages} = data;
            const busy = active.includes(job.stage);
            const focusedCancel = busy && host.contains(document.activeElement);
            host.replaceChildren();
            if (job.stage === 'installed') {
                host.append(element('strong', `Strata ${job.version} ` + tr('installed', '已安装')),
                    element('small', tr('Restart Studio, then select a GGUF model here.', '请重启 Studio，再回到这里选择 GGUF 模型。')));
                installedNow();
                return;
            }
            if (busy) {
                const row = element('div', '', 'sai-strata-row');
                const downloading = ['download', 'retry'].includes(job.stage);
                const stage = {
                    download: tr('Downloading from ModelScope', '正在从魔搭下载'), retry: tr('Reconnecting', '正在重试'),
                    verify: tr('Verifying package', '正在校验安装包'), cancelling: tr('Cancelling', '正在取消'),
                    installing: tr('Installing, please keep Studio running', '正在安装，请保持 Studio 运行'),
                }[job.stage];
                row.append(element('strong', `${stage} · ${job.version}`));
                if (downloading || job.stage === 'verify') {
                    row.append(action(tr('Cancel', '取消下载'), () => update({cancel: job.id})));
                }
                host.append(row);
                if (focusedCancel) row.querySelector('button')?.focus({preventScroll: true});
                if (downloading) {
                    const bar = element('progress');
                    bar.max = job.total;
                    bar.value = job.current;
                    bar.setAttribute('aria-label', stage);
                    host.append(bar, element('small', `${Math.floor(job.current * 100 / job.total)}% · ${mib(job.current)} / ${mib(job.total)}`));
                }
                return;
            }
            const chosen = selection || (packages[data.recommended] ? data.recommended : '');
            const row = element('div', '', 'sai-strata-row');
            row.append(element('strong', installed ? `Strata ${installed}` : tr('Install Strata', '安装 Strata 推理组件')));
            if (installed) {
                const variant = installed.split('+')[1] || chosen;
                const upgrade = packages[variant] && packages[variant].version !== installed;
                const toggle = action(expanded ? tr('Collapse', '收起') : upgrade ? tr('Update', '查看更新') : tr('Manage', '管理版本'),
                    () => { expanded = !expanded; draw(); });
                toggle.setAttribute('aria-expanded', String(expanded));
                row.append(toggle);
            }
            host.append(row);
            if (installed && !expanded) return;
            const devices = data.devices.map(d => `${d.name} (SM${d.sm})`).join(' / ');
            host.append(element('small', [devices, data.hint && message(data.hint)].filter(Boolean).join(' · ')));
            const controls = element('div', '', 'sai-strata-row');
            const choices = element('select');
            choices.setAttribute('aria-label', tr('Strata version', 'Strata 版本'));
            if (!data.recommended) choices.add(new Option(tr('Choose a package', '请选择安装包'), ''));
            for (const [key, item] of Object.entries(packages)) {
                const kind = key === 'cu129' ? tr('Compatibility', '兼容版') : tr('Standard', '标准版');
                const label = key === data.recommended ? tr('Recommended · ', '推荐 · ') : '';
                choices.add(new Option(`${label}${kind} ${item.version} · ${mib(item.size)}`, key));
            }
            choices.value = chosen;
            const submit = action('', () => update({version: packages[choices.value].version, installed, previous: job.id}), 'sai-strata-install');
            choices.onchange = () => {
                selection = choices.value;
                const version = packages[selection]?.version;
                submit.disabled = !version;
                submit.textContent = !installed ? tr('Install', '在线安装') : version === installed ? tr('Reinstall', '重新安装')
                    : installed.includes('+') && !installed.endsWith('+' + selection) ? tr('Switch version', '切换版本') : tr('Update', '在线更新');
            };
            choices.onchange();
            controls.append(choices, submit);
            host.append(controls, element('small', tr('Downloads from ModelScope to the Studio machine. Restart Studio after installation.',
                '从魔搭下载到 Studio 所在电脑，安装后需重启 Studio。')));
            if (job.stage === 'failed') host.append(element('strong', message(job.error)));
            if (job.stage === 'cancelled') host.append(element('small', tr('Cancelled. Select the same version to resume.', '已取消。再次安装相同版本可续传。')));
        }

        async function update(body, poll = false) {
            clearTimeout(timer);
            controller?.abort();
            const task = controller = new AbortController();
            const timeout = setTimeout(() => task.abort(), 15000);
            if (body) host.inert = true;
            try {
                const res = await fetch('/vlm-strata' + (poll ? '?progress=true' : ''), {
                    cache: 'no-store', signal: task.signal,
                    ...(body && {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)}),
                });
                const result = await res.json();
                if (controller !== task) return;
                if (res.status === 409 && ['job_changed', 'version_changed', 'restart_required'].includes(result.error)) return update();
                if (res.status === 409 && body) {
                    data.job = {...data.job, stage: 'failed', error: result.error};
                    draw();
                    return;
                }
                if (!res.ok || !result.ok) {
                    if (result.error === 'linux_pending' && hasRuntime) {
                        host.replaceChildren(element('strong', `Strata ${result.installed || ''}`),
                            element('small', tr('Installed locally. Online updates are not available yet.', '已在本机安装，暂未开放在线更新。')));
                    } else if (result.error === 'admin_required' && hasRuntime) host.hidden = true;
                    else host.replaceChildren(element('small', message(result.error)));
                    return;
                }
                data = body || poll ? {...data, job: result.job} : result;
                if (!poll && !body && data.job.stage !== 'idle') {
                    selection = Object.keys(data.packages).find(key => data.packages[key].version === data.job.version) || '';
                    expanded = true;
                }
                draw();
                if (active.includes(data.job.stage)) timer = setTimeout(() => update(null, true), 900);
            } catch {
                if (controller === task) host.replaceChildren(element('small', message()), action(tr('Check status', '重新检查'), () => update()));
            } finally {
                clearTimeout(timeout);
                if (controller === task) host.inert = false;
            }
        }
        host.hidden = false;
        host.inert = false;
        host.replaceChildren(element('small', tr('Checking Strata…', '正在检查 Strata…')));
        update();
        return () => {
            clearTimeout(timer);
            controller?.abort();
            controller = null;
            host.hidden = true;
        };
    }

    // Use the built-in package ID for downloads. A selectable Strata ID only exists after scanning the GGUF.
    function strataModelDownload(host, model, restartRequired, refresh) {
        const ids = model.expected_files.map(file => `${model.source_catalog}/${file}`.replaceAll('\\', '/'));
        const sizes = Object.values(model.runtime_config.model_sizes);
        const total = sizes.reduce((sum, size) => sum + size, 0);
        const format = bytes => bytes >= 1e9 ? `${(bytes / 1e9).toFixed(2)} GB` : `${Math.round(bytes / 1e6)} MB`;
        const row = element('div', '', 'sai-strata-row');
        const info = element('small', tr('Checking model files…'));
        const bar = element('progress');
        const submit = action('', null);
        const heading = element('strong', model.label);
        row.append(heading, submit);
        bar.max = total;
        bar.setAttribute('aria-label', model.label);
        bar.hidden = submit.hidden = true;
        host.replaceChildren(element('small', tr('Recommended model')), row, bar, info);
        host.hidden = false;
        let timer, controller, disposed = false;

        function offer(label, icon, run) {
            submit.hidden = false;
            submit.className = icon === 'stop' ? '' : 'sai-strata-install';
            const symbol = element('i', '', `fa-solid fa-${icon}`);
            symbol.setAttribute('aria-hidden', 'true');
            submit.replaceChildren(symbol, document.createTextNode(label));
            submit.onclick = run;
        }
        function ready() {
            bar.hidden = submit.hidden = true;
            if (!restartRequired && !model.installed && refresh) return refresh();
            info.textContent = restartRequired ? tr('Model files are ready. Restart Studio to use Strata.')
                : tr('Strata could not recognize the downloaded model. Check the GGUF files and refresh the list.');
        }
        function draw(data) {
            const tasks = data.download_tasks.filter(task => ids.includes(task.task_id));
            const active = tasks.filter(task => task.active);
            if (!active.length && data.ready) return ready();
            const missing = data.missing_models;
            const needed = missing.reduce((sum, file) => sum + file.size, 0);
            const allowed = data.can_download === true;
            bar.hidden = !active.length;
            submit.hidden = !allowed;
            if (active.length) {
                const partial = missing.reduce((sum, file) => {
                    const task = tasks.find(t => t.task_id === `${file.cata}/${file.path_file}`);
                    return sum + Math.min(file.size, task?.current || 0);
                }, 0);
                bar.value = total - needed + partial;
                info.textContent = `${tr('Downloading')} ${Math.floor(100 * bar.value / total)}% · ${format(bar.value)} / ${format(total)}`;
                if (allowed) offer(tr('Cancel download'), 'stop', () => update('cancel', active.map(task => task.task_id)));
                timer = setTimeout(() => update(), 1500);
                return;
            }
            if (!allowed) {
                info.textContent = tr('Model downloads are unavailable. Contact your Studio administrator.');
                return;
            }
            const failed = tasks.some(task => task.status === 'error');
            const stopped = tasks.some(task => task.status === 'stopped');
            const size = tr('Download size: {size}').replace('{size}', format(needed));
            info.textContent = [failed ? tr('Download interrupted. Retry to resume.') : stopped ? tr('Download cancelled.') : '', size]
                .filter(Boolean).join(' · ');
            offer(failed ? tr('Retry download') : stopped ? tr('Resume download') : tr('Download model'),
                'download', () => update('start'));
        }

        async function update(operation = 'status', taskIds = ids) {
            if (disposed) return;
            clearTimeout(timer);
            controller?.abort();
            const task = controller = new AbortController();
            const timeout = setTimeout(() => task.abort(), 15000);
            if (operation !== 'status') submit.disabled = true;
            try {
                const endpoint = {start: 'downloads', cancel: 'download-cancel', status: 'download-status'}[operation];
                const payload = {params: {version: model.id}};
                if (operation !== 'start') payload.task_ids = taskIds;
                const res = await fetch(`/canvas-workbench/vlm-model-${endpoint}`, {
                    method: 'POST', headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify(payload), signal: task.signal, cache: 'no-store',
                });
                const data = await res.json();
                if (disposed || controller !== task) return;
                if (res.status === 401 || res.status === 403 || (!data.ok && data.can_download === false)) {
                    bar.hidden = submit.hidden = true;
                    info.textContent = tr('Model downloads are unavailable. Contact your Studio administrator.');
                    return;
                }
                if (!res.ok || !data.ok) throw new Error();
                if (operation !== 'status') return update();
                if (data.version !== model.id) throw new Error();
                draw(data);
            } catch {
                if (disposed || controller !== task) return;
                bar.hidden = true;
                info.textContent = tr('Could not check the download. Check the status before retrying.');
                offer(tr('Check status'), 'rotate-right', () => update());
            } finally {
                clearTimeout(timeout);
                if (controller === task) submit.disabled = false;
            }
        }
        if (model.installed) ready();
        else update();
        return () => {
            disposed = true;
            clearTimeout(timer);
            controller?.abort();
            host.hidden = true;
        };
    }

    function sync() {
        const status = byId('describe_vlm_model_status');
        if (status && status !== watchedStatus) {
            statusChanges.disconnect();
            watchedStatus = status;
            statusChanges.observe(status, {subtree: true, childList: true, attributeFilter: ['data-vlm-version']});
        }
        const version = current();
        syncPower(version);
        const dropdown = byId('describe_vlm_model_dropdown');
        if (!version || !dropdown || !bridge() || !button('describe_vlm_model_select_btn')) return;
        if (pending && pending.id === version) {
            clearTimeout(pending.timer);
            pending = null;
            dialog?.close();
        }
        const selected = catalog.get(version);
        const raw = dropdown.querySelector('input')?.value?.replace(/^[✓✔⚠⬇↓]\s*/, '') || version;
        const label = selected?.label || raw.replace(/^\[[^\]]+\]\s*/, '');
        const engine = names[selected?.backend] || (version.startsWith('strata:') ? 'Strata'
            : version.startsWith('custom_api:') ? 'API' : version.startsWith('comfy:') ? 'Comfy'
            : version.startsWith('llamacpp:') ? 'llama.cpp' : raw.match(/^\[([^\]]+)\]/)?.[1] || tr('Model', '模型'));
        for (const host of [dropdown, document.querySelector('[data-describe-vlm-chat-model]'),
            document.querySelector('#describe_vlm_chat_modal .describe-vlm-chat-title')]) {
            if (!host) continue;
            let trigger = host.querySelector('.sai-vlm-trigger');
            if (!trigger) {
                trigger = action('', () => openPicker(trigger), 'sai-vlm-trigger');
                trigger.setAttribute('aria-haspopup', 'dialog');
                trigger.append(element('strong'), element('span'));
                host.append(trigger);
            }
            if (powerVersion) addPower(host);
            const text = `${title()} · ${engine} · ${label}`;
            if (trigger.title !== text) {
                trigger.title = text;
                trigger.setAttribute('aria-label', text);
                trigger.firstElementChild.textContent = engine;
                trigger.lastElementChild.textContent = label;
            }
            if (trigger.disabled !== Boolean(pending)) trigger.disabled = Boolean(pending);
        }
        if (lastVersion && lastVersion !== version) {
            const previous = lastVersion;
            lastVersion = version;
            window.dispatchEvent(new CustomEvent('simpai:vlm-selection', {detail: {previous, version}}));
        }
        lastVersion = version;
    }

    function openPicker(opener) {
        if (dialog || pending) return;
        const panel = dialog = element('dialog', '', 'sai-vlm-picker');
        panel.setAttribute('aria-label', title());
        const head = element('header');
        const close = action('×', () => panel.close(), 'sai-vlm-close');
        close.setAttribute('aria-label', tr('Close', '关闭'));
        const reload = action(tr('Refresh', '刷新列表'), () => load(true), 'sai-vlm-refresh');
        head.append(element('h2', title()), reload, close);
        const search = element('input');
        search.type = 'search';
        search.placeholder = tr('Search model, file or API name', '搜索模型、文件名或 API 配置');
        search.setAttribute('aria-label', search.placeholder);
        const filters = element('div', '', 'sai-vlm-filters');
        const installed = element('input');
        installed.type = 'checkbox';
        const toggle = element('label');
        toggle.append(installed, document.createTextNode(tr('Hide incomplete', '隐藏缺项')));
        const note = element('p');
        note.setAttribute('role', 'status');
        const runtime = element('section', '', 'sai-strata-runtime');
        runtime.hidden = true;
        runtime.setAttribute('aria-label', tr('Strata installation', 'Strata 安装与更新'));
        const modelDownload = element('section', '', 'sai-strata-model');
        modelDownload.hidden = true;
        modelDownload.setAttribute('aria-label', tr('Recommended model'));
        const manual = element('small', tr('Manual setup: put a compatible Qwen4 or Qwen3.8 GGUF and all shards in your LLM folder, then refresh.'));
        manual.hidden = true;
        let stopInstaller, stopDownload, refreshedModel, restartRequired = false;
        const list = element('div', '', 'sai-vlm-results');
        const footer = element('footer');
        const settings = button('describe_vlm_api_settings_btn');
        const canConfigure = opener.closest('#describe_vlm_model_dropdown') && settings?.getClientRects().length && !settings.disabled;
        if (canConfigure) {
            footer.append(action(tr('API settings', 'API 设置'), () => {
                panel.close();
                if (settings.isConnected && settings.getClientRects().length && !settings.disabled
                    && !byId('describe_vlm_custom_panel')?.getClientRects().length) settings.click();
            }));
        }
        const summary = element('span');
        footer.prepend(summary);
        if (powerVersion) addPower(footer);
        let engine = '', items = [], strataInstalled;
        function select(row) {
            if (pending || panel !== dialog || !panel.open || reload.disabled) return;
            if (row.id === current()) return panel.close();
            const field = bridge(), apply = button('describe_vlm_model_select_btn');
            if (!field || !apply || apply.disabled) {
                note.textContent = tr('Model control unavailable. Reload this page.', '模型控件不可用，请刷新页面。');
                return;
            }
            note.textContent = tr('Switching model…', '正在切换模型…');
            list.inert = filters.inert = search.disabled = reload.disabled = footer.inert = true;
            pending = {id: row.id, timer: setTimeout(() => {
                pending = null;
                list.inert = filters.inert = search.disabled = reload.disabled = footer.inert = false;
                sync();
                note.textContent = tr('Switch not confirmed. Check the current model.', '未收到切换确认，请检查当前模型。');
            }, 15000)};
            sync();
            const proto = field instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
            Object.getOwnPropertyDescriptor(proto, 'value').set.call(field, row.id);
            field.dispatchEvent(new Event('input', {bubbles: true}));
            field.dispatchEvent(new Event('change', {bubbles: true}));
            apply.click();
        }
        function render() {
            if (pending) return;
            if (engine === 'strata' && !stopInstaller) stopInstaller = strataInstaller(runtime, strataInstalled, () => {
                strataInstalled = false;
                restartRequired = true;
                items = items.filter(row => row.backend !== 'strata');
                stopDownload?.();
                stopDownload = null;
                render();
            });
            if (engine !== 'strata' && stopInstaller) {
                stopInstaller();
                stopInstaller = null;
            }
            const emptyStrata = engine === 'strata' && (strataInstalled || restartRequired)
                && !items.some(row => row.backend === 'strata');
            manual.hidden = !emptyStrata;
            if (emptyStrata && !stopDownload) {
                const model = items.find(row => row.downloadable && row.runtime_config?.strata_recommended
                    && row.expected_files?.length && row.runtime_config.model_sizes);
                if (model) {
                    const refresh = refreshedModel === model.id ? null : () => load(true, model.id);
                    stopDownload = strataModelDownload(modelDownload, model, restartRequired, refresh);
                }
            } else if (!emptyStrata && stopDownload) {
                stopDownload();
                stopDownload = null;
            }
            const query = search.value.trim().toLowerCase().split(/\s+/);
            const rows = items.filter(row => (!engine || row.backend === engine)
                && (!installed.checked || row.installed)
                && query.every(word => `${row.label} ${row.id} ${row.runtime_config?.model_file || ''} ${names[row.backend] || ''}`.toLowerCase().includes(word)));
            for (const tab of filters.querySelectorAll('button')) {
                tab.setAttribute('aria-pressed', String(tab.dataset.backend === engine));
            }
            const hints = {
                strata: tr('No compatible Strata models found.'),
                custom_api: canConfigure ? tr('Use API settings below to add a connection.', '点击下方「API 设置」添加服务。')
                    : tr('No saved API profiles. Check API settings in Studio.', '暂无 API 配置，请在 Studio 主界面检查 API 设置。')
            };
            note.hidden = engine === 'strata' && !strataInstalled && !rows.length;
            note.textContent = rows.length ? tr(`${rows.length} models · Select one to switch`, `${rows.length} 个模型 · 选中模型后切换`)
                : (!items.some(row => row.backend === engine) && hints[engine]) || tr('No matches. Change the filters.', '没有匹配的模型，请调整筛选条件。');
            list.replaceChildren();
            for (const row of rows) {
                const api = row.backend === 'custom_api';
                const selected = row.id === current();
                const choice = action('', () => select(row), 'sai-vlm-choice');
                choice.setAttribute('aria-pressed', String(selected));
                const copy = element('span');
                const meta = [names[row.backend] || row.group || row.backend];
                meta.push(row.vision_status === 'missing' ? tr('Missing vision model', '缺少视觉组件')
                    : row.vision_available || row.capabilities?.includes('image') ? tr('Vision', '可看图') : tr('Text', '纯文本'));
                const file = row.runtime_config?.model_file || '';
                const path = file.split(/[\\/]/).slice(0, -1).join('/');
                if (path && !api) meta.push(path);
                copy.append(element('strong', row.label || row.id), element('small', meta.join('  ·  ')));
                const status = row.installed
                    ? (api ? tr('Configured', '已配置') : tr('Installed', '已安装'))
                    : (api ? tr('Incomplete', '配置不全') : tr('Missing files', '缺少文件'));
                if (selected && !row.installed) copy.lastElementChild.textContent += `  ·  ${status}`;
                choice.append(copy, element('span', selected ? tr('Current', '当前使用') : status));
                if (!row.installed) choice.classList.add('is-missing');
                list.append(choice);
            }
            list.scrollTop = 0;
        }
        for (const [key, name] of Object.entries({'': tr('All', '全部'), ...names})) {
            const tab = action(name, () => { engine = key; render(); });
            tab.dataset.backend = key;
            filters.append(tab);
        }
        filters.append(toggle);
        search.oninput = installed.onchange = render;
        panel.append(head, search, filters, runtime, note, modelDownload, manual, list, footer);
        panel.onkeydown = event => {
            event.stopPropagation();
            const focused = document.activeElement;
            if (!['ArrowDown', 'ArrowUp'].includes(event.key) || (focused !== search && !list.contains(focused))) return;
            event.preventDefault();
            if (focused === search) list.firstElementChild?.focus();
            else if (event.key === 'ArrowDown') focused.nextElementSibling?.focus();
            else (focused.previousElementSibling || search).focus();
        };
        panel.onclose = () => {
            request?.abort();
            stopInstaller?.();
            stopDownload?.();
            dialog = null;
            panel.remove();
            if (opener.isConnected && !opener.disabled) opener.focus({preventScroll: true});
        };
        // showModal puts the picker in the top layer, but its colors inherit from the opener's UI.
        const themeHost = opener.closest('.describe-vlm-chat-panel, .gradio-container') || document.body;
        themeHost.append(panel);
        panel.showModal();
        if (powerVersion) paintPower();
        if (!matchMedia('(pointer: coarse)').matches) search.focus();
        async function load(force, completedModel) {
            request?.abort();
            stopInstaller?.();
            stopInstaller = null;
            stopDownload?.();
            stopDownload = null;
            manual.hidden = true;
            restartRequired = false;
            refreshedModel = completedModel;
            const controller = request = new AbortController();
            const timer = setTimeout(() => controller.abort(), 30000);
            note.hidden = false;
            note.textContent = tr('Reading model list…', '正在读取模型列表…');
            filters.inert = reload.disabled = true;
            search.readOnly = true;
            list.inert = true;
            try {
                const res = await fetch('/vlm-model-catalog?include_dynamic=true' + (force ? '&refresh=true' : ''),
                    {cache: 'no-store', signal: controller.signal});
                const data = await res.json();
                if (panel !== dialog || request !== controller || !panel.open) return;
                if (!res.ok || !data.ok || !Array.isArray(data.items)) throw new Error();
                items = data.items.filter(row => row?.id && row.id !== 'Custom');
                strataInstalled = data.strata_installed;
                catalog = new Map(items.map(row => [row.id, row]));
                items.sort((a, b) => Number(b.id === current()) - Number(a.id === current())
                    || Number(b.installed) - Number(a.installed));
                const active = catalog.get(current());
                summary.textContent = tr('Current: ', '当前：') + [names[active?.backend], active?.label || current()].filter(Boolean).join(' · ');
                window.dispatchEvent(new CustomEvent('simpai:vlm-model-catalog', {detail: data}));
                sync();
                render();
            } catch {
                if (request !== controller || !panel.open) return;
                items = [];
                strataInstalled = false;
                list.replaceChildren();
                note.textContent = tr('Cannot read the model list. Refresh to retry.', '模型列表读取失败，请点击「刷新列表」重试。');
            } finally {
                clearTimeout(timer);
                if (request === controller) list.inert = filters.inert = search.readOnly = reload.disabled = false;
            }
        }
        load(false);
    }
    window.SimpAIVlmPicker = {sync, current};
    window.addEventListener('simpai:system-params-updated', () => {
        if (owner !== identity()) {
            owner = identity();
            dialog?.close();
            clearTimeout(pending?.timer);
            pending = null;
            catalog.clear();
            syncPower('');
        }
        sync();
    });
    if (typeof window.onAfterUiUpdate === 'function') window.onAfterUiUpdate(sync);
    if (typeof window.onUiLoaded === 'function') window.onUiLoaded(sync);
    sync();
})();
