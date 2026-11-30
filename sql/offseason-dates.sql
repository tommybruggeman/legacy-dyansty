-- Rookie draft and FA auction start times (Settings > League Tools > Rules). Safe to run more than once.
alter table public.league_ai_settings add column if not exists rookie_draft_at text not null default '';
alter table public.league_ai_settings add column if not exists fa_auction_at text not null default '';
