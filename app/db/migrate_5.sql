-- Версія схеми 4 -> 5: великі документи. Лише нові таблиці; вони такі самі, як у memory_schema.sql.
CREATE TABLE document (                      -- великий документ користувача (курсова, методичка)
  id        INTEGER PRIMARY KEY,
  title     TEXT NOT NULL,
  file_name TEXT NOT NULL,
  kind      TEXT NOT NULL,                    -- опис виду, як у матеріалів: «Word», «PDF»
  hash      TEXT NOT NULL UNIQUE,             -- SHA-256 тексту: той самий документ удруге не додається
  chars     INTEGER NOT NULL CHECK (chars > 0),
  active    INTEGER NOT NULL DEFAULT 0 CHECK (active IN (0,1)),    -- вибраний для запитань
  added_at  TEXT NOT NULL                     -- коли додано цю версію
);

CREATE TABLE doc_part (                      -- частина документа, дослівно
  id          INTEGER PRIMARY KEY,
  document_id INTEGER NOT NULL REFERENCES document(id) ON DELETE CASCADE,
  position    INTEGER NOT NULL,               -- порядок у документі, спільний із doc_heading
  section     TEXT NOT NULL,                  -- шлях заголовків: «2 Проєктування › 2.3 ER-модель»
  page        INTEGER,                        -- де починається; NULL: невідомо
  text        TEXT NOT NULL,
  UNIQUE (document_id, position)
);

CREATE TABLE doc_heading (                   -- зміст документа: заголовок є тут, навіть якщо під ним немає тексту
  document_id INTEGER NOT NULL REFERENCES document(id) ON DELETE CASCADE,
  position    INTEGER NOT NULL,               -- порядок у документі, спільний із doc_part
  level       INTEGER NOT NULL,
  page        INTEGER,
  text        TEXT NOT NULL,
  PRIMARY KEY (document_id, position)
);

-- Пошук по документах, окремо від пар. Основи слів пише лише documents.py; rowid = номер частини.
CREATE VIRTUAL TABLE doc_search USING fts5(title, body, detail = 'full');
CREATE TRIGGER doc_search_del AFTER DELETE ON doc_part BEGIN DELETE FROM doc_search WHERE rowid = old.id; END;

PRAGMA user_version = 5;
