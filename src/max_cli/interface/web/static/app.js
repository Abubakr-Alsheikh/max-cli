"use strict";
// The page for `max serve`. The server describes every action (forms.py) and
// this file draws it. Text goes in with textContent only: file names and
// PDF fields come from files anyone may have made.

const POLL_MS = 400;
const RETRY_MS = 3000;
const MAX_TRIES = 5; // of an upload that gets no further
const JOB_KEY = "max-job"; // sessionStorage: a phone reloads a page it put away
// Types some browsers leave out of video/* and audio/*.
const MORE_SUFFIXES = ",.mkv,.avi,.flv,.wmv,.wma,.opus,.heic";
const BUSY = ["waiting", "running"];
const $ = (id) => document.getElementById(id);

const state = {
  setup: null, // the actions and limits
  job: null, // promise of the job's id
  files: [], // {name, size, kind, number, status, request}
  action: null,
  running: false,
};

function make(tag, props = {}, ...children) {
  const element = Object.assign(document.createElement(tag), props);
  element.append(...children);
  return element;
}

function sizeText(bytes) {
  const units = ["B", "KB", "MB", "GB"];
  let step = 0;
  while (bytes >= 1000 && step < units.length - 1) {
    bytes /= 1000;
    step += 1;
  }
  return `${step ? bytes.toFixed(1) : bytes} ${units[step]}`;
}

const sleep = (ms) => new Promise((done) => setTimeout(done, ms));

function show(element, text) {
  element.textContent = text;
  element.hidden = !text;
}

class Unreachable extends Error {}

async function call(method, path, data) {
  const options = { method, headers: { "X-Max-Request": "1" } };
  if (method === "POST") options.body = JSON.stringify(data || {});
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new Unreachable("Max isn't answering. Is max serve still running?");
  }
  const reply = await response.json();
  if (!response.ok) throw new Error(reply.error);
  return reply;
}

// --- files -----------------------------------------------------------------

function addFiles(list) {
  show($("notice"), "");
  const room = state.setup.max_files - state.files.length;
  const chosen = [...list];
  if (chosen.length > room) {
    show($("notice"), `Max takes ${state.setup.max_files} files at a time.`);
  }
  for (const source of chosen.slice(0, room)) {
    const file = { name: source.name, size: source.size, status: "0%" };
    state.files.push(file);
    const suffix = (/\.[^.]*$/.exec(source.name) || [""])[0].toLowerCase();
    if (!state.setup.suffixes.includes(suffix)) {
      fail(file, "Max's page doesn't take this type");
    } else if (source.size > state.setup.max_upload) {
      fail(file, `Over the ${sizeText(state.setup.max_upload)} limit`);
    } else {
      upload(file, source);
    }
  }
  drawFiles();
}

function fail(file, message) {
  file.failed = true;
  file.status = message;
}

async function newJob() {
  const job = await call("POST", "/api/jobs");
  sessionStorage.setItem(JOB_KEY, job.id);
  return job.id;
}

async function upload(file, source) {
  try {
    state.job = state.job || newJob();
    const job = await state.job;
    if (file.removed) return;
    Object.assign(file, await send(file, source, job), { status: "" });
  } catch (error) {
    if (!state.files.some((other) => other.number !== undefined)) state.job = null;
    fail(file, error.message);
  }
  drawFiles();
}

// crypto.randomUUID isn't there on a page without HTTPS.
const newKey = () => [...crypto.getRandomValues(new Uint8Array(16))].map((n) => n.toString(16).padStart(2, "0")).join("");

function showStatus(file, text) {
  file.status = text;
  if (file.sizeText) file.sizeText.textContent = text;
}

// Send the file. When the connection drops, ask how much arrived and send the
// rest: a phone that sleeps or changes network doesn't start again.
async function send(file, source, job) {
  file.key = newKey();
  let from = 0;
  let tries = 0;
  for (;;) {
    try {
      return await put(file, source, job, from);
    } catch (error) {
      if (!(error instanceof Unreachable) || file.removed) throw error;
    }
    const before = from;
    const arrived = await askArrived(file, job);
    if (arrived.file) return arrived.file;
    from = arrived.bytes;
    tries = from > before ? 0 : tries + 1;
    if (tries >= MAX_TRIES) throw new Error("The upload keeps stopping. Add the file again.");
  }
}

// How much of the file Max has, once it answers again.
async function askArrived(file, job) {
  for (;;) {
    showStatus(file, "Waiting for the connection...");
    await sleep(RETRY_MS);
    if (file.removed) throw new Error("Removed");
    try {
      const status = await call("GET", `/api/jobs/${job}`);
      const whole = status.files.find((other) => other.key === file.key);
      if (whole) return { file: whole };
      const bytes = status.arrived[file.key] || 0;
      if (bytes < file.size) return { bytes }; // else Max is checking it
    } catch (error) {
      if (!(error instanceof Unreachable)) throw error;
    }
  }
}

// fetch can't report an upload's progress, XMLHttpRequest can.
function put(file, source, job, from) {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    file.request = request;
    request.open("PUT", `/api/jobs/${job}/files?name=${encodeURIComponent(source.name)}&key=${file.key}&from=${from}`);
    request.setRequestHeader("X-Max-Request", "1");
    request.upload.onprogress = (event) => {
      showStatus(file, `${Math.floor(((from + event.loaded) / source.size) * 100)}%`);
    };
    request.onerror = () => reject(new Unreachable("The upload stopped."));
    request.onload = () => {
      let reply = {};
      try {
        reply = JSON.parse(request.responseText);
      } catch {
        // an empty answer: the message below covers it
      }
      if (request.status === 201) resolve(reply);
      else reject(new Error(reply.error || "The upload failed."));
    };
    request.send(from ? source.slice(from) : source);
  });
}

async function removeFile(file) {
  file.removed = true;
  if (file.request) file.request.abort();
  state.files = state.files.filter((other) => other !== file);
  drawFiles();
  if (file.number === undefined && !file.key) return;
  const sent = file.number === undefined ? `uploads/${file.key}` : `files/${file.number}`;
  try {
    await call("DELETE", `/api/jobs/${await state.job}/${sent}`);
  } catch (error) {
    show($("notice"), error.message);
  }
}

function moveUp(index) {
  const [file] = state.files.splice(index, 1);
  state.files.splice(index - 1, 0, file);
  drawFiles();
  const buttons = $("files").children[index - 1].querySelectorAll("button");
  buttons[0].focus();
}

function drawFiles() {
  const ordered = state.files.length > 1;
  $("files").replaceChildren(
    ...state.files.map((file, index) => {
      file.sizeText = make("span", {
        className: "file-size",
        textContent: file.status || sizeText(file.size),
      });
      const row = make("li", { className: file.failed ? "failed" : "" });
      row.append(make("span", { className: "name", textContent: file.name }), file.sizeText);
      if (ordered && index > 0) {
        const up = make("button", { type: "button", className: "quiet", textContent: "↑" });
        up.setAttribute("aria-label", `Move ${file.name} up`);
        up.disabled = state.running;
        up.onclick = () => moveUp(index);
        row.append(up);
      }
      const remove = make("button", { type: "button", className: "quiet", textContent: "✕" });
      remove.setAttribute("aria-label", `Remove ${file.name}`);
      remove.disabled = state.running;
      remove.onclick = () => removeFile(file);
      row.append(remove);
      return row;
    }),
  );
  $("clear").hidden = !state.files.length;
  $("clear").disabled = state.running;
  drawActions();
}

async function startOver() {
  const job = state.job;
  for (const file of state.files) {
    file.removed = true;
    if (file.request) file.request.abort();
  }
  Object.assign(state, { job: null, files: [], action: null });
  sessionStorage.removeItem(JOB_KEY);
  $("results-card").hidden = true;
  $("form").hidden = true;
  show($("notice"), "");
  drawFiles();
  if (!job) return;
  try {
    await call("DELETE", `/api/jobs/${await job}`);
  } catch (error) {
    show($("notice"), error.message);
  }
}

// --- actions ---------------------------------------------------------------

const ready = () => state.files.filter((file) => file.number !== undefined);

function fits(action, files) {
  return (
    files.every((file) => action.kinds.includes(file.kind)) &&
    (action.mode !== "set" || files.length === action.count)
  );
}

function drawActions() {
  const files = ready();
  const offered = files.length ? state.setup.actions.filter((item) => fits(item, files)) : [];
  const lost = files.length && !offered.length;
  show($("actions-note"), lost ? "No action takes these files together. Remove one kind." : "");
  $("actions-card").hidden = !files.length;
  $("actions").replaceChildren(
    ...offered.map((action) => {
      const button = make("button", { type: "button", textContent: action.title });
      button.title = action.summary;
      button.disabled = state.running;
      button.setAttribute("aria-pressed", String(state.action === action));
      button.onclick = () => chooseAction(action);
      return button;
    }),
  );
  if (state.action && !offered.includes(state.action)) {
    state.action = null;
    $("form").hidden = true;
  }
  const uploading = state.files.some((file) => file.number === undefined && !file.failed);
  $("run").disabled = state.running || uploading;
}

function chooseAction(action) {
  state.action = action;
  $("form-title").textContent = action.title;
  $("form-summary").textContent = action.summary;
  $("fields").replaceChildren(...action.fields.filter((f) => !f.advanced).map(drawField));
  const more = action.fields.filter((f) => f.advanced).map(drawField);
  $("more-fields").replaceChildren(...more);
  $("more").hidden = !more.length;
  $("more").open = false;
  show($("form-error"), "");
  $("progress").textContent = "";
  $("form").hidden = false;
  drawActions();
}

function control(field) {
  if (field.kind === "choice") {
    const list = make("select");
    list.append(...field.choices.map((choice) => make("option", { value: choice, textContent: choice })));
    if (field.default !== null) list.value = field.default;
    return list;
  }
  if (field.kind === "bool") {
    return make("input", { type: "checkbox", checked: Boolean(field.default) });
  }
  if (field.multiple) return make("textarea", { value: (field.default || []).join("\n") });
  const input = make("input", { value: field.default === null ? "" : field.default });
  if (field.kind === "int" || field.kind === "float") {
    input.type = "number";
    input.step = field.kind === "int" ? "1" : "any";
    if (field.minimum !== null) input.min = field.minimum;
    if (field.maximum !== null) input.max = field.maximum;
  } else if (field.kind === "secret") {
    input.type = "password";
    input.autocomplete = "new-password";
  }
  return input;
}

function drawField(field) {
  const input = control(field);
  input.id = `field-${field.name}`;
  input.name = field.name;
  input.required = field.required;
  const help = make("small", {
    id: `help-${field.name}`,
    textContent: field.multiple ? `${field.help} One per line.` : field.help,
  });
  input.setAttribute("aria-describedby", help.id);
  const label = make("label", { htmlFor: input.id });
  if (field.kind === "bool") {
    label.append(input, field.label);
    return make("div", { className: "field check" }, label, help);
  }
  label.append(field.label);
  return make("div", { className: "field" }, label, input, help);
}

function values() {
  const filled = {};
  for (const field of state.action.fields) {
    const input = $(`field-${field.name}`);
    if (field.kind === "bool") filled[field.name] = input.checked;
    else if (field.multiple) filled[field.name] = input.value.split("\n").filter((line) => line.trim());
    else filled[field.name] = input.value;
  }
  return filled;
}

// --- running ---------------------------------------------------------------

function setRunning(running) {
  state.running = running;
  $("stop").hidden = !running;
  $("picker").disabled = running;
  drawFiles();
}

async function run(event) {
  event.preventDefault();
  if (state.running || !state.action) return;
  show($("form-error"), "");
  const broken = [...$("form").elements].find((input) => !input.checkValidity());
  if (broken) {
    if ($("more-fields").contains(broken)) $("more").open = true;
    broken.focus();
    show($("form-error"), `${broken.labels[0].textContent}: ${broken.validationMessage}`);
    return;
  }
  $("results-card").hidden = true;
  // Players hold on to their file, which the next run replaces.
  for (const media of document.querySelectorAll("#results video, #results audio")) {
    media.onerror = null;
    media.removeAttribute("src");
    media.load();
  }
  $("results").replaceChildren();
  setRunning(true);
  try {
    const job = await state.job;
    const status = await call("POST", `/api/jobs/${job}/run`, {
      action: state.action.id,
      values: values(),
      files: ready().map((file) => file.number),
    });
    await follow(status);
  } catch (error) {
    $("progress").textContent = "";
    $("bar").hidden = true;
    show($("form-error"), error.message);
  }
  setRunning(false);
}

function clock(ms) {
  const seconds = Math.floor(ms / 1000);
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

const percent = (progress) => Math.floor(((progress && progress.share) || 0) * 100);

// Some work can't say how far it is: then only the time shows.
function workingText(progress, ms) {
  const parts = [];
  if (progress && progress.runs > 1) parts.push(`File ${progress.run} of ${progress.runs}`);
  if (percent(progress)) parts.push(`${percent(progress)}%`);
  return `${parts.join(" · ") || "Working..."} · ${clock(ms)}`;
}

function drawBar(job) {
  const done = job.status === "running" ? percent(job.progress) : 0;
  $("bar").hidden = !done;
  $("bar").value = done;
}

// Watch the job until it ends. A phone that sleeps loses the connection while
// the computer works on, so a failed look is tried again.
async function follow(status) {
  let started = 0;
  while (BUSY.includes(status.status)) {
    if (status.status === "waiting") {
      $("progress").textContent = status.ahead ? `Waiting: ${status.ahead} before this one` : "Waiting...";
    } else {
      started = started || Date.now();
      $("progress").textContent = workingText(status.progress, Date.now() - started);
    }
    drawBar(status);
    await sleep(POLL_MS);
    try {
      status = await call("GET", `/api/jobs/${status.id}`);
    } catch (error) {
      if (!(error instanceof Unreachable)) throw error;
      $("progress").textContent = "Can't reach Max. Trying again...";
      await sleep(RETRY_MS);
    }
  }
  drawBar(status);
  $("progress").textContent = { done: "Done", stopped: "Stopped" }[status.status] || "";
  if (status.status === "done" || status.status === "failed") drawResults(status);
}

// The page was reloaded: show the job it had.
async function resume() {
  const id = sessionStorage.getItem(JOB_KEY);
  if (!id) return;
  let job;
  try {
    job = await call("GET", `/api/jobs/${id}`);
  } catch {
    sessionStorage.removeItem(JOB_KEY); // the job is gone: start fresh
    return;
  }
  state.job = Promise.resolve(id);
  state.files = job.files.map((file) => ({ ...file, status: "" }));
  drawFiles();
  const action = state.setup.actions.find((item) => item.id === job.action);
  if (!action || !fits(action, ready())) return;
  chooseAction(action);
  setRunning(BUSY.includes(job.status));
  try {
    await follow(job);
  } catch (error) {
    show($("form-error"), error.message);
  }
  setRunning(false);
}

async function stop() {
  try {
    await call("POST", `/api/jobs/${await state.job}/stop`);
  } catch (error) {
    show($("form-error"), error.message);
  }
}

function drawResult(job, result, number) {
  const url = `/api/jobs/${job.id}/results/${number}`;
  const row = make("li");
  if (/\.(jpe?g|png|webp|gif|avif)$/i.test(result.name)) {
    // A new address each run: the browser would show the last run's picture.
    const view = `${url}?view=1&at=${Date.now()}`;
    // Opened full size, a phone can save the picture to its photos.
    const open = make("a", { href: view, target: "_blank", rel: "noopener", className: "preview" });
    open.setAttribute("aria-label", `Open ${result.name}`);
    open.append(make("img", { src: view, alt: "", loading: "lazy" }));
    row.append(open);
  }
  const player = /\.(mp4|m4v|webm|mov)$/i.test(result.name)
    ? "video"
    : /\.(mp3|m4a|aac|wav|flac|ogg|opus)$/i.test(result.name) && "audio";
  if (player) {
    const media = make(player, { controls: true, preload: "metadata", src: `${url}?view=1&at=${Date.now()}` });
    media.setAttribute("playsinline", ""); // iPhones go full screen without it
    media.onerror = () => media.remove(); // a format this browser can't play
    row.append(media);
  }
  row.append(make("span", { className: "name", textContent: result.all ? "Everything in one ZIP" : result.name }));
  const size = make("span", { className: "size", textContent: sizeText(result.size) });
  if (result.source_size) {
    const change = Math.round((1 - result.size / result.source_size) * 100);
    size.textContent = `${sizeText(result.source_size)} → ${sizeText(result.size)} `;
    if (change > 0) size.append(make("span", { className: "saved", textContent: `${change}% smaller` }));
    else if (change < 0) size.append(`${-change}% larger`);
  }
  const link = make("a", { href: url, download: result.name, textContent: "Download" });
  link.setAttribute("aria-label", `Download ${result.name}`);
  row.append(size, link);
  return row;
}

function drawResults(job) {
  const items = (list) => list.map((text) => make("li", { textContent: text }));
  $("problems").replaceChildren(...items(job.problems));
  // Files speak for themselves. Without any, the message is the answer.
  show($("message"), job.results.length ? "" : job.messages.join(" "));
  $("notes").replaceChildren(...items(job.notes));
  $("values").replaceChildren(
    ...Object.entries(job.fields).flatMap(([name, value]) => [
      make("dt", { textContent: name }),
      make("dd", { textContent: value }),
    ]),
  );
  $("results").replaceChildren(...job.results.map((result, number) => drawResult(job, result, number)));
  $("results-card").hidden = false;
  $("results-title").focus();
}

// --- start -----------------------------------------------------------------

async function start() {
  const code = new URLSearchParams(location.hash.slice(1)).get("code");
  // The code is a key: take it out of the address bar and the history.
  if (code) history.replaceState(null, "", "/");
  try {
    if (code) {
      try {
        await call("POST", "/api/pair", { code });
      } catch (error) {
        // An old link in a browser that's already in still works.
        await call("GET", "/api/actions").catch(() => {
          throw error;
        });
      }
    }
    state.setup = await call("GET", "/api/actions");
  } catch (error) {
    show($("notice"), error.message);
    return;
  }
  if (state.setup.on_network) {
    $("where").textContent = "Files go to the computer running Max, over your network. Max works on copies.";
  } else {
    $("picker").accept += MORE_SUFFIXES;
  }
  $("files-card").hidden = false;
  await resume();
}

$("picker").onchange = (event) => {
  addFiles(event.target.files);
  event.target.value = ""; // so the same file can be chosen again
};
for (const name of ["dragenter", "dragover"]) {
  $("drop").addEventListener(name, (event) => {
    event.preventDefault();
    $("drop").classList.add("over");
  });
}
$("drop").addEventListener("dragleave", () => $("drop").classList.remove("over"));
$("drop").addEventListener("drop", (event) => {
  event.preventDefault();
  $("drop").classList.remove("over");
  if (!state.running) addFiles(event.dataTransfer.files);
});
// A file dropped beside the box would open in the tab and lose the page.
for (const name of ["dragover", "drop"]) window.addEventListener(name, (event) => event.preventDefault());
$("clear").onclick = startOver;
$("form").onsubmit = run;
$("stop").onclick = stop;
start();
