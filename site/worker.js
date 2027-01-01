// Runs the released Graveyard in the browser. Nothing is sent to a server.
import { loadPyodide } from "https://cdn.jsdelivr.net/pyodide/v314.0.8/full/pyodide.mjs";

const SOURCE = "https://cdn.jsdelivr.net/gh/mumernadeem/graveyard@v0.8.1/src/cli/";
const FILES = ["graveyard", "config", "ddr_writer", "fileio", "rules", "version", "checks/__init__", "checks/cost_check",
  "checks/dependency_check", "checks/incident_check", "checks/k8s_check", "checks/security_check", "checks/test_check"];

// One check in an empty folder. It uses the same function as the command "graveyard".
const RUN = `
import contextlib, io, os, pathlib, shutil, sys
sys.path[:0] = [] if "/cli" in sys.path else ["/cli"]
import graveyard

def check(incident, manifest):
    os.chdir("/")
    shutil.rmtree("/work", ignore_errors=True)
    os.makedirs("/work/incidents")
    os.chdir("/work")
    pathlib.Path(".graveyard.yml").write_text("project: checkout\\nenvironment: production\\n")
    options = ["check"]
    if incident.strip():
        pathlib.Path("incidents/incident.md").write_text(incident, encoding="utf-8")
    if manifest.strip():
        pathlib.Path("deploy.yaml").write_text(manifest, encoding="utf-8")
        options += ["--k8s-dir", "deploy.yaml"]
    output, code = io.StringIO(), 0
    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
        try:
            graveyard.main(options)
        except SystemExit as e:
            code = e.code or 0
    # The record is a file, and nobody can open it here.
    lines = [line for line in output.getvalue().splitlines() if not line.startswith("  Record: ")]
    answers = [word for line in lines for word in ("GO", "CAUTION", "BLOCK") if line.startswith(f"  {word}: ") or line.strip() == word]
    return [chr(10).join(lines), answers[-1] if answers else "", code]
`;

async function load() {
  postMessage({ state: "Loading Python …" });
  const python = await loadPyodide();
  await python.loadPackage(["pyyaml", "tzdata"], { messageCallback: () => {} });
  postMessage({ state: "Loading Graveyard …" });
  python.FS.mkdirTree("/cli/checks");
  await Promise.all(FILES.map(async (name) => {
    const answer = await fetch(`${SOURCE}${name}.py`);
    if (!answer.ok) throw new Error(`${name}.py: ${answer.status}`);
    python.FS.writeFile(`/cli/${name}.py`, await answer.text());
  }));
  python.runPython(RUN);
  return python;
}

let ready;
onmessage = async ({ data }) => {
  try {
    const python = await (ready ??= load());
    postMessage({ running: true });
    const [output, answer, code] = python.globals.get("check")(data.incident, data.manifest).toJs();
    postMessage({ output, answer, code });
  } catch (e) {
    postMessage({ error: `The check could not run: ${e.message}` });
  }
};
