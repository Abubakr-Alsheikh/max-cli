"""`max serve`: Max's tools as a page in the browser.

- `security.py` who may use it: the one-time code, the session cookie, and
  the Host and Origin checks;
- `forms.py` the catalog as forms, and a filled form as operation arguments;
- `workspace.py` each job's own folder, and safe names for uploaded files;
- `jobs.py` the jobs, each run by `run_job.py` in a process of its own;
- `server.py` the HTTP side, on Python's own web server;
- `static/` the page.
"""
