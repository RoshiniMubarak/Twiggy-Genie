create table users (id serial primary key, email text unique, password_hash text,
  diet text not null check (diet in ('veg','jain','eggetarian','nonveg')),
  allergens text[] not null default '{}', city text not null,
  lat float8 not null, lng float8 not null, budget int not null);
create table tokens (token_hash text primary key, user_id int not null references users);
create table restaurants (id text primary key, name text, city text, cuisine text,
  description text, lat float8, lng float8, rating float8, open_hours text,
  is_open boolean, price_band int);
create table dishes (id text primary key, restaurant_id text references restaurants,
  name text, veg_type text, jain_friendly boolean, spice_level int,
  allergens text[], price int, prep_minutes int, rating float8);
create table cart_items (user_id int references users, dish_id text references dishes,
  qty int check (qty > 0), primary key (user_id, dish_id));
create table previews (id uuid primary key default gen_random_uuid(),
  user_id int references users, cart_hash text, expires_at timestamptz,
  used boolean not null default false);
create table orders (id serial primary key, user_id int references users,
  items jsonb, total int, eta_minutes int,
  placed_at timestamptz default now(), cancelled_at timestamptz);