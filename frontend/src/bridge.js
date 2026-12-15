// What the copilot panel can see and touch on the page underneath (CopilotKit's readables and actions, without its runtime):
// the route, what the page shows (useCopilotView, useCopilotDetail), the actions it offers (useCopilotActions) and the open
// form (useCopilotForm). The panel sends all of it as AG-UI state on every message; it runs fill() and actions in the browser.
import {useEffect,useRef} from 'react';

// views and actionSets are stacks: a dialog (a finding over the Findings list) adds its own on top while it is open.
export const bridge={route:null,page:null,form:null,environments:[],views:[],details:{},actionSets:[],
  get view(){return top(this.views)||null},
  // 0.20.0: page-level action sets add up (an assessment's own and its findings list's); an open dialog takes over.
  get actions(){const o=this.actionSets.filter(x=>x.overlay);return o.length?o[o.length-1]:this.actionSets.flat()}};
// The newest overlay (a dialog) wins over any page view, whatever order React mounted them in.
function top(list){const o=list.filter(x=>x.overlay);return (o.length?o:list)[(o.length?o:list).length-1]}

const SECRET=new Set(['password','totp_secret','session_token','api_key','secret','token','csrf']);
const clean=v=>Array.isArray(v)?v.slice(0,40).map(clean):v&&typeof v==='object'?Object.fromEntries(Object.entries(v).filter(([k])=>!SECRET.has(k)).map(([k,x])=>[k,clean(x)])):v;
export function pageState(){
  const f=bridge.form,v=bridge.view;
  return {route:bridge.route,page:bridge.page,environments:bridge.environments,
    view:v?{kind:v.kind,title:v.title,data:clean({...v.data,...bridge.details})}:null,
    actions:bridge.actions.map(a=>({name:a.name,label:a.label,args:a.args||{}})),
    form:f?{kind:f.kind,values:Object.fromEntries(Object.entries(f.values||{}).filter(([k])=>!SECRET.has(k)))}:null};
}
export function pageAction(name){return bridge.actions.find(a=>a.name===name)||null}

// kind: 'environment' | 'plan' | 'persona'. values: the form's current values. fill(args): apply the copilot's values.
export function useCopilotForm(kind,values,fill){
  const latest=useRef(fill);latest.current=fill;
  const entry=useRef({kind,values,fill:a=>latest.current(a)});entry.current.values=values;
  useEffect(()=>{bridge.form=entry.current;return()=>{if(bridge.form===entry.current)bridge.form=null}},[kind]);
}

// What the page shows: kind ('assessment', 'finding', 'findings', ...), a title and plain data. Updated on every render.
export function useCopilotView(kind,title,data,{overlay=false}={}){
  const entry=useRef({kind,title,data,overlay});entry.current.kind=kind;entry.current.title=title;entry.current.data=data;
  useEffect(()=>{const e=entry.current;bridge.views.push(e);return()=>{bridge.views=bridge.views.filter(x=>x!==e);if(!bridge.views.length)bridge.details={}}},[]);
}
// A part of the page that loads on its own (an assessment's live progress) adds its data under one key.
export function useCopilotDetail(key,data){
  useEffect(()=>{if(data!==undefined)bridge.details[key]=data},[key,data]);
  useEffect(()=>()=>{delete bridge.details[key]},[key]);
}
// Actions the copilot may propose here: [{name,label,args:{name:'description'},run:async args=>'what happened'}].
// The operator clicks the card's button to run one; the copilot never runs them itself.
export function useCopilotActions(actions,{overlay=false}={}){
  const latest=useRef(actions);latest.current=actions;
  const entry=useRef(Object.assign([],{overlay}));
  entry.current.length=0;for(const a of actions||[])entry.current.push({...a,run:args=>latest.current.find(x=>x.name===a.name)?.run(args)});
  useEffect(()=>{const e=entry.current;bridge.actionSets.push(e);return()=>{bridge.actionSets=bridge.actionSets.filter(x=>x!==e)}},[]);
}
