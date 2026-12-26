-- PostgreSQL 16. 在空 schema 中执行，调用方控制事务。
CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public;

-- 对齐 Python str.strip 的空白字符，避免 C 和中文 locale 的分类差异。
CREATE OR REPLACE FUNCTION has_text(value text) RETURNS boolean
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE
RETURN btrim(value,
    U&'\0009\000A\000B\000C\000D\001C\001D\001E\001F\0020\0085\00A0\1680\2000\2001\2002\2003\2004\2005\2006\2007\2008\2009\200A\2028\2029\202F\205F\3000') <> '';

CREATE TABLE members (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    username varchar(32) NOT NULL UNIQUE CHECK (username ~ '^[a-z0-9_]{3,32}$'),
    nickname varchar(40) NOT NULL CONSTRAINT members_nickname_text CHECK (has_text(nickname)),
    password_hash text,
    is_seed boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT members_seed_prefix CHECK (is_seed OR left(username, 5) <> 'seed_'),
    CHECK ((is_seed AND password_hash IS NULL) OR
           (NOT is_seed AND password_hash IS NOT NULL AND password_hash <> ''))
);

CREATE TABLE movies (
    id bigint PRIMARY KEY CHECK (id > 0),
    title varchar(200) NOT NULL CONSTRAINT movies_title_text CHECK (has_text(title)),
    year smallint NOT NULL CHECK (year BETWEEN 1888 AND 2100),
    director text NOT NULL CONSTRAINT movies_director_text CHECK (has_text(director)),
    summary text NOT NULL CONSTRAINT movies_summary_text CHECK (has_text(summary)),
    source_score numeric(3,1) NOT NULL CHECK (source_score BETWEEN 0 AND 10),
    source_url text NOT NULL UNIQUE
        CONSTRAINT movies_source_id_match
        CHECK (source_url = 'https://movie.douban.com/subject/' || id::text || '/')
);
CREATE INDEX movies_title_trgm ON movies USING gin (title gin_trgm_ops);
CREATE TABLE tags (
    id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name varchar(40) NOT NULL UNIQUE CONSTRAINT tags_name_text CHECK (has_text(name))
);
CREATE TABLE movie_tags (
    movie_id bigint REFERENCES movies ON DELETE CASCADE,
    tag_id integer REFERENCES tags ON DELETE CASCADE,
    PRIMARY KEY (movie_id, tag_id)
);
CREATE INDEX movie_tags_reverse ON movie_tags(tag_id, movie_id);

CREATE TABLE marks (
    user_id bigint REFERENCES members ON DELETE CASCADE,
    movie_id bigint REFERENCES movies ON DELETE CASCADE,
    status varchar(2) NOT NULL CHECK (status IN ('想看','在看','看过')),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, movie_id)
);
CREATE TABLE reviews (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id bigint NOT NULL REFERENCES members ON DELETE CASCADE,
    movie_id bigint NOT NULL REFERENCES movies ON DELETE CASCADE,
    rating smallint CHECK (rating BETWEEN 1 AND 5),
    body varchar(500) CONSTRAINT reviews_body_text CHECK (has_text(body)),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    revision bigint NOT NULL DEFAULT 1 CONSTRAINT reviews_revision_positive CHECK (revision > 0),
    UNIQUE (user_id, movie_id),
    CHECK (rating IS NOT NULL OR body IS NOT NULL)
);
CREATE INDEX reviews_movie_recent ON reviews(movie_id, updated_at DESC);
CREATE INDEX reviews_user_published ON reviews(user_id, created_at DESC, id DESC);

CREATE OR REPLACE FUNCTION version_review() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    -- 由数据库维护内容版本。禁止客户端把版本调回旧值。
    IF NEW.revision IS DISTINCT FROM OLD.revision THEN
        RAISE EXCEPTION '评价版本由数据库管理' USING ERRCODE = '23514';
    END IF;
    IF ROW(NEW.user_id, NEW.movie_id, NEW.rating, NEW.body)
       IS DISTINCT FROM ROW(OLD.user_id, OLD.movie_id, OLD.rating, OLD.body) THEN
        NEW.revision := OLD.revision + 1;
        NEW.updated_at := clock_timestamp();
    END IF;
    RETURN NEW;
END $$;

CREATE OR REPLACE TRIGGER reviews_version
    BEFORE UPDATE ON reviews
    FOR EACH ROW EXECUTE FUNCTION version_review();

CREATE TABLE likes (
    user_id bigint REFERENCES members ON DELETE CASCADE,
    review_id bigint REFERENCES reviews ON DELETE CASCADE,
    PRIMARY KEY (user_id, review_id)
);
CREATE INDEX likes_review ON likes(review_id);

-- 让点赞与旧快照下的清空也发生写冲突。业务版本和更新时间均不改变。
CREATE OR REPLACE FUNCTION validate_like() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    author_id bigint;
    comment_body text;
BEGIN
    EXECUTE format('UPDATE %I.reviews AS r SET revision = r.revision
                    WHERE r.id = $1 RETURNING r.user_id, r.body', TG_TABLE_SCHEMA)
        INTO author_id, comment_body USING NEW.review_id;
    IF author_id IS NULL THEN
        RAISE EXCEPTION '被点赞评价不存在或尚未可见' USING ERRCODE = '23503';
    END IF;
    IF author_id = NEW.user_id OR comment_body IS NULL THEN
        RAISE EXCEPTION '点赞仅适用于其他用户的文字短评' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER likes_validate
    BEFORE INSERT OR UPDATE OF user_id, review_id ON likes
    FOR EACH ROW EXECUTE FUNCTION validate_like();

CREATE OR REPLACE FUNCTION remove_invalid_likes() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    EXECUTE format('DELETE FROM %I.likes WHERE review_id = $1 AND ($2 OR user_id = $3)',
                   TG_TABLE_SCHEMA)
        USING NEW.id, NEW.body IS NULL, NEW.user_id;
    RETURN NEW;
END $$;

CREATE TRIGGER reviews_prune_likes
    AFTER UPDATE OF body, user_id ON reviews
    FOR EACH ROW
    WHEN (OLD.body IS DISTINCT FROM NEW.body OR OLD.user_id IS DISTINCT FROM NEW.user_id)
    EXECUTE FUNCTION remove_invalid_likes();
CREATE TABLE follows (
    follower_id bigint REFERENCES members ON DELETE CASCADE,
    target_id bigint REFERENCES members ON DELETE CASCADE,
    PRIMARY KEY (follower_id, target_id),
    CHECK (follower_id <> target_id)
);
CREATE INDEX follows_reverse ON follows(target_id, follower_id);
CREATE TABLE playlists (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id bigint NOT NULL REFERENCES members ON DELETE CASCADE,
    name varchar(80) NOT NULL CONSTRAINT playlists_name_text CHECK (has_text(name)),
    description varchar(500) NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, name)
);
CREATE TABLE playlist_items (
    playlist_id bigint REFERENCES playlists ON DELETE CASCADE,
    movie_id bigint REFERENCES movies ON DELETE CASCADE,
    note varchar(300) NOT NULL DEFAULT '',
    added_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (playlist_id, movie_id)
);

-- 聚合只接触评分事实，避免多标签、多点赞使计数成倍增加。
CREATE VIEW movie_stats AS
SELECT m.id AS movie_id, avg(r.rating) AS mean, count(r.rating) AS votes,
       count(*) FILTER (WHERE rating=1) AS s1,
       count(*) FILTER (WHERE rating=2) AS s2,
       count(*) FILTER (WHERE rating=3) AS s3,
       count(*) FILTER (WHERE rating=4) AS s4,
       count(*) FILTER (WHERE rating=5) AS s5
FROM movies m LEFT JOIN reviews r ON m.id=r.movie_id
GROUP BY m.id;
