-- Bids come out of cap space (Tommy, 2026-12-03): "you have $5" means $5 of salary cap left, not a separate FAAB
-- pot carried over from Sleeper. The app and website show cap space left on the bid sheet; a win may still take a
-- team over the cap (Tommy, 2026-11-17: going over is allowed, but starting a Sunday over the cap forfeits that week).
--
-- So the only hard ceiling on a bid is the league's whole salary cap. place_waiver_claim_authenticated and
-- process_due_waivers both read faab_balance_private; it now returns that ceiling instead of the faab_ledger sum.
-- faab_ledger stays (wins still write a row there as a record), it just no longer limits bids.
create or replace function public.faab_balance_private(p_league_id uuid, p_team_id uuid, p_season int) returns numeric
language sql stable security definer set search_path = pg_catalog, public as $$
  select coalesce((select salary_cap from public.league_rules where league_id = p_league_id), 225)  -- same default as api/teams.py DEFAULT_CAP
$$;
