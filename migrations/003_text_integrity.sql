-- 对齐 Python str.strip 的空白字符，避免 C 和中文 locale 的分类差异。
CREATE OR REPLACE FUNCTION has_text(value text) RETURNS boolean
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE
RETURN btrim(value,
    U&'\0009\000A\000B\000C\000D\001C\001D\001E\001F\0020\0085\00A0\1680\2000\2001\2002\2003\2004\2005\2006\2007\2008\2009\200A\2028\2029\202F\205F\3000') <> '';

-- 先验证已有数据，成功后再替换旧 CHECK。遇到空白记录则整次迁移回滚。
DO $$
DECLARE
    target record;
    new_name text;
BEGIN
    FOR target IN
        SELECT * FROM (VALUES
            ('members', 'nickname'), ('movies', 'title'), ('movies', 'director'),
            ('movies', 'summary'), ('tags', 'name'), ('reviews', 'body'),
            ('playlists', 'name')
        ) AS columns_to_check(tbl, col)
    LOOP
        new_name := target.tbl || '_' || target.col || '_text';
        IF NOT EXISTS (SELECT FROM pg_constraint
                       WHERE conrelid = target.tbl::regclass AND conname = new_name) THEN
            EXECUTE format(
                'ALTER TABLE %I ADD CONSTRAINT %I CHECK (has_text(%I)), DROP CONSTRAINT IF EXISTS %I',
                target.tbl, new_name, target.col, target.tbl || '_' || target.col || '_check'
            );
        END IF;
    END LOOP;
    IF NOT EXISTS (SELECT FROM pg_constraint WHERE conrelid = 'members'::regclass
                   AND conname = 'members_seed_prefix') THEN
        ALTER TABLE members ADD CONSTRAINT members_seed_prefix
            CHECK (is_seed OR left(username, 5) <> 'seed_');
    END IF;
END $$;
