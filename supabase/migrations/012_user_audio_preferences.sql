-- =============================================================
-- Migration 012: Synced TTS Audio Preferences on public.users
-- =============================================================

ALTER TABLE public.users
  ADD COLUMN IF NOT EXISTS audio_engine TEXT NOT NULL DEFAULT 'neuralKokoro'
    CHECK (audio_engine IN ('neuralKokoro', 'deviceFree')),
  ADD COLUMN IF NOT EXISTS audio_voice_gender TEXT NOT NULL DEFAULT 'female'
    CHECK (audio_voice_gender IN ('female', 'male'));

GRANT UPDATE (audio_engine, audio_voice_gender) ON public.users TO authenticated;
