-- =============================================================
-- Migration 001: Deck Options (~90% Anki / FSRS settings) & Decks
-- =============================================================

CREATE TABLE IF NOT EXISTS public.deck_options (
  id                       UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id                  UUID NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
  name                     TEXT NOT NULL DEFAULT 'Default',
  new_cards_per_day        INT NOT NULL DEFAULT 20 CHECK (new_cards_per_day >= 0 AND new_cards_per_day <= 9999),
  max_reviews_per_day      INT NOT NULL DEFAULT 200 CHECK (max_reviews_per_day >= 0 AND max_reviews_per_day <= 9999),
  desired_retention        DOUBLE PRECISION NOT NULL DEFAULT 0.90 CHECK (desired_retention >= 0.70 AND desired_retention <= 0.99),
  learning_steps_minutes   TEXT NOT NULL DEFAULT '1,10',
  relearning_steps_minutes TEXT NOT NULL DEFAULT '10',
  max_interval_days        INT NOT NULL DEFAULT 365 CHECK (max_interval_days >= 1 AND max_interval_days <= 36500),
  bury_siblings            BOOLEAN NOT NULL DEFAULT TRUE,
  leech_threshold          INT NOT NULL DEFAULT 8 CHECK (leech_threshold >= 1),
  leech_action             TEXT NOT NULL DEFAULT 'tag' CHECK (leech_action IN ('tag', 'suspend')),
  review_order             TEXT NOT NULL DEFAULT 'due_first' CHECK (review_order IN ('due_first', 'new_first', 'mixed')),
  day_rollover_hour        SMALLINT NOT NULL DEFAULT 4 CHECK (day_rollover_hour >= 0 AND day_rollover_hour <= 23),
  autoplay_audio           BOOLEAN NOT NULL DEFAULT TRUE,
  enable_fuzz              BOOLEAN NOT NULL DEFAULT TRUE,
  fsrs_parameters_json     JSONB NULL,
  created_at               TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at               TIMESTAMPTZ NOT NULL DEFAULT now(),
  deleted_at               TIMESTAMPTZ NULL
);

CREATE INDEX IF NOT EXISTS idx_deck_options_user_updated
  ON public.deck_options(user_id, updated_at);

DROP TRIGGER IF EXISTS trg_deck_options_updated_at ON public.deck_options;
CREATE TRIGGER trg_deck_options_updated_at
  BEFORE UPDATE ON public.deck_options
  FOR EACH ROW EXECUTE FUNCTION public.update_updated_at();

CREATE TABLE IF NOT EXISTS public.decks (
  id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id     UUID NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
  options_id  UUID NULL REFERENCES public.deck_options(id) ON DELETE SET NULL,
  name        TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  source_lang TEXT NOT NULL DEFAULT 'pt' CHECK (source_lang IN ('pt', 'es', 'en')),
  target_lang TEXT NOT NULL DEFAULT 'en' CHECK (target_lang IN ('es', 'en')),
  voice_name  TEXT NOT NULL DEFAULT 'en-US-Chirp3-HD-Charon',
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  deleted_at  TIMESTAMPTZ NULL
);

CREATE INDEX IF NOT EXISTS idx_decks_user_updated
  ON public.decks(user_id, updated_at);

DROP TRIGGER IF EXISTS trg_decks_updated_at ON public.decks;
CREATE TRIGGER trg_decks_updated_at
  BEFORE UPDATE ON public.decks
  FOR EACH ROW EXECUTE FUNCTION public.update_updated_at();
