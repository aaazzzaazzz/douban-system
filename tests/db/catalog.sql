-- 仅统计 public 业务表。定义包含自动索引、列顺序、排序、空值位置和谓词。
WITH t AS (
 SELECT oid, relname, relrowsecurity FROM pg_class
 WHERE relnamespace = 'public'::regnamespace AND relkind = 'r'
), c AS (
 SELECT t.relname AS tab, a.attname AS col, format_type(a.atttypid,a.atttypmod) AS typ,
        a.attnotnull AS required, a.attidentity AS identity_kind, a.attgenerated AS generated,
        pg_get_expr(d.adbin,d.adrelid) AS expression, a.attnum AS pos
 FROM t JOIN pg_attribute a ON a.attrelid=t.oid
 LEFT JOIN pg_attrdef d ON d.adrelid=t.oid AND d.adnum=a.attnum
 WHERE a.attnum > 0 AND NOT a.attisdropped
), k AS (
 SELECT t.relname AS tab, conname AS key, contype AS kind, pg_get_constraintdef(p.oid) AS definition,
        confdeltype AS del, confupdtype AS upd, convalidated AS valid
 FROM t JOIN pg_constraint p ON p.conrelid=t.oid
), i AS (
 SELECT t.relname AS tab, cl.relname AS name, indisprimary AS pk, indisunique AS uq,
        indisvalid AS valid, pg_get_indexdef(indexrelid) AS definition
 FROM t JOIN pg_index ON indrelid=t.oid JOIN pg_class cl ON cl.oid=indexrelid
), tr AS (
 SELECT t.relname AS tab, tgname AS name, pg_get_triggerdef(g.oid) AS definition,
        g.tgenabled AS enabled, p.prosecdef AS definer, p.proconfig AS settings,
        pg_get_userbyid(p.proowner) AS owner
 FROM t JOIN pg_trigger g ON tgrelid=t.oid JOIN pg_proc p ON p.oid=tgfoid
 WHERE NOT tgisinternal
)
SELECT jsonb_build_object(
 'tables', (SELECT jsonb_agg(relname ORDER BY relname) FROM t),
 'columns', (SELECT jsonb_agg(c ORDER BY tab,pos) FROM c),
 'keys', (SELECT jsonb_agg(k ORDER BY tab,key) FROM k),
 'indexes', (SELECT jsonb_agg(i ORDER BY name) FROM i),
 'triggers', (SELECT jsonb_agg(tr ORDER BY name) FROM tr),
 'views', (SELECT jsonb_object_agg(viewname,definition) FROM pg_views WHERE schemaname='public'),
 'rls', (SELECT jsonb_agg(relname) FROM t WHERE relrowsecurity),
 'policies', (SELECT jsonb_agg(p ORDER BY policyname) FROM pg_policies p WHERE schemaname='public')
);
