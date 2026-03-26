import asyncio
import json
import os
import shutil
import subprocess
import tempfile
import time
import uuid

import weave
from weave import Evaluation, Model

weave.init("openclaw-eval")

def parse_json(text: str):
    text = text.strip()
    return json.loads(text) if text else None

@weave.op()
def run_clawteam(args, *, data_dir, transport="file", env=None):
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)

    cmd = ["clawteam", "--data-dir", data_dir, "--transport", transport, "--json", *args]
    started = time.time()
    proc = subprocess.run(cmd, capture_output=True, text=True, env=merged_env)
    elapsed = round(time.time() - started, 3)

    return {
        "cmd": cmd,
        "returncode": proc.returncode,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
        "latency_s": elapsed,
        "json": parse_json(proc.stdout) if proc.returncode == 0 and proc.stdout.strip() else None,
    }

@weave.op()
def demo_workflow(subject: str, description: str, owner: str, send_status_message: bool, transport: str = "file"):
    data_dir = tempfile.mkdtemp(prefix="clawteam-eval-")
    team = f"eval-{uuid.uuid4().hex[:8]}"
    steps = []

    try:
        steps.append(
            run_clawteam(
                ["team", "spawn-team", team, "-d", description, "-n", "leader"],
                data_dir=data_dir,
                transport=transport,
            )
        )

        task_create = run_clawteam(
            ["task", "create", team, subject, "--description", description, "--owner", owner],
            data_dir=data_dir,
            transport=transport,
        )
        steps.append(task_create)
        task_id = task_create["json"]["id"]

        steps.append(
            run_clawteam(
                ["task", "update", team, task_id, "--status", "in_progress"],
                data_dir=data_dir,
                transport=transport,
                env={"CLAWTEAM_AGENT_NAME": owner},
            )
        )

        if send_status_message:
            steps.append(
                run_clawteam(
                    ["inbox", "send", team, "leader", f"{owner} finished first pass for {task_id}", "--from", owner],
                    data_dir=data_dir,
                    transport=transport,
                )
            )

        steps.append(
            run_clawteam(
                ["task", "update", team, task_id, "--status", "completed"],
                data_dir=data_dir,
                transport=transport,
                env={"CLAWTEAM_AGENT_NAME": owner},
            )
        )

        final_tasks = run_clawteam(["task", "list", team], data_dir=data_dir, transport=transport)
        steps.append(final_tasks)

        return {
            "team": team,
            "transport": transport,
            "send_status_message": send_status_message,
            "steps": steps,
            "final_tasks": final_tasks["json"],
            "total_latency_s": round(sum(step["latency_s"] for step in steps), 3),
            "failures": [step for step in steps if step["returncode"] != 0],
        }
    finally:
        run_clawteam(["team", "cleanup", team, "-f"], data_dir=data_dir, transport=transport)
        shutil.rmtree(data_dir, ignore_errors=True)

class ClawTeamWorkflow(Model):
    name: str
    transport: str = "file"
    send_status_message: bool = False

    @weave.op()
    def predict(self, subject: str, description: str, owner: str, expected_status: str):
        return demo_workflow(
            subject=subject,
            description=description,
            owner=owner,
            send_status_message=self.send_status_message,
            transport=self.transport,
        )

# NOTE: In newer versions of weave, scorer functions receive dataset columns as
# individual arguments (not wrapped in 'example'). The article's original code used
# 'example' which is no longer supported. We fix by using column names directly.

@weave.op()
def correctness(subject: str, expected_status: str, output):
    matches = [task for task in output["final_tasks"] if task["subject"] == subject]
    ok = bool(matches) and matches[0]["status"] == expected_status
    return {"correctness": float(ok)}

@weave.op()
def usefulness(output):
    leader_updates = [
        step for step in output["steps"]
        if step["json"] and isinstance(step["json"], dict) and step["json"].get("to") == "leader"
    ]
    return {"usefulness": float(len(leader_updates) > 0)}

@weave.op()
def false_positives(subject: str, output):
    unexpected = [task for task in output["final_tasks"] if task["subject"] != subject]
    return {"false_positives": float(len(unexpected))}

@weave.op()
def latency(output):
    return {"latency_s": output["total_latency_s"]}

@weave.op()
def cleanup_cost(output):
    return {"human_cleanup": float(len(output["failures"]))}

examples = [
    {
        "subject": "Prepare a one-paragraph incident brief from sandbox data",
        "description": "Safe reporting dry run with local JSON only",
        "owner": "analyst",
        "expected_status": "completed",
    },
    {
        "subject": "Triaged two synthetic support tickets",
        "description": "Internal support rehearsal with no live systems",
        "owner": "triage-bot",
        "expected_status": "completed",
    },
]

baseline = ClawTeamWorkflow(
    name="baseline-file-no-status-message",
    transport="file",
    send_status_message=False,
)

candidate = ClawTeamWorkflow(
    name="candidate-file-with-status-message",
    transport="file",
    send_status_message=True,
)

evaluation = Evaluation(
    dataset=examples,
    scorers=[correctness, usefulness, false_positives, latency, cleanup_cost],
)

async def main():
    await evaluation.evaluate(model=baseline)
    await evaluation.evaluate(model=candidate)

asyncio.run(main())
