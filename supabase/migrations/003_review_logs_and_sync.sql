-- =============================================================
-- Migration 003: Append-Only Review Logs & Delta Sync Indexes
-- =============================================================

CREATE TABLE IF NOT EXISTS public.review_logs (
  id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id           UUID NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
  card_id           UUID NOT NULL REFERENCES public.cards(id) ON DELETE CASCADE,
  deck_id           UUID NOT NULL REFERENCES public.decks(id) ON DELETE CASCADE,
  rating            SMALLINT NOT NULL CHECK (rating BETWEEN 1 AND 4),
  state_before      TEXT NOT NULL CHECK (state_before IN ('new', 'learning', 'review', 'relearning')),
  stability_before  DOUBLE PRECISION NULL,
  difficulty_before DOUBLE PRECISION NULL,
  scheduled_days    DOUBLE PRECISION NOT NULL DEFAULT 0,
  elapsed_days      DOUBLE PRECISION NOT NULL DEFAULT 0,
  duration_ms       INT NOT NULL DEFAULT 0 CHECK (duration_ms >= 0),
  reviewed_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Fast delta sync and analytics queries
CREATE INDEX IF NOT EXISTS idx_review_logs_user_updated
  ON public.review_logs(user_id, updated_at);
CREATE INDEX IF NOT EXISTS idx_review_logs_user_reviewed
  ON public.review_logs(user_id, reviewed_at DESC);
CREATE INDEX IF NOT EXISTS idx_review_logs_deck_reviewed
  ON public.review_logs(deck_id, reviewed_at ASC);
CREATE INDEX IF NOT EXISTS idx_review_logs_card_reviewed
  ON public.review_logs(card_id, reviewed_at ASC);
