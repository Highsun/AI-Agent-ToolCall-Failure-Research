"""Rebuild offline UI with the checked out Pi and one complete study run."""
import csv, json, subprocess, sys
from pathlib import Path
here = Path(__file__).resolve().parent
project = here.parent.parent
pi = project / 'pi'
run = Path(sys.argv[1]).resolve() if len(sys.argv)>1 else project/'outputs/archives/v1/trace/study/run-yxztcf5l'
raw = (run/'calls.csv').read_text()
rows = list(csv.DictReader(raw.splitlines()))
logs = {}
for line in (run/'study.log').read_text().splitlines():
    if line.startswith('BATCH_TRACE '):
        b = json.loads(line.split(' ',1)[1])
        if not b['abort']:
            assert b['name'] not in logs
            logs[b['name']] = b
assert list(logs)==list(dict.fromkeys(r['case'] for r in rows))
assert len(logs)==18 and len(rows)==54
for name,b in logs.items():
    group = [r for r in rows if r['case']==name]
    assert b['effects']==(run/(name+'.effects')).read_text().splitlines()
    assert b['order']==''.join(r['request'] for r in group)
    assert b['ends']==[r['same_position_end'] for r in group]
    assert sorted(b['order'])==sorted(b['ends'])==list('ABC')
    by_id={a['id']:a for a in b['stored']}
    assert len(by_id)==3
    for r,t in zip(group,b['batches'][0]):
        q=r['request']
        e=r['same_position_end']
        assert r['entry']==t['entryId'] and q==t['id']==r['joined_end']
        assert int(r['wrong_identity'])==(q!=e)
        assert int(r['wrong_error'])==(by_id[q]['error']!=by_id[e]['error'])
        assert int(r['error'])==by_id[q]['error']==t['error']
        assert int(r['executed'])==t['executed']
        assert q==b['ends'][t['endIndex']]
data = json.dumps(dict(run=run.name,logs=list(logs.values()),csv=raw),ensure_ascii=False)
bundle=subprocess.check_output([str(pi/'node_modules/.bin/esbuild'),
      '../demo/lab/main.js','--bundle','--platform=browser','--conditions=source',
      '--alias:@earendil-works/pi-ai=./packages/ai/src/index.ts','--minify','--target=es2022'],
      cwd=pi,text=True)
html=(here/'shell.html').read_text().replace('/*STYLE*/',(here/'style.css').read_text())
html=html.replace('/*APP*/',('const study='+data+';\n'+bundle).replace('</script','<\\/script'))
html=html.replace('<!--LICENSE-->','<!--\n'+(pi/'LICENSE').read_text()+(pi/'packages/schema/THIRD_PARTY_NOTICES/typebox-LICENSE').read_text()+'\n-->')
destination = run if len(sys.argv)>1 else project/'outputs/replay/v1/demo'
if destination.is_relative_to((project/'outputs/archives').resolve()):
    destination = project/'outputs/replay'/run.name/'demo'
destination.mkdir(parents=True, exist_ok=True)
(destination/'Pi-Lab.html').write_text(html)
print(run.name,len(logs),'batches',len(rows),'calls',len(html),'characters')
