-- Rams players never locked at kickoff: nfl_games (from nflverse) calls the Rams 'LA', while players carry
-- Sleeper's 'LAR'. Same lock rules as before, with the Rams matched either way (Tommy, 2026-12-04: Kyren Williams
-- could still be benched after his Thursday game). Covers lineups and trades.

create or replace function public.nfl_team_code_private(p_team text) returns text
language sql immutable set search_path=pg_catalog,public as $$
 select case p_team when 'LA' then 'LAR' else p_team end
$$;

create or replace function public.player_locked_for_week_private(p_player_id text,p_season int,p_week int) returns boolean
language sql stable security definer set search_path=pg_catalog,public as $$
 select exists(
  select 1 from public.nfl_games g
  where g.season=p_season and g.week=p_week and g.gameday is not null and g.gametime is not null
    and public.nfl_team_code_private(coalesce((select p.team from public.nfl_players p where p.sleeper_id=p_player_id),p_player_id))
        in(public.nfl_team_code_private(g.home_team),public.nfl_team_code_private(g.away_team))
    and ((g.gameday+g.gametime::time) at time zone 'America/New_York')<=now()
 )
$$;

create or replace function public.player_locked_this_week_private(p_player_id text) returns boolean
language sql stable security definer set search_path=pg_catalog,public as $$
 with wk as (
  select (date_trunc('day',now() at time zone 'America/New_York')
          - make_interval(days=>((extract(isodow from now() at time zone 'America/New_York')::int-2+7)%7)))::timestamp as start_et
 )
 select exists(
  select 1 from public.nfl_players p
  join public.nfl_games g on public.nfl_team_code_private(p.team) in(public.nfl_team_code_private(g.home_team),public.nfl_team_code_private(g.away_team)), wk
  where p.sleeper_id=p_player_id and g.gameday is not null and g.gametime is not null
    and (g.gameday+g.gametime::time) >= wk.start_et
    and ((g.gameday+g.gametime::time) at time zone 'America/New_York') <= now()
 )
$$;

revoke all on function public.nfl_team_code_private(text) from public,anon,authenticated;
revoke all on function public.player_locked_for_week_private(text,int,int) from public,anon,authenticated;
revoke all on function public.player_locked_this_week_private(text) from public,anon,authenticated;
grant execute on function public.nfl_team_code_private(text) to service_role;
grant execute on function public.player_locked_for_week_private(text,int,int) to service_role;
