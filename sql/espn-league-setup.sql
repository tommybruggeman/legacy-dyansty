-- Leagues set up from ESPN (league_source/espn.py).
--
-- A league imported from ESPN has no Sleeper league: its season's sleeper_league_id holds a source id
-- ("espn-<league id>-<season>", digits written as letters so no Sleeper job ever picks it up), and the server reads
-- rosters and lineups from ESPN's league API under it, one way only. A private ESPN league needs the commissioner's two
-- ESPN cookies (espn_s2 and SWID). They are kept here: nobody can read this table directly (only the service key);
-- a signed-in member of that league can read their own league's cookies through one function, which is how the
-- server reads a private league for them.
begin;
set local search_path = pg_catalog, public;

create table if not exists public.league_source_credentials(
  source_id text primary key,
  league_id uuid not null references public.leagues(id) on delete cascade,
  espn_s2 text,
  swid text,
  updated_at timestamptz not null default clock_timestamp()
);
alter table public.league_source_credentials enable row level security;
revoke all on public.league_source_credentials from public, anon, authenticated;

-- The cookies of the caller's own league (its active season's source), members only. Empty when it has none.
create or replace function public.league_source_cookies_authenticated(p_league_id uuid)
returns table(espn_s2 text, swid text)
language sql stable security definer set search_path = pg_catalog, public as $$
  select c.espn_s2, c.swid
  from public.league_source_credentials c
  join public.league_seasons s on s.league_id = c.league_id and s.is_active and s.sleeper_league_id = c.source_id
  where c.league_id = p_league_id
    and exists (select 1 from public.league_memberships m where m.league_id = p_league_id and m.user_id = auth.uid())
$$;
revoke all on function public.league_source_cookies_authenticated(uuid) from public, anon;
grant execute on function public.league_source_cookies_authenticated(uuid) to authenticated;

-- The first (active) season of a brand-new league set up from ESPN. Service key only (League Setup calls it after
-- checking the signed-in commissioner). Refuses a league that already has a season, so it can never touch Legacy.
create or replace function public.create_outside_league_season_private(p_league_id uuid, p_season int, p_source text)
returns uuid language plpgsql security definer set search_path = pg_catalog, public as $$
declare sid uuid;
begin
  if p_source !~ '^espn-[a-j]+-[a-j]{4}$' then raise exception 'not an outside league source id'; end if;
  if exists (select 1 from public.league_seasons where league_id = p_league_id) then
    raise exception 'league already has seasons';
  end if;
  insert into public.league_seasons(league_id, season, sleeper_league_id, is_active, status)
  values (p_league_id, p_season, p_source, true, 'active') returning id into sid;
  return sid;
end $$;
revoke all on function public.create_outside_league_season_private(uuid, int, text) from public, anon, authenticated;
grant execute on function public.create_outside_league_season_private(uuid, int, text) to service_role;

commit;
