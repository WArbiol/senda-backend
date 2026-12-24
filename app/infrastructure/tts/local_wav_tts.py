import io
import math
import struct
import wave

from app.application.gateways import TTSProvider
from app.domain.audio import SynthesizedAudio


class LocalWavTTSProvider(TTSProvider):
    """Development TTS provider generating valid, pleasant 16-bit PCM WAV chimes."""

    SAMPLE_RATE = 22050

    @property
    def provider_name(self) -> str:
        return "local_wav"

    async def synthesize(
        self,
        text: str,
        language_code: str,
        voice_name: str,
    ) -> SynthesizedAudio:
        # Scale duration smoothly between 0.45s and 1.35s based on text length
        duration_sec = max(0.45, min(1.35, 0.35 + len(text) * 0.018))
        num_samples = int(self.SAMPLE_RATE * duration_sec)

        # Pick gentle pentatonic base note by language so ES vs EN sound subtly distinct
        base_freq = 440.0 if language_code.lower().startswith("en") else 523.25
        fifth_freq = base_freq * 1.498  # musical fifth
        max_amp = 0.22 * 32767.0

        fade_samples = max(1, int(self.SAMPLE_RATE * 0.04))
        frames = bytearray()

        for i in range(num_samples):
            t = i / self.SAMPLE_RATE
            # Smooth attack & gentle exponential decay envelope
            if i < fade_samples:
                env = i / fade_samples
            else:
                decay = math.exp(-3.2 * (t / duration_sec))
                tail = min(1.0, (num_samples - i) / fade_samples)
                env = decay * tail

            sample = 0.70 * math.sin(2.0 * math.pi * base_freq * t) + 0.30 * math.sin(
                2.0 * math.pi * fifth_freq * t
            )
            pcm = int(max(-32767, min(32767, sample * max_amp * env)))
            frames.extend(struct.pack("<h", pcm))

        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as wav_file:
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)  # 16-bit PCM
            wav_file.setframerate(self.SAMPLE_RATE)
            wav_file.writeframes(bytes(frames))

        return SynthesizedAudio(
            audio_bytes=buffer.getvalue(),
            mime_type="audio/wav",
            provider=self.provider_name,
        )
