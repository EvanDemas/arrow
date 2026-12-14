import json, os, pathlib, re, subprocess, sys, time

SPEC = pathlib.Path(sys.argv[1]).read_text()
OUT = pathlib.Path(os.environ["OUT_DIR"]); OUT.mkdir(parents=True, exist_ok=True)
ISSUE = os.environ.get("ISSUE_NUM", "")
HOLDOUT_DIR = os.environ.get("HOLDOUT_DIR")
MAX_ATTEMPTS = int(os.environ.get("MAX_ATTEMPTS", "3"))
MAX_TURNS = os.environ.get("MAX_TURNS", "30")
TASK_BUDGET = float(os.environ.get("TASK_BUDGET_USD", "1.50"))
ATTEMPT_TIMEOUT = int(os.environ.get("TIMEOUT_S", "900"))
TOOLS = "Read,Edit,Write,Glob,Grep,Bash(python -m pytest:*),Bash(git status:*),Bash(git diff:*)"

RULES = """You are implementing a task in this repository (the Python library "arrow").
Rules:
- Change only what the spec requires. Respect its "Out of scope" section.
- Never modify anything under .github/ or factory/.
- Add or update tests for your change.
- Run `python -m pytest -q` and fix failures you caused.
- Do not commit. Leave changes in the working tree.
- Finish with a 3-5 sentence summary of what you did.
"""

def build_prompt(feedback):
    p = f"{RULES}\nSPEC:\n{SPEC}\n"
    if feedback:
        p += ("\nA previous attempt already modified the working tree, but verification failed. "
              "Fix the problem. Do not start over unless necessary.\n\n"
              "VERIFICATION OUTPUT (tail):\n" + feedback)
    return p

def run_agent(prompt, budget_left):
    cmd = ["docker", "run", "--rm",
           "--user", f"{os.getuid()}:{os.getgid()}",
           "-e", "HOME=/tmp/agent-home", "-e", "ANTHROPIC_API_KEY",
           "--memory", "4g", "--cpus", "2",
           "-v", f"{os.getcwd()}:/work", "-w", "/work",
           "factory-agent",
           "claude", "-p", prompt, "--output-format", "json",
           "--max-turns", MAX_TURNS, "--max-budget-usd", f"{budget_left:.2f}",
           "--allowedTools", TOOLS]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=ATTEMPT_TIMEOUT)
    except subprocess.TimeoutExpired:
        return {"timeout": True}
    try:
        r = json.loads(p.stdout)
    except Exception:
        r = {}
    r["_rc"] = p.returncode
    (OUT / "last_agent_stderr.txt").write_text(p.stderr[-4000:])
    return r

def host_env():
    return {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}

def run_tests():
    try:
        p = subprocess.run([sys.executable, "-m", "pytest", "-q"],
                           capture_output=True, text=True, timeout=600, env=host_env())
        tail = "\n".join((p.stdout + p.stderr).strip().splitlines()[-60:])
        return p.returncode == 0, tail
    except subprocess.TimeoutExpired:
        return False, "pytest timed out after 600s"

def run_holdouts():
    """Returns (True/False/None, counts_only_summary). None means no holdouts apply."""
    if not HOLDOUT_DIR:
        return None, ""
    base = pathlib.Path(HOLDOUT_DIR) / "scenarios"
    paths = [str(p) for p in (base / "regression", base / f"issue_{ISSUE}") if p.exists()]
    if not paths:
        return None, ""
    try:
        p = subprocess.run([sys.executable, "-m", "pytest", "-q", "--tb=no",
                            "-p", "no:cacheprovider", *paths],
                           capture_output=True, text=True, timeout=600, env=host_env())
    except subprocess.TimeoutExpired:
        return False, "timed out"
    lines = [l for l in p.stdout.strip().splitlines() if l.strip()]
    counts = re.findall(r"\d+ (?:passed|failed|errors?)", lines[-1]) if lines else []
    return p.returncode == 0, ", ".join(counts) or "no result"

def diff_stats():
    subprocess.run(["git", "add", "-N", "."], capture_output=True)
    out = subprocess.run(["git", "diff", "--numstat"], capture_output=True, text=True).stdout
    files = lines = 0
    for row in out.splitlines():
        a, d, _ = row.split("\t", 2)
        files += 1
        lines += (int(a) if a.isdigit() else 0) + (int(d) if d.isdigit() else 0)
    return files, lines

attempts, spent, feedback, status = [], 0.0, None, "failed"
t_start = time.time()
for n in range(1, MAX_ATTEMPTS + 1):
    left = TASK_BUDGET - spent
    if left < 0.02:
        status = "budget_exhausted"
        break
    t0 = time.time()
    r = run_agent(build_prompt(feedback), left)
    cost = float(r.get("total_cost_usd") or 0)
    spent += cost
    (OUT / f"attempt{n}_result.json").write_text(json.dumps(r, indent=2))

    repo_ok, tail = run_tests()
    files, lines = diff_stats()
    ok, holdout = repo_ok, None
    if ok and files == 0:
        ok, tail = False, "No files were changed. Implement the spec."
    if ok:
        holdout, hsum = run_holdouts()
        if holdout is False:
            ok = False
            tail = (f"Hidden behavioral checks failed ({hsum}). The visible tests pass, but "
                    "behavior the spec requires is still wrong. Re-read the acceptance "
                    "criteria and think about edge cases.")
    (OUT / f"attempt{n}_tests.txt").write_text(tail)
    attempts.append({"attempt": n, "cost_usd": round(cost, 4), "turns": r.get("num_turns"),
                     "seconds": round(time.time() - t0), "tests_passed": repo_ok,
                     "holdout": {True: "pass", False: "fail", None: "none"}[holdout],
                     "files_changed": files, "lines_changed": lines})
    if ok:
        status = "passed"
        break
    feedback = tail
    if spent >= TASK_BUDGET:
        status = "budget_exhausted"
        break

metrics = {"issue": ISSUE, "status": status, "total_cost_usd": round(spent, 4),
           "seconds": round(time.time() - t_start), "attempts": attempts}
(OUT / "metrics.json").write_text(json.dumps(metrics, indent=2))

rows = "\n".join(
    f"| {a['attempt']} | ${a['cost_usd']} | {a['turns']} | {a['seconds']}s | "
    f"{'pass' if a['tests_passed'] else 'fail'} | {a['holdout']} | "
    f"{a['files_changed']} files / {a['lines_changed']} lines |" for a in attempts)
summary = (f"**Factory run: {status}**\n\nTotal cost: ${metrics['total_cost_usd']} "
           f"(task budget ${TASK_BUDGET:.2f}), {metrics['seconds']}s\n\n"
           "| Attempt | Cost | Turns | Time | Tests | Hidden checks | Diff |\n"
           f"|---|---|---|---|---|---|---|\n{rows}\n")
(OUT / "summary.md").write_text(summary)
print(summary)

with open(os.environ["GITHUB_OUTPUT"], "a") as f:
    f.write(f"status={status}\n")