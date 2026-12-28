-- PostgreSQL 14, UTF8。仅在已准备的空库中由专用对象所有者运行。
BEGIN;
SET LOCAL search_path = public, pg_catalog;

-- 统一检测 ASCII 空白、Unicode 空白及常见不可见字符，保留正文内部格式。
CREATE FUNCTION public.edge_trim(text) RETURNS text
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE SET search_path = pg_catalog
AS $$
  SELECT btrim($1, E' \t\n\r\f' || chr(11) ||
    U&'\0085\00A0\1680\180E\2000\2001\2002\2003\2004\2005\2006\2007\2008\2009\200A\200B\200C\200D\2028\2029\202F\205F\2060\3000\FEFF')
$$;

CREATE TABLE users (
    user_id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    username text NOT NULL UNIQUE,
    password_hash text NOT NULL,
    nickname text NOT NULL,
    registered_at timestamptz NOT NULL DEFAULT now(),
    session_version integer NOT NULL DEFAULT 0,
    CONSTRAINT users_username_clean CHECK (username <> '' AND username = public.edge_trim(username)),
    CONSTRAINT users_hash_present CHECK (public.edge_trim(password_hash) <> ''),
    CONSTRAINT users_nickname_present CHECK (public.edge_trim(nickname) <> ''),
    CONSTRAINT users_version_valid CHECK (session_version >= 0)
);

CREATE TABLE movies (
    movie_id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    title text NOT NULL,
    raw_title text NOT NULL,
    original_title text,
    release_year smallint NOT NULL,
    summary text NOT NULL,
    CONSTRAINT movies_title_present CHECK (public.edge_trim(title) <> ''),
    CONSTRAINT movies_raw_present CHECK (public.edge_trim(raw_title) <> ''),
    CONSTRAINT movies_original_valid CHECK (original_title IS NULL OR public.edge_trim(original_title) <> ''),
    CONSTRAINT movies_year_valid CHECK (release_year BETWEEN 1888 AND 9999),
    CONSTRAINT movies_summary_present CHECK (public.edge_trim(summary) <> '')
);

CREATE TABLE directors (
    director_id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name text NOT NULL CONSTRAINT directors_name_present CHECK (public.edge_trim(name) <> '')
);

CREATE TABLE movie_directors (
    movie_id integer REFERENCES movies ON DELETE CASCADE ON UPDATE NO ACTION,
    director_id integer REFERENCES directors ON DELETE RESTRICT ON UPDATE NO ACTION,
    billing_order smallint NOT NULL CONSTRAINT billing_positive CHECK (billing_order >= 1),
    PRIMARY KEY (movie_id, director_id),
    CONSTRAINT billing_position_unique UNIQUE (movie_id, billing_order)
);

CREATE TABLE genres (
    genre_id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name text NOT NULL UNIQUE,
    CONSTRAINT genres_name_clean CHECK (name <> '' AND name = public.edge_trim(name))
);

CREATE TABLE movie_genres (
    movie_id integer REFERENCES movies ON DELETE CASCADE ON UPDATE NO ACTION,
    genre_id integer REFERENCES genres ON DELETE RESTRICT ON UPDATE NO ACTION,
    PRIMARY KEY (movie_id, genre_id)
);

CREATE TABLE movie_sources (
    movie_id integer PRIMARY KEY REFERENCES movies ON DELETE CASCADE ON UPDATE NO ACTION,
    douban_id text NOT NULL UNIQUE,
    source_url text NOT NULL,
    source_mode text NOT NULL,
    captured_at timestamptz NOT NULL,
    time_basis text NOT NULL,
    sha256 text NOT NULL,
    douban_rating numeric NOT NULL,
    rating_scale smallint NOT NULL,
    CONSTRAINT source_id_valid CHECK (douban_id ~ '^[1-9][0-9]*$'),
    CONSTRAINT source_url_valid CHECK (source_url = 'https://movie.douban.com/subject/' || douban_id || '/'),
    CONSTRAINT source_mode_valid CHECK (source_mode IN ('offline','online')),
    CONSTRAINT source_time_valid CHECK (time_basis IN
        ('confirmed_file_mtime','user_provided','existing_sidecar','request_time','response_time')),
    CONSTRAINT source_digest_valid CHECK (sha256 ~ '^[0-9a-fA-F]{64}$'),
    CONSTRAINT source_scale_valid CHECK (rating_scale = 10),
    CONSTRAINT source_rating_valid CHECK (douban_rating > 0 AND douban_rating <= rating_scale)
);

CREATE TABLE movie_statuses (
    user_id integer REFERENCES users ON DELETE CASCADE ON UPDATE NO ACTION,
    movie_id integer REFERENCES movies ON DELETE RESTRICT ON UPDATE NO ACTION,
    status text NOT NULL CONSTRAINT status_valid CHECK (status IN ('want','watching','watched')),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, movie_id)
);

CREATE TABLE ratings (
    user_id integer REFERENCES users ON DELETE CASCADE ON UPDATE NO ACTION,
    movie_id integer REFERENCES movies ON DELETE RESTRICT ON UPDATE NO ACTION,
    stars numeric NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, movie_id),
    CONSTRAINT ratings_stars_valid CHECK (stars BETWEEN 1 AND 5 AND stars = trunc(stars)),
    CONSTRAINT ratings_time_valid CHECK (updated_at >= created_at)
);

CREATE TABLE reviews (
    review_id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    movie_id integer NOT NULL REFERENCES movies ON DELETE RESTRICT ON UPDATE NO ACTION,
    origin text NOT NULL,
    user_id integer REFERENCES users ON DELETE CASCADE ON UPDATE NO ACTION,
    source_id text,
    body text NOT NULL CONSTRAINT reviews_body_present CHECK (public.edge_trim(body) <> ''),
    published_at timestamptz,
    updated_at timestamptz,
    source_movie_id integer GENERATED ALWAYS AS
        (CASE WHEN origin = 'douban' THEN movie_id ELSE NULL END) STORED
        REFERENCES movie_sources ON DELETE RESTRICT ON UPDATE NO ACTION,
    CONSTRAINT reviews_origin_valid CHECK ((
        (origin = 'local' AND user_id IS NOT NULL AND source_id IS NULL
         AND published_at IS NOT NULL AND updated_at IS NOT NULL AND updated_at >= published_at)
        OR
        (origin = 'douban' AND user_id IS NULL AND source_id IS NOT NULL
         AND source_id ~ '^[1-9][0-9]*$' AND published_at IS NULL AND updated_at IS NULL)
    ) IS TRUE)
);
CREATE UNIQUE INDEX reviews_external_uidx ON reviews(source_id) WHERE origin = 'douban';

CREATE TABLE review_likes (
    review_id integer REFERENCES reviews ON DELETE CASCADE ON UPDATE NO ACTION,
    user_id integer REFERENCES users ON DELETE CASCADE ON UPDATE NO ACTION,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (review_id, user_id)
);

CREATE TABLE movie_lists (
    list_id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    owner_id integer NOT NULL REFERENCES users ON DELETE CASCADE ON UPDATE NO ACTION,
    name text NOT NULL CONSTRAINT lists_name_present CHECK (public.edge_trim(name) <> ''),
    description text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE movie_list_items (
    list_id integer REFERENCES movie_lists ON DELETE CASCADE ON UPDATE NO ACTION,
    movie_id integer REFERENCES movies ON DELETE RESTRICT ON UPDATE NO ACTION,
    recommendation text,
    added_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (list_id, movie_id),
    CONSTRAINT recommendation_valid CHECK (recommendation IS NULL OR public.edge_trim(recommendation) <> '')
);

CREATE TABLE follows (
    follower_id integer REFERENCES users ON DELETE CASCADE ON UPDATE NO ACTION,
    followed_id integer REFERENCES users ON DELETE CASCADE ON UPDATE NO ACTION,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (follower_id, followed_id),
    CONSTRAINT follows_not_self CHECK (follower_id <> followed_id)
);

-- 身份固定。BEFORE 阶段不访问 NEW.source_movie_id。
CREATE FUNCTION public.guard_review_identity() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF ROW(NEW.review_id, NEW.user_id, NEW.movie_id, NEW.origin, NEW.source_id, NEW.published_at)
       IS DISTINCT FROM
       ROW(OLD.review_id, OLD.user_id, OLD.movie_id, OLD.origin, OLD.source_id, OLD.published_at) THEN
        RAISE EXCEPTION 'review identity or publication time changed'
            USING ERRCODE = 'P5101', CONSTRAINT = 'review_identity_fixed';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE EXECUTE ON FUNCTION public.guard_review_identity() FROM PUBLIC;
CREATE TRIGGER reviews_identity_guard BEFORE UPDATE ON reviews
FOR EACH ROW EXECUTE FUNCTION public.guard_review_identity();

-- 只有此短小函数以所有者身份锁行，避免给点赞者开放目标短评的管理权限。
CREATE FUNCTION public.guard_like() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    author integer;
    kind text;
BEGIN
    IF TG_OP = 'UPDATE' AND
       ROW(NEW.review_id, NEW.user_id) IS DISTINCT FROM ROW(OLD.review_id, OLD.user_id) THEN
        RAISE EXCEPTION 'delete and insert to change a like'
            USING ERRCODE = 'P5102', CONSTRAINT = 'like_identity_fixed';
    END IF;
    SELECT r.user_id, r.origin INTO author, kind
    FROM public.reviews AS r WHERE r.review_id = NEW.review_id FOR SHARE;
    IF NOT FOUND THEN
        RETURN NEW;  -- 交给外键报告缺失的目标
    END IF;
    IF kind IS DISTINCT FROM 'local' OR author IS NULL THEN
        RAISE EXCEPTION 'a local review is required'
            USING ERRCODE = 'P5103', CONSTRAINT = 'like_local_only';
    END IF;
    IF author = NEW.user_id THEN
        RAISE EXCEPTION 'cannot like own review'
            USING ERRCODE = 'P5104', CONSTRAINT = 'like_not_self';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE EXECUTE ON FUNCTION public.guard_like() FROM PUBLIC;
CREATE TRIGGER review_likes_guard BEFORE INSERT OR UPDATE ON review_likes
FOR EACH ROW EXECUTE FUNCTION public.guard_like();

-- 默认拒绝非所有者访问短评，部署角色策略见 sql/roles.sql。
ALTER TABLE reviews ENABLE ROW LEVEL SECURITY;

CREATE VIEW movie_rating_stats AS
SELECT m.movie_id, avg(r.stars) AS average_rating, count(r.user_id) AS rating_count,
       count(*) FILTER (WHERE r.stars = 1) AS star_1,
       count(*) FILTER (WHERE r.stars = 2) AS star_2,
       count(*) FILTER (WHERE r.stars = 3) AS star_3,
       count(*) FILTER (WHERE r.stars = 4) AS star_4,
       count(*) FILTER (WHERE r.stars = 5) AS star_5
FROM movies m LEFT JOIN ratings r ON r.movie_id = m.movie_id
GROUP BY m.movie_id;

CREATE VIEW review_like_stats AS
SELECT r.review_id, count(l.user_id) AS like_count
FROM reviews r LEFT JOIN review_likes l ON l.review_id = r.review_id
GROUP BY r.review_id;

-- 类型找片与反查粉丝，分别反转联合主键方向。
CREATE INDEX movies_title_idx ON movies(title);
CREATE INDEX genres_movies_idx ON movie_genres(genre_id, movie_id);
CREATE INDEX followers_idx ON follows(followed_id, follower_id);
CREATE INDEX ratings_movie_idx ON ratings(movie_id, stars);
CREATE INDEX lists_owner_idx ON movie_lists(owner_id, created_at DESC, list_id DESC);
CREATE INDEX reviews_movie_idx ON reviews(movie_id, published_at DESC NULLS LAST, review_id DESC);
CREATE INDEX reviews_author_idx ON reviews(user_id, published_at DESC, review_id DESC)
    WHERE origin = 'local';
COMMIT;
