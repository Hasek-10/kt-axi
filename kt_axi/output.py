"""TOON output boundary for flat summaries and tables."""
import json
import re

SHARED_MIN_ROWS = 16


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
    if result.get("count") == 1 and "results" in result and "cursor" not in result:
        return result["results"][0]
    if "selected" in result:
        return {**result, "selected": [dict(line=n, text=s) for n, s in result["selected"]]}
    if "sha256" in result:
        return dict(run=result["run"], failed=result["failed"], rc=result["rc"],
                    measurements=len(result["results"]), help=f"kt results --run {result['run']}")
    return result


def compact(result, mode=None):
    """Keep scalar metadata and render flat tables with explicit column names."""
    if mode is None:
        # Only count rows actually emitted, regardless of total matches or cursor.
        large = any(isinstance(v, list) and len(v) >= SHARED_MIN_ROWS for v in result.values())
        mode = "shared" if large else "toon"
    if mode == "toon":
        return render(summary(result))
    sep = " " if mode in ("space", "shared") else "\t"

    def encode(value):
        if mode in ("space", "shared") and isinstance(value, str) and " " in value:
            return json.dumps(value, ensure_ascii=False)
        return cell(value)

    lines = []
    for key, value in result.items():
        if not isinstance(value, list) or not value:
            lines.append(render({key: value}))
            continue
        fields = list(value[0])
        lines.append(f"{key}[{len(value)}]:")
        if mode == "shared" and len(value) > 1:
            fixed = []
            for k in fields:
                first = encode(value[0][k])
                if all(encode(row[k]) == first for row in value):
                    fixed.append(k)
            if len(fixed) == len(fields):
                fixed = fixed[:-1]
            if fixed:
                lines.append("all rows: " + " ".join(f"{k}={encode(value[0][k])}" for k in fixed))
                fields = [k for k in fields if k not in fixed]
        lines.append(sep.join(fields))
        lines.extend(sep.join(encode(row[k]) for k in fields) for row in value)
    tabbed = "\n".join(lines)
    if mode in ("tsv", "space", "shared"):
        return tabbed
    return min(render(summary(result)), tabbed, key=lambda s: len(s.encode("utf-8")))


def load_counter(path):
    """Load a local tokenizer without downloading files or running model code."""
    try:
        from tokenizers import Tokenizer
    except ImportError as exc:
        raise ValueError("install kt-axi[tokenizer] to use --tokenizer") from exc
    try:
        tokenizer = Tokenizer.from_file(str(path))
        tokenizer.no_padding()
        tokenizer.no_truncation()
    except Exception as exc:
        raise ValueError(f"cannot load tokenizer from {path}") from exc

    def count(text):
        try:
            return len(tokenizer.encode(text, add_special_tokens=False).ids)
        except Exception as exc:
            raise ValueError("tokenizer could not encode the response") from exc
    return count


def select_output(result, count):
    """Return the winning format, response without newline and exact token count."""
    choices = {
        "toon": compact(result, "toon"),
        "tsv": compact(result, "tsv"),
        "space": compact(result, "space"),
        "shared": compact(result, "shared"),
        "json": json.dumps(result, separators=(",", ":"), allow_nan=False),
    }
    scored = [(name, text, count(text + "\n")) for name, text in choices.items()]
    return min(scored, key=lambda item: item[2])
