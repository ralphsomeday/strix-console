// 0.17.1: renders parseMarkdown's data as React elements (text only, no HTML). In-app links stay in the app.
import React,{useMemo} from 'react';
import {Link} from 'react-router-dom';
import {parseMarkdown} from './markdown.js';

function Inline({tokens}){return tokens.map((t,i)=>t.t==='text'?<React.Fragment key={i}>{t.v}</React.Fragment>:t.t==='br'?<br key={i}/>:t.t==='code'?<code key={i}>{t.v}</code>:t.t==='b'?<strong key={i}><Inline tokens={t.c}/></strong>:t.t==='i'?<em key={i}><Inline tokens={t.c}/></em>:t.t==='a'?(t.href.startsWith('/')?<Link to={t.href} key={i}><Inline tokens={t.c}/></Link>:<a key={i} href={t.href} target="_blank" rel="noopener noreferrer"><Inline tokens={t.c}/></a>):null)}

function List({b}){const items=b.items.map((x,i)=><li key={i}><Inline tokens={x.c}/>{x.sub.map((s,j)=><List key={j} b={s}/>)}</li>);return b.t==='ol'?<ol start={b.start}>{items}</ol>:<ul>{items}</ul>}

function Blocks({blocks}){return blocks.map((b,i)=>{const H='h'+(b.level+2);switch(b.t){
case 'p':return <p key={i}><Inline tokens={b.c}/></p>;
case 'h':return <H key={i}><Inline tokens={b.c}/></H>;
case 'ul':case 'ol':return <List key={i} b={b}/>;
case 'table':return <div key={i} className="md-table" tabIndex={0} role="region" aria-label="Table"><table><thead><tr>{b.head.map((c,j)=><th key={j}><Inline tokens={c}/></th>)}</tr></thead><tbody>{b.rows.map((r,j)=><tr key={j}>{b.head.map((_,k)=><td key={k}><Inline tokens={r[k]||[]}/></td>)}</tr>)}</tbody></table></div>;
case 'quote':return <blockquote key={i}><Blocks blocks={b.c}/></blockquote>;
case 'pre':return <pre key={i}><code>{b.v}</code></pre>;
case 'hr':return <hr key={i}/>;
default:return null}})}

export default function Markdown({text}){const blocks=useMemo(()=>parseMarkdown(text),[text]);return <div className="md"><Blocks blocks={blocks}/></div>}
