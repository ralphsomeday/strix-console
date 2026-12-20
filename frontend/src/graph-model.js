// 0.25.0: the exploration graph's nodes, lines and columns, built from one run's events record (/api/jobs/<id>/events).
// Pure: no React, no DOM, so node can test it. Columns run left to right; each node sits one column right of the node
// that points to it, and in a column nodes follow the order (and stay level with) what they come from.
export const COL_W=340,ROW_H=150,NOTE_LIMIT=4,FANOUT=12,FOLD_OVER=30;
const KIND_ORDER={agent:0,moreagents:1,note:2,more:3,finding:4};
const arr=x=>Array.isArray(x)?x:[];
const text=(x,n=300)=>{const s=String(x??'').replace(/\s+/g,' ').trim();return s.length>n?s.slice(0,n-1)+'…':s};

// Over FOLD_OVER agents, each agent shows its first FANOUT sub-agents; the rest fold into one node that counts their
// agents and findings and opens in place (open: ids of agents whose sub-agents are all shown).
export function buildGraph(data,{goal=null,noteLimit=NOTE_LIMIT,open=[]}={}){
  const d=data&&typeof data==='object'?data:{};
  const agents=arr(d.agents).filter(a=>a&&typeof a==='object'&&a.id!=null).map(a=>({...a,id:String(a.id)}));
  const findings=arr(d.findings).filter(f=>f&&typeof f==='object'&&f.id!=null);
  const byId=new Map(agents.map(a=>[a.id,a]));
  const notes={};arr(d.events).forEach(e=>{if(e&&e.kind==='note'&&e.agent!=null&&byId.has(String(e.agent)))(notes[String(e.agent)]||=[]).push(text(e.title,240))});
  const found={};findings.forEach(f=>{const k=f.agent!=null&&byId.has(String(f.agent))?String(f.agent):'';(found[k]||=[]).push(f)});
  const nodes=[],edges=[],seen=new Set(),ids=new Set(),opened=new Set(arr(open).map(String)),fold=agents.length>FOLD_OVER;
  const node=(id,kind,col,parent,extra)=>{if(ids.has(id))return;ids.add(id);nodes.push({id,kind,col,parent,data:extra});if(parent)edges.push({id:parent+'>'+id,source:parent,target:id,rel:kind==='agent'||kind==='moreagents'?'spawns':kind==='finding'?'proves':'learned'})};
  node('start','start',0,null,{title:goal||'Assessment',targets:arr(d.targets).map(t=>String(t))});
  const kids={};agents.forEach(a=>{const p=a.parent!=null&&byId.has(String(a.parent))&&String(a.parent)!==a.id?String(a.parent):'';(kids[p]||=[]).push(a)});
  const walk=(a,col,parent)=>{if(seen.has(a.id))return;seen.add(a.id);const id='a:'+a.id,mine=found[a.id]||[];
    node(id,'agent',col,parent,{agent:a.id,name:text(a.name||'Agent',80),task:text(a.task,240),status:String(a.status||'unknown'),steps:Number(a.steps)||0,findings:mine.length});
    const ns=notes[a.id]||[];ns.slice(0,noteLimit).forEach((t,i)=>node('n:'+a.id+':'+i,'note',col+1,id,{title:t,agent:a.id}));
    if(ns.length>noteLimit)node('more:'+a.id,'more',col+1,id,{count:ns.length-noteLimit,agent:a.id});
    mine.forEach(f=>node('f:'+f.id,'finding',col+1,id,{findingId:f.id,title:text(f.title||'Finding',200),severity:String(f.severity||'low')}));
    const ks=kids[a.id]||[],shown=fold&&!opened.has(a.id)?ks.slice(0,FANOUT):ks;shown.forEach(k=>walk(k,col+1,id));
    if(shown.length<ks.length){const hidden=[];const add=x=>{if(hidden.includes(x)||seen.has(x.id))return;hidden.push(x);(kids[x.id]||[]).forEach(add)};ks.slice(FANOUT).forEach(add);hidden.forEach(x=>seen.add(x.id));
      node('moreagents:'+a.id,'moreagents',col+1,id,{parent:a.id,count:hidden.length,findings:hidden.reduce((n,x)=>n+(found[x.id]||[]).length,0)})}};
  (kids['']||[]).forEach(a=>walk(a,1,'start'));
  agents.forEach(a=>walk(a,1,'start')); // agents only reachable through a parent cycle: hang them off Start
  (found['']||[]).forEach(f=>node('f:'+f.id,'finding',1,'start',{findingId:f.id,title:text(f.title||'Finding',200),severity:String(f.severity||'low')}));
  // Rows: column by column, in the order of the parent's row; a node stays level with its parent when there is room.
  const row=new Map([['start',0]]),index=new Map(nodes.map((n,i)=>[n.id,i]));
  const maxCol=nodes.reduce((m,n)=>Math.max(m,n.col),0);
  for(let c=1;c<=maxCol;c++){let next=0;nodes.filter(n=>n.col===c).sort((x,y)=>(row.get(x.parent)??0)-(row.get(y.parent)??0)||KIND_ORDER[x.kind]-KIND_ORDER[y.kind]||index.get(x.id)-index.get(y.id)).forEach(n=>{const r=Math.max(next,row.get(n.parent)??0);row.set(n.id,r);next=r+1})}
  nodes.forEach(n=>{n.row=row.get(n.id)??0;n.x=n.col*COL_W;n.y=n.row*ROW_H});
  return {nodes,edges};
}

// The node, everything above it and everything under it (for highlighting one chain).
export function chainOf(graph,id){
  const up=new Map(),down={};arr(graph?.edges).forEach(e=>{up.set(e.target,e.source);(down[e.source]||=[]).push(e.target)});
  const out=new Set();if(!id)return [];let p=id;while(p&&!out.has(p)){out.add(p);p=up.get(p)}
  const stack=[...(down[id]||[])];while(stack.length){const n=stack.pop();if(out.has(n))continue;out.add(n);stack.push(...(down[n]||[]))}
  return [...out];
}
