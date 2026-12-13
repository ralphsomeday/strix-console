// The Console's own confirmation dialog: `if(!await ask({...}))return` replaces the browser's built-in confirm box, which looks
// foreign, can't be styled and shows the site's address as its title. One <ConfirmHost/> renders every question.
import {useEffect,useRef,useState} from 'react';
import {createPortal} from 'react-dom';

let show=null;

// ask({title, body, details:[lines], note, confirm:'Start', danger}) resolves true when confirmed, false otherwise.
export function ask(question){return new Promise(resolve=>{if(!show){resolve(false);return}show({...question,resolve})})}

export function ConfirmHost(){
  const [q,setQ]=useState(null),cancel=useRef(null),ok=useRef(null);
  useEffect(()=>{show=next=>setQ(prev=>{prev?.resolve(false);return next});return()=>{show=null}},[]);
  const done=value=>{q?.resolve(value);setQ(null)};
  useEffect(()=>{
    if(!q)return;
    const was=document.activeElement;(q.danger?cancel:ok).current?.focus();
    // Capture phase: Escape answers only this question and never reaches a dialog underneath it.
    const key=e=>{if(e.key==='Escape'){e.stopPropagation();e.preventDefault();q.resolve(false);setQ(null)}};
    window.addEventListener('keydown',key,true);
    return()=>{window.removeEventListener('keydown',key,true);was?.focus?.()};
  },[q]);
  if(!q)return null;
  return createPortal(<div className="modal-backdrop confirm-backdrop" onPointerDown={e=>{if(e.target===e.currentTarget)done(false)}}>
    <div role="alertdialog" aria-modal="true" aria-labelledby="confirm-title" aria-describedby="confirm-body" className="panel modal confirm-dialog fade-in">
      <h2 id="confirm-title">{q.title}</h2>
      <div id="confirm-body">
        {q.body&&<p>{q.body}</p>}
        {q.details?.length>0&&<ul className="confirm-details">{q.details.filter(Boolean).map((d,i)=><li key={i}>{d}</li>)}</ul>}
        {q.note&&<p className="hint">{q.note}</p>}
      </div>
      <div className="confirm-actions">
        <button type="button" className="button subtle" ref={cancel} onClick={()=>done(false)}>Cancel</button>
        <button type="button" className={'button '+(q.danger?'danger-solid':'primary')} ref={ok} onClick={()=>done(true)}>{q.confirm||'Continue'}</button>
      </div>
    </div>
  </div>,document.body);
}
