-- Players reported stepping away from football (api/player_news.py): matching news headlines, and one flag per player
-- while the reports stand. The status watcher on the VM fills both every 15 minutes; the app reads them.
begin;

create table if not exists public.nfl_player_news (
  id bigint generated always as identity primary key,
  sleeper_id text not null,
  kind text not null,                 -- 'away' (retiring / stepping away) or 'back' (says he's not leaving)
  title text not null,
  source text not null,
  url text not null,
  published_at timestamptz not null,
  seen_at timestamptz not null default now(),
  unique (sleeper_id, url)
);
create index if not exists nfl_player_news_player_idx on public.nfl_player_news (sleeper_id, published_at desc);

create table if not exists public.nfl_player_flags (
  sleeper_id text primary key,
  flag text not null default 'Away',
  since timestamptz,                  -- the first headline
  last_seen timestamptz,              -- the newest headline
  title text,
  source text,
  url text,
  flagged_at timestamptz not null default now(),
  cleared_at timestamptz              -- set when he's back, officially retired, or the reports go stale
);

alter table public.nfl_player_news enable row level security;
alter table public.nfl_player_flags enable row level security;
do $$
declare t text;
begin
  foreach t in array array['nfl_player_news','nfl_player_flags'] loop
    execute format('drop policy if exists %I on public.%I', t||'_authenticated_read', t);
    execute format('create policy %I on public.%I for select to authenticated using (true)', t||'_authenticated_read', t);
    execute format('grant select on public.%I to authenticated', t);
  end loop;
end$$;

commit;
