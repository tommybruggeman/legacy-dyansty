"""Shared authenticated canonical roster, cap, dead-cap, and activity reads."""
from __future__ import annotations
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Mapping, MutableMapping

class CanonicalTeamStateError(RuntimeError): pass
def _text(value: Any)->str:
    # pandas turns a column a row lacks into float NaN, which is truthy and
    # stringifies to "nan". That leaked into the cap panel as "+$12 from nan".
    if value is None or value!=value:return ""
    return str(value or "").strip()
def _money(value: Any)->Decimal:
    try:return Decimal(str(value or 0))
    except (InvalidOperation,ValueError,TypeError):return Decimal("0")

def roster_designation(row:Mapping[str,Any])->str|None:
    value=_text(row.get("roster_designation")).lower()
    return value if value in {"taxi","ir"} else None

def load_team_state(client:Any,league_id:str,season:int,league_team_id:str|None=None)->dict[str,Any]:
    if client is None or not _text(league_id):raise CanonicalTeamStateError("Canonical team state requires an authenticated client and league")
    request={"league_id":str(league_id),"season":int(season)}
    if _text(league_team_id):request["league_team_id"]=str(league_team_id)
    try:payload=client.rpc("read_canonical_team_state_authenticated",{"p_request":request}).execute().data
    except Exception as exc:
        # Background jobs (service key, no signed-in owner) read the whole league through the jobs reader
        # (read_canonical_team_state_for_jobs, already in the database, service_role only). Team-scoped requests
        # never fall back, so a job can't get other teams' rows where it asked for one team.
        if _text(league_team_id):raise CanonicalTeamStateError("Canonical team state authorization/read failed") from exc
        try:payload=client.rpc("read_canonical_team_state_for_jobs",{"p_league_id":str(league_id),"p_season":int(season)}).execute().data
        except Exception:raise CanonicalTeamStateError("Canonical team state authorization/read failed") from exc
    if not isinstance(payload,Mapping) or payload.get("schema")!="canonical-team-state-v1":raise CanonicalTeamStateError("Canonical team state returned an invalid payload")
    if str(payload.get("league_id"))!=str(league_id) or int(payload.get("season",0))!=int(season):raise CanonicalTeamStateError("Canonical team state returned mismatched authority")
    result=dict(payload)
    for key in("teams","roster","dead_cap","activity","cap_adjustments","draft_picks"):
        if not isinstance(result.get(key),list):raise CanonicalTeamStateError(f"Canonical team state omitted {key}")
    retained=[dict(row)for row in result.get("retained_salary",[])if isinstance(row,Mapping)]
    retained_by_contract={}
    for row in retained:retained_by_contract[str(row.get("contract_agreement_id"))]=retained_by_contract.get(str(row.get("contract_agreement_id")),Decimal("0"))+_money(row.get("amount"))
    result["roster"]=[{**row,"cap_hit":max(Decimal("0"),_money(row.get("cap_hit"))-retained_by_contract.get(str(row.get("contract_agreement_id")),Decimal("0")))}for row in result["roster"]]
    result["roster"]=_nfl_positions(client,result["roster"])
    displayed_retained=[row for row in retained if not _text(league_team_id)or _text(row.get("retaining_league_team_id"))==_text(league_team_id)]
    result["dead_cap"]=[*result["dead_cap"],*[{**row,"league_team_id":row.get("retaining_league_team_id"),"player_name":_text(row.get("player_name"))or _text(row.get("player_id"))or"Player","adjustment_type":"trade_retained_salary"}for row in displayed_retained]]
    return result

class JobsClient:
    """A service-key Supabase client that reads team state the way background jobs must.

    read_canonical_team_state_authenticated needs a signed-in owner, so a job holding the service key (the
    lock screen watcher, push alerts) gets CanonicalTeamStateError from it. This wrapper sends that one call
    to read_canonical_team_state_for_jobs (whole league) and passes every other call straight through."""

    def __init__(self, client: Any):
        self._client = client

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)

    def rpc(self, name: str, params: Mapping[str, Any] | None = None, *args: Any, **kwargs: Any) -> Any:
        if name == "read_canonical_team_state_authenticated":
            req = (params or {}).get("p_request") or {}
            return self._client.rpc("read_canonical_team_state_for_jobs",
                                    {"p_league_id": str(req.get("league_id")), "p_season": int(req.get("season") or 0)})
        return self._client.rpc(name, params, *args, **kwargs)


def jobs_client(client: Any) -> Any:
    """Wrap a service-key client once (wrapping twice is harmless)."""
    return client if isinstance(client, JobsClient) else JobsClient(client)

def _nfl_positions(client:Any,roster:list[dict[str,Any]])->list[dict[str,Any]]:
    """Each player's position from nfl_players (kept current from the NFL feeds), the same one lineup slots check.
    The team-state read takes it from player_universe, an older snapshot that had players at the wrong position
    (Dylan Sampson and Tyler Allgeier showed as WR, 2026-12-13). Falls back to the snapshot when a player is missing."""
    ids=sorted({_text(r.get("sleeper_player_id"))for r in roster if _text(r.get("sleeper_player_id"))})
    found:dict[str,str]={}
    try:
        for i in range(0,len(ids),200):
            for r in client.table("nfl_players").select("sleeper_id,position").in_("sleeper_id",ids[i:i+200]).execute().data or[]:
                if _text(r.get("position")):found[_text(r.get("sleeper_id"))]=_text(r.get("position"))
    except Exception:
        return roster
    return[{**row,"pos":found.get(_text(row.get("sleeper_player_id")))or row.get("pos")}for row in roster]

def _normalized_roster(rows):
    return[{**r,"owner":r.get("owner_name"),"owner_team_name":r.get("team_name"),"player":r.get("player_name"),"player_position":r.get("pos"),"sleeper_id":r.get("sleeper_player_id"),"salary":r.get("cap_hit",r.get("salary")),"years":r.get("contract_years_left"),"roster_designation":roster_designation(r)}for r in rows]
def _normalized_activity(rows):
    return[{**r,"owner":r.get("owner_name"),"player":r.get("player_name"),"tx_type":r.get("action"),"acquisition":"added" if r.get("action")=="add" else "dropped","ts":r.get("effective_at")or r.get("created_at"),"_source":"contract_events","_canonical_event_id":r.get("id")}for r in rows]

def state_roster(state:Mapping[str,Any])->list[dict[str,Any]]:return _normalized_roster(state["roster"])
def state_activity(state:Mapping[str,Any],limit:int=500)->list[dict[str,Any]]:return _normalized_activity(state["activity"][:limit])
def dead_cap_display_rows(rows:Iterable[Mapping[str,Any]])->list[tuple[str,Decimal]]:
    """Return the only two values authorized for Dead Cap presentation."""
    return [((_text(row.get("player_name")) or "Player")+(f" — Retained Salary ({row.get('season')})"if row.get("adjustment_type")=="trade_retained_salary"else""),_money(row.get("amount")))for row in rows if row.get("adjustment_type")in{"dropped_player_charge","trade_retained_salary"}]
def cap_adjustment_display_rows(rows:Iterable[Mapping[str,Any]])->list[tuple[str,str|None]]:
    displayed=[]
    for row in rows:
        adjustment_type=row.get("adjustment_type")
        if adjustment_type=="trade_carryover":
            amount=_money(row.get("amount"));absolute=abs(amount);currency=f"${absolute:.0f}"if absolute==absolute.to_integral_value()else f"${absolute:.2f}"
            counterparty=_text(row.get("counterparty_owner"))
            if amount>0:label=f"{currency} to {counterparty}"if counterparty else f"{currency} cap traded away"
            elif amount<0:label=f"+{currency} from {counterparty}"if counterparty else f"+{currency} cap received"
            else:label="$0 cap trade"
            displayed.append((label,None))
        elif adjustment_type in{"dropped_player_charge","trade_retained_salary"}:
            label,amount=dead_cap_display_rows([row])[0]
            displayed.append((label,f"${amount:.2f}"))
    return displayed
def state_cap_adjustments(state:Mapping[str,Any])->list[dict[str,Any]]:
    canonical=list(state["dead_cap"]);keys={(str(r.get("league_team_id")),_text(r.get("player_id")).casefold(),int(r.get("season")or 0))for r in canonical};merged=list(canonical)
    for raw in state["cap_adjustments"]:
        row=dict(raw);key=(str(row.get("league_team_id")),_text(row.get("sleeper_player_id")).casefold(),int(row.get("season")or 0))
        if row.get("adjustment_type")=="dropped_player_charge" and key in keys:continue
        merged.append(row)
    return merged
def load_canonical_roster(client,league_id,season,league_team_id=None):return state_roster(load_team_state(client,league_id,season,league_team_id))
def load_canonical_dead_cap(client,league_id,season,league_team_id=None):return list(load_team_state(client,league_id,season,league_team_id)["dead_cap"])
def load_team_cap_adjustments(client,league_id,season,league_team_id=None):return state_cap_adjustments(load_team_state(client,league_id,season,league_team_id))
def load_canonical_activity(client,league_id,limit=500,*,season,league_team_id=None):return state_activity(load_team_state(client,league_id,season,league_team_id),limit)

def invalidate_team_state_session_cache(session_state:MutableMapping[str,Any])->int:
    value=int(session_state.get("team_state_cache_epoch",0))+1;session_state["team_state_cache_epoch"]=value;return value

def merge_activity(canonical_rows:Iterable[Mapping[str,Any]],legacy_rows:Iterable[Mapping[str,Any]])->list[dict[str,Any]]:
    canonical=[dict(r)for r in canonical_rows];keys={(str(r.get("league_team_id")or""),_text(r.get("player_id")or r.get("player_name")).casefold(),_text(r.get("action")).casefold())for r in canonical};merged=list(canonical);seen={_text(r.get("id")or r.get("idempotency_key"))for r in canonical}
    for raw in legacy_rows:
        row=dict(raw);identity=_text(row.get("id")or row.get("idempotency_key"))
        if identity and identity in seen:continue
        action=_text(row.get("action")or row.get("tx_type")or row.get("acquisition")).casefold();action="add"if action in{"add","added","sign","signed","waiver","free_agent"}else("drop"if action in{"drop","dropped","released"}else action)
        player=_text(row.get("player_id")or row.get("player_sleeper_id")or row.get("player_name")or row.get("player")).casefold();team=str(row.get("league_team_id")or"")
        if action in{"add","drop"}and any(action==k[2]and player==k[1]and(not team or team==k[0])for k in keys):continue
        merged.append(row)
        if identity:seen.add(identity)
    return merged

def calculate_team_financials(roster_rows,adjustment_rows,*,salary_cap,league_team_id=None,owner_name=None):
    team_id=_text(league_team_id);owner=_text(owner_name).casefold()
    def belongs(r):return(bool(team_id)and _text(r.get("league_team_id"))==team_id)or(bool(owner)and owner in{_text(r.get("owner")or r.get("owner_name")).casefold(),_text(r.get("team_name")or r.get("owner_team_name")).casefold()})
    roster=[r for r in roster_rows if belongs(r)];adjustments=[r for r in adjustment_rows if belongs(r)];active=sum((_money(r.get("cap_hit",r.get("salary")))for r in roster),Decimal("0"));total=sum((_money(r.get("amount"))for r in adjustments),Decimal("0"));dead=sum((_money(r.get("amount"))for r in adjustments if r.get("adjustment_type")=="dropped_player_charge"),Decimal("0"));cap=_money(salary_cap);used=active+total
    return{"active_salary":active,"dead_cap":dead,"adjustments":total,"cap_used":used,"cap_space":cap-used}
