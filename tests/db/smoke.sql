-- 独立运行，仅用于空测试库。用显式测试键，不推进身份序列。
BEGIN;
SET LOCAL search_path = public, pg_catalog;
INSERT INTO users(user_id,username,password_hash,nickname) OVERRIDING SYSTEM VALUE
VALUES (801,'smoke_801','fixture-only','样例甲');
INSERT INTO movies(movie_id,title,raw_title,release_year,summary) OVERRIDING SYSTEM VALUE
VALUES (801,'独立检查','独立检查',2000,'仅测试');
DO $$
DECLARE
    violated text;
    s record;
BEGIN
    INSERT INTO ratings(user_id,movie_id,stars) VALUES (801,801,3.0);
    BEGIN
        UPDATE ratings SET stars=3.5 WHERE user_id=801 AND movie_id=801;
        RAISE EXCEPTION 'fractional stars accepted';
    EXCEPTION WHEN check_violation THEN
        GET STACKED DIAGNOSTICS violated = CONSTRAINT_NAME;
        IF violated IS DISTINCT FROM 'ratings_stars_valid' THEN RAISE; END IF;
    END;
    IF (SELECT stars FROM ratings WHERE user_id=801 AND movie_id=801) IS DISTINCT FROM 3 THEN
        RAISE EXCEPTION 'unexpected rating after rejected edit';
    END IF;
    DELETE FROM ratings WHERE user_id=801 AND movie_id=801;
    SELECT * INTO STRICT s FROM movie_rating_stats WHERE movie_id=801;
    IF s.average_rating IS NOT NULL OR
       ARRAY[s.rating_count,s.star_1,s.star_2,s.star_3,s.star_4,s.star_5] IS DISTINCT FROM
       ARRAY[0,0,0,0,0,0]::bigint[] THEN
        RAISE EXCEPTION 'empty stats failed';
    END IF;
END;
$$;
SELECT * FROM movie_rating_stats WHERE movie_id=801;
ROLLBACK;
