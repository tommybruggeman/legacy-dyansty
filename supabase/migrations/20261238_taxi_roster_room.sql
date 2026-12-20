-- Taxi rookies counted against the roster (Tommy, 2026-12-20: Connor couldn't add a free agent on Sunday).
-- The app's taxi squad lives in rookie_taxi_assignments (what team pages and the Add sheet read), but roster room and the
-- lineup "can't start a taxi player" check only looked at season_roster_assignments, which has no 2026 rows. So every team
-- with a taxi rookie looked one player over the 22 spots: the Add sheet said "pick who to drop", the server then said
-- "roster full", and taxi rookies could be put in a lineup. Both checks now read the taxi squad too.

create or replace function public.on_taxi_private(p_league_id uuid,p_season int,p_player_id text) returns boolean
language sql stable security definer set search_path=pg_catalog,public as $$
 select exists(select 1 from public.rookie_taxi_assignments ta join public.league_seasons ls on ls.id=ta.league_season_id and ls.league_id=ta.league_id
               where ta.league_id=p_league_id and ls.season=p_season and ta.player_id=p_player_id and ta.locked and ta.unlocked_at is null)
$$;
revoke all on function public.on_taxi_private(uuid,int,text) from public,anon,authenticated;
grant execute on function public.on_taxi_private(uuid,int,text) to service_role;

create or replace function public.roster_room_private(p_league_id uuid,p_team_id uuid,p_season int) returns int
language sql stable security definer set search_path=pg_catalog,public as $$
 select (select count(*)::int from public.league_ai_settings x, jsonb_array_elements_text(x.roster_positions) s
          where x.league_id=p_league_id and s not in('TAXI','IR'))
      - (select count(*)::int from public.contract_agreements a join public.contract_seasons cs on cs.contract_id=a.id
          where a.league_id=p_league_id and a.league_team_id=p_team_id and a.status='active' and a.superseded_by_contract_id is null
            and cs.season=p_season and cs.obligation_status='active'
            and not exists(select 1 from public.season_roster_assignments r join public.league_seasons ls on ls.id=r.league_season_id
                           where ls.league_id=p_league_id and ls.season=p_season and r.sleeper_player_id=a.player_id and r.roster_designation='taxi')
            and not public.on_taxi_private(p_league_id,p_season,a.player_id)
            and not exists(select 1 from public.cap_adjustments c where c.league_id=p_league_id and c.season=p_season
                           and c.adjustment_type='ir_adjustment' and c.sleeper_player_id=a.player_id))
$$;

create or replace function public.save_team_lineup_private(lid uuid,tid uuid,yr int,wk int,wanted jsonb,actor uuid)
returns jsonb language plpgsql security definer set search_path=pg_catalog,public as $$
declare sid uuid;config text[];base jsonb;i int;pid text;old text;pos text;seen text[]:='{}';
begin
 if not coalesce((select enabled from public.league_app_transactions where league_id=lid),false) then raise exception 'transactions_not_enabled';end if;
 select id into sid from public.league_seasons where league_id=lid and season=yr;
 if sid is null or wk is null or wk not between 1 and 18 then raise exception 'lineup_week_invalid';end if;
 if exists(select 1 from public.nfl_games where season=yr and week=wk)
    and not exists(select 1 from public.nfl_games where season=yr and week=wk
                   and (gameday is null or gametime is null or ((gameday+gametime::time) at time zone 'America/New_York')>now()))
  then raise exception 'lineup_week_closed';end if;

 select array_agg(s order by n) into config
   from public.league_ai_settings x, jsonb_array_elements_text(x.roster_positions) with ordinality as r(s,n)
  where x.league_id=lid and s not in('BN','TAXI','IR');
 if config is null then raise exception 'lineup_slots_missing';end if;
 if jsonb_typeof(wanted)<>'array' or jsonb_array_length(wanted)<>array_length(config,1) then raise exception 'lineup_shape_invalid';end if;

 select slots into base from public.league_lineups
  where league_id=lid and league_team_id=tid and season=yr and week<=wk order by week desc limit 1;

 for i in 0..array_length(config,1)-1 loop
  if wanted->i->>'slot' is distinct from config[i+1] then raise exception 'lineup_shape_invalid';end if;
  pid:=nullif(wanted->i->>'player_id','');
  old:=case when base is not null and base->i->>'slot'=config[i+1] then nullif(base->i->>'player_id','') end;
  if pid is not null then
   if pid=any(seen) then raise exception 'lineup_duplicate';end if;
   seen:=seen||pid;
   if not public.team_holds_player_private(lid,tid,pid,yr) then raise exception 'lineup_player_not_yours';end if;
   if exists(select 1 from public.season_roster_assignments a where a.league_season_id=sid and a.sleeper_player_id=pid and a.roster_designation in('taxi','ir'))
      or public.on_taxi_private(lid,yr,pid)
      or exists(select 1 from public.cap_adjustments c where c.league_id=lid and c.season=yr and c.adjustment_type='ir_adjustment' and c.sleeper_player_id=pid)
    then raise exception 'lineup_player_inactive';end if;
   select p.position into pos from public.nfl_players p where p.sleeper_id=pid;
   if not public.lineup_slot_fits_private(config[i+1],coalesce(pos,case when pid ~ '^[A-Z]{2,3}$' then 'DEF' end)) then raise exception 'lineup_slot_mismatch';end if;
  end if;
  if pid is distinct from old then
   if (pid is not null and public.player_locked_for_week_private(pid,yr,wk)) or (old is not null and public.player_locked_for_week_private(old,yr,wk))
    then raise exception 'lineup_player_locked';end if;
  end if;
 end loop;

 insert into public.league_lineups(league_id,league_team_id,season,week,slots,updated_by)
 values(lid,tid,yr,wk,wanted,actor)
 on conflict(league_id,league_team_id,season,week) do update set slots=excluded.slots,updated_by=excluded.updated_by,updated_at=clock_timestamp();
 return jsonb_build_object('week',wk,'slots',wanted);
end$$;

revoke all on function public.save_team_lineup_private(uuid,uuid,int,int,jsonb,uuid) from public,anon,authenticated;
