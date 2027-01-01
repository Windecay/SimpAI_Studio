"""Native ComfyUI SAMPLER & SIGMAS bridge for CFG-free joint video + audio MAGI-2 denoising.

Never imported at extension load time so ``torch`` / ``comfy.samplers`` stay lazy.
"""

from __future__ import annotations

import math
from typing import Callable

import torch
from torch import Tensor

MAGI2_SAMPLERS = [
    "unipc2_bh2_logsnr",
    "unipc2_bh2_shifted",
    "euler",
    "euler_ancestral",
    "heun",
    "heunpp2",
    "dpm_2",
    "dpmpp_2s_ancestral",
    "dpmpp_2m",
    "dpmpp_2m_sde",
    "dpmpp_3m_sde",
    "res_multistep",
    "res_multistep_ancestral",
    "uni_pc",
    "uni_pc_bh2",
    "deis",
    "ipndm",
    "er_sde",
    "sa_solver",
    "lcm",
]

MAGI2_SCHEDULERS = [
    "magi2_shifted",
    "simple",
    "normal",
    "sgm_uniform",
    "beta",
    "karras",
    "exponential",
    "ddim_uniform",
    "linear_quadratic",
]


def _shift_scalar(u: float, shift: float) -> float:
    return (shift * u) / max(1e-8, 1.0 + (shift - 1.0) * u)


def _unshift_scalar(sigma_v: float, shift: float) -> float:
    s = max(0.0, min(1.0, float(sigma_v)))
    denom = shift - (shift - 1.0) * s
    return max(0.0, min(1.0, s / max(1e-8, denom)))


def coupled_audio_sigma(sigma_v: float, video_shift: float, audio_shift: float) -> tuple[float, float]:
    """Map a video flow sigma to its coupled audio sigma and exact derivative ``dsigma_a / dsigma_v``."""
    u = _unshift_scalar(sigma_v, video_shift)
    sigma_a = _shift_scalar(u, audio_shift)
    denom_v = video_shift - (video_shift - 1.0) * max(0.0, min(1.0, float(sigma_v)))
    denom_a = 1.0 + (audio_shift - 1.0) * u
    ratio = (audio_shift * video_shift) / max(1e-8, (denom_v * denom_a) ** 2)
    return sigma_a, ratio


def _shift_tensor(t: Tensor, shift: float) -> Tensor:
    return (shift * t) / (1.0 + (shift - 1.0) * t)


def build_video_sigmas(
    steps: int,
    scheduler: str = "magi2_shifted",
    video_shift: float = 7.0,
    sigmas_override: Tensor | None = None,
) -> Tensor:
    """Build 1D float32 CPU sigma schedule in ``[1.0 .. 0.0]`` using ComfyUI schedulers or override."""
    if sigmas_override is not None:
        s = torch.as_tensor(sigmas_override, dtype=torch.float32, device="cpu").flatten()
        if s.numel() < 2:
            raise ValueError(f"SIGMAS override must have at least 2 entries (got {s.numel()}).")
        s_max = float(s.max().item())
        if s_max > 1.01:
            s = s / s_max
        return s.clamp(0.0, 1.0).contiguous()

    n = max(1, int(steps))
    if scheduler == "magi2_shifted":
        return _shift_tensor(torch.linspace(1.0, 0.0, n + 1, dtype=torch.float32), float(video_shift))

    # Try ComfyUI native scheduler calculation first
    try:
        import comfy.model_sampling as cms  # type: ignore
        import comfy.samplers as cs  # type: ignore

        class _FlowSampling(cms.ModelSamplingDiscreteFlow, cms.CONST):
            pass

        ms = _FlowSampling()
        ms.set_parameters(shift=float(video_shift), multiplier=1000.0)
        sigmas = cs.calculate_sigmas(ms, scheduler, n).to(dtype=torch.float32, device="cpu")
        if sigmas.numel() >= 2:
            s_max = float(sigmas.max().item())
            if s_max > 1.01:
                sigmas = sigmas / s_max
            return sigmas.clamp(0.0, 1.0).contiguous()
    except Exception:
        pass

    # Pure-PyTorch standalone fallbacks for CLI / test usage outside ComfyUI
    u = torch.linspace(1.0, 0.0, n + 1, dtype=torch.float32)
    if scheduler in ("simple", "normal", "sgm_uniform", "ddim_uniform"):
        return _shift_tensor(u, float(video_shift))
    if scheduler == "beta":
        # Smooth beta(0.6, 0.6) CDF-like warping fallback
        s = torch.sin(u * (math.pi / 2.0)).pow(2)
        return _shift_tensor(s, float(video_shift))
    if scheduler == "karras":
        rho = 7.0
        s_max, s_min = 1.0, 0.02
        ramp = torch.linspace(0.0, 1.0, n, dtype=torch.float32)
        vals = (s_max ** (1.0 / rho) + ramp * (s_min ** (1.0 / rho) - s_max ** (1.0 / rho))) ** rho
        return torch.cat([vals, torch.zeros(1, dtype=torch.float32)])
    if scheduler == "exponential":
        vals = torch.exp(torch.linspace(0.0, math.log(0.02), n, dtype=torch.float32))
        return torch.cat([vals, torch.zeros(1, dtype=torch.float32)])
    if scheduler == "linear_quadratic":
        lin = torch.linspace(1.0, 0.5, n // 2 + 1, dtype=torch.float32)[:-1]
        quad = 0.5 * torch.linspace(1.0, 0.0, n - lin.numel() + 1, dtype=torch.float32).pow(2)
        return torch.cat([lin, quad])
    return _shift_tensor(u, float(video_shift))


class _Magi2ConstFlowSampling:
    """Minimal ComfyUI-compatible CONST flow-matching ``model_sampling`` adapter."""

    def __init__(self) -> None:
        self.sigma_min = torch.tensor(0.0, dtype=torch.float32)
        self.sigma_max = torch.tensor(1.0, dtype=torch.float32)
        self.sigma_data = 1.0

    def noise_scaling(self, sigma: Tensor, noise: Tensor, latent_image: Tensor, max_denoise: bool = False) -> Tensor:
        if max_denoise:
            return noise
        s = sigma.reshape(sigma.shape[:1] + (1,) * (noise.ndim - 1)).to(noise.dtype)
        return s * noise + (1.0 - s) * latent_image

    def inverse_noise_scaling(self, sigma: Tensor, latent: Tensor) -> Tensor:
        return latent

    def calculate_denoised(self, sigma: Tensor, model_output: Tensor, model_input: Tensor) -> Tensor:
        s = sigma.reshape(sigma.shape[:1] + (1,) * (model_input.ndim - 1)).to(model_input.dtype)
        return model_input - s * model_output

    def percent_to_sigma(self, percent: float) -> float:
        return max(0.0, min(1.0, 1.0 - float(percent)))


class _DummyPatcherModel:
    __name__ = "Magi2TransformerW4A8"


class _DummyPatcher:
    def __init__(self, model_sampling: _Magi2ConstFlowSampling) -> None:
        self.model = _DummyPatcherModel()
        self._model_sampling = model_sampling

    def get_model_object(self, name: str):
        if name == "model_sampling":
            return self._model_sampling
        return getattr(self.model, name, None)


class _Magi2InnerModel:
    def __init__(self) -> None:
        self.model_sampling = _Magi2ConstFlowSampling()


class _Magi2ModelWrap:
    """Exposes MAGI-2 joint video+audio velocity prediction as a ComfyUI ``model_wrap`` returning ``x0``."""

    def __init__(
        self,
        eval_velocity_fn: Callable[[list[Tensor], float, list[Tensor], float], tuple[list[Tensor], list[Tensor]]],
        vid_shape: tuple[int, ...],
        aud_shape: tuple[int, ...],
        sigmas_cpu: Tensor,
        video_shift: float,
        audio_shift: float,
        first_frame: Tensor | None,
        guide_audio: Tensor | None = None,
        film_cb: Callable | None = None,
    ) -> None:
        self.eval_velocity_fn = eval_velocity_fn
        self.vid_shape = vid_shape
        self.aud_shape = aud_shape
        self.n_vid = math.prod(vid_shape)
        self.n_aud = math.prod(aud_shape)
        self.sigmas_cpu = sigmas_cpu
        self.audio_sigmas_cpu = torch.tensor(
            [_shift_scalar(_unshift_scalar(float(s), video_shift), audio_shift) for s in sigmas_cpu],
            dtype=torch.float32,
        )
        self.video_shift = float(video_shift)
        self.audio_shift = float(audio_shift)
        self.first_frame = first_frame
        self.guide_audio = guide_audio
        self.film_cb = film_cb
        self._films = 0
        self.inner_model = _Magi2InnerModel()
        self.model_patcher = _DummyPatcher(self.inner_model.model_sampling)
        self.cfg = 1.0

    def _audio_params(self, sigma_v: float) -> tuple[float, float]:
        # Prefer exact discrete secant ratio when sigma_v matches a schedule knot (exact Euler parity!)
        diffs = (self.sigmas_cpu[:-1] - sigma_v).abs()
        if diffs.numel() > 0:
            idx = int(diffs.argmin().item())
            if float(diffs[idx].item()) < 1e-5:
                dv = float(self.sigmas_cpu[idx] - self.sigmas_cpu[idx + 1])
                da = float(self.audio_sigmas_cpu[idx] - self.audio_sigmas_cpu[idx + 1])
                if dv > 1e-8:
                    return float(self.audio_sigmas_cpu[idx]), da / dv
        return coupled_audio_sigma(sigma_v, self.video_shift, self.audio_shift)

    def __call__(self, x_packed: Tensor, sigma: Tensor, **extra_args) -> Tensor:
        sigma_v = float(sigma.flatten()[0].item())
        sigma_a, audio_ratio = self._audio_params(sigma_v)
        B = x_packed.shape[0]
        flat = x_packed.reshape(B, -1)
        videos: list[Tensor] = []
        audios: list[Tensor] = []
        for b in range(B):
            vb = flat[b, : self.n_vid].reshape(self.vid_shape).float()
            ab = flat[b, self.n_vid : self.n_vid + self.n_aud].reshape(self.aud_shape).float()
            if self.first_frame is not None:
                vb = torch.cat([self.first_frame.to(vb), vb[:, 1:]], dim=1)
            if self.guide_audio is not None:
                ab = torch.cat([self.guide_audio.to(ab), ab[self.guide_audio.shape[0] :]], dim=0)
            videos.append(vb)
            audios.append(ab)

        v_vels, a_vels = self.eval_velocity_fn(videos, sigma_v, audios, sigma_a)

        out = torch.empty_like(flat)
        for b in range(B):
            dv = videos[b] - sigma_v * v_vels[b].float()
            if self.first_frame is not None:
                # Hold clean opening frame at x0 so k-diffusion updates never drift frame 0
                dv = torch.cat([self.first_frame.to(dv), dv[:, 1:]], dim=1)
            da = audios[b] - sigma_v * (a_vels[b].float() * audio_ratio)
            if self.guide_audio is not None:
                da = torch.cat([self.guide_audio.to(da), da[self.guide_audio.shape[0] :]], dim=0)
            if b == 0 and self.film_cb is not None:
                self._films += 1
                self.film_cb(self._films, dv)
            out[b, : self.n_vid] = dv.reshape(-1)
            out[b, self.n_vid : self.n_vid + self.n_aud] = da.reshape(-1)
        return out.reshape(x_packed.shape).to(x_packed.dtype)


def _standalone_sample(model_wrap: _Magi2ModelWrap, x: Tensor, sigmas: Tensor, sampler_name: str, seed: int) -> Tensor:
    """Pure-PyTorch fallback when ComfyUI's ``comfy.samplers`` is not importable."""
    gen = torch.Generator("cpu").manual_seed(int(seed))
    s_old = None
    d_old = None
    for i in range(len(sigmas) - 1):
        sigma = sigmas[i]
        sigma_next = sigmas[i + 1]
        sv = float(sigma.item())
        sn = float(sigma_next.item())
        dt = sn - sv
        denoised = model_wrap(x, sigma.expand(x.shape[0]))
        d = (x - denoised) / max(1e-8, sv)
        if sampler_name == "heun" and sn > 0.0:
            x_euler = x + d * dt
            denoised_2 = model_wrap(x_euler, sigma_next.expand(x.shape[0]))
            d_2 = (x_euler - denoised_2) / max(1e-8, sn)
            x = x + 0.5 * (d + d_2) * dt
        elif sampler_name == "dpmpp_2m" and s_old is not None and d_old is not None and sn > 0.0:
            t, t_next, t_old = -math.log(max(1e-8, sv)), -math.log(max(1e-8, sn)), -math.log(max(1e-8, s_old))
            h = t_next - t
            r = (t - t_old) / max(1e-8, h)
            x = (sn / sv) * x - math.expm1(-h) * ((1.0 + 1.0 / (2.0 * r)) * denoised - (1.0 / (2.0 * r)) * d_old)
        elif sampler_name == "euler_ancestral" and sn > 0.0:
            sigma_down = math.sqrt(max(0.0, sn**2 - (sn * 0.25) ** 2))
            sigma_up = math.sqrt(max(0.0, sn**2 - sigma_down**2))
            x = x + d * (sigma_down - sv) + torch.randn(x.shape, generator=gen).to(x) * sigma_up
        else:
            x = x + d * dt
        s_old = sv
        d_old = denoised
    return x


def _lcm(velocity, videos, audios, sigmas: Tensor, video_shift: float, audio_shift: float, first_frame, guide_audio, film_cb, seed: int):
    """LCM: after every step jump to the finished picture and sound, then add new noise for the next step.

    The LCM of ComfyUI has one noise level. MAGI-2 has two, because sound and video follow different schedules."""
    video_s = [float(s) for s in sigmas]
    audio_s = [_shift_scalar(_unshift_scalar(s, video_shift), audio_shift) for s in video_s]
    draws = [torch.Generator("cpu").manual_seed(int(seed) + b + 1_000_003) for b in range(len(videos))]

    def hold(x: Tensor, clean: Tensor | None, dim: int) -> Tensor:
        if clean is None:
            return x
        n = clean.shape[dim]
        return torch.cat([clean.to(x), x.narrow(dim, n, x.shape[dim] - n)], dim=dim)

    def noisy(x: Tensor, sigma: float, draw: torch.Generator) -> Tensor:
        return (1.0 - sigma) * x + sigma * torch.randn(x.shape, generator=draw).to(x) if sigma > 0.0 else x

    videos = [hold(v.float(), first_frame, 1) for v in videos]
    audios = [hold(a.float(), guide_audio, 0) for a in audios]
    for i in range(len(video_s) - 1):
        dv, da = velocity(videos, video_s[i], audios, audio_s[i])
        clean_v = [hold(v - video_s[i] * d.float(), first_frame, 1) for v, d in zip(videos, dv)]
        clean_a = [hold(a - audio_s[i] * d.float(), guide_audio, 0) for a, d in zip(audios, da)]
        if film_cb is not None:
            film_cb(i + 1, clean_v[0])
        videos = [hold(noisy(x, video_s[i + 1], g), first_frame, 1) for x, g in zip(clean_v, draws)]
        audios = [hold(noisy(x, audio_s[i + 1], g), guide_audio, 0) for x, g in zip(clean_a, draws)]
    return videos, audios


def run_comfy_sampler(
    eval_velocity_fn: Callable[[list[Tensor], float, list[Tensor], float], tuple[list[Tensor], list[Tensor]]],
    videos: list[Tensor],
    audios: list[Tensor],
    sigmas: Tensor,
    video_shift: float,
    audio_shift: float,
    first_frame: Tensor | None,
    sampler_name: str,
    sampler_override,
    seed: int,
    device: torch.device,
    guide_audio: Tensor | None = None,
    film_cb: Callable | None = None,
) -> tuple[list[Tensor], list[Tensor]]:
    """Run any native ComfyUI SAMPLER (or pure-PyTorch fallback) on joint MAGI-2 video + audio latents."""
    chosen = getattr(getattr(sampler_override, "sampler_function", None), "__name__", "") if sampler_override is not None else sampler_name
    if chosen in ("lcm", "sample_lcm"):
        return _lcm(eval_velocity_fn, videos, audios, sigmas, video_shift, audio_shift, first_frame, guide_audio, film_cb, seed)
    B = len(videos)
    vid_shape = tuple(videos[0].shape)
    aud_shape = tuple(audios[0].shape)
    n_vid = math.prod(vid_shape)
    n_aud = math.prod(aud_shape)

    x_init = torch.empty(B, 1, 1, n_vid + n_aud, dtype=torch.float32, device=device)
    for b in range(B):
        vb = videos[b].float()
        if first_frame is not None:
            vb = torch.cat([first_frame.to(vb), vb[:, 1:]], dim=1)
        x_init[b, 0, 0, :n_vid] = vb.reshape(-1)
        x_init[b, 0, 0, n_vid:] = audios[b].float().reshape(-1)

    sigmas_cpu = sigmas.detach().to(device="cpu", dtype=torch.float32).flatten()
    model_wrap = _Magi2ModelWrap(
        eval_velocity_fn=eval_velocity_fn,
        vid_shape=vid_shape,
        aud_shape=aud_shape,
        sigmas_cpu=sigmas_cpu,
        video_shift=video_shift,
        audio_shift=audio_shift,
        first_frame=first_frame,
        guide_audio=guide_audio,
        film_cb=film_cb,
    )

    sampler_obj = sampler_override
    if sampler_obj is None:
        try:
            import comfy.samplers as cs  # type: ignore

            sampler_obj = cs.sampler_object(sampler_name)
        except Exception:
            sampler_obj = None

    if sampler_obj is not None:
        x_out = sampler_obj.sample(
            model_wrap,
            sigmas_cpu.to(device),
            extra_args={"seed": int(seed)},
            callback=None,
            noise=x_init,
            latent_image=torch.zeros_like(x_init),
            disable_pbar=True,
        )
    else:
        x_out = _standalone_sample(model_wrap, x_init, sigmas_cpu.to(device), sampler_name, seed)

    out_vids: list[Tensor] = []
    out_auds: list[Tensor] = []
    for b in range(B):
        vb = x_out[b, 0, 0, :n_vid].reshape(vid_shape).float()
        if first_frame is not None:
            vb = torch.cat([first_frame.to(vb), vb[:, 1:]], dim=1)
        out_vids.append(vb)
        ab = x_out[b, 0, 0, n_vid:].reshape(aud_shape).float()
        if guide_audio is not None:
            ab = torch.cat([guide_audio.to(ab), ab[guide_audio.shape[0] :]], dim=0)
        out_auds.append(ab)
    return out_vids, out_auds
