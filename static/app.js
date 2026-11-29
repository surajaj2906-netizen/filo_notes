const $=s=>document.querySelector(s);
try{document.documentElement.classList.toggle('dark',localStorage.getItem('theme')==='dark')}catch{}
$('#theme')?.addEventListener('click',()=>{const on=document.documentElement.classList.toggle('dark');try{localStorage.setItem('theme',on?'dark':'light')}catch{}});
document.addEventListener('submit',e=>{const q=e.submitter?.dataset.confirm||e.target.dataset.confirm;if(q&&!confirm(q))e.preventDefault()});
$('[data-back]')?.addEventListener('click',()=>history.back());
$('[data-share]')?.addEventListener('click',async e=>{try{await navigator.clipboard.writeText(location.href);e.target.textContent='Link copied'}catch{prompt('Copy this resource link',location.href)}});
for(const img of document.querySelectorAll('.cover img')){if(!img.complete){const cover=img.parentElement;cover.classList.add('pending');for(const ev of ['load','error'])img.addEventListener(ev,()=>cover.classList.remove('pending'),{once:true})}}
const search=$('[data-suggest]');
if(search){
 const list=$('.suggestions');let serial=0;
 function recent(){try{return JSON.parse(localStorage.getItem('searches')||'[]')}catch{return []}}
 async function suggest(){const q=search.value.trim(),seq=++serial;let items=[];try{items=q?await (await fetch('/suggest?q='+encodeURIComponent(q))).json():recent().map(title=>({title}));}catch{}if(seq!==serial)return;list.replaceChildren();for(const item of items){const a=document.createElement('a');a.href=item.id?'/resource/'+item.id:'/browse?q='+encodeURIComponent(item.title);a.textContent=item.title;list.append(a)}list.hidden=!items.length}
 search.addEventListener('input',suggest);search.addEventListener('focus',suggest);
 search.form.addEventListener('submit',()=>{try{if(search.value.trim())localStorage.setItem('searches',JSON.stringify([...new Set([search.value.trim(),...recent()])].slice(0,5)))}catch{}});
 document.addEventListener('click',e=>{if(!search.form.contains(e.target))list.hidden=true});search.addEventListener('keydown',e=>{if(e.key==='Escape')list.hidden=true})
}
const upload=$('#upload');
if(upload){
 const input=$('#pdfs'),drop=$('.drop'),previews=$('#previews'),status=$('#uploadstatus'),cancel=$('#cancelupload'),progress=$('#progress');let xhr,urls=[];
 function preview(){urls.forEach(URL.revokeObjectURL);urls=[];previews.replaceChildren();let bad=false;for(const file of input.files){const line=document.createElement('p');line.textContent=file.name+' · '+(file.size/1048576).toFixed(2)+' MB';previews.append(line);if(file.size>Number(upload.dataset.max)*1048576||!file.name.toLowerCase().endsWith('.pdf'))bad=true;else{const frame=document.createElement('iframe');frame.title='Preview '+file.name;frame.src=URL.createObjectURL(new Blob([file],{type:'application/pdf'}));urls.push(frame.src);previews.append(frame)}}input.setCustomValidity(bad?'Choose PDFs within the configured size limit.':'');if(bad)input.reportValidity()}
 input.addEventListener('change',preview);for(const event of ['dragover','dragleave','drop'])drop.addEventListener(event,e=>{e.preventDefault();drop.classList.toggle('over',event==='dragover');if(event==='drop'){input.files=e.dataTransfer.files;preview()}});
 upload.addEventListener('submit',e=>{e.preventDefault();if(xhr)return;const req=xhr=new XMLHttpRequest();req.open('POST',location.href);req.upload.onprogress=e=>{if(e.lengthComputable)progress.value=e.loaded/e.total*100};req.onload=()=>{if(req.status>=200&&req.status<300){location.assign(req.responseURL);return}const doc=new DOMParser().parseFromString(req.responseText,'text/html');status.textContent=doc.querySelector('.auth p')?.textContent||'Upload failed. Check the file and retry.'};req.onerror=()=>status.textContent='Connection lost. Submit again to retry.';req.onabort=()=>status.textContent='Upload canceled.';req.onloadend=()=>{xhr=null;cancel.hidden=progress.hidden=true};status.textContent='Uploading…';cancel.hidden=progress.hidden=false;req.send(new FormData(upload,e.submitter))});cancel.onclick=()=>xhr?.abort()
}

