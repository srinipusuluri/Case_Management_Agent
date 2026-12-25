#!/usr/bin/env python3
"""python3 run.py seed | demo | serve | eval"""
import argparse
import os

parser = argparse.ArgumentParser(description="Customer Case Management Agent")
parser.add_argument("command", choices=["seed", "demo", "serve", "eval"])
parser.add_argument("--mode", choices=["crawl", "walk", "run"], help="rollout step (default: crawl)")
parser.add_argument("--model", help="Ollama model (default: qwen3:8b)")
parser.add_argument("--port", type=int, default=8790)
args = parser.parse_args()
if args.mode:
    os.environ["CASE_MODE"] = args.mode
if args.model:
    os.environ["CASE_MODEL"] = args.model

from caseagent import config, db  # noqa: E402  (config reads the environment on import)

if args.command == "seed":
    from caseagent import seed
    seed.seed()
    print(f"Seeded {config.DB_PATH}")
elif args.command == "eval":
    from caseagent import evals
    evals.run()
else:
    if not config.DB_PATH.exists() or not (db.init() or db.row("SELECT 1 x FROM accounts")):
        from caseagent import seed
        seed.seed()
    if args.command == "demo":
        from caseagent import demo
        demo.run()
    else:
        from caseagent import server
        server.serve(args.port)
