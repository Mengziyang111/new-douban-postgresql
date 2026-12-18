-- 由 db.py 在当前 schema、同一事务中执行，可重复运行。
-- 旧库仅有最后修改时间，无法恢复真实首发时间。保留现有时间作为回填近似值。
ALTER TABLE reviews ADD COLUMN IF NOT EXISTS created_at timestamptz;
UPDATE reviews SET created_at = updated_at WHERE created_at IS NULL;
ALTER TABLE reviews ALTER COLUMN created_at SET DEFAULT now();
ALTER TABLE reviews ALTER COLUMN created_at SET NOT NULL;
DO $$
BEGIN
    EXECUTE format('DROP INDEX IF EXISTS %I.reviews_user_recent', current_schema());
END $$;
CREATE INDEX IF NOT EXISTS reviews_user_published
    ON reviews(user_id, created_at DESC, id DESC);
