import {runAgentLoop} from '../../pi/packages/agent/src/agent-loop.ts'
import {createToolOutcomeObserver} from '../../pi/packages/agent/examples/course-tool-outcome-observer.ts'
import {createAssistantMessageEventStream} from '../../pi/packages/ai/src/utils/event-stream.ts'

const $=id=>document.getElementById(id)
const modes={parallel:'并行',sequential:'串行',all:'所有'}
const colors=['#c55026','#525fca','#08796a']
const labels=['按位置 · 归属错误','按位置 · 成败误判','按 ID · 归属错误']
let mode='parallel',shop=false,selected=0,batches=[],series=[],busy=false
const sleep=ms=>new Promise(r=>setTimeout(r,ms))
const sample='PK001    128.00    128.00\nPK002    360.00    300.00\nPK003     89.90      0.00\nPK004    260.00    275.00\nPK005     48.00     48.00'
$('input').value=sample
const money=cents=>'¥'+(cents/100).toFixed(2)
const batchesFor=m=>study.logs.filter(b=>m==='all'||b.mode===m)
function audit(groups){
  let identity=0,status=0,joined=0,changed=0,total=0,example=null
  const points=[[0,0,0]]
  for(const b of groups){
    const stored=new Map(b.stored.map(r=>[r.id,r]))
    if(b.order!==b.ends.join('')) changed++
    for(const t of b.batches[0]){
      const guess=b.ends[t.requestIndex]
      const correct=b.ends[t.endIndex]
      total++
      if(guess!==t.id) identity++
      if(correct!==t.id) joined++
      if(stored.get(guess).error!==stored.get(t.id).error){
        status++
        example??={req:t.id,guess,failed:stored.get(t.id).error,order:b.order,ends:b.ends.join('')}
      }
    }
    points.push([identity,status,joined])
  }
  return {total,changed,identity,status,joined,example,points,n:groups.length}
}
function inspect(index){
  selected=(index+batches.length)%batches.length
  $('pick').selectedIndex=selected
  const b=batches[selected]
  const stored=id=>b.stored.find(r=>r.id===id)
  const desc=id=>id+' · '+(stored(id).error?'失败':'成功')
  $('orders').innerHTML=[['请求',b.order],['结束',b.ends.join('')],['会话',b.stored.map(r=>r.id).join('')]]
    .map(([k,v])=>'<span>'+k+'　<b>'+v+'</b></span>').join(' → ')
  $('records').innerHTML=b.batches[0].map(t=>{
    const guess=b.ends[t.requestIndex],right=b.ends[t.endIndex]
    return '<tr><td>'+t.id+'</td><td class="'+(guess===t.id?'':'wrong')+'">'+desc(guess)+'</td><td class="ok">'+desc(right)+'</td><td>'+(b.effects.includes(t.id)?'已写入':'未写入')+'</td><td>'+t.entryId+'</td></tr>'
  }).join('')
  $('raw').textContent=JSON.stringify(b,null,2)
  draw()
}
function draw(){
  const c=$('plot'),w=c.clientWidth,h=c.clientHeight
  if(!w||!series.length) return
  const ratio=window.devicePixelRatio||1
  c.width=w*ratio;c.height=h*ratio
  const ctx=c.getContext('2d');ctx.scale(ratio,ratio)
  const n=series.length-1,max=Math.max(4,Math.ceil(Math.max(...series.flat())/4)*4)
  const x=i=>30+(w-51)*i/n,y=v=>h-27-(h-44)*v/max
  ctx.font='12px -apple-system,sans-serif'
  ctx.textAlign='right';ctx.fillStyle='#65778b'
  for(let i=0;i<=4;i++){
    const v=max*i/4
    ctx.fillText(v,21,y(v)+4)
    ctx.fillStyle='#e3e9ed';ctx.fillRect(x(0),y(v),w-51,1);ctx.fillStyle='#65778b'
  }
  ctx.textAlign='center'
  for(let i=0;i<=n;i++)if(!(i%(w<400&&n>6?3:n>12?2:1)))ctx.fillText(i,x(i),h-6)
  ctx.fillStyle='#e9eef5';ctx.fillRect(x(selected+1)-8,y(max)-7,16,y(0)-y(max)+14)
  colors.forEach((color,k)=>{
    ctx.beginPath();ctx.lineWidth=2.5;ctx.strokeStyle=color;ctx.fillStyle=color
    ctx.setLineDash(k===1?[5,3]:[])
    series.forEach((s,i)=>ctx.lineTo(x(i),y(s[k])));ctx.stroke();ctx.setLineDash([])
    series.forEach((s,i)=>{
      ctx.beginPath();ctx.arc(x(i),y(s[k]),i===selected+1?4.8:2.7,0,2*Math.PI);ctx.fill()
    })
  })
}
new ResizeObserver(draw).observe($('plot'))
$('plot').onclick=e=>inspect(Math.min(batches.length,Math.max(1,Math.round((e.offsetX-30)*batches.length/($('plot').clientWidth-51))))-1)
$('prev').onclick=()=>inspect(selected-1)
$('next').onclick=()=>inspect(selected+1)
$('pick').onchange=e=>inspect(e.target.selectedIndex)
$('save').onclick=()=>{
  const a=document.createElement('a')
  a.href=URL.createObjectURL(new Blob([study.csv],{type:'text/csv'}));a.download='calls.csv';a.click()
  setTimeout(()=>URL.revokeObjectURL(a.href),2000)
}
function renderAudit(m){
  batches=batchesFor(m)
  const a=audit(batches);series=a.points
  $('stats').innerHTML=labels.map((l,i)=>'<div class="metric" style="--c:'+colors[i]+'"><i></i>'+l+'<b>'+series.at(-1)[i]+'<small> / '+a.total+'</small></b></div>').join('')
  $('note').textContent='横轴为 CSV 批次序号，纵轴为累计条数。点击曲线可查看对应批次。'+(a.identity?'':'三条曲线均为 0，完全重合。')
  $('pick').replaceChildren(...batches.map((b,i)=>new Option((i+1)+' / '+batches.length+'　'+modes[b.mode]+' · '+b.order+' → '+b.ends.join(''),i)))
  inspect(0)
}
function parseOrders(){
  const lines=$('input').value.trim().split(/\r?\n/),seen=new Set()
  if(lines.length>20)throw Error('请控制在 20 笔以内。')
  const cents=s=>{const [whole,d='']=s.split('.');return Number(whole)*100+Number(d.padEnd(2,'0'))}
  return lines.map((line,i)=>{
    const parts=line.trim().split(/\s*[,，]\s*|\s+/),[id,due,paid]=parts
    if(parts.length!==3||!/^[\w-]{1,24}$/.test(id)||![due,paid].every(x=>/^\d{1,9}(\.\d{1,2})?$/.test(x)))
      throw Error('请检查第 '+(i+1)+' 行。订单号用英文、数字、下划线或短横线，金额限 9 位整数及 2 位小数。')
    if(seen.has(id))throw Error('订单号 '+id+' 重复，请按单号合并后再核对。')
    seen.add(id)
    return {id,due:cents(due),paid:cents(paid)}
  })
}
function renderOrders(rows,arrivals){
  const max=Math.max(1,...rows.map(r=>Math.abs(r.delta)))
  $('money').innerHTML='<table><thead><tr><th>订单</th><th>应收</th><th>实收</th><th>差额</th><th>有效返回次序</th><th>绝对差额</th></tr></thead><tbody>'+rows.map(r=>
    '<tr><td>'+r.id+'</td><td>'+money(r.due)+'</td><td>'+money(r.paid)+'</td><td class="'+(r.delta?'wrong':'ok')+'">'+(r.delta?(r.delta>0?'少收':'多收')+money(Math.abs(r.delta)):'相符')+'</td><td>第 '+(arrivals.indexOf(r.id)+1)+' 个</td><td><div class="track"><div style="width:'+Math.abs(r.delta)*100/max+'%"></div></div></td></tr>').join('')+'</tbody></table>'
}

// The policy below replaces only the model. Pi validates, dispatches, collects and
// feeds tool results into the next turn. Every retry depends on a real error.
function task(orders,inject,arrivals){
  const key=shop?'orderId':'scope',name=shop?'check_order':'audit_calls'
  const values=shop?orders.map(o=>o.id):[mode]
  const question=shop?'请核对这 '+orders.length+' 笔订单，分别列出少收和多收的订单，算出两类差额。':
    '检查'+modes[mode]+'批次。如果按工具返回的先后顺序认领结果，有多少条会判错成败？怎样才能配对正确？'
  const tool={name,label:name,description:question,parameters:{
    type:'object',properties:{[key]:{type:'string',enum:values}},required:[key],additionalProperties:false},
    async execute(callId,args){
      const v=args[key]
      let result
      if(shop){
        const r=orders.find(o=>o.id===v)
        if(v===values[inject?1:0])await sleep(90)
        result={...r,delta:r.due-r.paid}
      }else {
        const {points,...metrics}=audit(batchesFor(v))
        result=metrics
      }
      return {content:[{type:'text',text:JSON.stringify(result)}],details:result}
    }}
  const call=(i,retry=false)=>({type:'toolCall',name,id:retry?'retry-1':'call-'+(i+1),
    arguments:inject&&!retry&&i===0?{}:{[key]:values[i]}})
  function policy(_,ctx){
    const feedback=ctx.messages.filter(m=>m.role==='toolResult')
    let content
    if(!feedback.length) content=values.map((v,i)=>call(i))
    else {
      const rejected=feedback.find(m=>m.isError)
      if(rejected&&!feedback.some(m=>m.toolCallId==='retry-1')&&rejected.toolCallId==='call-1'
          &&rejected.content[0].text.includes(key+': missing')) content=[call(0,true)]
      else {
        const byId=new Map(feedback.map(m=>[m.toolCallId,m]))
        const results=values.map((_,i)=>byId.get(i===0&&byId.has('retry-1')?'retry-1':'call-'+(i+1)))
        if(results.some(r=>!r||r.isError))throw Error('工具返回不完整，请展开事件定位原因。')
        const rows=results.map(r=>JSON.parse(r.content[0].text))
        let text
        if(shop){
          renderOrders(rows,arrivals)
          const group=sign=>{
            const list=rows.filter(r=>r.delta*sign>0)
            return (sign>0?'少收':'多收')+' '+list.length+' 笔，共 '+money(list.reduce((a,r)=>a+Math.abs(r.delta),0))+'。'+(list.length?'涉及 '+list.map(r=>r.id).join('、')+'。':'')
          }
          text=group(1)+'\n'+group(-1)+'\n金额相符的订单有 '+rows.filter(r=>!r.delta).length+' 笔。'
        }else{
          const {total,n,changed,identity,status,joined,example:e}=rows[0]
          text=n+' 批中有 '+changed+' 批结束顺序发生变化。按位置配对会把 '+identity+' 条结果归错请求，其中 '+status+' 条会判错成败（占全部调用的 '+(100*status/total).toFixed(1)+'%）。\n'+
            (e?'例如，请求顺序是 '+e.order+'，结束顺序是 '+e.ends+'。'+e.req+' 实际'+(e.failed?'失败':'成功')+'，却会拿到 '+e.guess+' 的'+(e.failed?'成功':'失败')+'结果。\n':'本组中请求与结束顺序一致。\n')+
            '在每批内用调用 ID 匹配，'+total+' 条记录中有 '+joined+' 条归错请求。'
        }
        content=[{type:'text',text}]
      }
    }
    const reason=content[0].type==='toolCall'?'toolUse':'stop'
    const stream=createAssistantMessageEventStream()
    stream.push({type:'done',reason,message:{role:'assistant',content,stopReason:reason,
      api:'offline',provider:'local',model:'script',timestamp:Date.now(),
      usage:{input:0,output:0,cacheRead:0,cacheWrite:0,totalTokens:0,cost:{input:0,output:0,cacheRead:0,cacheWrite:0,total:0}}}})
    return stream
  }
  return {question,tool,policy,key,values}
}
function step(title,body,tag,fail){
  const div=document.createElement('div')
  div.className='step'+(fail?' fail':'')
  for(const [name,value] of [['code',tag],['b',title],['p',body]]){
    const part=document.createElement(name)
    part.textContent=value;div.appendChild(part)
  }
  $('steps').appendChild(div)
}
async function run(slow=true){
  if(busy)return
  busy=true
  const locks=document.querySelectorAll('#go,#fault,nav button,#filter button,#input,#submit,#reset')
  locks.forEach(x=>x.disabled=true)
  const observer=createToolOutcomeObserver(),hooks=[],events=[],arrivals=[]
  for(const id of ['steps','reply','events','observation','money','question'])$(id).replaceChildren()
  $('state').textContent='正在运行…'
  try{
    const orders=shop?parseOrders():[]
    const {question,tool,policy,key,values}=task(orders,$('fault').checked,arrivals)
    $('question').textContent=question
    const emit=async e=>{
      observer.observeEvent(e)
      events.push(e)
      if(shop&&e.type==='tool_execution_end'&&!e.isError)arrivals.push(e.result.details.id)
      if(e.type==='message_end'&&e.message.role==='assistant'){
        const msg=e.message.content[0]
        if(msg.type==='text'){
          const head=document.createElement('strong');head.textContent='Pi 的答复'
          $('reply').append(head,msg.text)
        }else{
          if(slow)await sleep(350)
          if(msg.id==='retry-1')step('收到校验反馈，补全参数',key+' = '+values[0]+'，只重试被拒绝的那次调用。','retry-1')
          else step('计划核对 '+(shop?values.length+' 笔订单':modes[mode]+'批次'),shop?'按订单号并行核算应收与实收的差额。':'读取'+modes[mode]+'批次的请求、结束事件和会话条目。',tool.name)
        }
      }
      if(e.type==='tool_execution_end'&&e.isError){
        if(slow)await sleep(350)
        step('参数校验未通过',e.result.content[0].text.split('\n').slice(0,2).join(' '),e.toolCallId,true)
      }
      if(e.type==='turn_end'&&e.toolResults?.length&&e.toolResults.every(r=>!r.isError)){
        if(slow)await sleep(350)
        const data=JSON.parse(e.toolResults[0].content[0].text)
        step('工具完成核对',shop?'已按调用 ID 取回 '+values.length+' 笔订单的结果。':'共读取 '+data.n+' 批、'+data.total+' 条记录，逐条比对结果归属和成败。',tool.name)
      }
    }
    await runAgentLoop([{role:'user',content:question,timestamp:Date.now()}],{messages:[],tools:[tool]},
      {model:{id:'script',provider:'local',api:'offline'},convertToLlm:messages=>messages,
       toolExecution:'parallel',afterToolCall:({toolCall})=>{hooks.push(toolCall.id)}},emit,undefined,policy)
    const count=observer.outcomes.length,missing=count-hooks.length
    $('observation').textContent='执行后回调记录了 '+hooks.length+' 次，改造后的结束事件观察器记录了 '+count+' 次。'+
      (missing?'多出的 '+missing+' 次在参数校验阶段就被拒绝，工具函数没有执行。':'本次参数完整，两者记录数一致。')
    $('state').textContent='运行完成'
  }catch(err){
    $('state').textContent='需要检查输入或事件'
    $('reply').textContent=err.message
  }finally{
    $('events').textContent=JSON.stringify({hooks,outcomes:observer.outcomes,events},null,2)
    busy=false
    locks.forEach(x=>x.disabled=false)
  }
}
function view(isShop){
  shop=isShop
  $('shop').classList.toggle('active',shop);$('lab').classList.toggle('active',!shop)
  $('ledger').hidden=!shop;$('audit').hidden=$('filter').hidden=shop
  $('headline').textContent=shop?'哪些订单的实收金额对不上？':mode==='parallel'?'并行调用中，结果会配错吗？':'按返回顺序配对，结果可靠吗？'
  $('subtitle').textContent=shop?'修改订单明细，让 Pi 并行核对每一笔收款。':'用 Pi 的工具事件和会话记录，核对每条请求的归属与成败。'
  $('source').textContent=shop?'示例或本地输入　·　数据仅留在当前页面':'数据源　'+study.run+' / study.log　·　calls.csv　·　.effects'
  for(const id of Object.keys(modes))$(id).classList.toggle('active',mode===id)
  if(!shop)renderAudit(mode)
  run(false)
}
$('lab').onclick=()=>view(false)
$('shop').onclick=()=>view(true)
$('input').oninput=()=>{
  $('money').replaceChildren()
  for(const id of ['steps','events','observation','question'])$(id).replaceChildren()
  $('reply').textContent='数据已修改，点击“开始对账”重新计算。'
  $('state').textContent='等待运行'
}
$('reset').onclick=()=>{$('input').value=sample;run(false)}
$('go').onclick=$('submit').onclick=()=>run()
$('fault').onchange=()=>run()
for(const id of Object.keys(modes))$(id).onclick=()=>{mode=id;view(false)}
view(false)
