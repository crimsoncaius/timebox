CREATE SCHEMA auth;
ALTER ROLE postgres SET search_path TO auth, public;

CREATE FUNCTION public.check_invite(event jsonb) RETURNS jsonb LANGUAGE sql AS $$
    SELECT CASE WHEN event->'user'->>'email' IN ('first@example.org', 'second@example.org')
        THEN '{}'::jsonb
        ELSE '{"error":{"message":"Invitation required","http_code":403}}'::jsonb
    END;
$$;

CREATE FUNCTION public.probe_audience(event jsonb) RETURNS jsonb LANGUAGE sql AS $$
    SELECT jsonb_build_object('claims', CASE WHEN event->'claims'->>'client_id' IS NOT NULL
        THEN event->'claims' || jsonb_build_object(
            'aud', 'https://timebox.example/mcp',
            'resource_seen', position('https://timebox.example/mcp' in event::text) > 0
                OR position('https://other.example/mcp' in event::text) > 0
        )
        ELSE event->'claims' END);
$$;
