-- =============================================================
-- Migration 002: Notes, Note Examples, and Cards (Full FSRS State)
-- =============================================================

CREATE TABLE IF NOT EXISTS public.notes (
  id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id         UUID NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
  deck_id         UUID NOT NULL REFERENCES public.decks(id) ON DELETE CASCADE,
  front           TEXT NOT NULL,
  word            TEXT NOT NULL,
  notes_json      JSONB NOT NULL DEFAULT '[]'::jsonb,
  tags_json       JSONB NOT NULL DEFAULT '[]'::jsonb,
  word_audio_hash TEXT NULL,
  source_type     TEXT NOT NULL DEFAULT 'ai' CHECK (source_type IN ('ai', 'anki_import', 'manual')),
  anki_guid       TEXT NULL,
  created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
  deleted_at      TIMESTAMPTZ NULL
);

CREATE INDEX IF NOT EXISTS idx_notes_user_updated
  ON public.notes(user_id, updated_at);
CREATE INDEX IF NOT EXISTS idx_notes_deck
  ON public.notes(deck_id);

DROP TRIGGER IF EXISTS trg_notes_updated_at ON public.notes;
CREATE TRIGGER trg_notes_updated_at
  BEFORE UPDATE ON public.notes
  FOR EACH ROW EXECUTE FUNCTION public.update_updated_at();

CREATE TABLE IF NOT EXISTS public.note_examples (
  id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id     UUID NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
  note_id     UUID NOT NULL REFERENCES public.notes(id) ON DELETE CASCADE,
  position    SMALLINT NOT NULL DEFAULT 0 CHECK (position >= 0),
  sentence    TEXT NOT NULL,
  translation TEXT NOT NULL DEFAULT '',
  audio_hash  TEXT NULL,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  deleted_at  TIMESTAMPTZ NULL
);

CREATE INDEX IF NOT EXISTS idx_note_examples_note_pos
  ON public.note_examples(note_id, position);
CREATE INDEX IF NOT EXISTS idx_note_examples_user_updated
  ON public.note_examples(user_id, updated_at);

DROP TRIGGER IF EXISTS trg_note_examples_updated_at ON public.note_examples;
CREATE TRIGGER trg_note_examples_updated_at
  BEFORE UPDATE ON public.note_examples
  FOR EACH ROW EXECUTE FUNCTION public.update_updated_at();

CREATE TABLE IF NOT EXISTS public.cards (
  id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id        UUID NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
  note_id        UUID NOT NULL REFERENCES public.notes(id) ON DELETE CASCADE,
  deck_id        UUID NOT NULL REFERENCES public.decks(id) ON DELETE CASCADE,
  ordinal        SMALLINT NOT NULL DEFAULT 0,
  state          TEXT NOT NULL DEFAULT 'new' CHECK (state IN ('new', 'learning', 'review', 'relearning')),
  step           INT NULL,
  stability      DOUBLE PRECISION NULL,
  difficulty     DOUBLE PRECISION NULL,
  due_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
  last_review_at TIMESTAMPTZ NULL,
  reps           INT NOT NULL DEFAULT 0 CHECK (reps >= 0),
  lapses         INT NOT NULL DEFAULT 0 CHECK (lapses >= 0),
  suspended      BOOLEAN NOT NULL DEFAULT FALSE,
  buried_until   TIMESTAMPTZ NULL,
  created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
  deleted_at     TIMESTAMPTZ NULL
);

CREATE INDEX IF NOT EXISTS idx_cards_user_updated
  ON public.cards(user_id, updated_at);
CREATE INDEX IF NOT EXISTS idx_cards_deck_due
  ON public.cards(deck_id, due_at) WHERE deleted_at IS NULL AND suspended = FALSE;

DROP TRIGGER IF EXISTS trg_cards_updated_at ON public.cards;
CREATE TRIGGER trg_cards_updated_at
  BEFORE UPDATE ON public.cards
  FOR EACH ROW EXECUTE FUNCTION public.update_updated_at();
