"""Run `ato build` plus an extra pass that evaluates every `assert`.

Why: atopile 0.15.x only evaluates assert predicates while picking parts from
its (sign-in gated) part API. All parts in this project are local atomic parts
(see tools/gen_parts.py), so no picking happens and asserts would be skipped
silently. This wrapper hooks the "post-solve-checks" build stage and, for each
`assert` written in the .ato sources, runs atopile's own solver (SimpleSolver,
one run per assert, targeting the parameters of that assert).

Each assert ends up as one of:
  PASS        solver evaluated the assert and it holds
  FAIL        solver deduced the assert to be false (Contradiction) -> build fails
  UNVERIFIED  solver could not decide (SafetyError / other solver limitation)

The report is written to build/assert_report_<target>.txt. Use --strict to also fail on
UNVERIFIED.

Usage (from hardware/):
  ~/.local/share/uv/tools/atopile/bin/python tools/ato_build_checked.py [--strict] [ato build args]
"""

import sys
from pathlib import Path

import atopile.build_steps as bs
import faebryk.core.node as fabll
import faebryk.library._F as F
from faebryk.core.solver.simple_solver import SimpleSolver

STRICT = "--strict" in sys.argv

_target = bs.muster.targets["post-solve-checks"]
_orig = _target.func


def _source_line(node) -> str:
    try:
        chunk = node.get_trait(F.has_source_chunk)
        for attr in ("get_text", "text", "get_source", "source"):
            v = getattr(chunk, attr, None)
            if v is not None:
                v = v() if callable(v) else v
                if isinstance(v, str):
                    return " ".join(v.split())
    except Exception:
        pass
    return ""


def _checked(ctx):
    _orig(ctx)
    app = ctx.require_app()
    results = []
    for pred in F.Expressions.is_predicate.bind_typegraph(app.tg).get_instances():
        node = fabll.Traits(pred.as_expression.get()).get_obj_raw()
        name = node.get_full_name()
        if not (node.has_trait(F.has_source_chunk) and "._assert" in name):
            continue
        params = list(
            {
                p
                for leaf in pred.as_expression.get().get_operand_leaves_operatable()
                if (p := leaf.as_parameter.try_get())
            }
        )
        if not params:
            continue
        try:
            SimpleSolver().simplify_for(*params, terminal=True)
            status, msg = "PASS", ""
        except Exception as e:
            kind = type(e).__name__
            status = "FAIL" if "Contradiction" in kind else "UNVERIFIED"
            msg = f"{kind}: " + " ".join(str(e).split())[:300]
        results.append((status, name, _source_line(node), msg))

    results.sort(key=lambda r: ({"FAIL": 0, "UNVERIFIED": 1, "PASS": 2}[r[0]], r[1]))
    counts = {s: sum(1 for r in results if r[0] == s) for s in ("PASS", "FAIL", "UNVERIFIED")}
    lines = [f"assert check: {counts}"]
    for status, name, src, msg in results:
        lines.append(f"{status:10s} {name}  {src}")
        if msg:
            lines.append(f"           -> {msg}")
    report = "\n".join(lines) + "\n"
    from atopile.config import config

    out = Path("build") / f"assert_report_{config.build.name}.txt"
    out.parent.mkdir(exist_ok=True)
    out.write_text(report)
    bs.logger.info(f"assert check: {counts} (report: {out})")
    if counts["FAIL"] or (STRICT and counts["UNVERIFIED"]):
        raise bs.UserException("assert check failed, see build/assert_report_<target>.txt:\n" + report)


_target.func = _checked

if __name__ == "__main__":
    from atopile.cli.cli import main

    args = [a for a in sys.argv[1:] if a != "--strict"]
    sys.argv = ["ato", "build", *args]
    main()
