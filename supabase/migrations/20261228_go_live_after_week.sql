-- Going live on the right week (Tommy, 2026-12-03): the league leaves Sleeper at week 15, never during week 14.
--
-- Turning the league switch on for a real league now ARMS it: nothing changes for owners until the week before
-- own_from_week is final (our own game week, api/game_week.py). Then the go-live job (api/go_live.py, run by the
-- live watcher every 5 minutes) calls go_live_handoff once, which in one transaction:
--   1. gives each team its starting FAAB (what it had left on Sleeper), for teams with none yet,
--   2. saves each team's last Sleeper lineup as its first app lineup (own_from_week), for teams with none yet,
--   3. pauses the Sleeper sync for good (moves made in Sleeper after this are ignored),
--   4. turns the switch on (lineups, bids, drops, own scoring) and records when.
-- Test leagues (leagues.is_test) still turn on right away, so the commissioner can try everything early.

alter table public.league_app_transactions add column if not exists armed boolean not null default false;
alter table public.league_app_transactions add column if not exists went_live_at timestamptz;

create or replace function public.commissioner_set_app_transactions_authenticated(p_league_id uuid, p_enabled boolean, p_own_from_week int)
returns jsonb language plpgsql security definer set search_path = pg_catalog, public as $$
declare
  test boolean := coalesce((select is_test from public.leagues where id = p_league_id), false);
  live boolean := coalesce((select enabled from public.league_app_transactions where league_id = p_league_id), false);
begin
  if not public.is_league_commissioner_private(p_league_id) then raise exception 'Commissioner authority required'; end if;
  insert into public.league_app_transactions as t (league_id, enabled, armed, own_from_week, updated_at)
  values (p_league_id,
          p_enabled and (test or live),            -- a real league only goes live through go_live_handoff
          p_enabled and not test and not live,     -- ...so turning it on arms it
          p_own_from_week, clock_timestamp())
  on conflict (league_id) do update set enabled = excluded.enabled, armed = excluded.armed,
    own_from_week = excluded.own_from_week, updated_at = clock_timestamp();
  return (select to_jsonb(t) from public.league_app_transactions t where league_id = p_league_id);
end $$;
revoke all on function public.commissioner_set_app_transactions_authenticated(uuid, boolean, int) from public, anon;
grant execute on function public.commissioner_set_app_transactions_authenticated(uuid, boolean, int) to authenticated;

-- p_faab: [{league_team_id, amount}]   p_lineups: [{league_team_id, slots: [{slot, player_id|null}]}]
create or replace function public.go_live_handoff(p_league_id uuid, p_season int, p_faab jsonb, p_lineups jsonb)
returns jsonb language plpgsql security definer set search_path = pg_catalog, public as $$
declare s record; nf int := 0; nl int := 0;
begin
  select * into s from public.league_app_transactions where league_id = p_league_id for update;
  if not found or s.enabled or not s.armed or s.own_from_week is null then
    return jsonb_build_object('changed', false, 'live', coalesce(s.enabled, false));
  end if;

  insert into public.faab_ledger(league_id, league_team_id, season, amount, reason, note)
  select p_league_id, (r->>'league_team_id')::uuid, p_season, round(greatest((r->>'amount')::numeric, 0), 2), 'start',
         'FAAB left on Sleeper when the league moved to the app'
  from jsonb_array_elements(coalesce(p_faab, '[]')) r
  where exists (select 1 from public.league_teams t where t.id = (r->>'league_team_id')::uuid and t.league_id = p_league_id)
    and not exists (select 1 from public.faab_ledger f where f.league_id = p_league_id and f.season = p_season and f.reason = 'start'
                    and f.league_team_id = (r->>'league_team_id')::uuid);
  get diagnostics nf = row_count;

  insert into public.league_lineups(league_id, league_team_id, season, week, slots)
  select p_league_id, (r->>'league_team_id')::uuid, p_season, s.own_from_week, r->'slots'
  from jsonb_array_elements(coalesce(p_lineups, '[]')) r
  where jsonb_typeof(r->'slots') = 'array'
    and exists (select 1 from public.league_teams t where t.id = (r->>'league_team_id')::uuid and t.league_id = p_league_id)
  on conflict (league_id, league_team_id, season, week) do nothing;
  get diagnostics nl = row_count;

  update public.league_sleeper_sync
     set sync_enabled = false, pause_reason = 'The league runs in the app from week ' || s.own_from_week,
         paused_at = clock_timestamp(), updated_at = clock_timestamp()
   where league_id = p_league_id;

  update public.league_app_transactions
     set enabled = true, armed = false, went_live_at = clock_timestamp(), updated_at = clock_timestamp()
   where league_id = p_league_id;

  return jsonb_build_object('changed', true, 'live', true, 'faab', nf, 'lineups', nl, 'week', s.own_from_week);
end $$;
revoke all on function public.go_live_handoff(uuid, int, jsonb, jsonb) from public, anon, authenticated;
grant execute on function public.go_live_handoff(uuid, int, jsonb, jsonb) to service_role;
