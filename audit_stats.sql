-- 只读核对。导入后执行，正常应返回零行。在同一条语句里读明细和视图。
-- 先按每部电影、每档星级计数，再做加权平均，独立于视图的 AVG 和 FILTER。
WITH buckets AS (
    SELECT movie_id, rating, count(*) AS n
    FROM reviews
    WHERE rating IS NOT NULL
    GROUP BY movie_id, rating
),
expected AS (
    SELECT m.id AS movie_id,
           sum(b.rating * b.n) / nullif(sum(b.n), 0) AS mean,
           coalesce(sum(b.n), 0) AS votes,
           ARRAY[
               sum(CASE WHEN b.rating = 1 THEN b.n ELSE 0 END),
               sum(CASE WHEN b.rating = 2 THEN b.n ELSE 0 END),
               sum(CASE WHEN b.rating = 3 THEN b.n ELSE 0 END),
               sum(CASE WHEN b.rating = 4 THEN b.n ELSE 0 END),
               sum(CASE WHEN b.rating = 5 THEN b.n ELSE 0 END)
           ]::bigint[] AS stars
    FROM movies AS m LEFT JOIN buckets AS b ON b.movie_id = m.id
    GROUP BY m.id
),
observed AS (
    SELECT movie_id, mean, votes, ARRAY[s1, s2, s3, s4, s5] AS stars,
           count(*) OVER (PARTITION BY movie_id) AS copies
    FROM movie_stats
)
SELECT coalesce(e.movie_id, o.movie_id) AS movie_id,
       e.mean AS expected_mean, o.mean AS view_mean,
       e.votes AS expected_votes, o.votes AS view_votes,
       e.stars AS expected_stars, o.stars AS view_stars, o.copies AS view_rows
FROM expected AS e FULL JOIN observed AS o USING (movie_id)
WHERE e.movie_id IS NULL OR o.movie_id IS NULL OR o.copies <> 1
   OR (e.mean, e.votes, e.stars) IS DISTINCT FROM (o.mean, o.votes, o.stars)
ORDER BY 1;
