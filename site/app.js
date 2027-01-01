// The page. The check itself runs in worker.js, so that the page never freezes.
const $ = (id) => document.getElementById(id);
const LIMIT = 30; // seconds for one check, after Python is loaded
let examples = [], worker = null, loaded = false, timer = 0;

function show(output, answer, note) {
  $("verdict").textContent = answer || "No answer";
  $("output").textContent = output.trim();
  $("result").dataset.answer = answer;
  $("state").textContent = note;
}

function choose(id) {
  const example = examples.find((e) => e.id === id);
  if (!example) return;
  $("incident").value = example.incident;
  $("manifest").value = example.manifest;
  for (const b of $("examples").children) b.setAttribute("aria-pressed", b.dataset.example === id);
  show(example.output, example.answer, "Saved answer for this example. Change something and check it yourself." + (loaded ? "" : " The first check loads Python, about 7 MB."));
}

function changed() {
  for (const b of $("examples").children) b.setAttribute("aria-pressed", false);
  $("state").textContent = "You changed something. This answer is still the old one.";
}

function stop(message) {
  clearTimeout(timer);
  worker?.terminate();
  worker = null;
  loaded = false;
  $("check").disabled = false;
  show(message, "", "");
}

function start() {
  worker = new Worker("worker.js", { type: "module" });
  worker.onerror = () => stop("Python could not be loaded. Is cdn.jsdelivr.net blocked in your network?");
  worker.onmessage = ({ data }) => {
    if (data.error) return stop(data.error);
    if (data.state) return void ($("state").textContent = data.state);
    if (data.running) {
      loaded = true;
      timer = setTimeout(() => stop(`The check did not finish in ${LIMIT} seconds.`), LIMIT * 1000);
      return;
    }
    clearTimeout(timer);
    $("check").disabled = false;
    show(data.output, data.answer, `Checked just now, in your browser. Exit code ${data.code}.`);
  };
}

$("check").onclick = () => {
  if (!worker) start();
  $("check").disabled = true;
  $("state").textContent = "Checking …";
  worker.postMessage({ incident: $("incident").value, manifest: $("manifest").value });
};
$("incident").oninput = $("manifest").oninput = changed;
$("copy").onclick = async () => {
  try {
    await navigator.clipboard.writeText($("install").textContent);
    $("copy").textContent = "Copied";
  } catch {
    getSelection().selectAllChildren($("install"));
    $("copy").textContent = "Press Ctrl+C";
  }
  setTimeout(() => ($("copy").textContent = "Copy"), 2000);
};
$("stones").onclick = (event) => {
  const stone = event.target.closest("button");
  if (!stone) return;
  choose(stone.dataset.example);
  $("try").scrollIntoView();
};

fetch("examples.json").then((r) => r.json()).then((list) => {
  examples = list;
  for (const e of list) {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = e.name;
    b.dataset.example = e.id;
    b.onclick = () => choose(e.id);
    $("examples").append(b);
  }
  choose(list[0].id);
}).catch(() => ($("state").textContent = "The examples could not be loaded. Please load the page again."));
