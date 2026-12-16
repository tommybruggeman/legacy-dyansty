-- Background jobs (live watcher, push alerts, finals, league history) run as service_role with no signed-in owner,
-- so read_canonical_team_state_authenticated (auth.uid() + membership) refused them. Once a league runs in the app
-- (own_from_week), those jobs need the app's rosters. This service-only reader runs the same authenticated read as
-- the league's commissioner (whole-league scope). Granted to service_role only.
create or replace function public.read_canonical_team_state_service(p_request jsonb)
returns jsonb language plpgsql volatile security definer set search_path = pg_catalog, public as $$
declare
  v_league uuid;
  v_user uuid;
begin
  if p_request is null or jsonb_typeof(p_request) <> 'object' then raise exception 'team_state_request_invalid'; end if;
  begin v_league := (p_request->>'league_id')::uuid; exception when others then raise exception 'team_state_request_invalid'; end;
  select user_id into v_user from public.league_memberships
   where league_id = v_league and role = 'commissioner' and user_id is not null
   order by user_id limit 1;
  if v_user is null then raise exception 'team_state_no_commissioner'; end if;
  perform set_config('request.jwt.claim.sub', v_user::text, true);
  perform set_config('request.jwt.claims', json_build_object('sub', v_user, 'role', 'authenticated')::text, true);
  return public.read_canonical_team_state_authenticated(p_request);
end $$;

revoke all on function public.read_canonical_team_state_service(jsonb) from public, anon, authenticated;
grant execute on function public.read_canonical_team_state_service(jsonb) to service_role;
