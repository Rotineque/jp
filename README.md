# JP

**Jobs that fit. A true CV for each.**

![Three job posts with their scores](docs/hero.png)

JP is a Windows app for job hunting. It reads public job boards for the titles you want, scores each job against your CV with reasons, and makes a CV for each one from statements you confirmed. It fills in application forms and stops there: you press Submit.

![JP showing why a job fits and what is missing](docs/app.png)

## What it does

- **Scores jobs honestly.** A score out of 100, what you match, what you are missing, what to check. It tells you when a job is not for you.
- **Uses only facts you ticked.** Your CV is split into single statements. A number or name that is not in them is blocked before a CV or letter is made.
- **Fills forms, never sends them.** Your details and drafted answers go into the employer's form in Microsoft Edge. The code refuses to click Submit.
- **Takes notes in interviews.** JP Notes records a call and writes the transcript and summary on your own PC. It is built on [Yogurt](https://github.com/FrigadeHQ/yogurt). Ask everyone on the call before you record.

JP does not open LinkedIn. You can paste a post from there.

## What you need

- 64-bit Windows 10 or 11 with Microsoft Edge
- Your own [Anthropic API key](https://platform.claude.com/settings/keys). Anthropic charges you directly; our estimate is about 3 US cents to score a job and 40 cents for a CV with a company brief
- For JP Notes: 8 GB of memory, and 5 to 12 GB of disk for the models it downloads

The app is in English. Your CV can be in English or Polish.

## Install

Download `JP-Setup-1.0.0.exe` from [Releases](https://github.com/Rotineque/jp/releases). It installs for your Windows account only and needs no administrator rights.

The installer is not code-signed yet, so Windows may say "Windows protected your PC". Compare the file's SHA-256 with the one on the release page before you choose to run it:

```powershell
Get-FileHash "$HOME\Downloads\JP-Setup-1.0.0.exe"
```

## Status

Version 1.0.0, a first public version. AI makes mistakes: read everything before you send it. Found a problem, or bad AI text? [Open an issue](https://github.com/Rotineque/jp/issues), without personal data: issues are public.

## Privacy

JP has no server and no tracking. Your files stay in `%LOCALAPPDATA%\JP`. Your CV, preferences and the jobs you score go to Anthropic under your own account. See [PRIVACY.md](PRIVACY.md) and [installer/TERMS.txt](installer/TERMS.txt).

## Build it yourself

```powershell
pwsh -NoProfile -File installer\build.ps1
```

This makes `dist\JP-Setup-1.0.0.exe`. The script's first lines list the tools it needs. To run the app from source:

```powershell
python -m venv .venv
.venv\Scripts\pip install -e ".[dev]"
$env:JP_HOME = "$env:TEMP\jp-dev"
.venv\Scripts\python -m jp.desktop.app
```

Tests: `.venv\Scripts\python -m pytest`. They use an invented person and call no AI and no job board.

## Credits

JP Notes is a modified version of **[Yogurt](https://github.com/FrigadeHQ/yogurt) by Frigade**, MIT licence. The recording, transcription and summaries are their work. Our changes are in [installer/yogurt.patch](installer/yogurt.patch) and [installer/notes_brand.py](installer/notes_brand.py). JP is not affiliated with Frigade; please bring JP Notes problems here, not to them.

The speech and notes models, and everything else JP builds on, are in [CREDITS.md](CREDITS.md).

JP uses Claude through your own account. It is not made or endorsed by Anthropic.

## Licence

[MIT](LICENSE). Other people's parts keep their own licences.
