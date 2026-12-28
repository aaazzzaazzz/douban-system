SELECT movie_id, title, raw_title, original_title,
       CASE WHEN original_title IS NULL THEN 'unsplit' ELSE 'explicit' END AS title_status
FROM public.movies ORDER BY movie_id;
