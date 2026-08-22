-- Media Compiler job queue.
-- Worker claims rows via public.claim_render_job (FOR UPDATE SKIP LOCKED).
-- Dashboard Database Webhook (UPDATE on status COMPLETED|FAILED) POSTs to Make.com.
-- Make scenario: Custom webhook → parse record.output.master_url / record.output.shorts.

create table if not exists public.render_jobs (
  id uuid primary key default gen_random_uuid(),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  claimed_at timestamptz,
  finished_at timestamptz,
  script_id uuid references public.autotube_scripts (id) on delete cascade,
  user_id uuid references auth.users (id) on delete set null,
  status text not null default 'queued'
    check (status in ('queued', 'processing', 'COMPLETED', 'FAILED')),
  attempt_count integer not null default 0,
  worker_id text,
  ast jsonb not null default '{}'::jsonb,
  error_message text,
  output jsonb not null default '{}'::jsonb,
  priority integer not null default 100
);

create index if not exists render_jobs_queue_idx
  on public.render_jobs (priority, created_at)
  where status = 'queued';

create index if not exists render_jobs_script_id_idx
  on public.render_jobs (script_id);

create index if not exists render_jobs_user_id_idx
  on public.render_jobs (user_id);

alter table public.render_jobs enable row level security;

drop policy if exists "Users read own render jobs" on public.render_jobs;
create policy "Users read own render jobs"
  on public.render_jobs
  for select
  to authenticated
  using (user_id is not null and user_id = (select auth.uid()));

drop policy if exists "Users insert own render jobs" on public.render_jobs;
create policy "Users insert own render jobs"
  on public.render_jobs
  for insert
  to authenticated
  with check (user_id is not null and user_id = (select auth.uid()));

grant select, insert on public.render_jobs to authenticated;
grant all on public.render_jobs to service_role;

create or replace function public.claim_render_job(p_worker_id text)
returns setof public.render_jobs
language plpgsql
security definer
set search_path = public
as $$
declare
  claimed public.render_jobs;
begin
  if p_worker_id is null or length(btrim(p_worker_id)) = 0 then
    raise exception 'worker_id required';
  end if;

  update public.render_jobs as j
  set
    status = 'processing',
    worker_id = p_worker_id,
    claimed_at = now(),
    updated_at = now(),
    attempt_count = j.attempt_count + 1
  where j.id = (
    select r.id
    from public.render_jobs as r
    where r.status = 'queued'
    order by r.priority asc, r.created_at asc
    for update skip locked
    limit 1
  )
  returning * into claimed;

  if claimed.id is null then
    return;
  end if;

  return next claimed;
end;
$$;

revoke all on function public.claim_render_job(text) from public, anon, authenticated;
grant execute on function public.claim_render_job(text) to service_role;
