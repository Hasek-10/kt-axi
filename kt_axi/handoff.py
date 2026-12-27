"""Small optional producer for a timed transfer in a common clock domain."""
from .trace import graph


def handoff(*, fixture, group, rows, layer, generation, source, destination, ticks):
    """Return a JSONL-compatible group. Supply six timestamps in microseconds.

    Source and destination are (chip, worker) pairs. Time zero is the beginning
    of this observation. Use synchronized clocks or a single common clock.
    """
    start, ready, issue, visible, consume, done = ticks
    spans = []
    for stage, lane, a, b, kind in (
        ("produce", source, start, ready, "work"),
        ("issue_delay", source, ready, issue, "wait"),
        ("in_flight", (source[0], "link/"+str(generation)), issue, visible, "boundary"),
        ("consumer_delay", destination, visible, consume, "wait"),
        ("consume", destination, consume, done, "work"),
    ):
        spans.append(dict(id=stage,chip=str(lane[0]),core=str(lane[1]),layer=layer,
                          stage=stage,kind=kind,start=a,end=b,
                          after=[spans[-1]["id"]] if spans else []))
    result = dict(fixture=fixture,group=group,rows=rows,generation=generation,spans=spans,
                  source="handoff")
    graph(result)
    return result
