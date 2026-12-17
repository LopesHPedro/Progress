#!/usr/bin/env python3
"""Gera os arquivos WAV com voz neural natural e acorde suave para os alertas do Progress."""

from __future__ import annotations

import argparse
import math
import shutil
import struct
import subprocess
import tempfile
import wave
from pathlib import Path

SAMPLE_RATE = 44100
DEFAULT_VOICE = "en-US-BrianNeural"


def _write_chime_wav(path: Path, freqs: tuple[float, ...]) -> None:
    """Sintetiza um acorde polifônico suave e sem cliques com cauda natural."""
    step_sec = 0.11
    ring_sec = 0.46
    tail_pad_sec = 0.06
    total_sec = (len(freqs) - 1) * step_sec + ring_sec + tail_pad_sec
    total_frames = int(SAMPLE_RATE * total_sec)
    mix = [0.0] * total_frames

    for idx, freq in enumerate(freqs):
        start_idx = int(idx * step_sec * SAMPLE_RATE)
        ring_frames = int(ring_sec * SAMPLE_RATE)
        for i in range(ring_frames):
            pos = start_idx + i
            if pos >= total_frames:
                break
            t = i / SAMPLE_RATE
            attack = min(1.0, t / 0.018)
            decay = math.exp(-t * 8.5)
            # Pequeno fade-out nos últimos 20ms da nota
            tail_fade = min(1.0, (ring_sec - t) / 0.020)
            env = attack * decay * tail_fade
            # Fundamental + leve chorus (+0.3%) + 2ª harmônica bem suave
            s1 = 0.65 * math.sin(2.0 * math.pi * freq * t)
            s2 = 0.25 * math.sin(2.0 * math.pi * (freq * 1.003) * t)
            s3 = 0.10 * math.sin(2.0 * math.pi * (freq * 2.0) * t)
            mix[pos] += (s1 + s2 + s3) * env

    peak = max((abs(v) for v in mix), default=1.0)
    scale = (15000.0 / peak) if peak > 0 else 1.0
    pcm = [max(-32767, min(32767, int(v * scale))) for v in mix]

    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(struct.pack(f"<{len(pcm)}h", *pcm))


def _write_silence_wav(path: Path, seconds: float) -> None:
    frames = max(1, int(SAMPLE_RATE * seconds))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(b"\x00\x00" * frames)


def _generate_voice_raw(
    phrase: str,
    raw_wav: Path,
    tmp: Path,
    voice: str,
    edge_tts_bin: str | None,
) -> bool:
    """Usa edge-tts (neural) se disponível; retorna True se usou neural, False se caiu no espeak-ng."""
    resolved_edge = edge_tts_bin or shutil.which("edge-tts")
    if resolved_edge:
        mp3_path = tmp / "voice.mp3"
        subprocess.run(
            [
                resolved_edge,
                "--voice",
                voice,
                "--rate=-5%",
                "--text",
                phrase,
                "--write-media",
                str(mp3_path),
            ],
            check=True,
        )
        mpg123 = shutil.which("mpg123")
        sox = shutil.which("sox")
        if mpg123:
            subprocess.run([mpg123, "-q", "-w", str(raw_wav), str(mp3_path)], check=True)
        elif sox:
            subprocess.run([sox, str(mp3_path), str(raw_wav)], check=True)
        else:
            raise RuntimeError("mpg123 ou sox é necessário para decodificar o MP3 do edge-tts.")
        return True

    espeak = shutil.which("espeak-ng")
    if not espeak:
        raise RuntimeError("Nenhum sintetizador encontrado (edge-tts ou espeak-ng).")
    subprocess.run(
        [espeak, "-v", "en-us", "-p", "42", "-s", "145", "-w", str(raw_wav), phrase],
        check=True,
    )
    return False


def _synthesize_phrase(
    out_path: Path,
    phrase: str,
    chime_freqs: tuple[float, ...],
    voice: str,
    edge_tts_bin: str | None,
) -> None:
    sox = shutil.which("sox")
    if not sox:
        raise RuntimeError("sox é necessário para processar os alertas de voz.")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="progress-sound-") as tmp_dir:
        tmp = Path(tmp_dir)
        chime_wav = tmp / "chime.wav"
        gap_wav = tmp / "gap.wav"
        pad_wav = tmp / "pad.wav"
        raw_voice = tmp / "voice_raw.wav"
        fx_voice = tmp / "voice_fx.wav"

        _write_chime_wav(chime_wav, chime_freqs)
        _write_silence_wav(gap_wav, 0.06)
        _write_silence_wav(pad_wav, 0.15)
        used_neural = _generate_voice_raw(phrase, raw_voice, tmp, voice, edge_tts_bin)

        if used_neural:
            sox_effects = [
                "rate",
                str(SAMPLE_RATE),
                "channels",
                "1",
                "silence",
                "1",
                "0.05",
                "0.5%",
                "reverse",
                "silence",
                "1",
                "0.05",
                "0.5%",
                "reverse",
                "reverb",
                "8",
                "30",
                "40",
                "gain",
                "-n",
                "-2",
            ]
        else:
            sox_effects = [
                "rate",
                str(SAMPLE_RATE),
                "channels",
                "1",
                "highpass",
                "120",
                "lowpass",
                "3600",
                "reverb",
                "12",
                "35",
                "45",
                "gain",
                "-n",
                "-3",
            ]

        subprocess.run([sox, str(raw_voice), str(fx_voice), *sox_effects], check=True)
        subprocess.run(
            [sox, str(chime_wav), str(gap_wav), str(fx_voice), str(pad_wav), str(out_path), "gain", "-n", "-2"],
            check=True,
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Gera os alertas sonoros do temporizador do Progress.")
    parser.add_argument("--voice", default=DEFAULT_VOICE, help="Voz neural do edge-tts.")
    parser.add_argument("--edge-tts-bin", default=None, help="Caminho explícito do binário edge-tts.")
    args = parser.parse_args(argv)

    repo_root = Path(__file__).resolve().parents[1]
    sounds_dir = repo_root / "src" / "progress" / "assets" / "sounds"
    _synthesize_phrase(
        sounds_dir / "time_to_focus.wav",
        "It's time to focus.",
        (523.25, 659.25, 783.99),
        voice=args.voice,
        edge_tts_bin=args.edge_tts_bin,
    )
    _synthesize_phrase(
        sounds_dir / "time_to_rest.wav",
        "It's time to rest.",
        (783.99, 659.25, 523.25),
        voice=args.voice,
        edge_tts_bin=args.edge_tts_bin,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
