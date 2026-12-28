-- Open bids no longer block an instant add (Tommy, 2026-12-28: "make sure we can pick up players who are eligible
-- immediately"). A bid placed Monday before the Sunday/Monday window shipped (or Sunday before 3 AM for the Wednesday run)
-- made add_free_agent_authenticated refuse with player_on_waivers, so nobody could add that player until Wednesday,
-- after his game. While free agency is open, the first owner to tap Add $1 gets him and any open bids on him are cancelled.
create or replace function public.add_free_agent_authenticated(p_request jsonb) returns jsonb
language plpgsql security definer set search_path=pg_catalog,public as $$
declare actor uuid:=public.require_authenticated_user();lid uuid:=(p_request->>'league_id')::uuid;me uuid;yr int;
 pid text:=p_request->>'player_id';drop_pid text:=nullif(p_request->>'drop_player_id','');k text:='owner-add:'||gen_random_uuid();result jsonb;
begin
 perform public.app_switch_private(lid);
 me:=public.my_league_team_private(lid);
 if me is null then raise exception 'not_a_team_owner';end if;
 if not public.free_agency_open_private() then raise exception 'free_agency_closed';end if;
 yr:=public.active_season_private(lid);
 perform pg_advisory_xact_lock(hashtextextended('waivers:'||lid,0));
 if public.player_has_live_contract_private(lid,pid,yr) then raise exception 'player_taken';end if;
 if public.player_locked_this_week_private(pid) then raise exception 'player_locked';end if;
 if drop_pid is not null then perform public.owner_drop_private(lid,me,drop_pid,yr,k||':drop',actor,'Dropped for a free agent in the app');end if;
 if public.roster_room_private(lid,me,yr)<1 then raise exception 'roster_full';end if;
 -- Free agency is first come, first served: an open bid on him (placed before the window opened) is cancelled, not a block.
 update public.app_waiver_claims set status='cancelled',decided_at=clock_timestamp(),note='Signed in free agency before the bid ran'
  where league_id=lid and player_id=pid and status='pending';
 result:=public.acquire_offseason_player_private(jsonb_build_object('league_id',lid,'player_id',pid,'league_team_id',me,'season',yr,'salary',1,'years',1,
   'acquisition_type','app_free_agent','idempotency_key',k,'notes','Free agent added in the app'),actor);
 return jsonb_build_object('contract_id',result->>'contract_agreement_id','salary',1);
end$$;
