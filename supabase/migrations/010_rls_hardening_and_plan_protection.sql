-- =============================================================
-- Migration 010: RLS Hardening, Plan Column Protection & Audio Privacy
-- =============================================================

-- 1. Column-level protection on public.users (prevent plan/id/email escalation)
REVOKE UPDATE ON public.users FROM authenticated, anon;
GRANT UPDATE (display_name, avatar_url, preferred_locale, theme_mode, fsrs_weights_json)
  ON public.users TO authenticated;

CREATE OR REPLACE FUNCTION public.protect_privileged_user_columns()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $$
BEGIN
  IF auth.role() IN ('authenticated', 'anon') AND (
    NEW.plan IS DISTINCT FROM OLD.plan
    OR NEW.id IS DISTINCT FROM OLD.id
    OR NEW.email IS DISTINCT FROM OLD.email
  ) THEN
    RAISE EXCEPTION 'Insufficient privilege to modify protected user columns'
      USING ERRCODE = '42501';
  END IF;
  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_users_protect_privileged_columns ON public.users;
CREATE TRIGGER trg_users_protect_privileged_columns
  BEFORE UPDATE ON public.users
  FOR EACH ROW EXECUTE FUNCTION public.protect_privileged_user_columns();

-- 2. Foreign-key ownership checks in RLS WITH CHECK policies
DROP POLICY IF EXISTS "own_decks" ON public.decks;
CREATE POLICY "own_decks" ON public.decks
  FOR ALL TO authenticated
  USING ((select auth.uid()) = user_id)
  WITH CHECK (
    (select auth.uid()) = user_id
    AND (
      options_id IS NULL
      OR EXISTS (
        SELECT 1 FROM public.deck_options o
        WHERE o.id = options_id AND o.user_id = (select auth.uid())
      )
    )
  );

DROP POLICY IF EXISTS "own_notes" ON public.notes;
CREATE POLICY "own_notes" ON public.notes
  FOR ALL TO authenticated
  USING ((select auth.uid()) = user_id)
  WITH CHECK (
    (select auth.uid()) = user_id
    AND EXISTS (
      SELECT 1 FROM public.decks d
      WHERE d.id = deck_id AND d.user_id = (select auth.uid())
    )
  );

DROP POLICY IF EXISTS "own_note_examples" ON public.note_examples;
CREATE POLICY "own_note_examples" ON public.note_examples
  FOR ALL TO authenticated
  USING ((select auth.uid()) = user_id)
  WITH CHECK (
    (select auth.uid()) = user_id
    AND EXISTS (
      SELECT 1 FROM public.notes n
      WHERE n.id = note_id AND n.user_id = (select auth.uid())
    )
  );

DROP POLICY IF EXISTS "own_cards" ON public.cards;
CREATE POLICY "own_cards" ON public.cards
  FOR ALL TO authenticated
  USING ((select auth.uid()) = user_id)
  WITH CHECK (
    (select auth.uid()) = user_id
    AND EXISTS (
      SELECT 1 FROM public.notes n
      WHERE n.id = note_id AND n.user_id = (select auth.uid())
    )
    AND EXISTS (
      SELECT 1 FROM public.decks d
      WHERE d.id = deck_id AND d.user_id = (select auth.uid())
    )
  );

DROP POLICY IF EXISTS "own_review_logs_insert" ON public.review_logs;
CREATE POLICY "own_review_logs_insert" ON public.review_logs
  FOR INSERT TO authenticated
  WITH CHECK (
    (select auth.uid()) = user_id
    AND EXISTS (
      SELECT 1 FROM public.cards c
      WHERE c.id = card_id AND c.user_id = (select auth.uid())
    )
    AND EXISTS (
      SELECT 1 FROM public.decks d
      WHERE d.id = deck_id AND d.user_id = (select auth.uid())
    )
  );

-- 3. Keep public.audio_assets private to service_role backend
DROP POLICY IF EXISTS "authenticated_read_audio_assets" ON public.audio_assets;
