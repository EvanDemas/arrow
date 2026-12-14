import datetime, json, os, pathlib, sys

mode = sys.argv[1]
data = pathlib.Path(os.environ["RUNNER_TEMP"]) / "data" / "runs"
now = datetime.datetime.now(datetime.timezone.utc)
today = now.strftime("%Y-%m-%d")   # the day boundary is UTC

if mode == "check":
    cap = float(os.environ["DAILY_CAP_USD"])
    per_task = float(os.environ.get("TASK_BUDGET_USD", "1.50"))
    spent = sum(float(json.loads(f.read_text()).get("total_cost_usd") or 0)
                for f in (data / today).glob("*.json"))
    task_budget = min(per_task, cap - spent)
    allowed = task_budget >= 0.05
    print(f"Spent today (UTC): ${spent:.2f} of ${cap:.2f}; this task may use ${max(task_budget, 0):.2f}")
    with open(os.environ["GITHUB_OUTPUT"], "a") as o:
        o.write(f"task_budget={max(task_budget, 0):.2f}\n")
    sys.exit(0 if allowed else 1)

elif mode == "record":
    mpath = pathlib.Path(os.environ["OUT_DIR"]) / "metrics.json"
    if mpath.exists():
        m = json.loads(mpath.read_text())
    else:
        m = {"issue": os.environ.get("ISSUE_NUM"), "status": "crashed",
             "total_cost_usd": 0, "attempts": []}
    m["run_id"] = os.environ["GITHUB_RUN_ID"]
    m["date_utc"] = today
    m["finished_at"] = now.isoformat()
    d = data / today
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{m['run_id']}.json").write_text(json.dumps(m, indent=2))