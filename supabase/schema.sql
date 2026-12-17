create table if not exists public.student_progress (
  user_id uuid not null references auth.users (id) on delete cascade,
  lesson_table text not null,
  row_id integer not null,
  score double precision not null default 0 check (score >= 0),
  xp integer not null default 0 check (xp >= 0),
  completed boolean not null default false,
  activity_completed boolean not null default false,
  completed_at timestamptz,
  updated_at timestamptz not null default now(),
  primary key (user_id, lesson_table, row_id)
);

create index if not exists student_progress_updated_at_idx
  on public.student_progress (updated_at desc);

alter table public.student_progress enable row level security;

drop policy if exists "Students read their own progress" on public.student_progress;
create policy "Students read their own progress"
  on public.student_progress for select to authenticated
  using (auth.uid() = user_id);

drop policy if exists "Students insert their own progress" on public.student_progress;
create policy "Students insert their own progress"
  on public.student_progress for insert to authenticated
  with check (auth.uid() = user_id);

drop policy if exists "Students update their own progress" on public.student_progress;
create policy "Students update their own progress"
  on public.student_progress for update to authenticated
  using (auth.uid() = user_id)
  with check (auth.uid() = user_id);

create or replace function public.record_student_progress(
  p_lesson_table text,
  p_row_id integer,
  p_completed boolean,
  p_activity_completed boolean,
  p_score double precision
)
returns table (
  user_id uuid,
  lesson_table text,
  row_id integer,
  score double precision,
  xp integer,
  completed boolean,
  activity_completed boolean,
  completed_at timestamptz,
  updated_at timestamptz,
  xp_awarded integer
)
language plpgsql
security invoker
set search_path = ''
as $$
declare
  current_record public.student_progress%rowtype;
  inserted_count integer;
  award integer := 0;
  caller_id uuid := auth.uid();
begin
  if caller_id is null then
    raise exception 'Authentication required';
  end if;
  if p_lesson_table is null or p_row_id is null or p_score < 0 then
    raise exception 'Invalid progress data';
  end if;

  insert into public.student_progress (
    user_id, lesson_table, row_id, score, xp, completed,
    activity_completed, completed_at, updated_at
  )
  values (
    caller_id, p_lesson_table, p_row_id, p_score,
    case when p_completed then 10 else 0 end,
    p_completed, p_activity_completed,
    case when p_completed then now() else null end, now()
  )
  on conflict (user_id, lesson_table, row_id) do nothing;
  get diagnostics inserted_count = row_count;

  if inserted_count = 1 then
    award := case when p_completed then 10 else 0 end;
  else
    select * into current_record
    from public.student_progress as progress
    where progress.user_id = caller_id
      and progress.lesson_table = p_lesson_table
      and progress.row_id = p_row_id
    for update;

    award := case when p_completed and not current_record.completed then 10 else 0 end;
    update public.student_progress as progress
    set score = greatest(progress.score, p_score),
        xp = progress.xp + award,
        completed = progress.completed or p_completed,
        activity_completed = progress.activity_completed or p_activity_completed,
        completed_at = coalesce(
          progress.completed_at,
          case when p_completed then now() else null end
        ),
        updated_at = now()
    where progress.user_id = caller_id
      and progress.lesson_table = p_lesson_table
      and progress.row_id = p_row_id
    returning * into current_record;
  end if;

  if inserted_count = 1 then
    select * into current_record
    from public.student_progress as progress
    where progress.user_id = caller_id
      and progress.lesson_table = p_lesson_table
      and progress.row_id = p_row_id;
  end if;

  return query select
    current_record.user_id,
    current_record.lesson_table,
    current_record.row_id,
    current_record.score,
    current_record.xp,
    current_record.completed,
    current_record.activity_completed,
    current_record.completed_at,
    current_record.updated_at,
    award;
end;
$$;

grant select, insert, update on public.student_progress to authenticated;
grant execute on function public.record_student_progress(text, integer, boolean, boolean, double precision)
  to authenticated;
