-- =============================================================
-- Migration 004: Global Audio Cache Table, RLS Policies & Storage Bucket
-- =============================================================

CREATE TABLE IF NOT EXISTS public.audio_assets (
  hash          TEXT PRIMARY KEY,
  text          TEXT NOT NULL,
  language_code TEXT NOT NULL,
  voice_name    TEXT NOT NULL,
  provider      TEXT NOT NULL,
  mime_type     TEXT NOT NULL DEFAULT 'audio/mpeg',
  storage_path  TEXT NOT NULL,
  size_bytes    INT NOT NULL DEFAULT 0,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_audio_assets_lang_voice
  ON public.audio_assets(language_code, voice_name);

-- -------------------------------------------------------------
-- Row Level Security (strict isolation by auth.uid() = user_id)
-- -------------------------------------------------------------

ALTER TABLE public.deck_options ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS "own_deck_options" ON public.deck_options;
CREATE POLICY "own_deck_options" ON public.deck_options
  FOR ALL TO authenticated
  USING ((select auth.uid()) = user_id)
  WITH CHECK ((select auth.uid()) = user_id);

ALTER TABLE public.decks ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS "own_decks" ON public.decks;
CREATE POLICY "own_decks" ON public.decks
  FOR ALL TO authenticated
  USING ((select auth.uid()) = user_id)
  WITH CHECK ((select auth.uid()) = user_id);

ALTER TABLE public.notes ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS "own_notes" ON public.notes;
CREATE POLICY "own_notes" ON public.notes
  FOR ALL TO authenticated
  USING ((select auth.uid()) = user_id)
  WITH CHECK ((select auth.uid()) = user_id);

ALTER TABLE public.note_examples ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS "own_note_examples" ON public.note_examples;
CREATE POLICY "own_note_examples" ON public.note_examples
  FOR ALL TO authenticated
  USING ((select auth.uid()) = user_id)
  WITH CHECK ((select auth.uid()) = user_id);

ALTER TABLE public.cards ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS "own_cards" ON public.cards;
CREATE POLICY "own_cards" ON public.cards
  FOR ALL TO authenticated
  USING ((select auth.uid()) = user_id)
  WITH CHECK ((select auth.uid()) = user_id);

ALTER TABLE public.review_logs ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS "own_review_logs_select" ON public.review_logs;
CREATE POLICY "own_review_logs_select" ON public.review_logs
  FOR SELECT TO authenticated
  USING ((select auth.uid()) = user_id);

DROP POLICY IF EXISTS "own_review_logs_insert" ON public.review_logs;
CREATE POLICY "own_review_logs_insert" ON public.review_logs
  FOR INSERT TO authenticated
  WITH CHECK ((select auth.uid()) = user_id);

-- Global audio cache is readable by any authenticated user; writes happen via service_role backend
ALTER TABLE public.audio_assets ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS "authenticated_read_audio_assets" ON public.audio_assets;
CREATE POLICY "authenticated_read_audio_assets" ON public.audio_assets
  FOR SELECT TO authenticated USING (true);

-- -------------------------------------------------------------
-- Supabase Storage bucket: audio-cache
-- -------------------------------------------------------------
INSERT INTO storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
VALUES (
  'audio-cache',
  'audio-cache',
  FALSE,
  5242880,
  ARRAY['audio/mpeg', 'audio/wav', 'audio/x-wav', 'audio/ogg']
)
ON CONFLICT (id) DO NOTHING;

DROP POLICY IF EXISTS "authenticated_read_audio_cache_bucket" ON storage.objects;
CREATE POLICY "authenticated_read_audio_cache_bucket"
  ON storage.objects FOR SELECT TO authenticated
  USING (bucket_id = 'audio-cache');
