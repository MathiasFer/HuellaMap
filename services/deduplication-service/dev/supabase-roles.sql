-- What a Supabase project already has and matters here: the roles of its HTTP API and the schema of the extensions.
CREATE ROLE anon NOLOGIN;
CREATE ROLE authenticated NOLOGIN;
CREATE SCHEMA extensions;
GRANT USAGE ON SCHEMA extensions TO anon, authenticated;
