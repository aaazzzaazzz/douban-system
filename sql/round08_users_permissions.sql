-- 第 08 轮批准的最小权限调整，仅对旧版 roles.sql 创建的现有库执行一次。
-- 新库直接执行更新后的 sql/roles.sql，不需要再执行本文件。
BEGIN;
SET LOCAL search_path = public, pg_catalog;
-- 实施前实际 ACL 检查确认 users 没有显式列级 UPDATE 授权，只有表级 UPDATE。
REVOKE UPDATE, DELETE ON users FROM :"app_role";
GRANT UPDATE (session_version) ON users TO :"app_role";
COMMIT;
