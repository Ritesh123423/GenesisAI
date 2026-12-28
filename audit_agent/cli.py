"""CLI entry point for the Audit AI Agent."""

from __future__ import annotations

import argparse
import json
import sys

from audit_agent.agent.loop import AuditAgent, run_automated_audit
from audit_agent.agent.ollama_client import OllamaClient, OllamaError
from audit_agent.genesis import gateway
from audit_agent.web.server import serve_web


def _cmd_check(args: argparse.Namespace) -> int:
    client = OllamaClient(model=args.model, base_url=args.base_url)
    status = client.check_health()
    print(json.dumps(status, indent=2))
    return 0 if status.get("running") and status.get("model_available") else 1


def _cmd_auto_audit(args: argparse.Namespace) -> int:
    result = run_automated_audit(input_dir=args.input, output_dir=args.output)
    print(json.dumps(result, indent=2))
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    agent = AuditAgent(model=args.model, base_url=args.base_url, trail_path=f"{args.output}/audit_trail.jsonl")
    try:
        reply = agent.run_turn(args.prompt)
        print("\n" + reply)
        return 0
    except OllamaError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


def _cmd_chat(args: argparse.Namespace) -> int:
    agent = AuditAgent(model=args.model, base_url=args.base_url, trail_path=f"{args.output}/audit_trail.jsonl")
    health = agent.client.check_health()
    print(f"AuditAgent (Ollama model: {args.model} | running: {health.get('running')})")
    if args.workspace:
        print(f"Tip: Ask me to collect evidence from `{args.workspace}`!")
    print("Type 'exit' or 'quit' to stop, '/reset' to clear memory.\n")

    while True:
        try:
            user_input = input("You> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nGoodbye.")
            return 0

        if not user_input:
            continue
        if user_input.lower() in {"exit", "quit"}:
            print("Goodbye.")
            return 0
        if user_input.lower() == "/reset":
            agent.reset()
            print("Memory cleared.\n")
            continue

        try:
            reply = agent.run_turn(user_input)
            print(f"\nAuditAgent>\n{reply}\n")
        except OllamaError as exc:
            print(f"\n[Ollama Error] {exc}\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="audit-agent", description="Agentic AI Audit Assistant powered by Ollama.")
    parser.add_argument("--model", default=None, help="Ollama model name (default: the one in the settings, else qwen2.5-coder:7b)")
    parser.add_argument("--base-url", default=None, help="Ollama server URL (default: http://localhost:11434)")
    parser.add_argument("--output", default="./audit_output", help="Directory for reports and audit trail")

    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check", help="Check Ollama server and model availability")
    p_check.set_defaults(func=_cmd_check)

    p_auto = sub.add_parser("auto-audit", help="Run automated offline audit pipeline on a folder")
    p_auto.add_argument("--input", required=True, help="Directory with audit evidence files")
    p_auto.set_defaults(func=_cmd_auto_audit)

    p_run = sub.add_parser("run", help="Run a single audit prompt using Ollama agent loop")
    p_run.add_argument("prompt", help="Instruction for the audit agent")
    p_run.set_defaults(func=_cmd_run)

    p_chat = sub.add_parser("chat", help="Start interactive audit chat session")
    p_chat.add_argument("--workspace", default=None, help="Optional evidence folder path")
    p_chat.set_defaults(func=_cmd_chat)

    p_web = sub.add_parser("web", help="Start the local Claude-Code-style Web UI on localhost")
    p_web.add_argument("--host", default="127.0.0.1", help="Host to bind (default: 127.0.0.1)")
    p_web.add_argument("--port", type=int, default=8787, help="Port to listen on (default: 8787)")
    p_web.add_argument("--workspace", default="./sample_audit_data", help="Default evidence folder path")
    p_web.set_defaults(
        func=lambda a: (
            serve_web(
                host=a.host,
                port=a.port,
                model=a.model_override,
                base_url=a.base_url,
                workspace_dir=a.workspace,
                output_dir=a.output,
            )
            or 0
        )
    )

    args = parser.parse_args(argv)
    # The web server needs to know whether --model was given: if not, a saved
    # administrator setting applies.
    args.model_override = args.model
    args.model = args.model or gateway.local_model()
    return args.func(args)
