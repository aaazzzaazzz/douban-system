-- 由建表所有者在专用空库建表后执行一次。app_role 和 import_role 为不同的受限角色。
BEGIN;
SET LOCAL search_path = public, pg_catalog;
GRANT USAGE ON SCHEMA public TO :"app_role", :"import_role";
GRANT EXECUTE ON FUNCTION public.edge_trim(text) TO :"app_role", :"import_role";
GRANT SELECT ON movies, movie_sources, directors, genres, movie_directors, movie_genres,
    reviews TO :"app_role", :"import_role";
GRANT INSERT ON movies, movie_sources, directors, genres, movie_directors, movie_genres,
    reviews TO :"import_role";
GRANT SELECT ON movie_rating_stats, review_like_stats TO :"app_role";
-- 第 08 轮批准的最小权限：注册可查/新增用户，退出只可更新 session_version。
GRANT SELECT, INSERT ON users TO :"app_role";
GRANT UPDATE (session_version) ON users TO :"app_role";
GRANT SELECT, INSERT, UPDATE, DELETE ON movie_statuses, ratings, movie_lists,
    movie_list_items TO :"app_role";
GRANT SELECT, INSERT, DELETE ON follows, review_likes TO :"app_role";
GRANT INSERT, DELETE, UPDATE(body, updated_at) ON reviews TO :"app_role";

CREATE POLICY read_reviews ON reviews FOR SELECT TO :"app_role", :"import_role" USING (true);
CREATE POLICY publish_local ON reviews FOR INSERT TO :"app_role" WITH CHECK (origin = 'local');
CREATE POLICY edit_local ON reviews FOR UPDATE TO :"app_role"
    USING (origin = 'local') WITH CHECK (origin = 'local');
CREATE POLICY remove_local ON reviews FOR DELETE TO :"app_role" USING (origin = 'local');
CREATE POLICY import_external ON reviews FOR INSERT TO :"import_role" WITH CHECK (origin = 'douban');
COMMIT;
