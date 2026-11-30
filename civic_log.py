#!/usr/bin/env python3
"""CLI face of civic_utils.log_failure, for the shell orchestrator.

civic-pipeline is bash and the record format lives in Python. Rather than keep
a second JSON writer in shell and let the two drift, the orchestrator shells
out to this. Failures are rare, so a process per failure is cheap.

    python3 -m civic_log fail --agency carlsbad --phase fetch --rc 3
    python3 -m civic_log fail --agency vista --phase fetch --rc 124 --timeout
    python3 -m civic_log fail --phase "Meeting merge" --rc 1 --log-tail data/meeting-merge.log
    python3 -m civic_log report --agency del_mar --phase "escribe sweep" --rc 1

`--log-tail` sends the end of the phase's own log to GlitchTip, never to errors.jsonl.
`report` sends to GlitchTip only: for failures outside a pipeline run (escribe-sweep),
whose ad-hoc run id would otherwise become the "latest run" the doctor reads.

Always exits 0. Recording a failure must never become a second failure.
"""

import argparse
import sys

import civic_utils

TAIL_LINES = 60


def log_tail(path, lines=TAIL_LINES):
    """The last `lines` lines of a log, or None. Reads at most the last 64KB."""
    if not path:
        return None
    try:
        with open(path, "rb") as fh:
            fh.seek(0, 2)
            fh.seek(max(0, fh.tell() - 65536))
            text = fh.read().decode("utf-8", "replace")
    except OSError:
        return None
    return "\n".join(text.splitlines()[-lines:]) or None


def main(argv=None):
    parser = argparse.ArgumentParser(prog="civic_log")
    sub = parser.add_subparsers(dest="cmd")
    fail = sub.add_parser("fail", help="append one record to errors.jsonl")
    report = sub.add_parser("report", help="send to GlitchTip only")
    for p in (fail, report):
        p.add_argument("--agency", default="")
        p.add_argument("--platform")
        p.add_argument("--phase", required=True)
        p.add_argument("--rc", type=int)
        p.add_argument("--timeout", action="store_true",
                       help="the phase hit run_with_timeout, not a scraper error")
        p.add_argument("--msg")
        p.add_argument("--url")
        p.add_argument("--fixture")
        p.add_argument("--log-tail", dest="log_tail",
                       help="a log file whose tail goes to GlitchTip as detail")

    try:
        args = parser.parse_args(argv)
    except SystemExit:
        return 0

    if args.cmd not in ("fail", "report"):
        return 0

    try:
        fields = dict(
            platform=args.platform,
            rc=args.rc,
            timed_out=True if args.timeout else None,
            msg=args.msg,
            url=args.url,
            fixture=args.fixture,
            source="orchestrator",
        )
        detail = log_tail(args.log_tail)
        if args.cmd == "fail":
            civic_utils.log_failure(args.agency, args.phase, detail=detail, **fields)
        else:
            civic_utils.report_failure(
                civic_utils.failure_entry(args.agency, args.phase, **fields), detail=detail)
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
