-- Download tracking: how people find the app, and what visitors who aren't in the league do.
-- 1. app_store_daily: Apple's daily App Store numbers (downloads and discovery by source), filled by
--    scripts/app_store_analytics.py from the App Store Connect Analytics Reports API (GitHub Actions, daily).
-- 2. app_visitors + app_visitor_events: an anonymous install id for anyone using the app while signed out
--    (screens, time, sign-in attempts, "How did you find us?").
-- 3. app_link_clicks: our own share link (GET /get on the Legacy API) logs each click, then sends people to the App Store.
-- Only accounts in app_activity_viewers can read any of it (the same rule as Owner activity).
-- Safe to run more than once.

-- 1. Apple's numbers ------------------------------------------------------------------------------
create table if not exists public.app_store_daily (
  key text primary key,                       -- instance + every field below, so a rerun never double counts
  instance_id text not null,
  report text not null,                       -- downloads | discovery | web_preview | installs | sessions
  detailed boolean not null default false,    -- detailed rows have referrers/campaigns but hide groups under 5 people
  granularity text not null default 'DAILY',  -- DAILY | WEEKLY | MONTHLY (date = first day of the period)
  day date not null,
  event text not null default '',             -- download type, or Impression / Page view / Tap
  engagement text not null default '',
  source_type text not null default '',
  source_info text not null default '',       -- referring website or app (detailed only)
  campaign text not null default '',          -- ct= campaign token (detailed only)
  page_type text not null default '',
  page_title text not null default '',
  territory text not null default '',
  device text not null default '',
  counts integer not null default 0,
  unique_counts integer,
  fetched_at timestamptz not null default now()
);
create index if not exists app_store_daily_day_idx on public.app_store_daily (day, report);

create table if not exists public.app_store_sync (
  id text primary key default 'apple',
  ran_at timestamptz,
  status text,
  note text
);

-- 2. Visitors (signed out) --------------------------------------------------------------------------
create table if not exists public.app_visitors (
  install_id text primary key check (char_length(install_id) between 8 and 64),
  first_seen timestamptz not null default now(),
  last_seen timestamptz not null default now(),
  build text,
  version text,
  os text,
  device text,
  locale text,
  tz text,
  found_via text,
  found_words text,
  found_at timestamptz,
  user_id uuid,                               -- set once this install signs in
  signed_in_at timestamptz
);

create table if not exists public.app_visitor_events (
  id bigserial primary key,
  install_id text not null,
  at timestamptz not null default now(),
  kind text not null check (char_length(kind) <= 30),
  screen text check (char_length(screen) <= 120),
  seconds integer not null default 0 check (seconds between 0 and 3600),
  detail jsonb check (detail is null or octet_length(detail::text) <= 600)
);
create index if not exists app_visitor_events_install_idx on public.app_visitor_events (install_id, at);
create index if not exists app_visitor_events_at_idx on public.app_visitor_events (at);

-- 3. Share link clicks -----------------------------------------------------------------------------
create table if not exists public.app_link_clicks (
  id bigserial primary key,
  at timestamptz not null default now(),
  src text check (char_length(src) <= 60),
  referer text check (char_length(referer) <= 300),
  visitor text check (char_length(visitor) <= 32),  -- a salted hash of network + browser, to count repeat clicks
  device text check (char_length(device) <= 40),
  lang text check (char_length(lang) <= 40)
);
create index if not exists app_link_clicks_at_idx on public.app_link_clicks (at);

-- Writes: only through these two functions (callable without signing in, sizes capped), never straight into the tables.
create or replace function public.log_visitor(p_install text, p_profile jsonb, p_events jsonb)
returns integer language plpgsql security definer set search_path = public as $$
declare
  e jsonb;
  n integer := 0;
  uid uuid := auth.uid();
begin
  if p_install is null or char_length(p_install) not between 8 and 64 then return 0; end if;
  insert into app_visitors (install_id, build, version, os, device, locale, tz)
  values (p_install, left(p_profile->>'build', 20), left(p_profile->>'version', 20), left(p_profile->>'os', 40),
          left(p_profile->>'device', 40), left(p_profile->>'locale', 20), left(p_profile->>'tz', 64))
  on conflict (install_id) do update set last_seen = now(),
    build = coalesce(excluded.build, app_visitors.build), version = coalesce(excluded.version, app_visitors.version),
    os = coalesce(excluded.os, app_visitors.os), device = coalesce(excluded.device, app_visitors.device),
    locale = coalesce(excluded.locale, app_visitors.locale), tz = coalesce(excluded.tz, app_visitors.tz);
  if uid is not null then
    update app_visitors set user_id = uid, signed_in_at = coalesce(signed_in_at, now()) where install_id = p_install;
  end if;
  for e in select * from jsonb_array_elements(coalesce(p_events, '[]'::jsonb)) limit 100 loop
    if e->>'kind' = 'found' then
      update app_visitors set found_via = left(e->'detail'->>'via', 40), found_words = left(e->'detail'->>'words', 200), found_at = now()
      where install_id = p_install;
    end if;
    insert into app_visitor_events (install_id, at, kind, screen, seconds, detail)
    values (p_install,
            least(now(), greatest(now() - interval '7 days', coalesce((e->>'at')::timestamptz, now()))),
            left(coalesce(e->>'kind', 'screen'), 30), left(e->>'screen', 120),
            greatest(0, least(3600, coalesce((e->>'seconds')::integer, 0))),
            case when octet_length((e->'detail')::text) <= 600 then e->'detail' end);
    n := n + 1;
  end loop;
  return n;
exception when others then
  return n;
end $$;
revoke all on function public.log_visitor(text, jsonb, jsonb) from public;
grant execute on function public.log_visitor(text, jsonb, jsonb) to anon, authenticated;

create or replace function public.log_link_click(p_src text, p_referer text, p_visitor text, p_device text, p_lang text)
returns void language sql security definer set search_path = public as $$
  insert into app_link_clicks (src, referer, visitor, device, lang)
  values (left(p_src, 60), left(p_referer, 300), left(p_visitor, 32), left(p_device, 40), left(p_lang, 40));
$$;
revoke all on function public.log_link_click(text, text, text, text, text) from public;
grant execute on function public.log_link_click(text, text, text, text, text) to anon, authenticated;

-- Reads: the activity viewer only. --------------------------------------------------------------------
alter table public.app_store_daily enable row level security;
alter table public.app_store_sync enable row level security;
alter table public.app_visitors enable row level security;
alter table public.app_visitor_events enable row level security;
alter table public.app_link_clicks enable row level security;

drop policy if exists app_store_daily_viewer_read on public.app_store_daily;
create policy app_store_daily_viewer_read on public.app_store_daily for select to authenticated
  using (exists (select 1 from public.app_activity_viewers v where v.user_id = auth.uid()));
drop policy if exists app_store_sync_viewer_read on public.app_store_sync;
create policy app_store_sync_viewer_read on public.app_store_sync for select to authenticated
  using (exists (select 1 from public.app_activity_viewers v where v.user_id = auth.uid()));
drop policy if exists app_visitors_viewer_read on public.app_visitors;
create policy app_visitors_viewer_read on public.app_visitors for select to authenticated
  using (exists (select 1 from public.app_activity_viewers v where v.user_id = auth.uid()));
drop policy if exists app_visitor_events_viewer_read on public.app_visitor_events;
create policy app_visitor_events_viewer_read on public.app_visitor_events for select to authenticated
  using (exists (select 1 from public.app_activity_viewers v where v.user_id = auth.uid()));
drop policy if exists app_link_clicks_viewer_read on public.app_link_clicks;
create policy app_link_clicks_viewer_read on public.app_link_clicks for select to authenticated
  using (exists (select 1 from public.app_activity_viewers v where v.user_id = auth.uid()));

grant select on public.app_store_daily, public.app_store_sync, public.app_visitors, public.app_visitor_events, public.app_link_clicks to authenticated;
