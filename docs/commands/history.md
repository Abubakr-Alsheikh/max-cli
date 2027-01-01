# History

`max history` lists what Max did, newest first: commands from any terminal, the dashboard, the web page, the queue and the AI. The dashboard's Activity page shows the same list.

```bash
max history                     # the last 20
max history -n 100
max history --kind pdf          # only PDF commands
max history --failed            # only what failed
max history --search holiday    # a name, file or message
```

**Options:**

- `-n`, `--limit` - Rows to show, up to 500 (default: 20)
- `-k`, `--kind` - Only one kind: `download`, `video`, `audio`, `images`, `pdf`, `files`, `ai` or `tools`
- `--failed` - Only what failed
- `-s`, `--search` - Only entries with this text in the name, files or message

Max keeps the last 500 entries in `~/.max_cli/activity_log.json`. Passwords never go in. To empty it, use **Clear history** on the dashboard.

Three other lists are about something else: `max files history` shows the changes `max files undo` can reverse, `max grab history` your downloads, and `max queue history` the finished background jobs.
