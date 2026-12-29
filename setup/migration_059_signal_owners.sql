-- Migration 059: whose account and whose phone a signal came from
--
-- Owner-first cards show a calendar, mail or phone card only to the person it belongs to, so the
-- source has to be recorded with the signal.
--
-- integrations_tokens.user_id: who connected the account. NULL means nobody has said, and counts as
-- the main owner's (common/card_audience.py). No foreign key on purpose: deleting a person must not
-- turn their mailbox into the owner's, which SET NULL would do.
--
-- attention_telemetry_history.user_id: whose phone reported it, from the signed request. Older rows
-- stay NULL.
ALTER TABLE `integrations_tokens`
  ADD COLUMN `user_id` INT NULL DEFAULT NULL AFTER `integration_type`;
ALTER TABLE `attention_telemetry_history`
  ADD COLUMN `user_id` INT NULL DEFAULT NULL;
