-- Senior Pomidor: пам'ять лекцій (workspace/lectures/memory.db), версія схеми 5
PRAGMA journal_mode = WAL;      -- читання не блокує запис під час пари
PRAGMA foreign_keys = ON;       -- вмикати при КОЖНОМУ підключенні

CREATE TABLE subject (                       -- предмет
  id   INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE
);

CREATE TABLE lecture (                       -- пара
  id         INTEGER PRIMARY KEY,
  subject_id INTEGER REFERENCES subject(id) ON DELETE RESTRICT,  -- NULL: предмет ще не вибрано
  title      TEXT,                            -- тема пари, з'являється після розшифровки
  summary    TEXT,                            -- про що була пара, 1-2 речення для агента
  started_at TEXT NOT NULL,                   -- ISO 8601
  status     TEXT NOT NULL DEFAULT 'recording' CHECK (status IN ('recording','paused','finished')),
  audio_path TEXT UNIQUE                      -- стиснений запис усієї пари, коли готовий
);

CREATE TABLE chunk (                         -- шматок запису, 45-75 секунд
  id          INTEGER PRIMARY KEY,
  lecture_id  INTEGER NOT NULL REFERENCES lecture(id) ON DELETE CASCADE,
  start_ms    INTEGER NOT NULL CHECK (start_ms >= 0),   -- від початку запису, без пауз
  duration_ms INTEGER NOT NULL DEFAULT 0 CHECK (duration_ms >= 0),
  audio_path  TEXT UNIQUE,                    -- NULL після стиснення пари
  UNIQUE (lecture_id, start_ms)
);

CREATE TABLE transcript (                    -- розшифровка шматка (немає рядка = ще в черзі)
  chunk_id   INTEGER PRIMARY KEY REFERENCES chunk(id) ON DELETE CASCADE,
  text       TEXT NOT NULL,
  model      TEXT NOT NULL,
  created_at TEXT NOT NULL,                   -- коли розпізнано: звідси рахується термін видалення звуку
  heard      TEXT,                            -- текст, як його почула програма; NULL: абзац не змінювали
  fixed_by   TEXT CHECK (fixed_by IN ('person','ai'))     -- хто змінив останнім; NULL: ніхто
);

CREATE TABLE topic (                         -- частина пари про одну тему, 5-15 хвилин
  id         INTEGER PRIMARY KEY,
  lecture_id INTEGER NOT NULL REFERENCES lecture(id) ON DELETE CASCADE,
  start_ms   INTEGER NOT NULL CHECK (start_ms >= 0),    -- триває до початку наступної теми
  title      TEXT NOT NULL,
  summary    TEXT NOT NULL,
  UNIQUE (lecture_id, start_ms)
);

CREATE TABLE explanation (                   -- відповідь на «Про що мова?»
  id         INTEGER PRIMARY KEY,
  lecture_id INTEGER NOT NULL REFERENCES lecture(id) ON DELETE CASCADE,
  from_ms    INTEGER NOT NULL,
  to_ms      INTEGER NOT NULL CHECK (to_ms > from_ms),
  text       TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE chat (                          -- чат: «Запитати» або стрічка «Підказки»
  id         TEXT PRIMARY KEY,                -- той самий номер, що App.chat_id
  created_at TEXT NOT NULL
);

CREATE TABLE question (                      -- одне запитання й відповідь на нього
  id         INTEGER PRIMARY KEY,
  chat_id    TEXT NOT NULL REFERENCES chat(id) ON DELETE CASCADE,
  parent_id  INTEGER REFERENCES question(id) ON DELETE SET NULL,   -- уточнення: до якої підказки
  lecture_id INTEGER REFERENCES lecture(id) ON DELETE SET NULL,    -- NULL: запитання не під час пари
  at_ms      INTEGER CHECK (at_ms >= 0),      -- момент пари
  source     TEXT NOT NULL,                   -- voice, text, f7, hint, materials
  text       TEXT NOT NULL,                   -- що спитав користувач або що почуто за F7
  answer     TEXT NOT NULL,                   -- порожньо, якщо сталася помилка
  mode       TEXT NOT NULL,
  error      TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE note (                          -- конспект (можна зробити заново)
  id         INTEGER PRIMARY KEY,
  lecture_id INTEGER NOT NULL REFERENCES lecture(id) ON DELETE CASCADE,
  model      TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE section (                       -- розділи конспекту: довідник
  id          INTEGER PRIMARY KEY,
  name        TEXT NOT NULL UNIQUE,
  position    INTEGER NOT NULL UNIQUE,
  instruction TEXT NOT NULL                   -- що саме ШІ має знайти для цього розділу
);

CREATE TABLE note_item (                     -- пункт конспекту
  id          INTEGER PRIMARY KEY,
  note_id     INTEGER NOT NULL REFERENCES note(id) ON DELETE CASCADE,
  section_id  INTEGER NOT NULL REFERENCES section(id) ON DELETE RESTRICT,
  position    INTEGER NOT NULL,
  heading     TEXT NOT NULL,                  -- термін, формула або питання
  body        TEXT,                           -- пояснення або відповідь
  start_ms    INTEGER CHECK (start_ms >= 0),  -- де на парі про це сказано
  needs_check INTEGER NOT NULL DEFAULT 0 CHECK (needs_check IN (0,1)),   -- «перевір»
  UNIQUE (note_id, section_id, position)
);

CREATE TABLE export (                        -- куди й коли збережено файл конспекту
  id          INTEGER PRIMARY KEY,
  note_id     INTEGER NOT NULL REFERENCES note(id) ON DELETE CASCADE,
  path        TEXT NOT NULL,
  exported_at TEXT NOT NULL
);

CREATE INDEX lecture_subject  ON lecture(subject_id, started_at);
CREATE INDEX explanation_lect ON explanation(lecture_id);
CREATE INDEX note_lecture     ON note(lecture_id, created_at);
CREATE INDEX item_section     ON note_item(section_id);
CREATE INDEX export_note      ON export(note_id);
CREATE INDEX question_chat    ON question(chat_id, id);
CREATE INDEX question_lecture ON question(lecture_id, at_ms);
CREATE INDEX question_parent  ON question(parent_id);
CREATE INDEX question_time    ON question(created_at);

-- Теми беруться з таблиці topic, тому окремого розділу для них немає. Новий розділ конспекту - рядок тут і в міграції.
INSERT INTO section(name, position, instruction) VALUES
 ('Важливо', 0, 'Що викладач задав, до якого терміну, що буде на контрольній або іспиті. heading: що зробити або вивчити, body: термін і подробиці. Нічого не задав: розділ порожній.'),
 ('Терміни', 1, 'Слова, яким викладач дав визначення або які пояснював. heading: термін, body: пояснення одним-двома реченнями словами викладача.'),
 ('Формули', 2, 'Формули, рівняння й правила, записані символами. heading: формула у $...$, body: що означає кожна літера.'),
 ('Питання для повторення', 3, 'Питання, які перевіряють головне з пари. Спершу ті, про які викладач сказав, що вони будуть на контрольній або іспиті. heading: питання, body: відповідь лише за матеріалом пари.');

-- ПОШУК. Один індекс для тем, пунктів конспекту й розшифровки. Це не дані: його завжди можна зібрати заново.
-- У ньому лежать початкові форми слів («залежності» -> «залежність»), тому пише в нього лише програма (memory_search.py).
-- rowid = id * 4 + вид: 1 тема, 2 пункт конспекту, 3 шматок.
CREATE VIRTUAL TABLE search USING fts5(title, body, detail = 'full');
CREATE TRIGGER search_topic_del AFTER DELETE ON topic      BEGIN DELETE FROM search WHERE rowid = old.id * 4 + 1; END;
CREATE TRIGGER search_item_del  AFTER DELETE ON note_item  BEGIN DELETE FROM search WHERE rowid = old.id * 4 + 2; END;
CREATE TRIGGER search_text_del  AFTER DELETE ON transcript BEGIN DELETE FROM search WHERE rowid = old.chunk_id * 4 + 3; END;

-- ВЕЛИКІ ДОКУМЕНТИ. Окремо від пар: свої таблиці й свій індекс.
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

PRAGMA user_version = 5;        -- номер схеми; перехід зі старої - migrate_2.sql … migrate_5.sql
