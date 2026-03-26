import json
import os
import subprocess
import sys
from pathlib import Path

data_dir, team, task_id, source_path = sys.argv[1:5]
rows = json.loads(Path(source_path).read_text())
open_rows = [row for row in rows if row["status"] == "open"]

brief = "Open items: {count}. Top issue: {top}".format(
    count=len(open_rows),
    top=open_rows[0]["summary"] if open_rows else "none",
)

env = {
    **os.environ,
    "CLAWTEAM_DATA_DIR": data_dir,
    "CLAWTEAM_AGENT_NAME": "reporting-extension",
    "CLAWTEAM_TRANSPORT": "file",
}

subprocess.run(
    ["clawteam", "--json", "inbox", "send", team, "leader", brief, "--from", "reporting-extension"],
    check=True,
    env=env,
)

subprocess.run(
    ["clawteam", "--json", "task", "update", team, task_id, "--status", "completed"],
    check=True,
    env=env,
)
