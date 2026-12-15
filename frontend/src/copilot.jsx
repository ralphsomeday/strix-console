// Assessment copilot: a side panel on every page, chatting with the Console's Pydantic AI agent over AG-UI (@ag-ui/client, MIT).
// It sees the page and its open form (bridge.js) and can fill that form; it proposes, the operator saves or runs.
import React,{useEffect,useMemo,useRef,useState} from 'react';
import {ask as confirmFirst} from './confirm.jsx';
import {Link,useNavigate} from 'react-router-dom';
import {HttpAgent} from '@ag-ui/client';
import {ArrowUp,ArrowUpRight,Boxes,Check,LoaderCircle,MousePointerClick,PenLine,Play,Sparkles,Square,UserPlus,Wrench,X} from 'lucide-react';
import {bridge,pageAction,pageState} from './bridge.js';
import {actionArgs} from './action-args.js';
import Markdown from './markdown-view.jsx';

const TOOLS=[
 {name:'propose_environment',description:'Show the operator a draft environment (application, environment, targets, personas, run settings and the brief for the testing agents) as a card with Save and Run buttons. Call check_environment_draft first.',
  parameters:{type:'object',properties:{
   application:{type:'string',description:'Application name, existing or new'},
   environment:{type:'string',description:'Environment name such as Staging'},
   targets:{type:'array',items:{type:'string'},description:'Full http(s) URLs inside the workspace scope'},
   personas:{type:'array',items:{type:'string'},description:'Persona names to sign in as'},
   goal:{type:'string',enum:['full','auth','roles','api','quick']},
   mode:{type:'string',enum:['quick','standard','deep']},
   budget_usd:{type:'number'},timeout_minutes:{type:'integer'},max_turns:{type:'integer'},
   skills:{type:'array',items:{type:'string'}},
   instructions:{type:'string',description:'Brief for the testing agents, with rules of engagement'},
   why:{type:'string',description:'One or two sentences for the operator: what this run will find out and what it costs at most'}},
   required:['application','environment','targets','mode','budget_usd','timeout_minutes','instructions']}},
 {name:'fill_environment_form',description:'Fill the environment form the operator has open (current_page shows form.kind "environment"). They review and save it.',
  parameters:{type:'object',properties:{name:{type:'string'},targets:{type:'array',items:{type:'string'},description:'Full http(s) URLs inside the workspace scope'}}}},
 {name:'fill_plan_form',description:'Fill the assessment plan form the operator has open (form.kind "plan"). They review and save it.',
  parameters:{type:'object',properties:{name:{type:'string'},goal:{type:'string',enum:['full','auth','roles','api','quick']},mode:{type:'string',enum:['quick','standard','deep']},
   budget_usd:{type:'number'},timeout_minutes:{type:'integer'},max_turns:{type:'integer'},instructions:{type:'string'},
   skills:{type:'array',items:{type:'string'},description:'The full set of Strix skills to load (at most 20), chosen from form.available_skills; replaces the current selection, so include the ones to keep.'},
   repository:{type:'string',description:'One of form.available_repositories, or "" for a black-box (URL only) assessment.'},
   use_history:{type:'boolean',description:'Brief the agent on earlier findings of the environment (default true; false for a fresh-eyes test).'}}}},
 {name:'fill_persona_form',description:'Fill the persona form the operator has open (form.kind "persona"), never a password, code or token. They add the secret and save.',
  parameters:{type:'object',properties:{name:{type:'string',description:'lowercase-with-dashes'},role:{type:'string'},description:{type:'string'},username:{type:'string'},
   login_method:{type:'string',enum:['password','password_totp','email_link','session']},login_target:{type:'string',description:'One of the environment targets'},login_path:{type:'string',description:'Path of the sign-in page, e.g. /login'}}}},
 {name:'navigate_to',description:'Open a page of the Console for the operator, e.g. /app/assessments/<id>, /app/findings?open=<finding id>, /app/settings?tab=llm. Opens at once; only /app/ pages.',
  parameters:{type:'object',properties:{path:{type:'string',description:'An /app/... path'},why:{type:'string'}},required:['path']}},
 {name:'propose_page_action',description:'Propose one of the actions the current page offers (see "Actions this page offers"). The operator sees a card and clicks its button to do it; nothing happens until they do.',
  parameters:{type:'object',properties:{name:{type:'string',description:'The action name, e.g. raise_budget'},args:{type:'object',description:'The action arguments, as the page describes them'},why:{type:'string',description:'One short sentence for the operator'}},required:['name']}},
 {name:'propose_persona',description:'Show the operator a persona (test account) to create. The operator types its secret into the form; never ask for it.',
  parameters:{type:'object',properties:{
   name:{type:'string',description:'lowercase-with-dashes, e.g. customer-a'},role:{type:'string'},
   description:{type:'string',description:'What the account has and what it must never reach'},
   login_url:{type:'string'},username:{type:'string'},
   login_method:{type:'string',enum:['password','password_totp','email_link','session']}},
   required:['name','role','login_url','username','login_method']}}];
const FRONTEND=new Set(TOOLS.map(t=>t.name));
const FILLS={fill_environment_form:'environment',fill_plan_form:'plan',fill_persona_form:'persona'};
function PageActionCard({args}){const [state,setState]=useState(''),[result,setResult]=useState(''),[error,setError]=useState(''),action=pageAction(args.name),a=actionArgs(args),empty=!!action?.empty?.(a);
 const go=async()=>{setState('running');setError('');try{const r=await action.run(a);setResult(typeof r==='string'?r:'Done.');setState('done')}catch(e){setError(e?.message||'That did not work.');setState('')}};
 return <div className="copilot-card page-action"><div className="copilot-card-head"><MousePointerClick size={14}/><b>{action?.label||args.name}</b></div>{args.why&&<p className="copilot-why">{args.why}</p>}
  {action?.preview?action.preview(a):Object.keys(a).length>0&&<dl className="persona-facts">{Object.entries(a).map(([k,v])=><React.Fragment key={k}><dt>{k.replaceAll('_',' ')}</dt><dd>{typeof v==='object'?JSON.stringify(v):String(v)}</dd></React.Fragment>)}</dl>}
  {error&&<p className="copilot-error">{error}</p>}
  <div className="copilot-actions">{!action?<span className="hint">Not available on this page any more.</span>:state==='done'?<span className="hint"><Check size={12}/> {result}</span>:empty?<div className="hint">Nothing to apply: Copilot sent no item this action can read. Ask it again.<details className="sent-args"><summary>What Copilot sent</summary><pre>{JSON.stringify(a,null,2).slice(0,4000)}</pre></details></div>:<button className="button primary pressable" disabled={!!state} onClick={go}>{state==='running'?<LoaderCircle className="spin" size={13}/>:<Check size={13}/>}{action.label}</button>}</div></div>}
const BACKEND_LABEL={navigate_to:'Opened a page',workspace_overview:'Read the workspace',current_page:'Looked at this page',check_environment_draft:'Checked the draft'};
const STARTERS=['Can one customer see another customer’s orders? Plan a test on staging.','Set up weekly-ready environments for staging and production of my app.','What personas do I need to test seller versus customer permissions?'];
const parse=s=>{try{return JSON.parse(s||'{}')}catch{return {}}};
const uid=()=>crypto.randomUUID?crypto.randomUUID():String(Date.now()+Math.random());

function EnvironmentCard({args,ctx}){const {user,request,PersonaAvatar,personas,money}=ctx,navigate=useNavigate(),[state,setState]=useState(''),[error,setError]=useState(''),[saved,setSaved]=useState(null);
 const byName=Object.fromEntries((personas||[]).map(p=>[p.name,p]));
 const csrf=(method,body)=>({method,headers:{'X-CSRF-Token':user.csrf},...(body?{body:JSON.stringify(body)}:{})});
 // Saves the environment (targets) and its run settings as an assessment plan named after it.
 const save=async()=>{const apps=await request('/api/applications');let app=apps.find(a=>a.name.toLowerCase()===String(args.application).toLowerCase());if(!app)app=await request('/api/applications',csrf('POST',{name:args.application}));
  const existing=(app.environments||[]).find(e=>e.name.toLowerCase()===String(args.environment).toLowerCase());
  const env=await request(existing?'/api/environments/'+existing.id:`/api/applications/${app.id}/environments`,csrf(existing?'PUT':'POST',{name:args.environment,targets:args.targets||[]}));
  const planName=`${app.name} · ${args.environment}`.slice(0,60),plans=await request('/api/plans'),old=plans.find(p=>p.name.toLowerCase()===planName.toLowerCase());
  const run_config={goal:args.goal||null,mode:args.mode||'standard',budget_usd:Number(args.budget_usd),timeout_minutes:Number(args.timeout_minutes),max_turns:Number(args.max_turns||500),skills:args.skills||[],instructions:args.instructions||''};
  const plan=await request(old?'/api/plans/'+old.id:'/api/plans',csrf(old?'PUT':'POST',{name:planName,run_config}));
  return {env:env.id||existing?.id,plan:plan.id||old?.id}};
 const act=async run=>{if(run&&!await confirmFirst({title:`Start an assessment of ${args.application} · ${args.environment}?`,details:[...(args.targets||[]),`Budget up to ${money(Number(args.budget_usd))} · ${args.timeout_minutes} min`],note:'You confirm you own these targets or have explicit permission to test them.',confirm:'Start assessment'}))return;
  setState(run?'running':'saving');setError('');try{const ids=saved||await save();setSaved(ids);if(run){const own=await request('/api/personas?environment='+ids.env),persona_ids=own.filter(p=>(args.personas||[]).includes(p.name)).map(p=>p.id);const j=await request(`/api/environments/${ids.env}/run`,csrf('POST',{plan_id:ids.plan,targets:args.targets,persona_ids}));navigate('/app/assessments/'+j.id)}else setState('saved')}catch(e){setError(e.message);setState('')}};
 return <div className="copilot-card"><div className="copilot-card-head"><Boxes size={14}/><b>{args.application} · {args.environment}</b><span className="badge">draft</span></div>
  {args.why&&<p className="copilot-why">{args.why}</p>}
  <dl className="persona-facts"><dt>Targets</dt><dd>{(args.targets||[]).join(' · ')}</dd><dt>Plan</dt><dd>{args.mode} · up to {money(Number(args.budget_usd))} · {args.timeout_minutes} min · {args.max_turns||500} steps per agent</dd>
  {(args.personas||[]).length>0&&<><dt>Sign in as</dt><dd className="copilot-people">{args.personas.map(n=>byName[n]?<span key={n} className="copilot-person"><PersonaAvatar p={byName[n]} size={20}/>{n}</span>:<span key={n} className="copilot-person missing">{n} · not created yet</span>)}</dd></>}</dl>
  {args.instructions&&<details className="copilot-brief"><summary>Brief for the testing agents</summary><p>{args.instructions}</p></details>}
  {error&&<p className="copilot-error">{error}</p>}
  <p className="hint">Saves the environment and a plan named after it. Personas sign in only once they exist in that environment.</p>
  <div className="copilot-actions">{state==='saved'?<span className="hint"><Check size={12}/> Saved · <Link to="/app/applications">open Applications</Link></span>:<button className="button subtle pressable" disabled={!!state} onClick={()=>act(false)}>{state==='saving'?<LoaderCircle className="spin" size={13}/>:<Check size={13}/>}Save</button>}<button className="button primary pressable" disabled={!!state&&state!=='saved'||!user.ready} onClick={()=>act(true)}>{state==='running'?<LoaderCircle className="spin" size={13}/>:<Play size={13}/>}Save and run</button></div></div>}

function PersonaCard({args,ctx}){const navigate=useNavigate(),exists=(ctx.personas||[]).some(p=>p.name===args.name);
 return <div className="copilot-card persona"><div className="copilot-card-head"><ctx.PersonaAvatar p={{name:args.name||'?',avatar:'violet'}} size={26}/><b>{args.name}</b><small>{args.role}</small></div>{args.description&&<p className="copilot-why">{args.description}</p>}
  <dl className="persona-facts"><dt>Signs in at</dt><dd>{args.login_url}</dd><dt>As</dt><dd>{args.username}</dd></dl>
  <div className="copilot-actions">{exists?<span className="hint"><Check size={12}/> {args.name} exists</span>:<button className="button subtle pressable" onClick={()=>navigate('/app/personas',{state:{draft:{...args,avatar:'violet'}}})}><UserPlus size={13}/>Create persona · you add the secret</button>}</div></div>}

export default function CopilotPanel({user,request,PersonaAvatar,money,onClose,workspaceId,ask}){
 const navigate=useNavigate(),[messages,setMessages]=useState([]),[input,setInput]=useState(''),[busy,setBusy]=useState(false),[error,setError]=useState(''),[personas,setPersonas]=useState([]),listRef=useRef(null),inputRef=useRef(null),filled=useRef(new Map()),[conns,setConns]=useState([]),[connId,setConnId]=useState(()=>localStorage.getItem('strix-copilot-connection')||'');
 const agent=useMemo(()=>new HttpAgent({url:'/api/copilot',headers:{'X-CSRF-Token':user.csrf,...(workspaceId?{'X-Workspace':workspaceId}:{})},threadId:uid()}),[user.csrf,workspaceId]);
 useEffect(()=>{const sub=agent.subscribe({onMessagesChanged:({messages})=>setMessages([...messages])});setMessages([]);return()=>sub.unsubscribe()},[agent]);
 useEffect(()=>{request('/api/personas').then(setPersonas).catch(()=>{})},[workspaceId]);
 // The operator's own connections; the choice is remembered on this browser and sent per request.
 useEffect(()=>{request('/api/settings/llm/connections').then(all=>{const list=all.filter(c=>c.available_here!==false);setConns(list);setConnId(id=>list.some(c=>c.id===id)?id:(list.find(c=>c.is_default)||list[0])?.id||'')}).catch(()=>{})},[]);
 const pickConn=id=>{setConnId(id);localStorage.setItem('strix-copilot-connection',id)};
 useEffect(()=>{const el=listRef.current;if(el)el.scrollTop=el.scrollHeight},[messages]);
 useEffect(()=>{inputRef.current?.focus()},[]);
 // Apply fill_* calls to the open form once each; the result tells the agent what happened.
 const applyFills=ms=>{for(const m of ms)for(const c of m.toolCalls||[]){if(filled.current.has(c.id))continue;const name=c.function.name,args=parse(c.function.arguments);if(name==='navigate_to'){const path=String(args.path||'');if(path.startsWith('/app/')&&!path.startsWith('//')){navigate(path);filled.current.set(c.id,`Opened ${path}. The panel stays open; the next message sees the new page.`)}else filled.current.set(c.id,'Only Console pages under /app/ can be opened.');continue}if(name==='propose_page_action'){if(!pageAction(args.name))filled.current.set(c.id,`This page has no action ${args.name}. Its actions: ${bridge.actions.map(a=>a.name).join(', ')||'none'}.`);continue}const kind=FILLS[name];if(!kind)continue;const f=bridge.form;
  if(f&&f.kind===kind){try{f.fill(parse(c.function.arguments));filled.current.set(c.id,`Filled the open ${kind} form. The operator reviews it and saves; secrets are theirs to type.`)}catch{filled.current.set(c.id,'The form could not be filled.')}}
  else filled.current.set(c.id,`No ${kind} form is open on this page. Ask the operator to open one, or propose a card instead.`)}};
 const answered=ms=>{const done=new Set(ms.filter(m=>m.role==='tool').map(m=>m.toolCallId));return ms.flatMap(m=>(m.toolCalls||[]).filter(c=>(FRONTEND.has(c.function.name)||FILLS[c.function.name])&&!done.has(c.id)).map(c=>({id:uid(),role:'tool',toolCallId:c.id,content:filled.current.get(c.id)||'Shown to the operator as a card with its buttons. They decide; do not repeat it.'})))};
 const run=async()=>{agent.headers={...agent.headers,...(connId?{'X-Copilot-Connection':connId}:{})};agent.setState?agent.setState(pageState()):(agent.state=pageState());await agent.runAgent({tools:TOOLS,context:[]})};
 const send=async text=>{if(!text.trim()||busy)return;setError('');setInput('');const pending=answered(agent.messages);if(pending.length)agent.addMessages(pending);agent.addMessage({id:uid(),role:'user',content:text.trim()});setBusy(true);
  try{await run();for(let i=0;i<2;i++){const before=filled.current.size;applyFills(agent.messages);if(filled.current.size===before)break;agent.addMessages(answered(agent.messages));await run()}}
  catch(e){setError(/409/.test(String(e?.message))?'Save a model connection in Settings before using the copilot.':'The copilot could not answer: '+(e?.message||'unknown error'))}finally{setBusy(false);request('/api/personas').then(setPersonas).catch(()=>{})}};
 const stop=()=>{agent.abortRun();setBusy(false)};
 // A page can open the panel with a question (for example New assessment's Ask Copilot): send it once.
 useEffect(()=>{if(ask?.id)send(ask.text)},[ask?.id]);
 const ctx={user,request,PersonaAvatar,personas,money};
 const visible=messages.filter(m=>m.role==='user'||m.role==='assistant');
 return <aside className="copilot-drawer" aria-label="Copilot"><div className="copilot-drawer-head"><Sparkles size={15}/><div><b>Copilot</b><small>Sees {bridge.view?`${bridge.view.kind}${bridge.view.title?' · '+bridge.view.title:''}`:'this page'}{bridge.form?` · ${bridge.form.kind} form open`:''}</small></div><button className="icon-button" aria-label="Close the copilot" onClick={onClose}><X size={15}/></button></div>
 <div className="copilot-log" ref={listRef} aria-live="polite">
  {!visible.length&&<div className="copilot-empty"><Sparkles size={22}/><h3>What should we test?</h3><p>It sees the page you’re on and can fill the form you have open. It runs on the model connection picked below and can’t start anything without your click.</p><div className="copilot-starters">{STARTERS.map(s=><button key={s} className="copilot-starter" onClick={()=>send(s)}>{s}</button>)}</div></div>}
  {visible.map(m=>m.role==='user'?<div key={m.id} className="copilot-msg user"><p>{m.content}</p></div>:<div key={m.id} className="copilot-msg assistant">{m.content&&<Markdown text={m.content}/>}{(m.toolCalls||[]).map(c=>c.function.name==='propose_environment'?<EnvironmentCard key={c.id} args={parse(c.function.arguments)} ctx={ctx}/>:c.function.name==='propose_persona'?<PersonaCard key={c.id} args={parse(c.function.arguments)} ctx={ctx}/>:c.function.name==='propose_page_action'?<PageActionCard key={c.id} args={parse(c.function.arguments)}/>:c.function.name==='navigate_to'?<span key={c.id} className="copilot-tool"><ArrowUpRight size={11}/>Opened {parse(c.function.arguments).path}</span>:FILLS[c.function.name]?<span key={c.id} className="copilot-tool"><PenLine size={11}/>Filled the {FILLS[c.function.name]} form</span>:<span key={c.id} className="copilot-tool"><Wrench size={11}/>{BACKEND_LABEL[c.function.name]||c.function.name}</span>)}</div>)}
  {busy&&<div className="copilot-msg assistant"><span className="hint"><LoaderCircle className="spin" size={12}/> Thinking…</span></div>}
 </div>
 {error&&<p className="copilot-error">{error} {/connection/.test(error)&&<Link to="/app/settings" onClick={onClose}>Open Settings</Link>}</p>}
 <form className="copilot-input" onSubmit={e=>{e.preventDefault();send(input)}}><div className="copilot-composer"><textarea ref={inputRef} value={input} rows={2} maxLength={20000} aria-label="Message the copilot" placeholder="e.g. Test whether a seller can edit another seller’s products, on staging" onChange={e=>setInput(e.target.value)} onKeyDown={e=>{if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();send(input)}}}/><div className="copilot-composer-foot">{conns.length>0?<select className="copilot-model" aria-label="Model connection for the copilot" value={connId} disabled={busy} onChange={e=>pickConn(e.target.value)}>{conns.map(c=><option key={c.id} value={c.id}>{c.name} · {c.model.replace(c.provider+'/','')}</option>)}</select>:<span/>}{busy?<button type="button" className="copilot-send stop pressable" onClick={stop} aria-label="Stop"><Square size={12}/></button>:<button className="copilot-send pressable" disabled={!input.trim()} aria-label="Send"><ArrowUp size={15}/></button>}</div></div></form>
 </aside>}
