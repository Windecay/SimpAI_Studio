(function () {
    'use strict';

    function preferredMimeType() {
        if (!window.MediaRecorder || typeof MediaRecorder.isTypeSupported !== 'function') return '';
        return [
            'audio/webm;codecs=opus',
            'audio/webm',
            'audio/mp4',
            'audio/ogg;codecs=opus'
        ].find(value => MediaRecorder.isTypeSupported(value)) || '';
    }

    function bind(options) {
        const button = options?.button;
        if (!button) return { available: false };
        const t = typeof options.t === 'function' ? options.t : value => value;
        const iconOnly = options.iconOnly === true;
        const originalMarkup = iconOnly ? button.innerHTML : '';
        const setStatus = value => {
            if (typeof options.setStatus === 'function') options.setStatus(value);
        };
        const maxSeconds = Math.max(5, Number(options.maxSeconds) || 120);
        let recorder = null;
        let stream = null;
        let chunks = [];
        let timer = null;
        let startedAt = 0;

        const available = !!(navigator.mediaDevices?.getUserMedia && window.MediaRecorder);
        button.disabled = !available;
        button.setAttribute('aria-pressed', 'false');
        button.title = t(available ? 'Voice input' : 'Voice input is unavailable in this browser');
        if (iconOnly) button.setAttribute('aria-label', button.title);

        function clearTimer() {
            if (timer) window.clearInterval(timer);
            timer = null;
        }

        function updateLabel() {
            if (!recorder) {
                button.setAttribute('aria-pressed', 'false');
                button.classList.remove('is-recording');
                if (iconOnly) {
                    button.innerHTML = originalMarkup;
                    button.setAttribute('aria-label', t('Voice input'));
                } else {
                    button.textContent = t('Voice input');
                }
                return;
            }
            const seconds = Math.min(maxSeconds, Math.max(0, Math.floor((Date.now() - startedAt) / 1000)));
            button.setAttribute('aria-pressed', 'true');
            button.classList.add('is-recording');
            if (iconOnly) {
                button.innerHTML = '<i class="fa-solid fa-stop"></i>';
                button.setAttribute('aria-label', `${t('Stop recording')} ${String(Math.floor(seconds / 60)).padStart(2, '0')}:${String(seconds % 60).padStart(2, '0')}`);
            } else {
                button.textContent = `${t('Stop recording')} ${String(Math.floor(seconds / 60)).padStart(2, '0')}:${String(seconds % 60).padStart(2, '0')}`;
            }
        }

        function finishTracks() {
            for (const track of stream?.getTracks?.() || []) track.stop();
            stream = null;
        }

        async function stop() {
            if (!recorder) return;
            const current = recorder;
            recorder = null;
            clearTimer();
            try {
                current.stop();
            } catch (_) {
                finishTracks();
            }
        }

        async function start() {
            if (!available || recorder) return;
            try {
                stream = await navigator.mediaDevices.getUserMedia({ audio: true });
                chunks = [];
                const mimeType = preferredMimeType();
                recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
                const activeRecorder = recorder;
                recorder.addEventListener('dataavailable', event => {
                    if (event.data?.size) chunks.push(event.data);
                });
                recorder.addEventListener('stop', async () => {
                    const type = activeRecorder?.mimeType || mimeType || 'audio/webm';
                    const blob = new Blob(chunks, { type });
                    chunks = [];
                    finishTracks();
                    updateLabel();
                    if (!blob.size) {
                        setStatus(t('The recording is empty.'));
                        return;
                    }
                    try {
                        setStatus(t('Transcribing audio…'));
                        const result = await options.transcribe(blob, {
                            filename: `voice-${Date.now()}.${type.includes('mp4') ? 'm4a' : 'webm'}`,
                            language: typeof options.getLanguage === 'function' ? options.getLanguage() : ''
                        });
                        const text = typeof result === 'string' ? result : result?.text;
                        if (!String(text || '').trim()) throw new Error('speech_empty');
                        options.onText?.(String(text).trim(), result);
                        setStatus(t('Voice input added.'));
                    } catch (error) {
                        setStatus(options.errorText?.(error) || t('Voice input failed. Check the speech model.'));
                    }
                }, { once: true });
                recorder.start();
                startedAt = Date.now();
                timer = window.setInterval(() => {
                    updateLabel();
                    if (Date.now() - startedAt >= maxSeconds * 1000) void stop();
                }, 250);
                updateLabel();
                setStatus(t('Recording… Speak now.'));
            } catch (error) {
                finishTracks();
                recorder = null;
                clearTimer();
                updateLabel();
                setStatus(options.errorText?.(error) ||
                    (error?.name === 'NotFoundError'
                        ? t('No microphone was found. Connect a microphone and try again.')
                        : t('Microphone permission was denied.')));
            }
        }

        button.addEventListener('click', () => {
            if (recorder) void stop();
            else void start();
        });

        return {
            available,
            start,
            stop,
            isRecording: () => !!recorder
        };
    }

    window.SimpAISpeechInput = Object.assign({}, window.SimpAISpeechInput || {}, { bind });
})();
