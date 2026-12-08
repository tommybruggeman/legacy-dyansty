-- Completed app trades for the league Activity feed: every member sees every accepted trade (Tommy: the league must
-- be able to see all trades). trade_offers itself stays readable only by the two teams in the offer.
create or replace function public.read_league_trades_authenticated(p_league_id uuid)
returns table(id uuid, decided_at timestamptz, from_league_team_id uuid, to_league_team_id uuid, players jsonb, picks jsonb, cap jsonb)
language sql stable security definer set search_path = pg_catalog, public as $$
  select o.id, o.decided_at, o.from_league_team_id, o.to_league_team_id, o.players, o.picks, o.cap
  from public.trade_offers o
  where o.league_id = p_league_id and o.status = 'accepted'
    and exists (select 1 from public.league_memberships m where m.league_id = p_league_id and m.user_id = auth.uid())
  order by o.decided_at desc
  limit 300;
$$;
revoke all on function public.read_league_trades_authenticated(uuid) from public, anon;
grant execute on function public.read_league_trades_authenticated(uuid) to authenticated;
