// 0.26.0: the Overview's charts and live panel, drawn as plain SVG from overview-model.js (our own code; ARTEX's overview
// was the inspiration, nothing of it is copied). Helpers from main.jsx arrive as `kit` so this file imports nothing from it.
import React,{useState,useEffect} from 'react';
import {Link} from 'react-router-dom';
import {LEVELS,totalOf,rangePoints,stack,testLine,spendBars,nearest} from './overview-model.js';

const RANGES=[[30,'30 days'],[90,'3 months'],[365,'1 year']];
const LABEL={critical:'Critical',high:'High',medium:'Medium',low:'Low',info:'Info'};
const dayFmt=new Intl.DateTimeFormat(undefined,{day:'numeric',month:'short'});
const day=t=>dayFmt.format(new Date(t*1000));
const W=600,H=160;

export function TrendChart({trend}){
  const [days,setDays]=useState(()=>{const v=Number(localStorage.getItem('strix-overview-range'));return RANGES.some(([d])=>d===v)?v:30}),[hover,setHover]=useState(null);
  useEffect(()=>setHover(null),[trend]);
  const pick=d=>{setDays(d);setHover(null);localStorage.setItem('strix-overview-range',String(d))};
  const points=rangePoints(trend,days),{max,layers}=stack(points,W,H);
  const first=points[0],last=points[points.length-1],n=points.length;
  const tip=hover!=null&&points[hover];
  const move=e=>{const r=e.currentTarget.getBoundingClientRect();setHover(nearest(n,e.clientX-r.left,r.width))};
  const summary=n>1?`Open findings went from ${totalOf(first)} on ${day(first.at)} to ${totalOf(last)} today.`:'';
  return <section className="panel overview-trend" aria-label="Open findings over time">
    <div className="panel-heading"><div><h2>Open findings over time</h2><p className="hint">{n>1?summary:'The trend starts once findings have been tracked for more than a day.'}</p></div>
      <div className="filter-bar" role="radiogroup" aria-label="Period">{RANGES.map(([d,l])=><button key={d} type="button" role="radio" aria-checked={days===d} className={'filter-chip'+(days===d?' on':'')} onClick={()=>pick(d)}>{l}</button>)}</div></div>
    {n>1&&max>0&&<div className="trend-chart">
      <span className="trend-max" aria-hidden="true">{max}</span>
      <div className="trend-plot" onPointerDown={move} onPointerMove={move} onPointerLeave={()=>setHover(null)}>
        <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" role="img" aria-label={summary}>
          {[.25,.5,.75].map(f=><line key={f} className="trend-grid" x1="0" x2={W} y1={H*f} y2={H*f} vectorEffect="non-scaling-stroke"/>)}
          {layers.map(l=><path key={l.level} className={'trend-area sev-'+l.level} d={l.d}/>)}
          {tip&&<line className="trend-cursor" x1={hover/(n-1)*W} x2={hover/(n-1)*W} y1="0" y2={H} vectorEffect="non-scaling-stroke"/>}
        </svg>
        {tip&&<div className={'trend-tip'+(hover>(n-1)/2?' left':'')} style={{left:hover/(n-1)*100+'%'}} aria-hidden="true"><strong>{hover===n-1?'Today':day(tip.at)}</strong><span>{totalOf(tip)} open</span>{LEVELS.filter(k=>tip[k]).map(k=><span key={k} className={'trend-tip-row sev-'+k}><i/>{tip[k]} {LABEL[k]}</span>)}</div>}
      </div>
      <div className="trend-axis" aria-hidden="true"><span>{day(first.at)}</span><span>Today</span></div>
      <div className="trend-legend" aria-hidden="true">{layers.map(l=><span key={l.level} className={'sev-'+l.level}><i/>{LABEL[l.level]}</span>)}</div>
    </div>}
  </section>}

// What each finished test of an environment found, oldest to newest: going down means the environment is getting safer.
export function TestLine({tests}){
  const w=96,h=24,{values,points}=testLine(tests,w,h);if(!values.length)return null;
  const dir=values.length<2?'same':values[values.length-1]<values[0]?'down':values[values.length-1]>values[0]?'up':'same';
  const shown=values.length>4?['…',...values.slice(-4)]:values;
  return <span className={'test-line '+dir} title="Found by each finished test, oldest to newest">
    <svg viewBox={`0 0 ${w} ${h}`} width={w} height={h} role="img" aria-label={'Found by each finished test, oldest to newest: '+values.join(', ')}>
      {points.length>1&&<polyline points={points.map(p=>p.join(',')).join(' ')}/>}
      {points.map((p,i)=><circle key={i} cx={p[0]} cy={p[1]} r={i===points.length-1?2.6:1.8}><title>{(tests[i].ended?day(tests[i].ended)+': ':'')+values[i]+' found'}</title></circle>)}
    </svg><span className="test-values" aria-hidden="true">{shown.join(' → ')}</span></span>}

// One running assessment: what it found so far, newest first, polled every 10 s (the assessment page itself polls faster).
function RunningJob({job,kit}){
  const [p,setP]=useState(null);
  useEffect(()=>{let stop=false;const load=()=>kit.request('/api/jobs/'+encodeURIComponent(job.id)+'/progress').then(d=>{if(!stop)setP(d)}).catch(()=>{});load();const t=setInterval(load,10000);return()=>{stop=true;clearInterval(t)}},[job.id]);
  const found=Array.isArray(p?.found)?p.found.slice(-3).reverse():[],f=p?.findings||{},total=LEVELS.reduce((n,k)=>n+(f[k]||0),0);
  const began=job.run_time?.started||job.created,name=job.environment?`${job.environment.application} · ${job.environment.name}`:job.target;
  return <li className="running-job"><div className="running-head"><span className="pulse" aria-hidden="true"/><Link to={'/app/assessments/'+job.id}>{name}</Link>
    <span className="overview-personas">{(job.personas||[]).slice(0,4).map(x=><kit.PersonaAvatar key={x.id||x.name} p={x} size={20}/>)}</span></div>
    <span className="live-meta">{began?kit.duration(Date.now()/1000-began)+' running':'Starting'}{p?.usage?.cost_usd!=null?' · '+kit.money(p.usage.cost_usd)+' so far':''} · {total} finding{total===1?'':'s'}{job.started_by?' · by '+job.started_by:''}</span>
    {found.length>0?<ul className="running-found" aria-label={'Latest findings of '+name}>{found.map(x=><li key={x.n}><Link to={'/app/assessments/'+job.id}><span className={'sev-pill sev-'+(x.severity||'low')}>{x.severity||'low'}</span><span>{String(x.title||'Untitled finding')}</span></Link></li>)}</ul>:<p className="hint">No findings yet.</p>}</li>}

export function RunningNow({running,kit}){
  const live=running.filter(j=>j.status==='running'),waiting=running.filter(j=>j.status!=='running');
  if(!running.length)return <p className="hint">Nothing is running. Start an assessment from an environment, or let a schedule start one.</p>;
  return <ul className="running-list">{live.slice(0,3).map(j=><RunningJob key={j.id} job={j} kit={kit}/>)}
    {live.slice(3).map(j=><li key={j.id} className="running-job"><Link to={'/app/assessments/'+j.id}>{j.environment?`${j.environment.application} · ${j.environment.name}`:j.target}</Link><span className="live-meta">Running</span></li>)}
    {waiting.slice(0,5).map(j=><li key={j.id} className="running-job queued"><Link to={'/app/assessments/'+j.id}>{j.environment?`${j.environment.application} · ${j.environment.name}`:j.target}</Link><span className="live-meta">Queued · waiting for the worker</span></li>)}
    {waiting.length>5&&<li className="hint"><Link to="/app/queue">{waiting.length-5} more queued</Link></li>}</ul>}

export function SpendPanel({spend,kit}){
  if(!spend)return null;const w=600,h=56,bars=spendBars(spend.by_day,spend.days,w,h);
  return <section className="panel overview-spend" aria-label="Spend in the last 30 days"><div className="panel-heading"><div><h2>Spend · last {spend.days} days</h2>
    <p className="hint">{spend.runs?`${kit.money(spend.total_usd)} across ${spend.runs} assessment${spend.runs===1?'':'s'}. Archived assessments count; deleted ones drop out.`:'No assessments in the last 30 days.'}</p></div><b className="spend-total">{kit.money(spend.total_usd)}</b></div>
    {bars.length>0&&<div className="spend-bars"><svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" role="img" aria-label={`Spend per day over the last ${spend.days} days, ${kit.money(spend.total_usd)} in all`}>
      {bars.map(b=><rect key={b.day} x={b.x} width={b.width} y={h-b.height} height={b.height} rx="1.5"><title>{(b.day===0?'Today':b.day===1?'Yesterday':b.day+' days ago')+`: ${kit.money(b.cost)} · ${b.runs} assessment${b.runs===1?'':'s'}`}</title></rect>)}
    </svg><div className="trend-axis" aria-hidden="true"><span>{spend.days} days ago</span><span>Today</span></div></div>}
  </section>}
