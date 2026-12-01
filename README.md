# Tortuga

Tortuga is a single-user notetaking app that runs on your computer. It saves voice and text transcripts to SQLite and uses OpenAI to turn them into ordered notes. Use Python 3.11 or newer and desktop Chrome for voice capture. Manual text entry is available in current desktop browsers with JavaScript enabled.

## Install

```sh
git clone https://github.com/kvilleda12/DS219-project.git
cd DS219-project
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

On Windows PowerShell, use these commands after cloning and entering the project folder.

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

## Configure OpenAI

Get your own key from the [OpenAI API keys page](https://platform.openai.com/api-keys). API usage can incur charges on your API account. API billing is separate from a ChatGPT subscription.

From the project root, run `cp .env.example .env` on macOS or Linux, or `Copy-Item .env.example .env` in PowerShell. Open the private `.env` file locally and paste your own key after `OPENAI_API_KEY=`.

```dotenv
OPENAI_API_KEY=
# OPENAI_MODEL=gpt-4o-mini
```

`.env` is gitignored. Keep it private and never upload, share, or commit it. To use a different model, set `OPENAI_MODEL` to an OpenAI model that supports structured outputs through Chat Completions. The default is [`gpt-4o-mini`](https://developers.openai.com/api/docs/models/gpt-4o-mini). Restart Tortuga after changing either setting.

## Run and capture notes

```sh
python app.py
```

Open [Tortuga on localhost](http://127.0.0.1:5050) in a foreground desktop Chrome tab.

1. Select **Enable listening** and allow microphone access when Chrome asks.
2. Say **Hey Tortuga** at the start of an utterance, or choose **Start**. Once the page shows **Recording**, dictate your note and follow the live transcript.
3. Say **Close Tortuga** on its own or at the end of an utterance, or choose **Stop and save**. Tortuga saves the finalized text and resumes wake-phrase listening after the request finishes if listening is still enabled.

You can pause while dictating. Chrome may briefly disconnect, and Tortuga will try to reconnect while keeping finalized text. **Disable listening** turns off recognition and moves finalized speech from the current note to the text draft, where you can save, edit, or discard it. If permission was denied, allow the microphone in Chrome’s site settings and select **Enable listening** again. Background tabs and closed pages are outside the supported voice workflow.

To use Tortuga without a microphone, type or paste your thoughts in **Text draft** and select **Save and organize**. Tortuga saves your original text before contacting OpenAI. Organized notes appear below the form and persist across restarts in `instance/tortuga.sqlite3`.

If organization fails or the key is missing, open **View saved transcript** to confirm the text was saved. After correcting the issue, use **Retry organization** on the saved transcript. An interrupted request becomes eligible for retry after five minutes. If OpenAI rejects access, check your key and project permissions. For rate or quota errors, check API billing and usage limits. For model errors, check `OPENAI_MODEL` and the model's structured-output support.

## Privacy

Browser speech recognition may send microphone audio to the browser vendor, including while waiting for the wake phrase. Tortuga discards idle recognition text and stores only intentionally captured text. Closing a voice note, selecting **Stop and save**, or submitting a text draft sends its completed text to OpenAI if a key is configured. The database stays on this computer. [Web Speech API privacy behavior](https://webaudio.github.io/web-speech-api/#cloud-based-vs.-on-device-implementations)

## Test

```sh
python -m pip install -r requirements-dev.txt
python -m pytest
node --test tests/voice.test.mjs
```

Use Node.js 22 or newer for the JavaScript tests. Tests use synthetic transcripts, temporary SQLite databases, simulated browser recognition events, and fake OpenAI responses. They require no real key, microphone, or paid API calls.
