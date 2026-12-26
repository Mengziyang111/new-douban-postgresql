-- 旧库只知道当前内容，从第 1 版起计。重复迁移不会改写已有版本和时间。
ALTER TABLE reviews ADD COLUMN IF NOT EXISTS revision bigint NOT NULL DEFAULT 1
    CONSTRAINT reviews_revision_positive CHECK (revision > 0);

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

-- 002 会在每次旧库初始化时安装原有的行锁检查。新增版本列后，补上跨快照保护。
-- 生成新的 PostgreSQL 行版本，用户看到的 revision 和 updated_at 保持不变。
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
