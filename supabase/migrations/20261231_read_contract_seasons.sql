-- contract_seasons is closed to direct reads; the app's Bid / Drop sheets (dead cap per season), the Contracts tab dots
-- and the commissioner's contract tools read it through this checked function instead. League members only.
create or replace function public.read_contract_seasons_authenticated(p_league_id uuid, p_contract_ids uuid[])
returns table(contract_id uuid, season integer, salary numeric, cap_hit numeric, obligation_status text)
language sql stable security definer set search_path = pg_catalog, public as $$
  select cs.contract_id, cs.season, cs.salary, cs.cap_hit, cs.obligation_status
  from public.contract_seasons cs
  where cs.league_id = p_league_id
    and cs.contract_id = any(p_contract_ids)
    and exists (select 1 from public.league_memberships m where m.league_id = p_league_id and m.user_id = auth.uid())
  order by cs.contract_id, cs.season;
$$;
revoke all on function public.read_contract_seasons_authenticated(uuid, uuid[]) from public, anon;
grant execute on function public.read_contract_seasons_authenticated(uuid, uuid[]) to authenticated;
