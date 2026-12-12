BEGIN;
CREATE FUNCTION public.timebox_probe_invite(event jsonb) RETURNS jsonb
LANGUAGE sql SET search_path = '' AS $$
    SELECT CASE WHEN event->'user'->>'email' = 'invited@example.org'
        AND event->'user'->'app_metadata'->>'provider' = 'google'
        THEN '{}'::jsonb
        ELSE '{"error":{"message":"Timebox proof: invitation required","http_code":403}}'::jsonb
    END;
$$;
REVOKE ALL ON FUNCTION public.timebox_probe_invite(jsonb) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.timebox_probe_invite(jsonb) TO supabase_auth_admin;
COMMIT;
