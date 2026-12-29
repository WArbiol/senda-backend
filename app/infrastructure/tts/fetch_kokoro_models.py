"""Download Kokoro-82M int8 ONNX model and prune voices to Senda's active set."""

import sys
import urllib.request
from pathlib import Path

import numpy as np

from app.domain.languages import KOKORO_ACTIVE_VOICES

MODEL_BASE_URL = (
    "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
)


def fetch_and_prune_models(target_dir: Path) -> None:
    target_dir.mkdir(parents=True, exist_ok=True)
    model_path = target_dir / "kokoro-v1.0.int8.onnx"
    full_voices_path = target_dir / "voices-v1.0.full.bin"
    pruned_voices_path = target_dir / "voices-v1.0-pruned.bin"

    if not model_path.is_file():
        urllib.request.urlretrieve(
            f"{MODEL_BASE_URL}/kokoro-v1.0.int8.onnx",
            model_path,
        )

    urllib.request.urlretrieve(
        f"{MODEL_BASE_URL}/voices-v1.0.bin",
        full_voices_path,
    )
    try:
        voices = np.load(full_voices_path)
        selected = {name: voices[name] for name in KOKORO_ACTIVE_VOICES}
        with open(pruned_voices_path, "wb") as out:
            np.savez(out, **selected)
    finally:
        full_voices_path.unlink(missing_ok=True)


if __name__ == "__main__":
    dest = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/app/models")
    fetch_and_prune_models(dest)
