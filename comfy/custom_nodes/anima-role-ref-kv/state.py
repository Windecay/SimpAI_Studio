"""Runtime state of one Anima Role Ref KV patch.

Everything that has to happen *while sampling* lives here: the text context of each
CFG branch, the reference keys/values (computed once, reused by every step), and the
sigma conversion. Pure torch, no ComfyUI imports, so it can be tested offline.

The reference stream uses the positive prompt context, or the empty-prompt context
stored in v3.1 adapters. Cached keys/values belong to the current sample, target
size, device and attention backend.
"""
import logging

import torch
from .native import inference_dtype


LOG = logging.getLogger("Anima Role Ref KV")


class RefState:
    def __init__(self, model, net, weights, ref_latent, texts, inject="cond only", strength=1.0,
                 sigma_mode="auto", *, pose_latent=None, empty_context=None):
        """``texts`` is {"cond": (emb, ids, weights), "uncond": (...)} of raw, unprocessed
        text embeds: ComfyUI's own preprocessing of them happens here, on the device that
        is actually sampling, because a node may run before the model is loaded.
        ``empty_context`` (v3.1 adapters) is the processed empty-prompt context both reference
        streams read instead of the prompt."""
        self.weights = weights
        self.ref_latent = ref_latent
        self.pose_latent = pose_latent
        self.empty_context = empty_context
        self.texts = texts
        self.inject = inject
        self.strength = strength
        self.sigma_mode = sigma_mode
        self.model_sampling = getattr(model, "model_sampling", None)
        self.sampler = None          # set by sample_wrapper(); gives the live sampler
        self.sigmas = None           # the sampler's own schedule, for the log
        self._logged = 0
        self._logged_hw = 0
        self.dtype = inference_dtype(net)
        self.device = None
        self.engine = None
        self._ctx = {}
        self._kv = {}

    # -- device ---------------------------------------------------------
    def engine_for(self, net, device):
        device = torch.device(device)
        if self.engine is None:
            from .native import NativeEngine
            self.engine = NativeEngine(net, self.weights, self.strength, device=device)
        else:
            self.engine.to(device)
        self.device = device
        return self.engine

    # -- sigma ----------------------------------------------------------
    def sampling(self):
        """The ``model_sampling`` that is actually driving this run.

        A ``ModelSampling*`` node patches the model object, so the one captured when the
        node was built can be stale; prefer the live one on the sampler (``inner_model``
        is filled in by ``outer_sample`` before any model call).
        """
        sampler = self.sampler
        model = getattr(sampler, "inner_model", None)
        if model is None:
            model = getattr(getattr(sampler, "model_patcher", None), "model", None)
        live = getattr(model, "model_sampling", None)
        return live if live is not None else self.model_sampling

    def sigma(self, timesteps):
        """The timestep the diffusion model receives -> the flow sigma the engine wants.

        ``BaseModel._apply_model`` does ``t = model_sampling.timestep(sigma)`` and nothing
        else, and ``timestep()`` is just ``sigma * multiplier`` (Anima is ``ModelType.FLOW``
        -> ``ModelSamplingDiscreteFlow``). So the inverse is ``t / multiplier``.

        ``model_sampling.sigma(t)`` is NOT that inverse: it is ``time_snr_shift(shift, ...)``,
        i.e. it applies the schedule shift a second time to a sigma that already carries it.
        With ``shift`` > 1 every step then sees a too-large sigma (mid schedule 0.4 -> 0.67),
        the engine predicts far too much velocity and the latent turns into noise.
        """
        t = timesteps if torch.is_tensor(timesteps) else torch.tensor([float(timesteps)])
        t = t.reshape(-1)
        sampling = self.sampling()
        if self.sigma_mode == "model_sampling" and sampling is not None:
            out = sampling.sigma(t)
        elif self.sigma_mode == "timestep":
            out = t / 1000.
        else:
            multiplier = getattr(sampling, "multiplier", None) or 1000.
            out = t / multiplier
        self._log_sigma(t, out, sampling)
        return out.reshape(-1)

    def _log_sigma(self, t, sigma, sampling):
        """Print the first few conversions: the cheapest way to see a wrong sigma."""
        if self._logged >= 4:
            return
        self._logged += 1
        schedule = ""
        if self.sigmas is not None:
            s = self.sigmas.reshape(-1).float()
            head = ", ".join(f"{float(v):.4f}" for v in s[:4])
            schedule = f" | sampler sigmas=[{head} ... {float(s[-1]):.4f}] n={s.numel()}"
        LOG.info("[Anima Role Ref KV] mode=%s shift=%s multiplier=%s t=%s -> sigma=%s%s",
                 self.sigma_mode,
                 getattr(sampling, "shift", None),
                 getattr(sampling, "multiplier", None),
                 ", ".join(f"{float(v):.4f}" for v in t[:4]),
                 ", ".join(f"{float(v):.4f}" for v in sigma[:4]),
                 schedule)

    # -- CFG branch -----------------------------------------------------
    @staticmethod
    def branch(transformer_options):
        """0 for the conditional branch, 1 for the unconditional one."""
        flags = transformer_options.get("cond_or_uncond")
        return 0 if flags is None or 0 in list(flags) else 1

    def use_ref(self, flag):
        """Should sample ``flag`` (0 = conditional, 1 = unconditional) get the reference?"""
        if self.inject == "none":
            return False
        if self.inject == "both":
            return True
        return flag == 0

    # -- cached tensors -------------------------------------------------
    def context(self, net, which):
        if which not in self.texts:
            which = "cond" if "cond" in self.texts else "uncond"
        if which not in self.texts:
            raise ValueError("Anima Role Ref KV: no text context on the model call and no "
                             "positive CONDITIONING wired into the node")
        key = (which, self.device)
        if key not in self._ctx:
            emb, ids, weights = self.texts[which]
            dtype = self.dtype if self.dtype in (torch.bfloat16, torch.float32) else torch.float32
            self._ctx[key] = net.preprocess_text_embeds(
                emb.to(self.device, dtype),
                None if ids is None else ids.unsqueeze(0).to(self.device),
                None if weights is None else weights.unsqueeze(0).unsqueeze(-1).to(self.device, dtype))
        return self._ctx[key]

    def sample_contexts(self, net, context, ids, weights):
        """Preprocess the incoming (per sample) text embeds exactly like ``Anima.forward``.

        Preferring these over the node's own CONDITIONING keeps every upstream text patch
        alive (negpip and friends sit above this wrapper) and makes cfg > 1 correct, where
        ComfyUI batches the conditional and unconditional branch into one call.
        """
        if context is None:
            return None
        dtype = self.dtype if self.dtype in (torch.bfloat16, torch.float32) else torch.float32
        n = context.shape[0]
        out = []
        for i in range(n):
            ids_i = None if ids is None else (ids[i:i + 1] if ids.shape[0] == n else ids[:1])
            w_i = None if weights is None else (weights[i:i + 1] if weights.shape[0] == n else weights[:1])
            out.append(net.preprocess_text_embeds(
                context[i:i + 1].to(self.device, dtype),
                None if ids_i is None else ids_i.to(self.device),
                None if w_i is None else w_i.to(self.device, dtype)))
        return out

    def kv(self, net, target_hw, ctx=None, *, transformer_options=None):
        key = (target_hw, self.device)
        backend = (transformer_options or {}).get("optimized_attention_override")
        if key not in self._kv or self._kv[key][0] is not backend:
            # ~0.5 GB of keys/values per reference at 768x768, invisible to ComfyUI's
            # memory manager: keep only the current size and attention backend.
            self._kv.clear()
            with torch.no_grad():
                pose = self.pose_latent.to(self.device, self.dtype) if self.pose_latent is not None else None
                role = self.ref_latent.to(self.device, self.dtype) if self.ref_latent is not None else None
                empty = (self.empty_context.to(self.device, self.dtype)
                         if self.empty_context is not None else None)
                refs = self.engine.references(
                    role, pose,
                    self.context(net, "cond") if ctx is None and empty is None else ctx, target_hw,
                    empty=empty, transformer_options=transformer_options)
                self._kv[key] = (backend, refs)
        return self._kv[key][1]

    def clear(self):
        self._kv.clear()
        self._ctx.clear()

    def sample_wrapper(self):
        """WrappersMP.OUTER_SAMPLE wrapper: borrow the sampler, drop the cache afterwards.

        ``outer_sample(noise, latent_image, sampler, sigmas, ...)``: the sampler gives us
        the live ``model_sampling`` (see ``sampling()``) and its real sigma table, which is
        what the log compares against.
        """
        def wrapper(executor, *args, **kwargs):
            self.sampler = executor.class_obj
            self.sigmas = args[3] if len(args) > 3 else kwargs.get("sigmas")
            self._logged = 0
            self._logged_hw = 0
            try:
                return executor(*args, **kwargs)
            finally:
                self._kv.clear()
                self.sampler = None
                self.sigmas = None
        return wrapper


def make_wrapper(state):
    """WrappersMP.DIFFUSION_MODEL wrapper: run the engine instead of the stock forward.

    The stock Anima forward is not patched at all, so the math stays byte for byte the
    one the original sampler node used; only the sampling loop is now ComfyUI's.

    The text context is taken from the call itself (the same raw embeds ``Anima.forward``
    would preprocess) and each sample is run separately: ComfyUI batches the conditional
    and unconditional branch into one call for cfg > 1, and only the conditional one may
    see the reference keys/values.
    """

    def wrapper(executor, x, timesteps, context=None, fps=None, padding_mask=None, **kwargs):
        net = executor.class_obj
        options = kwargs.get("transformer_options") or {}
        engine = state.engine_for(net, x.device)

        five_d = x.ndim == 4
        if five_d:
            x = x.unsqueeze(2)                      # (B,16,H,W) -> (B,16,1,H,W)

        sigma = state.sigma(timesteps)
        flags = list(options.get("cond_or_uncond") or [])
        contexts = state.sample_contexts(net, context, kwargs.get("t5xxl_ids"),
                                         kwargs.get("t5xxl_weights"))
        if contexts is None:                       # no context on the call: use the node's
            contexts = [state.context(net, "cond" if not flags or flags[i] == 0 else "uncond")
                        for i in range(x.shape[0])]

        # Reference RoPE positions are in latent units, not pixels: the original sampler
        # passed (height // 8, width // 8), i.e. exactly x.shape[-2:]. Scaling by 8 here
        # puts the reference tokens ~8x too far away, which shows up as a messy layout.
        target_hw = (x.shape[-2], x.shape[-1])
        ref_i = flags.index(0) if 0 in flags else 0       # the reference cache follows cond
        if state._logged_hw < 2:
            state._logged_hw += 1
            LOG.info("[Anima Role Ref KV] target_hw=%s latent=%s flags=%s", target_hw,
                     tuple(x.shape[-3:]), flags)

        outs = []
        with torch.autocast(x.device.type, dtype=torch.bfloat16,
                            enabled=state.dtype == torch.bfloat16):
            for i in range(x.shape[0]):
                flag = flags[i] if i < len(flags) else 0
                cache = (state.kv(net, target_hw, contexts[ref_i], transformer_options=options)
                         if state.use_ref(flag) else None)
                s = sigma[i:i + 1] if sigma.numel() == x.shape[0] else sigma
                outs.append(engine.velocity(x[i:i + 1].to(state.dtype), s, contexts[i], cache,
                                            transformer_options=options))
        out = torch.cat(outs) if len(outs) > 1 else outs[0]
        return out.squeeze(2) if five_d else out

    return wrapper
