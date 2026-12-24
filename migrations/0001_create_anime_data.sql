CREATE TABLE IF NOT EXISTS anime_data (
    row_index INTEGER PRIMARY KEY,
    payload TEXT NOT NULL,
    title TEXT,
    anidb INTEGER,
    anilist INTEGER,
    animenewsnetwork INTEGER,
    animeplanet TEXT,
    anisearch INTEGER,
    annict INTEGER,
    hikka TEXT,
    imdb TEXT,
    kaize TEXT,
    kaize_id INTEGER,
    kitsu INTEGER,
    letterboxd_lid TEXT,
    letterboxd_slug TEXT,
    letterboxd_uid INTEGER,
    livechart INTEGER,
    myanimelist INTEGER,
    nautiljon TEXT,
    nautiljon_id INTEGER,
    notify TEXT,
    otakotaku INTEGER,
    shikimori INTEGER,
    shoboi INTEGER,
    silveryasha INTEGER,
    simkl INTEGER,
    themoviedb INTEGER,
    themoviedb_season_id INTEGER,
    themoviedb_type TEXT,
    thetvdb INTEGER,
    thetvdb_season_id INTEGER,
    trakt INTEGER,
    trakt_may_invalid INTEGER,
    trakt_season INTEGER,
    trakt_season_id INTEGER,
    trakt_slug TEXT,
    trakt_type TEXT
) STRICT;

CREATE INDEX IF NOT EXISTS idx_anime_anidb ON anime_data(anidb);
CREATE INDEX IF NOT EXISTS idx_anime_anilist ON anime_data(anilist);
CREATE INDEX IF NOT EXISTS idx_anime_animenewsnetwork ON anime_data(animenewsnetwork);
CREATE INDEX IF NOT EXISTS idx_anime_animeplanet ON anime_data(animeplanet);
CREATE INDEX IF NOT EXISTS idx_anime_anisearch ON anime_data(anisearch);
CREATE INDEX IF NOT EXISTS idx_anime_annict ON anime_data(annict);
CREATE INDEX IF NOT EXISTS idx_anime_hikka ON anime_data(hikka);
CREATE INDEX IF NOT EXISTS idx_anime_imdb ON anime_data(imdb);
CREATE INDEX IF NOT EXISTS idx_anime_kaize ON anime_data(kaize);
CREATE INDEX IF NOT EXISTS idx_anime_kaize_id ON anime_data(kaize_id);
CREATE INDEX IF NOT EXISTS idx_anime_kitsu ON anime_data(kitsu);
CREATE INDEX IF NOT EXISTS idx_anime_letterboxd_lid ON anime_data(letterboxd_lid);
CREATE INDEX IF NOT EXISTS idx_anime_letterboxd_slug ON anime_data(letterboxd_slug);
CREATE INDEX IF NOT EXISTS idx_anime_letterboxd_uid ON anime_data(letterboxd_uid);
CREATE INDEX IF NOT EXISTS idx_anime_livechart ON anime_data(livechart);
CREATE INDEX IF NOT EXISTS idx_anime_myanimelist ON anime_data(myanimelist);
CREATE INDEX IF NOT EXISTS idx_anime_nautiljon ON anime_data(nautiljon);
CREATE INDEX IF NOT EXISTS idx_anime_nautiljon_id ON anime_data(nautiljon_id);
CREATE INDEX IF NOT EXISTS idx_anime_notify ON anime_data(notify);
CREATE INDEX IF NOT EXISTS idx_anime_otakotaku ON anime_data(otakotaku);
CREATE INDEX IF NOT EXISTS idx_anime_shikimori ON anime_data(shikimori);
CREATE INDEX IF NOT EXISTS idx_anime_shoboi ON anime_data(shoboi);
CREATE INDEX IF NOT EXISTS idx_anime_silveryasha ON anime_data(silveryasha);
CREATE INDEX IF NOT EXISTS idx_anime_simkl ON anime_data(simkl);
CREATE INDEX IF NOT EXISTS idx_anime_tmdb ON anime_data(themoviedb_type, themoviedb, trakt_season);
CREATE INDEX IF NOT EXISTS idx_anime_tvdb ON anime_data(thetvdb, trakt_season);
CREATE INDEX IF NOT EXISTS idx_anime_trakt ON anime_data(trakt_type, trakt, trakt_season);
CREATE INDEX IF NOT EXISTS idx_anime_trakt_slug ON anime_data(trakt_type, trakt_slug, trakt_season);
