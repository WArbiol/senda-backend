-- =============================================================
-- Migration 006: Covering indexes for foreign keys
-- =============================================================

CREATE INDEX IF NOT EXISTS idx_decks_options_id ON public.decks(options_id);
CREATE INDEX IF NOT EXISTS idx_cards_note_id ON public.cards(note_id);
