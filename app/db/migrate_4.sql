-- Версія схеми 3 -> 4: виправлення розшифровки. Стовпці дописуються, бо на таблиці transcript тригер пошуку.
ALTER TABLE transcript ADD COLUMN heard TEXT;
ALTER TABLE transcript ADD COLUMN fixed_by TEXT CHECK (fixed_by IN ('person','ai'));

PRAGMA user_version = 4;
