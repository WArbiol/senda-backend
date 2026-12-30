-- =============================================================
-- Migration 009: Expand decks source_lang and target_lang CHECK constraints
-- Matches all SendaLanguage codes supported by frontend and importer
-- =============================================================

ALTER TABLE public.decks DROP CONSTRAINT IF EXISTS decks_source_lang_check;
ALTER TABLE public.decks DROP CONSTRAINT IF EXISTS decks_target_lang_check;

ALTER TABLE public.decks
  ADD CONSTRAINT decks_source_lang_check
    CHECK (source_lang IN ('auto', 'general', 'pt', 'en', 'es', 'fr', 'de', 'it', 'ja', 'ko', 'zh', 'ru', 'nl', 'ar')),
  ADD CONSTRAINT decks_target_lang_check
    CHECK (target_lang IN ('auto', 'general', 'pt', 'en', 'es', 'fr', 'de', 'it', 'ja', 'ko', 'zh', 'ru', 'nl', 'ar'));
