-- =============================================================
-- Migration 005: Anki-faithful FSRS scheduler options
-- Adds learn_ahead_limit_minutes, new_card_gather_order,
-- review_sort_order, easy_days_json and aligns defaults with Anki FSRS.
-- =============================================================

ALTER TABLE public.deck_options
  ADD COLUMN IF NOT EXISTS new_card_gather_order TEXT NOT NULL DEFAULT 'random'
    CHECK (new_card_gather_order IN ('random', 'oldest')),
  ADD COLUMN IF NOT EXISTS review_sort_order TEXT NOT NULL DEFAULT 'descending_retrievability'
    CHECK (review_sort_order IN ('descending_retrievability', 'due_date')),
  ADD COLUMN IF NOT EXISTS learn_ahead_limit_minutes INT NOT NULL DEFAULT 2
    CHECK (learn_ahead_limit_minutes >= 0 AND learn_ahead_limit_minutes <= 60),
  ADD COLUMN IF NOT EXISTS easy_days_json JSONB NOT NULL DEFAULT
    '{"1":1.0,"2":1.0,"3":1.0,"4":1.0,"5":1.0,"6":0.5,"7":0.0}'::jsonb;

ALTER TABLE public.deck_options
  ALTER COLUMN new_cards_per_day SET DEFAULT 30,
  ALTER COLUMN max_reviews_per_day SET DEFAULT 999,
  ALTER COLUMN learning_steps_minutes SET DEFAULT '10m',
  ALTER COLUMN relearning_steps_minutes SET DEFAULT '10m',
  ALTER COLUMN max_interval_days SET DEFAULT 36500,
  ALTER COLUMN review_order SET DEFAULT 'new_first',
  ALTER COLUMN autoplay_audio SET DEFAULT FALSE;
