-- Версія схеми 1 -> 2: чати й підказки за F7 живуть в одній таблиці, без дублювання.
-- hint і hint_answer ще ніде не заповнюються (memory.save_hint ніхто не викликає), тому їх просто прибираємо.
DROP TABLE hint_answer;
DROP TABLE hint;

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

CREATE INDEX question_chat    ON question(chat_id, id);
CREATE INDEX question_lecture ON question(lecture_id, at_ms);
CREATE INDEX question_parent  ON question(parent_id);
CREATE INDEX question_time    ON question(created_at);

PRAGMA user_version = 2;
