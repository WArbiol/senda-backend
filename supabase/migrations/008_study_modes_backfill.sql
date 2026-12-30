-- =============================================================
-- Migration 008: Backfill study modes on public.deck_options
-- Mirrors production migration 20261226005007_add_study_modes_to_deck_options
-- =============================================================

ALTER TABLE public.deck_options
  ADD COLUMN IF NOT EXISTS default_direction TEXT NOT NULL DEFAULT 'standard'
    CHECK (default_direction IN ('standard', 'reversed', 'both')),
  ADD COLUMN IF NOT EXISTS audio_first BOOLEAN NOT NULL DEFAULT FALSE,
  ADD COLUMN IF NOT EXISTS type_answer BOOLEAN NOT NULL DEFAULT FALSE;
