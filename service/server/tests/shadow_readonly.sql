-- Operator only, on an already-authorized read-only PostgreSQL session.
-- One Israeli market window per invocation. No URLs, account data or chat records.
BEGIN READ ONLY;
SET LOCAL statement_timeout='5s';
SET LOCAL lock_timeout='500ms';
SET LOCAL TIME ZONE 'UTC';
WITH bounds AS (
 SELECT (:'day'::date + time '13:14') AT TIME ZONE 'Asia/Jerusalem' AS lo,
        (:'day'::date + time '20:03') AT TIME ZONE 'Asia/Jerusalem' AS hi
), scoped AS (
 SELECT source_key, event_id, provider_id, content_hash, collected_at, body_json::jsonb AS doc
 FROM ne_sources, bounds
 WHERE provider_id IN ('eia','federal_reserve','bls','ecb','yahoo_priority','scanner_yahoo')
   AND collected_at::timestamptz >= lo AND collected_at::timestamptz < hi
)
SELECT json_build_object('key',source_key,'cluster',event_id,'provider',provider_id,
 'digest',content_hash,'received',collected_at,'published',doc->>'published_at',
 'kind',doc->>'event_type','publisher',doc->>'publisher',
 'title',doc->>'title','excerpt',doc->>'source_excerpt')
FROM scoped WHERE doc->>'rights'='approved' AND doc->>'provider_id'=provider_id
ORDER BY collected_at,source_key;
ROLLBACK;
