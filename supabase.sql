-- یک بار در Supabase > SQL Editor اجرا کنید
create table if not exists mitra_state (id int primary key, data text not null);
create table if not exists mitra_blobs (key text primary key, data text not null);
alter table mitra_state enable row level security;   -- فقط کلید service_role (سرور) دسترسی دارد
alter table mitra_blobs enable row level security;
