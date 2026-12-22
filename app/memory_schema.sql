-- Senior Pomidor: пам'ять лекцій (workspace/lectures/memory.db), версія схеми 1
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
  created_at TEXT NOT NULL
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

CREATE TABLE hint (                          -- підказка за F7
  id         INTEGER PRIMARY KEY,
  lecture_id INTEGER REFERENCES lecture(id) ON DELETE CASCADE,   -- NULL: F7 поза парою
  at_ms      INTEGER,                         -- момент пари
  heard      TEXT NOT NULL,                   -- «Почув»
  created_at TEXT NOT NULL,
  CHECK (at_ms IS NULL OR lecture_id IS NOT NULL)
);

CREATE TABLE hint_answer (                   -- відповіді: основна, коротше, докладніше, приклад, допитування
  id         INTEGER PRIMARY KEY,
  hint_id    INTEGER NOT NULL REFERENCES hint(id) ON DELETE CASCADE,
  request    TEXT,                            -- що попросив користувач; NULL: основна відповідь
  text       TEXT NOT NULL,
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
CREATE INDEX hint_lecture     ON hint(lecture_id);
CREATE INDEX answer_hint      ON hint_answer(hint_id);
CREATE INDEX note_lecture     ON note(lecture_id, created_at);
CREATE INDEX item_section     ON note_item(section_id);
CREATE INDEX export_note      ON export(note_id);

-- Теми беруться з таблиці topic, тому окремого розділу для них немає.
INSERT INTO section(name, position, instruction) VALUES
 ('Терміни', 1, 'Слова, яким викладач дав визначення або які пояснював. heading: термін, body: пояснення одним-двома реченнями словами викладача.'),
 ('Формули', 2, 'Формули, рівняння й правила, записані символами. heading: формула у $...$, body: що означає кожна літера. Завжди став needs_check = 1, бо формулу розпізнано на слух.'),
 ('Питання для повторення', 3, 'Питання, які перевіряють головне з пари. Спершу ті, про які викладач сказав, що вони будуть на контрольній або іспиті. heading: питання, body: відповідь лише за матеріалом пари.');

-- ПОШУК. Один індекс для тем, пунктів конспекту й розшифровки. Це не дані: його завжди можна зібрати заново.
-- У ньому лежать початкові форми слів («залежності» -> «залежність»), тому пише в нього лише програма (memory_search.py).
-- rowid = id * 4 + вид: 1 тема, 2 пункт конспекту, 3 шматок.
CREATE VIRTUAL TABLE search USING fts5(title, body, detail = 'full');
CREATE TRIGGER search_topic_del AFTER DELETE ON topic      BEGIN DELETE FROM search WHERE rowid = old.id * 4 + 1; END;
CREATE TRIGGER search_item_del  AFTER DELETE ON note_item  BEGIN DELETE FROM search WHERE rowid = old.id * 4 + 2; END;
CREATE TRIGGER search_text_del  AFTER DELETE ON transcript BEGIN DELETE FROM search WHERE rowid = old.chunk_id * 4 + 3; END;

PRAGMA user_version = 1;        -- номер схеми для майбутніх міграцій
