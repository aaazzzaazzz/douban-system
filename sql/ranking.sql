SELECT movie_id, average_rating, rating_count
FROM public.movie_rating_stats
WHERE rating_count > 0
ORDER BY average_rating DESC, rating_count DESC, movie_id ASC;
