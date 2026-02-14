-- Run this in Supabase SQL Editor to fix:
--   PGRST204: Could not find the 'azimuth' column of 'wits_data' in the schema cache
--
-- Adds common WITS/survey columns to wits_data so the app can save WITS payloads.
-- Safe to run multiple times (IF NOT EXISTS).

ALTER TABLE wits_data ADD COLUMN IF NOT EXISTS azimuth numeric;
ALTER TABLE wits_data ADD COLUMN IF NOT EXISTS inclination numeric;
ALTER TABLE wits_data ADD COLUMN IF NOT EXISTS bit_depth numeric;
ALTER TABLE wits_data ADD COLUMN IF NOT EXISTS hole_depth numeric;
ALTER TABLE wits_data ADD COLUMN IF NOT EXISTS rop numeric;
ALTER TABLE wits_data ADD COLUMN IF NOT EXISTS torque numeric;
ALTER TABLE wits_data ADD COLUMN IF NOT EXISTS standpipe_pressure numeric;
ALTER TABLE wits_data ADD COLUMN IF NOT EXISTS mud_weight numeric;
ALTER TABLE wits_data ADD COLUMN IF NOT EXISTS gamma numeric;
ALTER TABLE wits_data ADD COLUMN IF NOT EXISTS gas numeric;
ALTER TABLE wits_data ADD COLUMN IF NOT EXISTS vibration numeric;
ALTER TABLE wits_data ADD COLUMN IF NOT EXISTS tvd numeric;
ALTER TABLE wits_data ADD COLUMN IF NOT EXISTS toolface numeric;
ALTER TABLE wits_data ADD COLUMN IF NOT EXISTS md numeric;
ALTER TABLE wits_data ADD COLUMN IF NOT EXISTS time_elapsed integer;
ALTER TABLE wits_data ADD COLUMN IF NOT EXISTS dip numeric;
ALTER TABLE wits_data ADD COLUMN IF NOT EXISTS total_ns numeric;
ALTER TABLE wits_data ADD COLUMN IF NOT EXISTS total_ew numeric;
ALTER TABLE wits_data ADD COLUMN IF NOT EXISTS a_total numeric;
ALTER TABLE wits_data ADD COLUMN IF NOT EXISTS b_total numeric;

-- Refresh PostgREST schema cache (Supabase may do this automatically; if 404 persists, reload in Dashboard)
-- NOTIFY pgrst, 'reload schema';
