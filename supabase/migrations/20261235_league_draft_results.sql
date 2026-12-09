-- League History: rookie drafts entered from the league's own records, used in place of a draft service's copy
-- for that season (the league's 2025 rookie draft was run off Sleeper). One row per pick.
begin;

create table if not exists public.league_draft_results (
  league_id uuid not null references public.leagues(id) on delete cascade,
  season integer not null,
  round integer not null,
  slot integer not null,
  owner_name text not null,               -- who made the pick
  player_name text not null,
  player_id text,                         -- nfl_players.sleeper_id when matched
  position text,
  source text not null default 'league_records',
  refreshed_at timestamptz not null default now(),
  primary key (league_id, season, round, slot)
);

alter table public.league_draft_results enable row level security;
drop policy if exists league_draft_results_member_select on public.league_draft_results;
create policy league_draft_results_member_select on public.league_draft_results for select to authenticated
  using (exists (select 1 from public.league_memberships lm where lm.league_id = league_draft_results.league_id and lm.user_id = auth.uid()));
grant select on public.league_draft_results to authenticated;

commit;
