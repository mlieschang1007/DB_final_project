"""Validate and time the SF0.1 SQL workload."""

import csv

from tpch_data import file_hash
from tpch_metrics import VALIDATION_MS, compare_query, execute_sql, explain, full_limit_sql, now, result_hash
from tpch_queries import DESIGNS

SCHEDULE = (("warmup", 1), ("measured", 1), ("measured", 2), ("measured", 3))


def query_text(folder, schema, query):
    return (folder / schema / f"q{query:02}.sql").read_text()


def work_queries(worker, observer, schemas, folder, state, check):
    references = {}
    full_references = {}

    def reference_for(query):
        if query not in references:
            references[query] = execute_sql(worker, observer, schemas["source"],
                                            query_text(folder,"source",query),False)[0]
        return references[query]

    def full_reference_for(query):
        if query not in full_references:
            full_references[query] = execute_sql(worker,observer,schemas["source"],
                full_limit_sql(query_text(folder,"source",query)),False)[0]
        return full_references[query]

    for model in DESIGNS:
        print(f"Validate {model} Q1–Q22", flush=True)
        # Validate all 22 queries before measuring the design.
        for query in range(1,23):
            check()
            state.progress(f"query_validation:{model}",query)
            if state.done(f"equivalence:{model}:{query}"):
                continue
            sql = query_text(folder,model,query)
            try:
                if not state.done(f"plan:{model}:{query}"):
                    with worker.cursor() as current:
                        current.execute("SET SESSION max_execution_time=%s", (VALIDATION_MS,))
                    state.mark(f"plan:{model}:{query}", explain(worker, schemas[model], sql))
                reference = reference_for(query)
                actual, _ = execute_sql(worker, observer, schemas[model], sql, False)
                compare_query(query, reference, actual, lambda: full_reference_for(query))
            except Exception as error:
                state.attempt(dict(schema=model,query_id=query,kind="validation",attempt_id=len(state.attempts)+1,
                    ended_at=now(),**failure(error)))
                raise
            state.mark(f"equivalence:{model}:{query}", dict(expected_count=len(reference),actual_count=len(actual),
                       reference_hash=result_hash(query,reference),actual_hash=result_hash(query,actual)))
        print(f"Time {model} Q1–Q22", flush=True)
        for query in range(1,23):
            check()
            reference = reference_for(query)
            sql = query_text(folder,model,query)
            for kind,repetition in SCHEDULE:
                check()
                state.progress(f"query:{model}:Q{query}:{kind}",repetition)
                base = {"schema":model,"query_id":query,"kind":kind,"repetition":repetition,"sf":0.1,
                        "experiment_id":state.data["identity"]["experiment_id"],"started_at":now(),
                        "is_warmup":kind!="measured","sql_hash":file_hash(folder / model / f"q{query:02}.sql"),
                        "attempt_id":len(state.attempts)+1}
                state.attempt(dict(base,status="running"))
                try:
                    rows,timing=execute_sql(worker,observer,schemas[model],sql,True)
                    compare_query(query,reference,rows,lambda: full_reference_for(query))
                    state.attempt(dict(base,**timing,result_hash=result_hash(query,rows),
                                       ended_at=now(),status="committed"))
                except Exception as error:
                    state.attempt(dict(base,ended_at=now(),**failure(error)))
                    raise


def failure(error):
    code = error.args[0] if error.args and type(error.args[0]) is int else None
    message = str(error)
    timeout = code == 3024 or isinstance(error, TimeoutError) or (
        code in {2006, 2013} and "timed out" in message.lower())
    return dict(status="timed_out" if timeout else "failed", error_code=code,
                error_message=message[:500])


def export_csv(path, records):
    if not records:
        return
    fields = list(dict.fromkeys(key for row in records for key in row))
    with path.open("x",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=fields)
        writer.writeheader()
        writer.writerows(records)
