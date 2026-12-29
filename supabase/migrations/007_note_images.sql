-- =============================================================
-- Migration 007: Optional Inline Card Images (SVG / Data URI)
-- =============================================================

ALTER TABLE public.notes
  ADD COLUMN IF NOT EXISTS image_data TEXT NULL;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1
    FROM pg_constraint
    WHERE conname = 'notes_image_data_max_len'
      AND conrelid = 'public.notes'::regclass
  ) THEN
    ALTER TABLE public.notes
      ADD CONSTRAINT notes_image_data_max_len
      CHECK (image_data IS NULL OR char_length(image_data) <= 750000);
  END IF;
END $$;
