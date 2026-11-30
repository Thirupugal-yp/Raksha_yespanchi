#!/usr/bin/env python3
"""Download the offline speech-to-text model (faster-whisper tiny, ~75 MB) used by Guard
for audio/video file content extraction. Result: <browser-guard>/models/faster-whisper-tiny/

Run automatically by the macOS/Windows PyInstaller specs (best effort). Safe to re-run.
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ID = "Systran/faster-whisper-tiny"
FILES = ["config.json", "model.bin", "tokenizer.json", "vocabulary.txt"]


def ensure_model(root: Path) -> Path | None:
    dest = Path(root) / "models" / "faster-whisper-tiny"
    if (dest / "model.bin").is_file() and (dest / "config.json").is_file():
        return dest
    try:
        from huggingface_hub import snapshot_download

        dest.mkdir(parents=True, exist_ok=True)
        snapshot_download(REPO_ID, local_dir=str(dest), allow_patterns=FILES)
    except Exception as e:  # offline build box: spec continues without STT model
        print(f"[fetch_stt_model] WARNING: could not download STT model: {e}", file=sys.stderr)
        return None
    return dest if (dest / "model.bin").is_file() else None


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    d = ensure_model(root)
    print(d if d else "NOT AVAILABLE")
    sys.exit(0 if d else 1)
