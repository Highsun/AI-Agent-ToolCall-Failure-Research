"""AgentLogs CC BY 4.0, RISEN Lab. Aggregate only. Don't print commands or raw logs."""

import json
from pathlib import Path

import duckdb

con = duckdb.connect()
q = con.execute
q("set threads=3")
q(
    """create view logs as select regexp_extract(filename,'([0-9]{5})[.]parquet',1) part,session.id sid,entry_index i,data d from read_parquet(['runtime/external/00000.parquet','runtime/external/00252.parquet','runtime/external/00504.parquet'],filename=true)"""
)
q("""create temp table calls as
with stream as (
 select part,sid,i,unnest(d.choices[1].delta.tool_calls) x from logs
 union all select part,sid,i,unnest(d.choices[1].message.tool_calls) x from logs
), dedup as (
 select part,sid,x.id cid,min(i) ci,first(x.function_name order by i) fn,
 count(distinct x.function_arguments) narg,max(x.function_arguments) arg
 from stream where x.id is not null and x.function_name is not null group by all
 having count(distinct x.function_name)=1
)
select *,lead(ci) over w ni, lead(fn) over w nf,lead(arg) over w na,lead(narg) over w nc
from dedup window w as (partition by part,sid order by ci,cid)""")
q(r"""create temp table results as
select part,sid,d.tool_call_id cid,min(i) ri,
try_cast(max(regexp_extract(trim(d.content[1].text),'exit code (-?[0-9]+)>$',1)) as int) code
from logs where d.role='tool' group by all having count(*)=1""")
q("""create temp table pairs as
select *,case when code=0 then 'zero' else 'nonzero' end outcome,
 (nf='bash') same_tool, coalesce(nf='bash' and narg=1 and nc=1 and length(arg)>2 and try(json_extract_string(arg,'$.command'))=try(json_extract_string(na,'$.command')),false) identical
from calls join results using(part,sid,cid) where ci<ri and fn='bash' and code is not null""")


def records(sql):
    r = q(sql)
    return [dict(zip([c[0] for c in r.description], x)) for x in r.fetchall()]


stats = records("""select count(*) entries,count(distinct sid) sessions,countif(d.role='tool') tool_results,
(select count(*) from calls) unique_calls,(select count(*) from calls join results using(part,sid,cid) where ci<ri) linked,
(select count(*) from calls where fn='bash') bash_calls from logs""")[0]
summary = records("""select part,outcome,count(*) n,count(distinct sid) sessions,countif(ni>ri) eligible,
countif(ni>ri and same_tool) same_tool,
countif(ni>ri and same_tool and narg=1 and nc=1 and try(json_extract_string(arg,'$.command')) is not null and try(json_extract_string(na,'$.command')) is not null) comparable,countif(ni>ri and identical) identical,countif(ni is null) terminal
from pairs group by grouping sets ((part,outcome),(outcome)) order by part,outcome""")
# Paired difference within each session that has both statuses and an observable next call.
control = records("""with x as (select part,sid,
avg(same_tool::int) filter(code!=0)-avg(same_tool::int) filter(code=0) as delta,
avg(identical::int) filter(code!=0)-avg(identical::int) filter(code=0) as exact_delta
from pairs where ni>ri group by all)
select count(delta) sessions,round(avg(delta),9) mean_difference,avg(exact_delta) exact_difference from x""")[
    0
]
# Many logs have a result immediately BEFORE its matching call entry. Use
# result order for sensitivity analysis only. Keep unmatched next events in
# the denominator, never silently skip to a later tool of the same type.
extra = records("""with stream as (
 select part,sid,ri,ci,fn,code,lead(fn) over w nf,
 case when narg=1 then try(json_extract_string(arg,'$.command')) end cmd
 from results left join (select * exclude (nf) from calls) using(part,sid,cid)
 window w as (partition by part,sid order by ri)
),seq as (
 select *,lead(cmd) over w next_cmd,lead(ri) over w nr,lead(code) over w next_code
 from stream window w as (partition by part,sid order by ri)
)
select case when code=0 then 'zero' else 'nonzero' end outcome,
count(*) n,countif(ci>ri) reversed_order,countif(nr is not null) eligible,
countif(nf='bash') same_tool,countif(nf='bash' and cmd=next_cmd) identical,
countif(nf='bash' and next_code is not null) observed_status,
countif(nf='bash' and next_code=0) next_zero
from seq where fn='bash' and code is not null group by all order by outcome desc""")
stats["linked_both_orders"] = q(
    "select count(*) from calls join results using(part,sid,cid)"
).fetchone()[0]
print(stats, summary[-2:], control, extra)
out = Path("outputs/sources")
out.mkdir(parents=True, exist_ok=True)
(out / "agentlogs.json").write_text(
    json.dumps(
        {"stats": stats, "summary": summary, "within": control, "by_result": extra},
        indent=2,
    )
)
