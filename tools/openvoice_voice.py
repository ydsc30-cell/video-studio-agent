"""Run the local OpenVoice V2 tone converter with the project's FFmpeg."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import wave
from pathlib import Path

from common import ROOT, ffmpeg_path

LOCAL = ROOT / ".voice-local"
OPENVOICE = Path(os.environ.get("SHORT_VIDEO_OPENVOICE_DIR") or LOCAL / "openvoice").resolve()
PROFILE = OPENVOICE / "profiles/my-voice.pt"
VOICE_ID = "openvoice:my-voice"


def _converter():
    sys.path[:0] = [str(OPENVOICE / "engine"), str(OPENVOICE / "runtime")]
    import numpy as np
    import torch
    from openvoice.models import SynthesizerTrn

    torch.set_num_threads(4)
    torch.manual_seed(21)
    converter = OPENVOICE / "converter"
    config = json.loads((converter / "config.json").read_text(encoding="utf-8"))
    data = config["data"]
    rate, fft, hop, window = (data[k] for k in ("sampling_rate", "filter_length", "hop_length", "win_length"))
    model = SynthesizerTrn(0, fft // 2 + 1, n_speakers=data["n_speakers"], **config["model"]).eval()
    state = torch.load(converter / "checkpoint.pth", map_location="cpu", weights_only=True)
    model.load_state_dict(state["model"])

    def spectrum(path):
        audio = subprocess.check_output([ffmpeg_path(), "-v", "error", "-nostdin", "-i", str(path),
                                         "-ac", "1", "-ar", str(rate), "-f", "f32le", "pipe:1"])
        signal = torch.from_numpy(np.frombuffer(audio, dtype="<f4").copy()).unsqueeze(0)
        # Same reflect padding and magnitude calculation used by OpenVoice's converter.
        pad = (fft - hop) // 2
        signal = torch.nn.functional.pad(signal.unsqueeze(1), (pad, pad), mode="reflect").squeeze(1)
        spec = torch.stft(signal, fft, hop_length=hop, win_length=window, window=torch.hann_window(window),
                          center=False, return_complex=True)
        return torch.sqrt(spec.abs().square() + 1e-6), len(audio) // 4

    return torch, np, model, rate, spectrum


def _target_embedding(torch, model, spectrum, references):
    if not references:
        raise ValueError("请提供至少一段目标音色参考。")
    embeddings = []
    for path in references:
        target, _ = spectrum(path)
        embeddings.append(model.ref_enc(target.transpose(1, 2)).unsqueeze(-1))
    return torch.stack(embeddings).mean(dim=0)


def save_profile(references, profile=PROFILE):
    torch, _, model, _, spectrum = _converter()
    profile = Path(profile)
    profile.parent.mkdir(parents=True, exist_ok=True)
    with torch.inference_mode():
        embedding = _target_embedding(torch, model, spectrum, references)
    if not torch.isfinite(embedding).all():
        raise ValueError("音色特征无效。")
    torch.save(embedding, profile)


def convert(source, reference, output, *, profile=None):
    torch, np, model, rate, spectrum = _converter()
    with torch.inference_mode():
        base, count = spectrum(source)
        if profile is not None:
            target_se = torch.load(profile, map_location="cpu", weights_only=True)
        else:
            references = [reference] if isinstance(reference, (str, Path)) else list(reference or [])
            target_se = _target_embedding(torch, model, spectrum, references)
        base_se = model.ref_enc(base.transpose(1, 2)).unsqueeze(-1)
        if target_se.shape != base_se.shape or not torch.isfinite(target_se).all():
            raise ValueError("目标音色配置无效。")
        audio = model.voice_conversion(base, torch.tensor([base.size(-1)]),
                                       sid_src=base_se, sid_tgt=target_se, tau=.3)[0][0, 0].numpy()
    # The converter emits a whole number of frames; preserve source cue timing.
    audio = np.pad(audio[:count], (0, max(0, count - len(audio))))
    pcm = np.rint(np.clip(audio, -1, 1) * 32767).astype("<i2")
    with wave.open(str(output), "wb") as file:
        file.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        file.writeframes(pcm.tobytes())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--reference", type=Path, action="append")
    target.add_argument("--profile", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    convert(args.source, args.reference, args.output, profile=args.profile)
