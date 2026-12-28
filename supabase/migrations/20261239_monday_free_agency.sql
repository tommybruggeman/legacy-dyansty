-- Monday works like Sunday (Tommy, 2026-12-28): after the Sunday 3:00 AM bid run, any free agent can be added straight
-- away at $1 through Monday night (midnight Eastern), instead of only on Sunday. Players still lock at their game's
-- kickoff, so Monday night's players can be added until their game starts. Bids run Wednesday 3:00 AM again after that.
create or replace function public.free_agency_open_private() returns boolean
language sql stable set search_path=pg_catalog,public as $$
 select (extract(isodow from now() at time zone 'America/New_York')=7 and (now() at time zone 'America/New_York')::time>=time '03:00')
     or extract(isodow from now() at time zone 'America/New_York')=1
$$;
