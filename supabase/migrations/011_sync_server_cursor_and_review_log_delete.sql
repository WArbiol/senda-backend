-- =============================================================
-- Migration 011: Server Sync Cursor (server_updated_at) & Review Log Soft-Delete
-- =============================================================

-- 1. Add server_updated_at cursor column to all 6 syncable tables
ALTER TABLE public.deck_options ADD COLUMN IF NOT EXISTS server_updated_at TIMESTAMPTZ;
UPDATE public.deck_options SET server_updated_at = COALESCE(updated_at, now()) WHERE server_updated_at IS NULL;
ALTER TABLE public.deck_options ALTER COLUMN server_updated_at SET DEFAULT now();
ALTER TABLE public.deck_options ALTER COLUMN server_updated_at SET NOT NULL;
CREATE INDEX IF NOT EXISTS idx_deck_options_user_server_updated
  ON public.deck_options(user_id, server_updated_at ASC, id ASC);

ALTER TABLE public.decks ADD COLUMN IF NOT EXISTS server_updated_at TIMESTAMPTZ;
UPDATE public.decks SET server_updated_at = COALESCE(updated_at, now()) WHERE server_updated_at IS NULL;
ALTER TABLE public.decks ALTER COLUMN server_updated_at SET DEFAULT now();
ALTER TABLE public.decks ALTER COLUMN server_updated_at SET NOT NULL;
CREATE INDEX IF NOT EXISTS idx_decks_user_server_updated
  ON public.decks(user_id, server_updated_at ASC, id ASC);

ALTER TABLE public.notes ADD COLUMN IF NOT EXISTS server_updated_at TIMESTAMPTZ;
UPDATE public.notes SET server_updated_at = COALESCE(updated_at, now()) WHERE server_updated_at IS NULL;
ALTER TABLE public.notes ALTER COLUMN server_updated_at SET DEFAULT now();
ALTER TABLE public.notes ALTER COLUMN server_updated_at SET NOT NULL;
CREATE INDEX IF NOT EXISTS idx_notes_user_server_updated
  ON public.notes(user_id, server_updated_at ASC, id ASC);

ALTER TABLE public.note_examples ADD COLUMN IF NOT EXISTS server_updated_at TIMESTAMPTZ;
UPDATE public.note_examples SET server_updated_at = COALESCE(updated_at, now()) WHERE server_updated_at IS NULL;
ALTER TABLE public.note_examples ALTER COLUMN server_updated_at SET DEFAULT now();
ALTER TABLE public.note_examples ALTER COLUMN server_updated_at SET NOT NULL;
CREATE INDEX IF NOT EXISTS idx_note_examples_user_server_updated
  ON public.note_examples(user_id, server_updated_at ASC, id ASC);

ALTER TABLE public.cards ADD COLUMN IF NOT EXISTS server_updated_at TIMESTAMPTZ;
UPDATE public.cards SET server_updated_at = COALESCE(updated_at, now()) WHERE server_updated_at IS NULL;
ALTER TABLE public.cards ALTER COLUMN server_updated_at SET DEFAULT now();
ALTER TABLE public.cards ALTER COLUMN server_updated_at SET NOT NULL;
CREATE INDEX IF NOT EXISTS idx_cards_user_server_updated
  ON public.cards(user_id, server_updated_at ASC, id ASC);

ALTER TABLE public.review_logs ADD COLUMN IF NOT EXISTS server_updated_at TIMESTAMPTZ;
UPDATE public.review_logs SET server_updated_at = COALESCE(updated_at, now()) WHERE server_updated_at IS NULL;
ALTER TABLE public.review_logs ALTER COLUMN server_updated_at SET DEFAULT now();
ALTER TABLE public.review_logs ALTER COLUMN server_updated_at SET NOT NULL;
CREATE INDEX IF NOT EXISTS idx_review_logs_user_server_updated
  ON public.review_logs(user_id, server_updated_at ASC, id ASC);

-- 2. Trigger function setting server_updated_at WITHOUT overwriting client updated_at
CREATE OR REPLACE FUNCTION public.touch_server_updated_at()
RETURNS TRIGGER
LANGUAGE plpgsql
SET search_path = ''
AS $$
BEGIN
  NEW.server_updated_at = now();
  IF NEW.updated_at IS NULL THEN
    NEW.updated_at = now();
  END IF;
  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_deck_options_updated_at ON public.deck_options;
DROP TRIGGER IF EXISTS trg_deck_options_server_updated_at ON public.deck_options;
CREATE TRIGGER trg_deck_options_server_updated_at
  BEFORE INSERT OR UPDATE ON public.deck_options
  FOR EACH ROW EXECUTE FUNCTION public.touch_server_updated_at();

DROP TRIGGER IF EXISTS trg_decks_updated_at ON public.decks;
DROP TRIGGER IF EXISTS trg_decks_server_updated_at ON public.decks;
CREATE TRIGGER trg_decks_server_updated_at
  BEFORE INSERT OR UPDATE ON public.decks
  FOR EACH ROW EXECUTE FUNCTION public.touch_server_updated_at();

DROP TRIGGER IF EXISTS trg_notes_updated_at ON public.notes;
DROP TRIGGER IF EXISTS trg_notes_server_updated_at ON public.notes;
CREATE TRIGGER trg_notes_server_updated_at
  BEFORE INSERT OR UPDATE ON public.notes
  FOR EACH ROW EXECUTE FUNCTION public.touch_server_updated_at();

DROP TRIGGER IF EXISTS trg_note_examples_updated_at ON public.note_examples;
DROP TRIGGER IF EXISTS trg_note_examples_server_updated_at ON public.note_examples;
CREATE TRIGGER trg_note_examples_server_updated_at
  BEFORE INSERT OR UPDATE ON public.note_examples
  FOR EACH ROW EXECUTE FUNCTION public.touch_server_updated_at();

DROP TRIGGER IF EXISTS trg_cards_updated_at ON public.cards;
DROP TRIGGER IF EXISTS trg_cards_server_updated_at ON public.cards;
CREATE TRIGGER trg_cards_server_updated_at
  BEFORE INSERT OR UPDATE ON public.cards
  FOR EACH ROW EXECUTE FUNCTION public.touch_server_updated_at();

DROP TRIGGER IF EXISTS trg_review_logs_server_updated_at ON public.review_logs;
CREATE TRIGGER trg_review_logs_server_updated_at
  BEFORE INSERT OR UPDATE ON public.review_logs
  FOR EACH ROW EXECUTE FUNCTION public.touch_server_updated_at();

-- 3. Soft-delete support on public.review_logs for post-sync undoReview
ALTER TABLE public.review_logs ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ NULL;

DROP POLICY IF EXISTS "own_review_logs_soft_delete" ON public.review_logs;
CREATE POLICY "own_review_logs_soft_delete" ON public.review_logs
  FOR UPDATE TO authenticated
  USING ((select auth.uid()) = user_id)
  WITH CHECK ((select auth.uid()) = user_id AND deleted_at IS NOT NULL);

CREATE OR REPLACE FUNCTION public.protect_review_log_immutable_fields()
RETURNS TRIGGER
LANGUAGE plpgsql
SET search_path = ''
AS $$
BEGIN
  IF NEW.user_id IS DISTINCT FROM OLD.user_id
     OR NEW.card_id IS DISTINCT FROM OLD.card_id
     OR NEW.deck_id IS DISTINCT FROM OLD.deck_id
     OR NEW.rating IS DISTINCT FROM OLD.rating
     OR NEW.state_before IS DISTINCT FROM OLD.state_before
     OR NEW.stability_before IS DISTINCT FROM OLD.stability_before
     OR NEW.difficulty_before IS DISTINCT FROM OLD.difficulty_before
     OR NEW.scheduled_days IS DISTINCT FROM OLD.scheduled_days
     OR NEW.elapsed_days IS DISTINCT FROM OLD.elapsed_days
     OR NEW.duration_ms IS DISTINCT FROM OLD.duration_ms
     OR NEW.reviewed_at IS DISTINCT FROM OLD.reviewed_at THEN
    RAISE EXCEPTION 'Insufficient privilege to modify immutable review_log fields'
      USING ERRCODE = '42501';
  END IF;
  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_review_logs_immutable_fields ON public.review_logs;
CREATE TRIGGER trg_review_logs_immutable_fields
  BEFORE UPDATE ON public.review_logs
  FOR EACH ROW EXECUTE FUNCTION public.protect_review_log_immutable_fields();
