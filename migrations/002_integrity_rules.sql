-- PostgreSQL 16，当前 schema 中执行。修复业务约束在直接 SQL 写入时的缺口。
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'movies'::regclass AND conname = 'movies_source_id_match'
    ) THEN
        ALTER TABLE movies ADD CONSTRAINT movies_source_id_match
            CHECK (source_url = 'https://movie.douban.com/subject/' || id::text || '/');
    END IF;
END $$;

-- 与评价修改使用同一行锁，即使绕过应用直接写 SQL 也不允许非法点赞。
CREATE OR REPLACE FUNCTION validate_like() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    author_id bigint;
    comment_body text;
BEGIN
    EXECUTE format('SELECT user_id, body FROM %I.reviews WHERE id = $1 FOR UPDATE',
                   TG_TABLE_SCHEMA)
        INTO author_id, comment_body USING NEW.review_id;
    -- 缺失或尚未可见的评价不能跳过跨表校验。
    IF author_id IS NULL THEN
        RAISE EXCEPTION '被点赞评价不存在或尚未可见' USING ERRCODE = '23503';
    END IF;
    IF author_id = NEW.user_id OR comment_body IS NULL THEN
        RAISE EXCEPTION '点赞仅适用于其他用户的文字短评' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;

CREATE OR REPLACE TRIGGER likes_validate
    BEFORE INSERT OR UPDATE OF user_id, review_id ON likes
    FOR EACH ROW EXECUTE FUNCTION validate_like();

-- 清空正文时，评价可以保留星级，其点赞在同一事务中自动移除。
CREATE OR REPLACE FUNCTION remove_invalid_likes() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    EXECUTE format('DELETE FROM %I.likes WHERE review_id = $1 AND ($2 OR user_id = $3)',
                   TG_TABLE_SCHEMA)
        USING NEW.id, NEW.body IS NULL, NEW.user_id;
    RETURN NEW;
END $$;

CREATE OR REPLACE TRIGGER reviews_prune_likes
    AFTER UPDATE OF body, user_id ON reviews
    FOR EACH ROW
    WHEN (OLD.body IS DISTINCT FROM NEW.body OR OLD.user_id IS DISTINCT FROM NEW.user_id)
    EXECUTE FUNCTION remove_invalid_likes();

-- 如旧库曾被绕过应用手工写入非法点赞，明确报错并整体回滚，待人工核对。
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM likes l JOIN reviews r ON r.id = l.review_id
               WHERE l.user_id = r.user_id OR r.body IS NULL) THEN
        RAISE EXCEPTION '旧库存在不合法点赞，请先核对后再执行迁移';
    END IF;
END $$;
