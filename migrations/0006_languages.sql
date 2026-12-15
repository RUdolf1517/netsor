CREATE TABLE languages (
    uid INTEGER PRIMARY KEY,
    lang TEXT NOT NULL CHECK(lang IN ('ru','en'))
) STRICT;
