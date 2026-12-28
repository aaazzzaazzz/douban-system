-- 仅临时库 A。101、102、103 分别为 A、B、C。101..124 号测试用户用于榜单。
BEGIN;
INSERT INTO users(user_id,username,password_hash,nickname) OVERRIDING SYSTEM VALUE
SELECT n,'fixture_'||n,'fixture-only','同昵称' FROM generate_series(101,124) n;
INSERT INTO movies(movie_id,title,raw_title,original_title,release_year,summary)
OVERRIDING SYSTEM VALUE
SELECT n,'同名测试片','同名测试片',CASE WHEN n=102 THEN 'Example' END,2000,'测试用'
FROM generate_series(101,112) n;
INSERT INTO directors(director_id,name) OVERRIDING SYSTEM VALUE VALUES (101,'同名导演'),(102,'同名导演');
INSERT INTO genres(genre_id,name) OVERRIDING SYSTEM VALUE VALUES (101,'类型甲'),(102,'类型乙'),(103,'类型丙');
INSERT INTO movie_directors VALUES (101,101,1);
INSERT INTO movie_genres VALUES (101,101);
COMMIT;
