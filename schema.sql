-- PostgreSQL 16. 在空 schema 中执行，调用方控制事务。
CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public;

CREATE TABLE members (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    username varchar(32) NOT NULL UNIQUE CHECK (username ~ '^[a-z0-9_]{3,32}$'),
    nickname varchar(40) NOT NULL CHECK (btrim(nickname) <> ''),
    password_hash text,
    is_seed boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((is_seed AND password_hash IS NULL) OR
           (NOT is_seed AND password_hash IS NOT NULL AND password_hash <> ''))
);

CREATE TABLE movies (
    id bigint PRIMARY KEY CHECK (id > 0),
    title varchar(200) NOT NULL CHECK (btrim(title) <> ''),
    year smallint NOT NULL CHECK (year BETWEEN 1888 AND 2100),
    director text NOT NULL CHECK (btrim(director) <> ''),
    summary text NOT NULL CHECK (btrim(summary) <> ''),
    source_score numeric(3,1) NOT NULL CHECK (source_score BETWEEN 0 AND 10),
    source_url text NOT NULL UNIQUE CHECK (source_url LIKE 'https://movie.douban.com/subject/%')
);
CREATE INDEX movies_title_trgm ON movies USING gin (title gin_trgm_ops);
CREATE TABLE tags (
    id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name varchar(40) NOT NULL UNIQUE CHECK (btrim(name) <> '')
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
    body varchar(500) CHECK (btrim(body) <> ''),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, movie_id),
    CHECK (rating IS NOT NULL OR body IS NOT NULL)
);
CREATE INDEX reviews_movie_recent ON reviews(movie_id, updated_at DESC);
CREATE INDEX reviews_user_published ON reviews(user_id, created_at DESC, id DESC);
CREATE TABLE likes (
    user_id bigint REFERENCES members ON DELETE CASCADE,
    review_id bigint REFERENCES reviews ON DELETE CASCADE,
    PRIMARY KEY (user_id, review_id)
);
CREATE INDEX likes_review ON likes(review_id);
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
    name varchar(80) NOT NULL CHECK (btrim(name) <> ''),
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
