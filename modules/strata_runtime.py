"""Studio-owned Strata process. Only server-side catalog entries may select model files."""
import atexit
from contextlib import ExitStack, contextmanager
import importlib.util
import logging
import os
from pathlib import Path
import threading

from modules.model_path_utils import find_model_in_dirs, normalize_model_dirs
from modules import strata_shared


PREFIX = "strata:LLM:"
logger = logging.getLogger(__name__)
_lock = threading.RLock()
_client = _identity = None
_active_model = None
_usage = ExitStack()
_restart_required = False
_installing = False


def available():
    from tools.strata_install import PLATFORM
    if _restart_required or _installing or not PLATFORM:
        return False
    spec = importlib.util.find_spec("simpai_strata")
    if PLATFORM == "linux_x86_64":
        if not spec or not spec.origin:
            return False
        engine = Path(spec.origin).parent / "_runtime/engine"
        return all((engine / name).is_file() and os.access(engine / name, os.X_OK)
                   for name in ("strata", "qwen4/strata"))
    return spec is not None


def glimmer_available():
    """Older wheels still serve Qwen but do not contain the Glimmer executable."""
    spec = importlib.util.find_spec("simpai_strata")
    if not spec or not spec.origin:
        return False
    name = "strata-glimmer.exe" if os.name == "nt" else "strata-glimmer"
    engine = Path(spec.origin).parent / "_runtime" / "engine" / name
    return engine.is_file() and os.access(engine, os.X_OK)


def check_installable():
    """Fail early for another process; our idle client can close at commit time."""
    from tools.strata_install import InstallError, runtime_access

    if _restart_required:
        raise InstallError("restart_required")
    if _client is None:
        with runtime_access(writing=True):
            pass


@contextmanager
def maintenance():
    """Claim an idle Studio slot only for replacement, never while downloading."""
    from modules.gpu_task_lock import exclusive_task_lock
    from tools.strata_install import InstallError

    global _installing, _restart_required
    if not exclusive_task_lock.acquire(blocking=False):
        raise InstallError("runtime_busy")
    try:
        if not _lock.acquire(blocking=False):
            raise InstallError("runtime_busy")
        try:
            if _restart_required:
                raise InstallError("restart_required")
            _installing = True
            close()
            yield
            _restart_required = True
        finally:
            _installing = False
            _lock.release()
    finally:
        exclusive_task_lock.release()


def _resolve(roots, name):
    if not name:
        return None
    path = find_model_in_dirs(roots, name)
    if path and Path(path).is_file():
        resolved = Path(path).resolve()
        if any(resolved.is_relative_to(Path(root).resolve()) for root in normalize_model_dirs(roots)):
            return str(resolved)
    raise FileNotFoundError("Strata model component unavailable: " + name)


def close():
    global _client, _identity, _active_model
    with _lock:
        if _active_model and _active_model[1] is _client:
            _active_model = None
        if _client is not None:
            _client.close()
            _client = _identity = None
        _usage.close()


atexit.register(close)


def model_memory(version, action=None):
    """Only target the client last loaded by Studio, never a path supplied by the browser."""
    from modules.gpu_task_lock import exclusive_gpu_task, GpuTaskCancelled

    if not _lock.acquire(False):
        return "busy"
    try:
        if not _active_model or _active_model[0] != version:
            return "idle"
        client = _active_model[1]
        if action is None:
            if isinstance(client, strata_shared.SharedClient):
                return strata_shared.state(client.spec)
            return strata_shared.memory_state(client.status())
        with exclusive_gpu_task(on_wait=strata_shared.reject_wait):
            return strata_shared.change_memory(client, action)
    except GpuTaskCancelled:
        return "busy"
    finally:
        _lock.release()


def stream_events(client, payload, cancelled):
    from modules.custom_llm_api import CustomLLMRequestCancelled
    options = {k: v for k, v in payload.items() if k != "model"}
    options["stream_options"] = {"include_usage": True}
    events = client.chat(**options)
    try:
        for event in events:
            if cancelled():
                raise CustomLLMRequestCancelled("Stopped.")
            yield event
        yield {"_done": True}
    finally:
        events.close()


def image_url(image, max_side=0):
    import base64
    import io
    import numpy as np
    from PIL import Image, ImageOps
    if not isinstance(image, Image.Image):
        image = Image.fromarray(np.asarray(image).astype(np.uint8, copy=False))
    image = ImageOps.exif_transpose(image).convert("RGB")
    if max_side:
        image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    output = io.BytesIO()
    image.save(output, "WEBP", quality=86)
    return "data:image/webp;base64," + base64.b64encode(output.getvalue()).decode("ascii")


def release_gpu(request_id=None):
    """Called inside Studio's GPU slot, before handing the device to another backend."""
    if strata_shared.enabled():
        return strata_shared.release_gpu(request_id)
    with _lock:
        if _client is None:
            return
        try:
            state = _client.status()
            if not state.get("loaded") or (state.get("gpu_sleep") or {}).get("state") == "asleep":
                return
            if (state.get("gpu_sleep") or {}).get("supported"):
                try:
                    if _client.sleep()["gpu_sleep"]["state"] == "asleep":
                        return
                except Exception:
                    logger.warning("Strata sleep failed; unloading the model.", exc_info=True)
            if _client.unload().get("loaded") is not False:
                close()
        except Exception:
            logger.warning("Stopping the owned Strata service after release failure.", exc_info=True)
            close()


@contextmanager
def session(config, roots, *, n_ctx, mtp=None, dflash=None, keep=True, cancelled=None, control_vector=None):
    """Caller holds exclusive_gpu_task. No service credentials enter browser parameters."""
    global _client, _identity, _active_model
    from enhanced.llamacpp_vlm import llamacpp_vlm
    from modules import strata_vectors
    from modules.standalone_inference import create_client
    from tools.strata_install import runtime_access

    def check():
        if cancelled and cancelled():
            from modules.gpu_task_lock import GpuTaskCancelled
            raise GpuTaskCancelled("Stopped by user.")

    with _lock:
        check()
        if _restart_required or _installing:
            raise RuntimeError("Restart Studio after installing Strata.")
        model = _resolve(roots, config["model_file"])
        projector = _resolve(roots, config.get("mmproj_file"))
        ple = _resolve(roots, config.get("ple_file"))
        selected_shard2 = _resolve(roots, config.get("strata_shard2_file"))
        family = config.get("strata_family")
        glimmer = family in ("Muse-Glimmer", "Muse Glimmer")
        if glimmer:
            draft = _resolve(roots, config.get("dflash_file")) if dflash else None
            policy = "dflash2" if draft else "off"
        else:
            draft = _resolve(roots, config.get("mtp_file")) if mtp and family == "Qwen4" else None
            policy = "auto" if mtp is None else "mtp" if mtp else "off"
        vector = strata_vectors.available(model, control_vector)
        enabled = bool(control_vector)
        spec = dict(model_path=model, projector=projector, shard2=selected_shard2,
                    ple_gguf=ple, mtp=None if glimmer else draft,
                    drafting=policy, context_size=n_ctx, glimmer=glimmer)
        if glimmer:
            spec["dflash2"] = draft
        if vector:
            spec["vector"] = vector
        files = tuple((p, os.stat(p).st_mtime_ns, os.stat(p).st_size)
                      for p in (model, projector, selected_shard2, ple, draft, *(_resolve(roots, name)
                                for name in config.get("strata_shards", ()))) if p)
        identity = files, n_ctx, policy, vector
        if strata_shared.enabled():
            llamacpp_vlm.free_model()
            shared = strata_shared.SharedClient(spec)
            status = shared.load()
            try:
                check()
                _active_model = (PREFIX + config["model_file"], shared)
                yield strata_vectors.RequestClient(shared, enabled) if vector else shared, status
            finally:
                if not keep:
                    shared.close()
                    _active_model = None
            return
        if _identity != identity:
            close()
            llamacpp_vlm.free_model()
            _usage.enter_context(runtime_access())
            try:
                _client = create_client(spec)
            except BaseException:
                _usage.close()
                raise
            _identity = identity
        try:
            status = _client.load()
            check()
            if not status.get("loaded"):
                raise RuntimeError("Strata did not load the selected model.")
            _active_model = (PREFIX + config["model_file"], _client)
            yield strata_vectors.RequestClient(_client, enabled) if vector else _client, status
        except BaseException:
            close()
            raise
        finally:
            if not keep:
                close()
