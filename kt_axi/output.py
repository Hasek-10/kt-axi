"""TOON output boundary for flat summaries and tables."""
import json
import re


def cell(value):
    if isinstance(value, str):
        if (re.fullmatch(r"[A-Za-z_][A-Za-z_0-9./ -]*", value)
                and value == value.strip() and value not in ("null", "true", "false")):
            return value
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def render(result):
    lines = []
    for key, value in result.items():
        if isinstance(value, list):
            if not value:
                lines.append(f"{key}[0]:")
                continue
            fields = list(value[0])
            lines.append(f"{key}[{len(value)}]{{{','.join(fields)}}}:")
            for row in value:
                lines.append("  " + ",".join(cell(row[f]) for f in fields))
        else:
            lines.append(f"{key}: {cell(value)}")
    return "\n".join(lines)


def summary(result):
    if result.get("count") == 1 and "results" in result:
        return result["results"][0]
    if "selected" in result:
        return {**result, "selected": [dict(line=n, text=s) for n, s in result["selected"]]}
    if "sha256" in result:
        return dict(run=result["run"], failed=result["failed"], rc=result["rc"],
                    measurements=len(result["results"]), help=f"kt results --run {result['run']}")
    return result
