-- Week 15 rules (Tommy, 2026-12-03). Run after 1-go-live-after-week-14.sql.
--
-- 1. Bid ties go to reverse standings (worst team first), like Sleeper's waiver priority. The order lives in
--    waiver_priority (1 = first claim); the go-live handoff writes it from the final regular-season standings, so it
--    stays frozen through the playoffs. A team with no row comes after every team with one; then the earlier bid.
-- 2. Trades reopen the Monday after the Super Bowl (our schedule's SB date, else the second Sunday of February).
-- 3. IR: only a player with an injury designation (Questionable, Doubtful, Out, IR, PUP, NFI, Suspended, DTD).

create table if not exists public.waiver_priority(
 league_id uuid not null references public.leagues(id),
 league_team_id uuid not null references public.league_teams(id),
 priority int not null check(priority>=1),
 updated_at timestamptz not null default clock_timestamp(),
 primary key(league_id,league_team_id)
);
alter table public.waiver_priority enable row level security;
revoke all on public.waiver_priority from public,anon,authenticated;
grant select on public.waiver_priority to authenticated;
grant select,insert,update,delete on public.waiver_priority to service_role;
drop policy if exists waiver_priority_member_read on public.waiver_priority;
create policy waiver_priority_member_read on public.waiver_priority for select to authenticated
 using(exists(select 1 from public.league_memberships m where m.league_id=waiver_priority.league_id and m.user_id=auth.uid()));

-- p_rows: [{league_team_id, priority}] (the go-live job with the service key, or the commissioner turning a test league on)
create or replace function public.set_waiver_priority(p_league_id uuid, p_rows jsonb) returns int
language plpgsql security definer set search_path=pg_catalog,public as $$
declare n int;
begin
 if auth.uid() is not null and not public.is_league_commissioner_private(p_league_id) then raise exception 'Commissioner authority required';end if;
 delete from public.waiver_priority where league_id=p_league_id;
 insert into public.waiver_priority(league_id,league_team_id,priority)
 select p_league_id,(r->>'league_team_id')::uuid,(r->>'priority')::int from jsonb_array_elements(coalesce(p_rows,'[]')) r
 where exists(select 1 from public.league_teams t where t.id=(r->>'league_team_id')::uuid and t.league_id=p_league_id);
 get diagnostics n=row_count;
 return n;
end$$;
revoke all on function public.set_waiver_priority(uuid,jsonb) from public,anon,authenticated;
grant execute on function public.set_waiver_priority(uuid,jsonb) to authenticated,service_role;

create or replace function public.process_due_waivers(p_league_id uuid) returns jsonb
language plpgsql security definer set search_path=pg_catalog,public as $$
declare c public.app_waiver_claims%rowtype;yr int;result jsonb;won int:=0;lost int:=0;failed int:=0;why text;
begin
 if auth.uid() is not null and not exists(select 1 from public.league_memberships where league_id=p_league_id and user_id=auth.uid()) then
  raise exception 'not_a_member';end if;
 if not coalesce((select enabled from public.league_app_transactions where league_id=p_league_id),false) then return jsonb_build_object('processed',0);end if;
 if not exists(select 1 from public.app_waiver_claims where league_id=p_league_id and status='pending' and process_at<=now()) then return jsonb_build_object('processed',0);end if;
 perform pg_advisory_xact_lock(hashtextextended('waivers:'||p_league_id,0));
 for c in select * from public.app_waiver_claims where league_id=p_league_id and status='pending' and process_at<=now()
          order by bid desc,
            coalesce((select p.priority from public.waiver_priority p where p.league_id=app_waiver_claims.league_id
                      and p.league_team_id=app_waiver_claims.league_team_id),999),
            created_at for update loop
  yr:=c.season;why:=null;
  if public.player_has_live_contract_private(c.league_id,c.player_id,yr) then
   update public.app_waiver_claims w set status='lost',decided_at=clock_timestamp(),
     winning_team_id=(select x.league_team_id from public.app_waiver_claims x where x.league_id=c.league_id and x.player_id=c.player_id and x.status='won' and x.process_at=c.process_at limit 1),
     winning_bid=(select x.bid from public.app_waiver_claims x where x.league_id=c.league_id and x.player_id=c.player_id and x.status='won' and x.process_at=c.process_at limit 1),
     note=case when exists(select 1 from public.app_waiver_claims x where x.league_id=c.league_id and x.player_id=c.player_id and x.status='won' and x.process_at=c.process_at)
               then 'Outbid' else 'Signed by another team' end where w.id=c.id;
   lost:=lost+1;continue;
  end if;
  if c.bid>public.faab_balance_private(c.league_id,c.league_team_id,yr) then why:='Not enough FAAB left';
  elsif public.player_locked_this_week_private(c.player_id) then why:='His game had already started';
  elsif c.drop_player_id is not null and not public.team_holds_player_private(c.league_id,c.league_team_id,c.drop_player_id,yr) then why:='The player to drop is no longer on your roster';
  elsif c.drop_player_id is not null and public.player_locked_this_week_private(c.drop_player_id) then why:='The player to drop had already played';
  elsif c.drop_player_id is null and public.roster_room_private(c.league_id,c.league_team_id,yr)<1 then why:='Roster full';
  end if;
  if why is not null then
   update public.app_waiver_claims set status='failed',decided_at=clock_timestamp(),note=why where id=c.id;failed:=failed+1;continue;
  end if;
  begin
   if c.drop_player_id is not null then
    perform public.owner_drop_private(c.league_id,c.league_team_id,c.drop_player_id,yr,'waiver-drop:'||c.id,c.created_by,'Dropped for a waiver claim');
   end if;
   result:=public.acquire_offseason_player_private(jsonb_build_object('league_id',c.league_id,'player_id',c.player_id,'league_team_id',c.league_team_id,
     'season',yr,'salary',greatest(c.bid,1),'years',1,'acquisition_type','app_waiver','idempotency_key','waiver:'||c.id,
     'notes','Won on waivers for $'||c.bid||' FAAB'),c.created_by);
   insert into public.faab_ledger(league_id,league_team_id,season,amount,reason,ref_id,note)
   values(c.league_id,c.league_team_id,yr,-c.bid,'waiver',c.id,'Waiver win') on conflict do nothing;
   update public.app_waiver_claims set status='won',decided_at=clock_timestamp(),winning_team_id=c.league_team_id,winning_bid=c.bid,
     contract_id=(result->>'contract_agreement_id')::uuid where id=c.id;
   won:=won+1;
  exception when others then
   update public.app_waiver_claims set status='failed',decided_at=clock_timestamp(),note='Not processed: '||left(sqlerrm,120) where id=c.id;failed:=failed+1;
  end;
 end loop;
 return jsonb_build_object('processed',won+lost+failed,'won',won,'lost',lost,'failed',failed);
end$$;
revoke all on function public.process_due_waivers(uuid) from public,anon;
grant execute on function public.process_due_waivers(uuid) to authenticated,service_role;

create or replace function public.trade_window_closed_private(p_league_id uuid) returns boolean
language sql stable security definer set search_path=pg_catalog,public as $$
 with s as (
  select nullif(substring(coalesce(trade_deadline,'') from '\d+'),'')::int as deadline
  from public.league_ai_settings where league_id=p_league_id
 ), today as (
  select (now() at time zone 'America/New_York')::date as d
 ), yr as (  -- the season today belongs to (January and February are last season's)
  select case when extract(month from d)>=3 then extract(year from d)::int else extract(year from d)::int-1 end as season from today
 ), reopen as (  -- the Monday after the Super Bowl
  select coalesce((select max(g.gameday) from public.nfl_games g, yr where g.season=yr.season and g.game_type='SB'),
                  (select make_date(season+1,2,1) + ((7-extract(dow from make_date(season+1,2,1))::int)%7) + 7 from yr))::date + 1 as d
 ), wk as (
  select (date_trunc('day',now() at time zone 'America/New_York')
          - make_interval(days=>((extract(isodow from now() at time zone 'America/New_York')::int-2+7)%7)))::date as tuesday
 ), cur as (  -- this regular-season week; past the last one, the season's last week
  select coalesce((select min(g.week) from public.nfl_games g, wk, yr where g.season=yr.season and g.gameday>=wk.tuesday and g.week<=18
                   and coalesce(g.game_type,'REG')='REG'),
                  (select max(g.week)+1 from public.nfl_games g, yr where g.season=yr.season and coalesce(g.game_type,'REG')='REG')) as week
 )
 select coalesce((select deadline from s) < (select week from cur), false) and (select d from today) < (select d from reopen)
$$;
revoke all on function public.trade_window_closed_private(uuid) from public,anon,authenticated,service_role;

-- IR: keep the checked call, and add the injury rule in front of it.
do $$ begin
 if not exists(select 1 from pg_proc where proname='persist_injured_reserve_assignment_base_private') then
  alter function public.persist_injured_reserve_assignment_authenticated(jsonb) rename to persist_injured_reserve_assignment_base_private;
 end if;
end $$;
revoke all on function public.persist_injured_reserve_assignment_base_private(jsonb) from public,anon,authenticated,service_role;

create or replace function public.persist_injured_reserve_assignment_authenticated(p_request jsonb) returns jsonb
language plpgsql security definer set search_path=pg_catalog,public as $$
declare status text;
begin
 select lower(btrim(coalesce(p.injury_status,''))) into status from public.nfl_players p where p.sleeper_id=nullif(btrim(p_request->>'player_id'),'');
 if coalesce(status,'') not in('questionable','q','doubtful','d','out','o','ir','pup','nfi','sus','suspended','dtd') then
  raise exception 'ir_not_injured';
 end if;
 return public.persist_injured_reserve_assignment_base_private(p_request);
end$$;
revoke all on function public.persist_injured_reserve_assignment_authenticated(jsonb) from public,anon,service_role;
grant execute on function public.persist_injured_reserve_assignment_authenticated(jsonb) to authenticated;
