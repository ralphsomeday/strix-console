// 0.17.0 (Graph on React Flow since 0.25.0): what the agents of one finished run did (Graph), when (Timeline) and what they touched (Coverage).
// All three read one events record from /api/jobs/<id>/events. Run text is shown as text only.
import React,{useMemo,useState,useLayoutEffect,useRef,useEffect} from 'react';
import {Bot,Lightbulb,Bug,Flag,Wrench,StickyNote,CircleCheck,CircleX,Play} from 'lucide-react';
import {ReactFlow,Background,BackgroundVariant,Controls,MiniMap,Panel,Handle,Position,MarkerType} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import {buildGraph,chainOf} from './graph-model.js';

const SEV=['critical','high','medium','low','info'];
const KIND={agent_started:{icon:Play,label:'Started'},agent_finished:{icon:CircleCheck,label:'Finished'},finding:{icon:Bug,label:'Finding'},note:{icon:StickyNote,label:'Note'},scan_finished:{icon:Flag,label:'Assessment finished'},step:{icon:Wrench,label:'Step'}};
const since=(at,start)=>{if(!at||!start)return '';const m=Math.max(0,Math.round((new Date(at)-new Date(start))/60000));return m<60?`+${m} min`:`+${Math.floor(m/60)} h ${m%60} min`};
const bare=h=>h.startsWith('[')?h.slice(1,h.indexOf(']')):h.split(':')[0];
const plural=(n,w)=>`${n.toLocaleString()} ${w}${n===1?'':'s'}`;

function useAgents(data){return useMemo(()=>{const byId={},kids={};(data.agents||[]).forEach(a=>{byId[a.id]=a;(kids[a.parent&&data.agents.some(b=>b.id===a.parent)?a.parent:'']||=[]).push(a)});const order=[],depth={};const walk=(id,d)=>(kids[id]||[]).forEach(a=>{depth[a.id]=d;order.push(a);walk(a.id,d+1)});walk('',0);const learned={},found={};(data.events||[]).forEach(e=>{if(e.kind==='note')(learned[e.agent]||=[]).push(e.title)});(data.findings||[]).forEach(f=>{(found[f.agent||'']||=[]).push(f)});return {byId,kids,order,depth,learned,found}},[data])}

export default function Activity({data,view,setView,onOpenFinding,goal}){const [agent,setAgent]=useState('');const tabs=data.partial?[['timeline','Timeline'],['coverage','Coverage']]:[['graph','Graph'],['timeline','Timeline'],['coverage','Coverage']];const a=useAgents(data);
// Switching tabs changes the panel's height; keep the tab bar where it was on screen instead of letting the page jump.
const bar=useRef(null),was=useRef(null);const go=k=>{was.current=bar.current?.getBoundingClientRect().top??null;setView(k)};
useLayoutEffect(()=>{if(was.current==null||!bar.current)return;const moved=bar.current.getBoundingClientRect().top-was.current;was.current=null;if(Math.abs(moved)>1)window.scrollBy(0,moved)},[view]);
return <section className="panel activity" aria-label="What the agents did"><div className="panel-heading"><h2>Activity</h2><span className="live-meta">{plural((data.agents||[]).length,'agent')} · {plural((data.events||[]).filter(e=>e.kind!=='step').length,'milestone')}</span></div>
<div className="activity-bar" ref={bar}><div className="source-switch activity-tabs" role="tablist" aria-label="Activity view">{tabs.map(([k,l])=><button key={k} type="button" role="tab" aria-selected={view===k} className={view===k?'on':''} onClick={()=>go(k)}>{l}</button>)}</div>{(data.agents||[]).length>1&&<label className="activity-filter" style={{visibility:view==='coverage'?'hidden':'visible'}} aria-hidden={view==='coverage'}><span className="sr-only">Agent</span><select value={agent} onChange={e=>setAgent(e.target.value)}><option value="">All agents</option>{a.order.map(x=><option key={x.id} value={x.id}>{'  '.repeat(a.depth[x.id]||0)+x.name}</option>)}</select></label>}</div>
{data.partial&&<p className="hint activity-partial">Recorded before 0.17.0: tasks, summaries and pages seen weren't kept, so this view is partial.</p>}
<div role="tabpanel">{view==='timeline'?<Timeline data={data} a={a} agent={agent} onOpenFinding={onOpenFinding}/>:view==='coverage'?<Coverage data={data} a={a} onOpenFinding={onOpenFinding}/>:<Graph data={data} a={a} agent={agent} setAgent={setAgent} onOpenFinding={onOpenFinding} goal={goal}/>}</div></section>}

// 0.25.0: the Graph is a React Flow canvas like ARTEX's exploration graph (our own code): pan, zoom, minimap, typed
// nodes in columns (graph-model.js). Clicking an agent lights its chain and opens its sheet; a finding opens the finding.
const REL={spawns:{label:'spawns',color:'#34d399'},learned:{label:'learned',color:'#f5b544'},proves:{label:'proves',color:'#f87171'}};
const KINDS=[['start','Start',Flag],['agent','Agent',Bot],['note','Learned',Lightbulb],['finding','Vulnerability',Bug]];
const Ports=()=><><Handle type="target" position={Position.Left} className="graph-port" isConnectable={false}/><Handle type="source" position={Position.Right} className="graph-port" isConnectable={false}/></>;
// Cards that do something are buttons, so keyboard users reach them with Tab and open them with Enter or Space.
const Card=({kind,label,Icon,right,children,data})=>{const cls='graph-card kind-'+kind+(data.selected?' selected':''),inner=<><Ports/><div className="graph-card-head"><span className="graph-card-icon"><Icon size={12}/></span><span className="graph-card-kind">{label}</span>{right}</div>{children}</>;
return data.onPick?<button type="button" className={'graph-card-btn '+cls} aria-pressed={kind==='agent'?!!data.selected:undefined} onClick={e=>{e.stopPropagation();data.onPick()}}>{inner}</button>:<div className={cls}>{inner}</div>};
const StartNode=({data})=><Card kind="start" label="Start" Icon={Flag} data={data}><strong className="graph-card-title">{data.title}</strong>{data.targets.length>0&&<p className="graph-card-text mono">{data.targets.join(', ')}</p>}</Card>;
const AgentNode=({data})=><Card kind="agent" label="Agent" Icon={Bot} data={data} right={<span className={'badge '+data.status}>{data.status}</span>}><strong className="graph-card-title">{data.name}</strong>{data.task&&<p className="graph-card-text">{data.task}</p>}<small className="graph-card-meta">{plural(data.steps,'step')}{data.findings?' · '+plural(data.findings,'finding'):''}</small></Card>;
const NoteNode=({data})=><Card kind="note" label="Learned" Icon={Lightbulb} data={data}><p className="graph-card-text">{data.title}</p></Card>;
const MoreNode=({data})=><Card kind="more" label="Learned" Icon={Lightbulb} data={data}><p className="graph-card-text">+{plural(data.count,'more note')} · all in the agent's details below</p></Card>;
const MoreAgentsNode=({data})=><Card kind="agent" label="More agents" Icon={Bot} data={data}><p className="graph-card-text">+{plural(data.count,'agent')}{data.findings?' · '+plural(data.findings,'finding'):''} folded</p><small className="graph-card-meta">Show all</small></Card>;
const FindingNode=({data})=><Card kind="finding" label="Vulnerability" Icon={Bug} data={data} right={<span className={'sev-pill sev-'+data.severity}>{data.severity}</span>}><p className="graph-card-text">{data.title}</p></Card>;
const NODE_TYPES={start:StartNode,agent:AgentNode,moreagents:MoreAgentsNode,note:NoteNode,more:MoreNode,finding:FindingNode};
const tint={start:'#8d949f',agent:'#60a5fa',moreagents:'#60a5fa',note:'#f5b544',more:'#f5b544',finding:'#f87171'};

function Graph({data,a,agent,setAgent,onOpenFinding,goal}){const [open,setOpen]=useState([]);
// A folded fan-out opens in place; picking a folded agent in the filter opens the fan-outs on its way, so its chain is always drawn.
const opened=useMemo(()=>{const by=new Map((data.agents||[]).map(x=>[String(x.id),x])),s=new Set(open);let p=by.get(agent)?.parent,n=0;while(p!=null&&by.has(String(p))&&n++<1000){s.add(String(p));p=by.get(String(p)).parent}return [...s]},[open,agent,data]);
const g=useMemo(()=>buildGraph(data,{goal,open:opened}),[data,goal,opened]);
const still=useMemo(()=>typeof window!=='undefined'&&!!window.matchMedia&&window.matchMedia('(prefers-reduced-motion: reduce)').matches,[]);
const narrow=useMemo(()=>typeof window!=="undefined"&&window.innerWidth<768,[]);
// On touch screens one finger scrolls the page as everywhere else; two fingers move and zoom the graph.
const touch=useMemo(()=>typeof window!=='undefined'&&!!window.matchMedia&&window.matchMedia('(pointer: coarse)').matches,[]);
const sheet=useRef(null);const show=id=>{setAgent(id);requestAnimationFrame(()=>sheet.current?.scrollIntoView({block:'nearest',behavior:still?'auto':'smooth'}))};
const pick=n=>n.kind==='finding'?()=>onOpenFinding(n.data.findingId):n.kind==='agent'?()=>setAgent(agent===n.data.agent?'':n.data.agent):n.kind==='moreagents'?()=>setOpen(o=>[...o,n.data.parent]):n.data.agent?()=>show(n.data.agent):undefined;const lit=useMemo(()=>agent?new Set(chainOf(g,'a:'+agent)):null,[g,agent]);
const nodes=useMemo(()=>g.nodes.map(n=>({id:n.id,type:n.kind,position:{x:n.x,y:n.y},data:{...n.data,selected:n.id==='a:'+agent,onPick:pick(n)},className:lit&&!lit.has(n.id)?'graph-dim':''})),[g,lit,agent]);
const labels=g.edges.length<=80;
const edges=useMemo(()=>g.edges.map(e=>{const r=REL[e.rel],on=lit&&lit.has(e.source)&&lit.has(e.target);return {id:e.id,source:e.source,target:e.target,label:labels?r.label:undefined,className:lit&&!on?'graph-dim':'',style:{stroke:r.color,strokeWidth:on?2:1.4},labelStyle:{fill:r.color,fontSize:10},labelBgStyle:{fill:'#15171b'},markerEnd:{type:MarkerType.ArrowClosed,color:r.color,width:14,height:14}}}),[g,lit,still,labels]);
const sel=a.byId[agent];
return <><div className="graph-canvas"><ReactFlow nodes={nodes} edges={edges} nodeTypes={NODE_TYPES} onPaneClick={()=>agent&&setAgent('')} colorMode="dark"
 defaultViewport={narrow?{x:12,y:160,zoom:.5}:{x:24,y:120,zoom:.8}} fitViewOptions={{padding:.12,maxZoom:1,duration:still?0:200}} minZoom={0.05} maxZoom={1.6} panOnDrag={!touch} nodesDraggable={false} nodesConnectable={false} elementsSelectable={false}
 zoomOnScroll={false} panOnScroll={false} preventScrolling={false} onlyRenderVisibleElements={g.nodes.length>150}>
<Background variant={BackgroundVariant.Dots} gap={18} size={1} color="#2d3139"/>
<Controls showInteractive={false} position="bottom-left"/>
<MiniMap pannable zoomable position="bottom-right" nodeColor={n=>tint[n.type]||'#8d949f'} maskColor="rgba(16,17,20,.72)" bgColor="#15171b"/>
<Panel position="top-left" className="graph-legend"><span className="graph-legend-row">{KINDS.map(([k,l,I])=><span key={k} className={'graph-legend-item kind-'+k}><I size={11}/>{l}</span>)}</span><span className="graph-legend-row">{['spawns','learned','proves'].map(k=><span key={k} className="graph-legend-item"><i style={{background:REL[k].color}}/>{REL[k].label}</span>)}</span><span className="graph-legend-hint">{touch?'Two fingers to move or zoom · tap an agent for its chain':'Drag to move · Ctrl or ⌘ + scroll to zoom · click an agent for its chain'}</span></Panel>
</ReactFlow></div><div ref={sheet}>{sel&&<AgentSheet data={data} x={sel} onOpenFinding={onOpenFinding}/>}</div></>}

function AgentSheet({data,x,onOpenFinding}){const mine=(data.events||[]).filter(e=>e.agent===x.id&&e.kind!=='step');return <div className="agent-sheet"><h3><Bot size={14}/>{x.name}</h3>{x.task?<p><span className="eyebrow">Task</span>{x.task}</p>:<p className="hint">Task not recorded.</p>}{x.summary&&<p><span className="eyebrow">Result</span>{x.summary}</p>}<ol className="timeline-list compact">{mine.map((e,i)=><TimelineItem key={i} e={e} data={data} onOpenFinding={onOpenFinding}/>)}</ol></div>}

function TimelineItem({e,data,name,onOpenFinding}){const K=KIND[e.kind]||KIND.step,Icon=e.kind==='agent_finished'&&e.success===false?CircleX:K.icon;const text=e.kind==='step'?e.text:e.kind==='finding'?e.title:e.kind==='note'?e.title:e.kind==='agent_started'?(e.task?'Task: '+e.task:'Started'):e.kind==='agent_finished'?(e.summary||(e.success===false?'Stopped without success':'Finished')):(e.summary||'Assessment finished');
const body=<><time dateTime={e.at} title={new Date(e.at).toLocaleString()}>{since(e.at,data.started)}</time><Icon size={13} className={'tl-icon '+e.kind}/>{name&&<span className="step-agent">{name}</span>}<span className="step-text">{e.kind==='finding'&&<span className={'sev-pill sev-'+e.severity}>{e.severity}</span>}{text}</span></>;
return <li className={'tl-'+e.kind}>{e.kind==='finding'&&e.finding_id?<button type="button" className="tl-open" onClick={()=>onOpenFinding(e.finding_id)}>{body}</button>:body}</li>}

function Timeline({data,a,agent,onOpenFinding}){const [all,setAll]=useState(false),[limit,setLimit]=useState(400);useEffect(()=>setLimit(400),[all,agent]);const list=(data.events||[]).filter(e=>(all||e.kind!=='step')&&(!agent||e.agent===agent));const steps=(data.events||[]).some(e=>e.kind==='step');
return <><div className="timeline-tools">{steps&&<label className="checkbox-line"><input type="checkbox" checked={all} onChange={e=>setAll(e.target.checked)}/>Show all steps</label>}{data.steps_dropped>0&&all&&<span className="hint">{plural(data.steps_dropped,'older step')} weren't kept.</span>}</div>
{list.length===0?<p className="hint">Nothing recorded{agent?' for this agent':''}.</p>:<ol className="timeline-list">{list.slice(0,limit).map((e,i)=><TimelineItem key={i} e={e} data={data} name={!agent?a.byId[e.agent]?.name:null} onOpenFinding={onOpenFinding}/>)}</ol>}
{list.length>limit&&<button type="button" className="quiet" onClick={()=>setLimit(l=>l+400)}>Show {Math.min(400,list.length-limit)} more</button>}</>}

function Coverage({data,a,onOpenFinding}){const hosts=data.coverage?.hosts||{},out=new Set(data.out_of_scope||[]),elsewhere=data.seen_elsewhere||[];const targets=data.targets||[];const rank=h=>{const b=bare(h),i=targets.indexOf(b);if(i>=0)return i*2;const j=targets.findIndex(t=>b.endsWith('.'+t));return j<0?999:j*2+1};const inScope=Object.keys(hosts).filter(h=>!out.has(h)&&!elsewhere.includes(h)).sort((x,y)=>rank(x)-rank(y)||x.localeCompare(y));
const names=ids=>ids.map(id=>a.byId[id]?.name||'an agent').join(', ');
return <>{inScope.length===0?<p className="hint">No paths were recorded for this assessment.</p>:inScope.map((h,i)=>{const paths=Object.entries(hosts[h].paths||{}).sort(([x],[y])=>x.localeCompare(y));const tested=paths.filter(([,p])=>p.tested?.length).length;const hits=paths.reduce((n,[,p])=>n+Object.values(p.findings||{}).reduce((s,v)=>s+v,0),0);
return <details key={h} className="coverage-host" open={i===0}><summary><strong>{h}</strong><span className="live-meta">{tested} tested · {paths.length-tested} seen, not tested{hits?` · ${plural(hits,'finding')}`:''}</span></summary><ul className="coverage-paths">{paths.slice(0,500).map(([p,v])=><li key={p}><code>{p}</code><span className={'coverage-state'+(v.tested?.length?' tested':'')}>{v.tested?.length?'Tested by '+names(v.tested):'Seen, not tested'}</span><span className="coverage-sev">{SEV.filter(s=>v.findings?.[s]).map(s=><span key={s} className={'chip sev-'+s}>{v.findings[s]} {s}</span>)}</span></li>)}{paths.length>500&&<li className="hint">{paths.length-500} more paths not shown.</li>}</ul></details>})}
{out.size>0&&<div className="coverage-out"><h3>Out of scope</h3><p className="hint">Hosts the agents reached for that aren't in this run's targets.</p><ul>{[...out].map(h=><li key={h}><code>{h}</code><span className="live-meta">{plural(Object.keys(hosts[h]?.paths||{}).length,'path')}</span></li>)}</ul></div>}
{elsewhere.length>0&&<details className="coverage-out seen"><summary><h3>Linked from pages</h3><span className="live-meta">{plural(elsewhere.length,'host')} the agents saw links to but never sent anything to</span></summary><ul>{elsewhere.map(h=><li key={h}><code>{h}</code></li>)}</ul></details>}
<p className="hint coverage-note">Paths seen or tested by the agents. Not a full inventory of the application.{data.coverage?.paths_dropped>0?` ${plural(data.coverage.paths_dropped,'more path')} weren't kept.`:''}</p></>}
