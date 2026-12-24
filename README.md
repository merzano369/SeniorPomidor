# Senior Pomidor

**English** · [Русский](README.ru.md) · [Українська](README.uk.md)

A voice assistant for Windows that stays on top of all windows. Version 3.0.

One window, two modes. **Ask**: you ask the question yourself, by voice or by typing, and the assistant sees your screen.
**Listen**: the assistant listens to computer sound and answers the question it heard.
**The window is not visible when you share your screen** (Zoom, Teams, Discord, Google Meet, OBS, screenshots), while on
your own monitor you see it as usual.

<p align="center"><img src="docs/screenshots/en/main.png" alt="Main window: a problem solved from a part of the screen, and an answer with code" width="820"></p>

It works with your claude.ai subscription (Pro/Max) through Claude Code, so no API key is needed. Questions count towards
the same subscription limits as the regular chat. You can also use **other providers with a key**: ChatGPT (OpenAI), Google
Gemini, OpenRouter, DeepSeek, Groq, Mistral, xAI (Grok), a model on your own computer (Ollama, LM Studio) or any
OpenAI-compatible service.

## Two modes

Switch between them at the top of the window.

| | **Ask** | **Listen** |
|---|---|---|
| Where the question comes from | you: by voice (“Claude, …” or F8) or by typing | computer sound: a lecture, a video, a call |
| How to ask | just say it or type it | **F7** at the start of the question and again at the end |
| What the assistant sees | a screenshot, or the part you selected (F10) | the recognized question and a screenshot |
| What the answer is like | detailed, like in a regular chat: solution, formulas, code | short, in plain words, plus a few points with details |
| What it is for | working through a problem, code, a chart or text on the screen | understanding what a lecture or video is talking about |

In both modes the answer takes your [materials](#materials-paperclip) into account, and has the buttons “Shorter”,
“More detail”, “Simpler” and “Example” below it.

## Installation (Windows 10/11)

You need Windows 10 (version 2004 or later) or Windows 11, an internet connection and a Claude Pro/Max subscription, or a
key from another service.

1. On the [project page](https://github.com/merzano369/SeniorPomidor) click the green **Code → Download ZIP** button
   ([direct link](https://github.com/merzano369/SeniorPomidor/archive/refs/heads/main.zip)).
2. Extract the whole archive (right-click → “Extract All”) to the place where the program will live.
3. Double-click **`Установить.bat`** (“Install”). It finds Python 3.10–3.14 (or installs a separate copy just for this
   program), creates an environment and downloads the libraries. The first time takes a few minutes; administrator rights
   are not needed.

Windows may show “Windows protected your PC”, because the file is not signed with a paid certificate: click “More info” →
“Run anyway”.

The setup wizard opens after installation:

1. **Claude Code**: finds or installs it, removes an old broken npm copy, helps you sign in (`/login` with your claude.ai
   account) and checks the sign-in with a test question.
2. **Settings conflicts**: finds a foreign server address or key in Claude Code settings and in Windows environment
   variables (they cause the “401 User not found” error) and removes them, keeping a backup.
3. **Graphics card**: if you have an NVIDIA card, downloads the CUDA libraries (0.7–1.2 GB) and checks that they work.
4. **Recognition models**: the ones recommended for your computer are marked; downloads show progress.
5. **Microphone and computer sound**: volume meters and a quick test of both.
6. **Keys**: F7/F8/F9/F10; you can reassign them by pressing a key.
7. **Shortcuts**: “Senior Pomidor” on the desktop and in the Start menu (and, if you like, start with Windows).

After that, start the program with the **“Senior Pomidor”** shortcut. There is no black console window.

Running `Установить.bat` again does no harm: it only adds what is missing. You can also open the wizard later:
Settings → “System” → “Check & repair”.

On the first start a short introduction opens: the two modes and the main keys, which you can try right there.
To see it again: Settings → “System” → “Show the introduction”.

<p align="center"><img src="docs/screenshots/en/welcome.png" alt="Introduction on the first start" width="720"></p>

## How to use it

| You say / press | What happens |
|---|---|
| “Claude, solve the problem on the screen” | screenshot + answer |
| “Claude, do it without loops” | a follow-up to the same problem (the conversation continues) |
| right after an answer, 15 s | you can follow up without saying “Claude” |
| “Claude” … pause … question | works too |
| “Claude, the next problem” | a new screenshot; earlier conditions are remembered |
| “Claude, new task, …” | clear the conversation and start over |
| “Claude, no screen, …” | a question without a screenshot |
| “Claude, stop” | interrupt the answer |
| “Claude, down” / “up” | scroll |
| “Claude, copy code” / “copy” | copy to the clipboard |
| “Claude, hide” / “show” | hide / show the window |
| **F7** | **Listen mode, a question from computer sound: press at the start of the question and again at the end** |
| Esc (while recording) | cancel the recording |
| F8 or the microphone | ask by voice without saying “Claude” |
| F9 | hide / show the window |
| **F10** or the camera icon | **select a part of the screen with the mouse**; it goes with your next question instead of the whole screen |
| Ctrl+Alt+arrows | move the window |
| Ctrl+Alt+X | clicks pass through the window: on / off |
| **Ctrl+Alt+Space** | **type a question**: the cursor goes to the field at the bottom of the window, Enter sends it |

### The window

At the top there is a switch between the [modes](#two-modes):

- **Ask**: your question is on the right, the answer below it. Formulas look like in a textbook, code is highlighted and has
  a “Copy” button, and long code is folded (“Show … more lines”).
- **Listen**: the “Hints” section shows what was heard and a card with the answer; “Record a question” is at the bottom.

Below an answer: copy, and one-click follow-ups in the same chat: **Shorter · More detail · Simpler · Example**.

Buttons at the top: **three lines** — all chats, new chat, help, quit · **crossed-out eye** — the window is not visible when
sharing the screen · **sliders** — settings · **arrow** — collapse to the header (the window expands by itself when an answer
comes) · **minus** — hide (F9 brings it back). In the question field: **model** (click to change), **book** — answer from your classes, **paperclip** — materials,
**camera** — a part of the screen, **microphone** — ask by voice.

A new question moves to the top of the window and the answer is written below it. If you have scrolled up, the window stays
where you are reading and an arrow to the latest answer appears at the bottom. Drag the window by its header and resize it by
its edges; position and size are remembered. Ctrl + mouse wheel changes the text size. The background is translucent
(Settings → “Appearance” → “Background opacity”), and the text is always crisp. With **clicks passing through the window**,
the mouse acts on the program underneath.

## Languages

The program speaks English, Ukrainian and Russian: windows, tooltips, messages and Claude's answers. By default it follows
the system language; to change it, go to Settings → “Appearance” → “Program language” (applies after a restart).

Voice commands (“Claude, stop”, “new task”, “copy the code”…) are expected in the program language. To choose another one:
Settings → “Speech recognition” → “Voice commands and microphone” → “Command language”; “Detect automatically” accepts all
languages at once.

To add a language, put one more file into `app/locales`: copy `en.json`, name it with the language code (`pl.json`) and
translate it. The code does not need to change.

## Typed questions, a part of the screen, chats

- **Typing**: use the “Ask anything” field at the bottom of the window when speaking aloud is inconvenient (in a library, for
  example). Commands work there too (“new task”, “no screen, …”). Ctrl+Alt+Space puts the cursor there from any program.
- **A part of the screen**: click the camera icon in the question field or press F10. The screen dims; select what you need (one
  problem, a chart, a piece of code). It goes with your next question (voice, typed or F7) instead of the whole screen, so
  the answer is more accurate and uses less of your limit. Esc cancels; the cross on the label above the field removes it.
- **Chats** (three lines at the top): all questions and answers are kept between starts. You can search for an old chat, open
  it and continue. To save everything to a file (.md): Settings → “System”. Only text is kept, only on your computer
  (`workspace\lectures\memory.db`); you can turn this off in Settings → “System”.

<p align="center"><img src="docs/screenshots/en/chats.png" alt="Chat menu" width="380"></p>

## Invisible when sharing the screen

All windows of the program (main window, settings, wizard, standard file dialogs, pop-up messages) are hidden from screen
capture. People in Zoom/Teams/Discord/Meet, OBS recordings, Snipping Tool and PrintScreen see what is under the window, while
for you the window stays in place. Click the crossed-out eye at the top of the window (or Settings → “System” → “Check
invisibility”) to see your screen the way others see it.

- There is no taskbar button and no entry in Alt+Tab. The tray icon is off by default (the taskbar is visible when sharing);
  you can turn it on in the settings.
- The cursor over the window is a regular arrow: a “hand” over an empty spot would give the window away.
- The window does not hide for its own screenshots for Claude, so nothing flickers.
- Windows 10 version 2004 or later is required. On older versions others see a black rectangle instead of the window, and the
  program tells you so.

**To be honest:** this does not protect you from a phone camera pointed at the monitor, from some remote access programs
(AnyDesk, TeamViewer and so on) or from very old screen capture drivers.

## Listen mode: a question from computer sound (F7)

1. When a question comes up in a lecture, video or call, press **F7**. The recording also includes the **2 seconds before you
   pressed it**: the program always keeps about the last 2 minutes of sound in memory (and sends it nowhere).
2. When the question ends, press **F7** again. Recording stops as soon as it is quiet, at most **1 second** later.
3. The whole piece is recognized by an accurate model (or, with cloud services, while the person is still speaking) and sent to Claude together with a screenshot. The answer is one or two
   simple sentences and, if needed, 2–3 short points with details.

- While recording, the window switches to the “Listen” tab by itself: it shows the time and a live sound wave, so you can see
  that sound is coming through. You can use the button at the bottom instead of F7. With “Pause” on (in the “Class” section), computer sound is not
  even kept in memory.
- While a class is being recorded, the question goes to Claude together with what was said in the last 5 minutes, so “why did we do
  that?” makes sense too. The chat keeps only the question itself.
- It can listen to the microphone too (a live lecture): Settings → “Speech recognition” → “What to listen to”.
- All output devices are listened to at once (speakers, headphones, HDMI), and the loudest one is used. If you switch
  headphones, the devices are reopened automatically. To choose a specific one: Settings → “Speech recognition” →
  “Recording a question”.
- Model: `large-v3` (the most accurate) with a graphics card, `large-v3-turbo` without one. While the right one is downloading,
  F7 uses a model you already have and then switches by itself. To choose another: Settings → “Speech recognition”.
- F7, F8 and F9 are captured completely and do not reach other programs.

The camera icon next to the F7 button turns the screenshot for the question on and off. When it is off, the screen is not captured at all, but a part selected with F10 is still attached.

## Materials (paperclip)

Attach what the assistant should rely on in its answers: lectures, notes, a study guide, a list of questions.
**Paperclip → “Attach files…”**, or **drag** files into the window; **paperclip → “Text from the clipboard”** / Ctrl+V for text.
Attached items are shown above the question field (the cross removes them). PDF, Word (.docx), PowerPoint (.pptx), text and
images are supported (scans and images are read by Claude itself). Save old .doc/.ppt files as .docx/.pptx or PDF. Claude
briefly tells you what it understood and then answers based on them; their terms also help speech recognition. Materials are
kept between starts; the list, text preview and removal are in Settings → “Materials”.

### Notes from a chat with Claude

1. Open **`Промпт для конспекта.txt`** (“Prompt for notes”, in Russian), copy the version you need and send it to Claude in a
   chat (version 1 is for the end of a chat, 2 gathers past chats, 3 is for the start of a new chat).
2. Click “Copy” under Claude's answer, then press **Ctrl+V** in the program (or paperclip → “Text from the clipboard”). Done.

## Settings

Saved in `workspace\settings.json` and applied immediately.

<p align="center"><img src="docs/screenshots/en/settings.png" alt="Settings window: answer tone and speech recognition" width="820"></p>

- **Answer tone**: length, tone, language, your own wishes; under “More”: notebook-style solutions, formulas, your own
  instructions.
- **Speech recognition**: what to listen to (computer sound or microphone), language, the model on your computer (download,
  select, delete) or cloud services; microphone, wake words, seconds before and after F7, “Compare models”.
- **AI models**: who answers — Claude by subscription, Claude by key or another service; the model, how much it thinks,
  a screenshot with each question.
- **Appearance**: background opacity, text size, clicks passing through the window, **colors** (Graphite, Midnight, Black, Warm,
  Light, Paper), program language; in “Ghost mode” the window fades when the mouse is not over it.
- **Keyboard shortcuts**: reassign by pressing a key, conflict check.
- **Materials**: list, text preview, removal.
- **Notes**: whether to make them right after the class, with which model, which sections they have; the folder where they are saved (Downloads by default), properties at the top of the file.
- **System**: invisibility and its check, start with Windows, tray icon, chats, log, diagnostics, “Check & repair”, introduction.

Six color themes, applied immediately without a restart:

<p align="center"><img src="docs/screenshots/en/themes.png" alt="Six themes: Graphite, Midnight, Black, Warm, Light, Paper" width="820"></p>

## Other AI providers

Settings → “AI models” → choose a service (the rest are under “Show all”), paste the key (there is a “Where to get a key” link
next to it), click “Save”, then “Load the model list” and choose a model (F7 can have a separate, faster one), then “Check”.
Keys are stored in `workspace\api_keys.json` on your computer and are never shown.

- You pay the provider at its prices (Gemini and Groq have a free tier). The screenshot goes to the same place as the question.
- If a model cannot see images (DeepSeek, for example), the screenshot is not sent and it answers from the question text.
- **Ollama / LM Studio**: the model runs right on your computer, without internet or a key. Download a model in that program and
  start its server (screenshots need a model with vision, such as `llama3.2-vision`).
- **Antigravity**: answers through your Google account, on your Antigravity plan, without a key. Install Antigravity CLI from the [official site](https://antigravity.google/docs/install?tab=cli),
  choose “Antigravity” in “AI models” and click “Sign in with Google”. The limit is shared with Antigravity itself; sign in with your own account. Google may
  use questions and answers to improve its products (you can turn this off in the Antigravity settings). The program gives it no access to files, commands or the
  internet and checks this on every new version. The screenshot for F7 is off at first with it.
- Scans and images in materials are still read by Claude Code (if it is installed).

## Speech recognition in the cloud

Without an NVIDIA graphics card, cloud services recognize F7 questions faster. Off by default. You can connect one service or several:

| Service | Model | Without paying | Key |
|---|---|---|---|
| Groq | Whisper large-v3 | 100 requests and 2 hours of sound a day | console.groq.com/keys |
| Google | Gemini Transcribe 1, Transcribe Live 1 | 300 requests a day, live separately | aistudio.google.com |
| ElevenLabs | Scribe v3 Live | 2.5 hours a month | elevenlabs.io |
| Deepgram | Nova-3 | one-time $200 credit | console.deepgram.com |
| Cloudflare | Whisper large-v3-turbo | about 3.5 hours of sound a day | dash.cloudflare.com (token and Account ID) |

1. Settings → “Speech recognition” → “Cloud services”.
2. In the service row: “Add a key” → paste the key, “Save”. The key is checked right away, and if it works, the service turns on. If the
   Google key was already entered for answers, turn the switch on yourself: it is your permission to send sound.
3. “Check” shows the response time, and the row shows how much of the limit is left and when it renews. “Who recognizes now” shows the
   order. “Compare services and models” puts the services next to local models on your last F7 question or on a piece of a recorded
   class.

With Google, ElevenLabs or Deepgram on, an F7 question is recognized while the person is still speaking: the recording strip shows the
words, and the text is ready almost right after the second press. The order is Google, ElevenLabs, Deepgram. If that fails, the recorded
piece goes to Groq, Google, Cloudflare, Deepgram, and your computer comes last. There are no connections until you press F7. A recorded class is
transcribed by the enabled services in a different order: Google, Cloudflare, Groq, Deepgram. For “Claude, …” commands the
cloud is turned on separately (“Voice commands and microphone”): then every phrase from the microphone goes to Groq or Cloudflare, if
they are on, and the request limit runs out faster.

On the free plan Google may use the sound to improve its products, and people may review it.

## If something is wrong

- **Error “401” / “User not found” / about signing in**: wizard, steps 1–2 (“Open sign-in window”, “Settings conflicts”).
- **Another provider returns an error**: what to do is written below the error; Settings → “AI models” → “Check”.
- **It does not hear “Claude”**: Settings → “Speech recognition” → “Voice commands and microphone”: check the microphone with the
  meter, add what it hears instead to “Wake words”, move “Sensitivity”.
- **F7: “The computer played no sound”**: Settings → “Speech recognition” → “Recording a question”: play a video and see which
  device's meter moves.
- **Recognition is slow**: wizard, step “Graphics card”; without NVIDIA, choose a lighter model (Settings → “Speech recognition”).
- **Anything else**: Settings → “System” → “Open log” (`workspace\overlay.log`) and “Diagnostic details”.

## Uninstalling

`Удалить.bat` (“Uninstall”) removes the shortcuts and the `.venv` environment and, if you choose so, the downloaded models and
the `workspace` folder (materials, settings, log).

## Lecture database

The program has a local SQLite database for classes: subjects, classes, recorded pieces, transcripts, topics, notes and
the list of saved files; your chats and F7 hints are kept there too. There is search across topics, notes and transcripts. It is the file `workspace\lectures\memory.db` on your computer;
the database itself sends nothing anywhere.

The “Class” section records the computer sound during a class (never the microphone): start, pause, finish. The sound is kept in
`workspace\lectures`, about 180 MB per class. The recording survives switching headphones, laptop sleep and a program crash.

The class turns into text by itself: paragraphs appear while it is still being recorded, and clicking a class in the list opens the
finished transcript. The cloud services you enabled in the settings do the work: they get only the sound without pauses, the language
and your terms. When the limits run out or the internet is gone for more than three minutes, your computer transcribes the class itself
without getting in the way of F7 (or waits — you choose in the settings). Transcribed sound is deleted after 3 days (settings →
“Speech recognition” → “Class recording”); sound that has not been transcribed is never deleted automatically.

After the class, as soon as the transcript is ready, the program makes the notes by itself: topics with explanations, “Important” (homework and
what will be on the exam), terms, formulas and review questions. The transcript, the subject and the questions you asked during the class go to
Claude (or the provider you chose). Every item is checked against the transcript: what was not found there gets a “check” mark; formulas always
have it, because they were recognised by ear. The mark does not catch everything, so check what matters yourself. You can copy the notes, save
them as an .md file or make them again. Older classes and classes shorter than 5 minutes have a “Make notes” button. To turn automatic notes
off or to choose the model and the sections: settings → “Notes”.

While making the notes, the assistant also corrects misheard terms in the transcript itself; such paragraphs are marked “corrected”.
Something is still wrong? Click a paragraph of a past class's transcript, correct it and save: search and new notes use your text, and “Restore the
original” brings back what the program heard. If the class already has notes, “Make the notes again” is right there.

“All classes” is the whole list by month with a filter by subject. The menu of a class (⋯) opens the transcript, changes the subject or deletes
the class with its recording, transcript and notes; the .md files you saved stay.

Lost the thread? The “What's it about?” button explains the last 3 minutes of the class in simple words. For that, the text of these
minutes goes to Claude (or the provider you chose).

**My classes** (the book in the question field): turn it on and ask “what did he say about normalization?”. The program searches the
transcripts and notes of your classes, and the answer says which class it comes from: subject, date and time from the start of the recording.
If nothing in your classes matches the question, they stay out of it. The button is off at first and turns off again in every new chat.

- Diagram of the tables: [`senior-pomidor-er.mmd`](app/db/senior-pomidor-er.mmd) (GitHub shows it as a picture).
- Tables: [`memory_schema.sql`](app/db/memory_schema.sql), functions: [`memory.py`](app/db/memory.py), search:
  [`memory_search.py`](app/db/memory_search.py).

## Privacy

Your voice and computer sound are recognized locally and go nowhere, unless you turn on cloud recognition yourself: then
recordings are sent only to the services you turned on (for F7, the question from 2 seconds before the first press to 1 second
after the second one; for a recorded class, its sound without pauses; for commands, every phrase from the microphone, to Groq or Cloudflare), with the language and terms from your materials.
Claude, or the provider you chose, gets only the recognized text of the question, the screenshot and your materials, and only when
you address “Claude”, type a question or press F7. If a class is being recorded, F7 also adds the text of its last 5 minutes. With “My classes” on, a question also takes
the list of your latest classes and the excerpts found in them. The log (`workspace\overlay.log`, only on your computer) contains service
messages and the text of “Claude, …” commands. For F7 questions it has only the service and the time: no question text, no answers,
no other speech from the microphone. Keys and tokens are never shown.

## For developers

- `start.bat` starts the program with a console (the log is visible); `python overlay.py --wizard` opens the wizard,
  `--settings` opens the settings right away.
- The code is in `app/` (its structure is described in `CLAUDE.md`, in Russian); default settings are in `app/config.py`.
- EXE installer: `setup\build.bat` (needs Inno Setup 6) → `Zip\SeniorPomidor-Setup-<version>.exe`.
- Screenshots for this file are in `docs/screenshots` (all questions and chats in them are made up).
- Tests: `.venv\Scripts\python.exe tests\test_overlay.py [--ui] [--whisper]`.
