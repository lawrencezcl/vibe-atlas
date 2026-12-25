-- 造物图谱 Vibe Atlas · WorkBuddy 云服务数据库结构
-- 在 WorkBuddy 云服务面板（数据库 → SQL）执行一次；user_id 统一为 auth.uid()。
-- 权限模型：登录用户只能读写自己的记录；公开只读视图可选另行开放。

-- 1) 收藏
create table if not exists public.atlas_favorites (
  user_id text not null default auth.uid(),
  slug text not null,
  created_at timestamptz not null default now(),
  primary key (user_id, slug)
);

-- 2) 我玩过
create table if not exists public.atlas_played (
  user_id text not null default auth.uid(),
  slug text not null,
  created_at timestamptz not null default now(),
  primary key (user_id, slug)
);

-- 3) 我的评分（1-5 星，按作品覆盖更新）
create table if not exists public.atlas_ratings (
  user_id text not null default auth.uid(),
  slug text not null,
  rating int not null check (rating between 1 and 5),
  updated_at timestamptz not null default now(),
  primary key (user_id, slug)
);

-- 4) 我的短评（追加式；详情页展示公开短评时可只展示最新 N 条）
create table if not exists public.atlas_comments (
  id bigserial primary key,
  user_id text not null default auth.uid(),
  slug text not null,
  author text not null default '社区用户',
  rating int not null default 5 check (rating between 1 and 5),
  text text not null check (char_length(text) between 4 and 300),
  created_at timestamptz not null default now()
);
create index if not exists atlas_comments_slug_idx on public.atlas_comments (slug, created_at desc);

-- 5) 作品提交（人工审核队列）
create table if not exists public.atlas_submissions (
  id bigserial primary key,
  user_id text not null default auth.uid(),
  payload jsonb not null,
  status text not null default 'pending',
  created_at timestamptz not null default now()
);

-- ---------- 授权与行级权限 ----------
alter table public.atlas_favorites enable row level security;
alter table public.atlas_played enable row level security;
alter table public.atlas_ratings enable row level security;
alter table public.atlas_comments enable row level security;
alter table public.atlas_submissions enable row level security;

-- 说明：WorkBuddy 云服务的数据库角色与 CloudBase 一致（匿名 anon / 登录 authenticated），
--       auth.uid() 未登录时返回 'anon' 而非 NULL，因此所有写策略都必须显式限定 to authenticated，
--       且表不得授权给 anon。
-- authenticated 角色：只能操作自己的行
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then
    raise notice 'authenticated role missing (managed by Cloud)';
  else
    execute 'grant select, insert, update, delete on public.atlas_favorites to authenticated';
    execute 'grant select, insert, update, delete on public.atlas_played to authenticated';
    execute 'grant select, insert, update, delete on public.atlas_ratings to authenticated';
    execute 'grant select, insert, delete on public.atlas_comments to authenticated';
    execute 'grant select, insert on public.atlas_submissions to authenticated';
    execute 'grant usage, select on sequence public.atlas_comments_id_seq to authenticated';
    execute 'grant usage, select on sequence public.atlas_submissions_id_seq to authenticated';
  end if;
end $$;

-- favorites
drop policy if exists atlas_fav_own on public.atlas_favorites;
create policy atlas_fav_own on public.atlas_favorites
  for all to authenticated using (user_id = auth.uid()) with check (user_id = auth.uid());

-- played
drop policy if exists atlas_played_own on public.atlas_played;
create policy atlas_played_own on public.atlas_played
  for all to authenticated using (user_id = auth.uid()) with check (user_id = auth.uid());

-- ratings
drop policy if exists atlas_rating_own on public.atlas_ratings;
create policy atlas_rating_own on public.atlas_ratings
  for all to authenticated using (user_id = auth.uid()) with check (user_id = auth.uid());

-- comments：本人可读写；已登录用户可读所有人的短评（公开反馈）
drop policy if exists atlas_comment_read on public.atlas_comments;
create policy atlas_comment_read on public.atlas_comments
  for select to authenticated using (true);
drop policy if exists atlas_comment_insert on public.atlas_comments;
create policy atlas_comment_insert on public.atlas_comments
  for insert to authenticated with check (user_id = auth.uid());
drop policy if exists atlas_comment_delete on public.atlas_comments;
create policy atlas_comment_delete on public.atlas_comments
  for delete to authenticated using (user_id = auth.uid());

-- submissions：本人可插入、可查看自己的提交
drop policy if exists atlas_submission_own on public.atlas_submissions;
create policy atlas_submission_own on public.atlas_submissions
  for all to authenticated using (user_id = auth.uid()) with check (user_id = auth.uid());
