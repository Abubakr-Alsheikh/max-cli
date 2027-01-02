---
name: max-cli
description: Work on local media and documents with the `max` command. Compress, convert, cut or join video and audio, make GIFs, edit music tags, transcribe speech, merge, split, compress, OCR or lock PDFs, resize, convert or strip images, download from YouTube and other sites, and find duplicate files. Use it when the user asks for any of these on files on their computer, or names Max CLI.
license: MIT
compatibility: Needs a shell on the user's computer and Max CLI (Python 3.9 or newer). Video and audio commands need FFmpeg.
---

# Max CLI

`max <group> <command>` does one job on files. Prefer it to writing FFmpeg, Pillow or PyMuPDF code by hand.

## Before the first command

1. Run `max --version`. If it is missing, tell the user and offer `uv tool install max-cli` (or `pipx install max-cli`). Install it only after they agree.
2. Run `max <group> <command> --help` before you use a command for the first time. It is the current list of options; don't guess one.
3. If something fails, `max doctor` checks FFmpeg, the AI, YouTube and the folders, and prints the fix for each.

Never run a bare `max`, `max dashboard` or `max ai chat`: they are interactive screens for people.

## Commands by job

| Job | Command |
|-----|---------|
| Make a video smaller | `max video compress in.mp4 -o out.mp4` (`--level high`, `balanced` or `max`; or `--size 25MB`) |
| Keep part of a video | `max video cut in.mp4 --start 00:01:00 --end 00:02:30 -o part.mp4` |
| Join videos | `max video concat a.mp4 b.mp4 -o joined.mp4` |
| Cut out the pauses | `max video cut-silence talk.mp4` |
| GIF, one frame, mute | `max video gif in.mp4`, `max video snap in.mp4 --time 5`, `max video mute in.mp4` |
| Sound from a video | `max video to-audio in.mp4 --format mp3` |
| Convert audio | `max video audio-convert in.wav --format mp3` |
| Make audio smaller | `max audio compress in.wav` |
| Read or write music tags | `max audio get song.mp3`, `max audio set song.mp3 --title "T" --artist "A"` |
| Transcript or subtitles | `max audio transcribe talk.mp3 --format srt` (uses the user's Gemini key) |
| Make images smaller | `max images compress photo.jpg` (`-q 80`, `-m 1920` for the longest side, `--size 2MB`) |
| Resize or convert images | `max images resize photo.jpg -w 1200`, `max images convert logo.svg --to png` |
| Remove GPS and camera data | `max images strip photo.jpg` |
| Merge PDFs | `max pdf merge a.pdf b.pdf -o both.pdf` |
| Keep some PDF pages | `max pdf split in.pdf --start 1 --end 10 -o part.pdf` (`--list` counts the pages) |
| Make a PDF smaller | `max pdf compress in.pdf` (`--size 5MB`) |
| Text from a scan | `max pdf ocr scan.pdf` (needs Tesseract) |
| Download a video | `max grab download "URL" --no-playlist --quality h -o FOLDER` |
| Download audio only | `max grab download "URL" --audio --no-playlist -o FOLDER` |
| Find duplicate files | `max files duplicates FOLDER --recursive` |

`max --help` lists the groups and `max <group> --help` the rest of the commands.

## How it behaves

- **Results are new files.** Most commands leave the input alone and save beside it, such as `in_compressed.mp4`. Give `-o` where the command has it, so you know the name. A result that exists can be replaced without a question, so check the `-o` path first.
- **Several files:** most commands take several files, a folder or a quoted pattern (`"*.m4a"`), with `--recursive` for subfolders. Files already done are skipped; `--redo` runs them again. With several files, leave `-o` out.
- **Exit codes:** 0 worked, 1 failed or was refused. The message says why. Afterwards check that the output file exists and isn't empty.
- **Questions:** with no terminal to answer in, a command that asks for confirmation stops with exit code 1 and changes nothing.
- **FFmpeg:** without a terminal Max won't offer to download it. `max config setup-ffmpeg` installs it; ask the user first.
- **Long work:** add `--queue` where the command has it. It returns at once; `max queue status` shows the jobs, `max queue history` how they ended, and `max queue cancel ID` stops one.
- **What ran before:** `max history` lists it, `max history --failed` only the failures.
- **Paths:** quote any path with spaces.

## Ask the user first

- Before anything that moves, renames, overwrites or deletes: `max files order`, `max files smart-sort`, `max files duplicates --delete`, `max files shred`, `max audio organize`, `max audio set`, `max audio batch`, `max audio clear`. Not all of them ask by themselves. `files order`, `files smart-sort` and `audio organize` take `--dry-run`: run that, show the plan, then ask.
- Before `--force`. It skips Max's own question, so pass it only when the user has agreed to that exact change. `files shred` can't be undone.
- Before a batch that will run for a long time or download a whole playlist.
- Before `max ai ...`, `max files smart-sort` and `max audio transcribe`: they send content to the user's AI provider and use their quota. You are an agent already, so don't call `max ai ask` to plan work you can do with the commands above.

`max files undo` puts back the last rename, move or delete that Max made.

Keep the user's secrets out of the chat: don't read `~/.max_config.env`, and don't run `max config export --include-secrets`. A password given to `max pdf lock --password` ends up in the shell's history, so suggest that the user runs that one.
