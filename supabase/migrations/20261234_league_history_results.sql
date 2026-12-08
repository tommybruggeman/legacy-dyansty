-- League History (Settings > History): each finished season's final places and the champion's title roster.
-- Written by pipeline/league_history (Sleeper's bracket for Sleeper seasons, our own bracket once the league runs in the app).
begin;

create table if not exists public.league_season_results (
  league_id uuid not null references public.leagues(id) on delete cascade,
  season integer not null,
  owner_name text not null,
  roster_id integer,
  playoff_place integer,                  -- 1 champion, 2 runner-up, 3, 4 ...
  title_roster jsonb,                     -- champion only: [{player_id, name, position, started}]
  source text not null default 'bracket',
  refreshed_at timestamptz not null default now(),
  primary key (league_id, season, owner_name)
);

alter table public.league_season_results enable row level security;
drop policy if exists league_season_results_member_select on public.league_season_results;
create policy league_season_results_member_select on public.league_season_results for select to authenticated
  using (exists (select 1 from public.league_memberships lm where lm.league_id = league_season_results.league_id and lm.user_id = auth.uid()));
grant select on public.league_season_results to authenticated;

commit;
