import hashlib, io, math, os, shutil, subprocess, tempfile
import pypdfium2 as pdfium
from PIL import Image, ImageOps
from threading import RLock
from flask import Response, abort, flash, g, jsonify, redirect, render_template, request, send_file, session
from core import *
from auth import password
from werkzeug.security import check_password_hash
from xml.sax.saxutils import escape
PDF_LOCK=RLock()
SELECT="""SELECT r.*,s.name subject_name,c.name category_name,f.size,f.pages,
(SELECT count(*) FROM events WHERE kind='read' AND resource=r.id) views,
(SELECT count(*) FROM events WHERE kind='download' AND resource=r.id) downloads
FROM resources r LEFT JOIN groups s ON s.id=r.subject LEFT JOIN groups c ON c.id=r.category JOIN files f ON f.hash=r.file"""
PUBLIC="""r.status='published' AND r.published<=CURRENT_TIMESTAMP AND coalesce(s.visible,1)=1 AND coalesce(c.visible,1)=1"""
def visible_groups():
    return "WITH RECURSIVE hidden(id) AS (SELECT id FROM groups WHERE visible=0 UNION SELECT n.id FROM groups n JOIN hidden h ON n.parent=h.id) SELECT id FROM hidden"
PUBLIC += " AND NOT EXISTS (SELECT 1 FROM ("+visible_groups()+") h WHERE h.id IN (r.subject,r.category))"
def available():
    return PUBLIC+(" AND r.visibility IN ('public','members')" if g.user else " AND r.visibility='public'")
def resource(i):
    item=one(SELECT+' WHERE r.id=?'+('' if admin() else ' AND '+available()),(i,))
    if not item: abort(404,'This resource is unavailable.')
    return item
def permit(r,download=False):
    if admin(): return
    if download and r['member_download'] and not g.user: abort(401,'Sign in to download these files.')
    if download and (not r['download'] or g.cfg['downloads']!='1'): abort(403,'Downloads are disabled for this resource.')
    if not g.user and g.cfg['guest_download' if download else 'guest_read']!='1': abort(401,'Sign in to access this resource.')
def uid(): return g.user['id'] if g.user else None
def event(kind,i=None): run('INSERT INTO events(user,resource,kind) VALUES(?,?,?)',(uid(),i,kind))
def news(): return rows("SELECT * FROM announcements WHERE start<=CURRENT_TIMESTAMP AND (expires IS NULL OR expires>CURRENT_TIMESTAMP) ORDER BY pinned DESC,start DESC")
def savepdf(stream,maximum):
    h=hashlib.sha256()
    with tempfile.NamedTemporaryFile(dir=DATA,delete=False) as out:
        tmp=Path(out.name)
        try:
            total=0
            while chunk:=stream.read(1024*256):
                total+=len(chunk)
                if total>maximum*1024**2: abort(413,'PDF exceeds the configured upload limit.')
                h.update(chunk)
                out.write(chunk)
        except BaseException:
            out.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        with tmp.open('rb') as f:
            if f.read(5)!=b'%PDF-': abort(400,'Select a valid PDF file.')
        if os.getenv('SCAN_COMMAND'):
            if subprocess.run([os.environ['SCAN_COMMAND'],str(tmp)],capture_output=True,timeout=90).returncode: abort(400,'The file did not pass the security scan.')
        digest=h.hexdigest()
        try:
            with PDF_LOCK,pdfium.PdfDocument(str(tmp)) as pdf:
                pages=len(pdf)
                if not pages: raise ValueError()
                cover=render_page(pdf,0,640)
                cover.save(STORE/(digest+'.webp'),'WEBP',quality=78)
        except Exception: abort(400,'This PDF is damaged, encrypted, or unsupported.')
        os.replace(tmp,STORE/(digest+'.pdf'))
        run('INSERT OR IGNORE INTO files VALUES(?,?,?)',(digest,total,pages))
        return digest
    finally: tmp.unlink(missing_ok=True)
def render_page(pdf,index,width):
    page=pdf[index]
    try:
        w,h=page.get_size()
        if min(w,h)<=0: raise ValueError('Invalid page size')
        bitmap=page.render(scale=min(width/w,2600/max(w,h)))
        try: return bitmap.to_pil().convert('RGB')
        finally: bitmap.close()
    finally: page.close()
def groups(): return rows('SELECT * FROM groups ORDER BY position,name')
@app.get('/')
def home():
    published=SELECT+' WHERE '+available()
    if not session.get('visited'):
        event('visit')
        db().commit()
        session['visited']=True
    return render_template('home.html',featured=rows(published+' AND featured=1 ORDER BY pinned DESC,r.id LIMIT 3'),latest=rows(published+' ORDER BY published DESC,r.id DESC LIMIT 4'),popular=rows(published+' ORDER BY views DESC,downloads DESC,r.id LIMIT 4'),subjects=rows("SELECT s.*,count(r.id) total FROM groups s LEFT JOIN ("+published+") r ON r.subject=s.id WHERE s.kind='subject' AND s.visible=1 AND s.homepage=1 GROUP BY s.id ORDER BY coalesce(s.homepage_order,s.position),s.name"),categories=rows('SELECT DISTINCT category id, category_name name FROM ('+published+') WHERE category IS NOT NULL ORDER BY name'),news=news())
@app.get('/browse')
@app.get('/categories')
def browse():
    sql=SELECT+' WHERE '+available()
    args=[]
    q=request.args.get('q','').strip()[:200]
    for word in q.split()[:12]:
        sql+=" AND lower(r.title||' '||r.description||' '||r.detail||' '||r.tags||' '||r.model||' '||r.board||' '||r.chapter||' '||r.type||' '||coalesce(s.name,'')||' '||coalesce(c.name,'')) LIKE ?"
        args.append('%'+word.lower()+'%')
    for col in ('subject','category','semester','chapter','type','course','branch','year'):
        if v:=request.args.get(col):
            sql+=' AND r.'+col+'=?'
            args.append(v)
    if request.args.get('featured'): sql+=' AND featured=1'
    sort={'oldest':'published','views':'views DESC','downloads':'downloads DESC'}.get(request.args.get('sort'),'published DESC')
    total=one('SELECT count(*) FROM ('+sql+')',args)[0]
    page=max(1,request.args.get('page',1,type=int))
    items=rows(sql+' ORDER BY pinned DESC,'+sort+',r.id DESC LIMIT 24 OFFSET ?',args+[(page-1)*24])
    return render_template('browse.html',selected_subject=one("SELECT name FROM groups WHERE kind='subject' AND visible AND id=?",(request.args.get('subject',type=int),)),items=items,groups=groups(),total=total,page=page,pages=math.ceil(total/24),categories=request.path=='/categories')
@app.get('/suggest')
def suggest():
    q=request.args.get('q','').strip()[:100]
    return jsonify([dict(x) for x in rows('SELECT id,title FROM ('+SELECT+' WHERE '+available()+') WHERE title LIKE ? OR tags LIKE ? LIMIT 6',('%'+q+'%','%'+q+'%'))] if q else [])
@app.get('/resource/<int:i>')
def details(i):
    r=resource(i)
    related=rows(SELECT+' WHERE '+available()+' AND r.subject=? AND r.id<>? LIMIT 3',(r['subject'],i))
    return render_template('detail.html',r=r,attachments=rows('SELECT id,name,label,length(data) size FROM attachments WHERE resource=? ORDER BY id',(i,)),related=related,saved=one('SELECT 1 FROM bookmarks WHERE user=? AND resource=?',(uid(),i)))
@app.get('/resource/<int:i>/attachment/<int:key>')
def attachment(i,key):
    permit(resource(i),True)
    item=one('SELECT name,data FROM attachments WHERE id=? AND resource=?',(key,i))
    if not item: abort(404)
    event('download',i)
    db().commit()
    return send_file(io.BytesIO(item['data']),download_name=item['name'],as_attachment=True,mimetype='application/octet-stream')

@app.get('/branding/<key>')
def branding(key):
    if not re.fullmatch('[a-f0-9]{48}',key) or '/branding/'+key not in [g.cfg[k] for k in ('logo','favicon','banner')]: abort(404)
    return send_file(STORE/(key+'.webp'),mimetype='image/webp')
@app.get('/cover/<int:i>')
def cover(i):
    r=resource(i)
    if not r['cover'] and not r['pages']: return redirect('/static/mark.svg')
    if r['cover'].startswith('seed:'): return redirect('/static/art/'+r['cover'][5:])
    return send_file(STORE/((r['cover'] or r['file'])+'.webp'),mimetype='image/webp')
@app.post('/bookmark/<int:i>')
@protect()
def bookmark(i):
    resource(i)
    if not run('DELETE FROM bookmarks WHERE user=? AND resource=?',(uid(),i)).rowcount: run('INSERT INTO bookmarks VALUES(?,?)',(uid(),i))
    db().commit()
    return redirect('/resource/'+str(i))
@app.get('/reader/<int:i>')
def reader(i):
    r=resource(i)
    permit(r)
    if not r['pages']: return redirect('/resource/'+str(i))
    event('read',i)
    last=one('SELECT page FROM history WHERE user=? AND resource=?',(uid(),i))
    if uid(): run('INSERT INTO history(user,resource) VALUES(?,?) ON CONFLICT(user,resource) DO UPDATE SET updated=CURRENT_TIMESTAMP',(uid(),i))
    db().commit()
    return render_template('reader.html',r=r,page=min(r['pages'],last[0] if last else 1))
@app.post('/position/<int:i>')
@protect()
def position(i):
    r=resource(i)
    permit(r)
    page=min(r['pages'],max(1,request.form.get('page',1,type=int)))
    run('INSERT INTO history(user,resource,page) VALUES(?,?,?) ON CONFLICT(user,resource) DO UPDATE SET page=excluded.page,updated=CURRENT_TIMESTAMP',(uid(),i,page))
    db().commit()
    return '',204
@app.get('/reader/<int:i>/page/<int:n>')
def pageimage(i,n):
    r=resource(i)
    permit(r)
    if not 1<=n<=r['pages']: abort(404)
    size=200 if request.args.get('thumb') else 1500
    with PDF_LOCK,pdfium.PdfDocument(str(STORE/(r['file']+'.pdf'))) as pdf:
        im=render_page(pdf,n-1,size)
    buf=io.BytesIO()
    im.save(buf,'WEBP',quality=88)
    buf.seek(0)
    return send_file(buf,mimetype='image/webp')
@app.get('/reader/<int:i>/text/<int:n>')
def pagetext(i,n):
    r=resource(i)
    permit(r)
    if not 1<=n<=r['pages']: abort(404)
    with PDF_LOCK,pdfium.PdfDocument(str(STORE/(r['file']+'.pdf'))) as pdf:
        page=pdf[n-1]
        txt=page.get_textpage()
        try: return jsonify(text=txt.get_text_bounded())
        finally:
            txt.close()
            page.close()
@app.get('/file/<int:i>')
def download(i):
    r=resource(i)
    permit(r,True)
    path=STORE/(r['file']+'.pdf')
    if not path.is_file(): abort(404,'The document file is missing. Please report the issue.')
    if 'print' not in request.args:
        event('download',i)
        db().commit()
    return send_file(path,mimetype='application/pdf',as_attachment='print' not in request.args,download_name=r['title']+'.pdf',conditional=True)
@app.route('/account',methods=['GET','POST'])
@protect()
def account():
    if request.method=='POST':
        action=val('action')
        if action=='password':
            if not check_password_hash(g.user['password'],val('current',256)): abort(403,'Current password is incorrect.')
            run('UPDATE users SET password=?,epoch=epoch+1 WHERE id=?',(password(),uid()))
            session['epoch']+=1
        elif action=='profile': run('UPDATE users SET name=?,notify=? WHERE id=?',(required('name',120),int(bool(val('notify'))),uid()))
        elif action=='seen': run('INSERT OR IGNORE INTO seen SELECT ?,id FROM announcements',(uid(),))
        db().commit()
        flash('Changes saved.')
        return redirect('/account')
    sql=SELECT+' WHERE '+available()
    saved=rows(sql+' AND r.id IN (SELECT resource FROM bookmarks WHERE user=?)',(uid(),))
    history=rows('SELECT x.*,h.page FROM ('+sql+') x JOIN history h ON h.resource=x.id WHERE h.user=? ORDER BY h.updated DESC',(uid(),))
    downloads=rows('SELECT x.*,e.created FROM ('+sql+") x JOIN events e ON e.resource=x.id WHERE e.user=? AND e.kind='download' ORDER BY e.id DESC LIMIT 100",(uid(),))
    return render_template('account.html',saved=saved,history=history,downloads=downloads,news=news(),seen={r[0] for r in rows('SELECT announcement FROM seen WHERE user=?',(uid(),))})
@app.route('/contact',methods=['GET','POST'])
def contact():
    if request.method=='POST':
        if not uid() and g.cfg['guest_feedback']!='1': abort(401,'Sign in to send feedback.')
        limit('feedback',12,3600)
        i=request.form.get('resource',type=int)
        if i: resource(i)
        run('INSERT INTO feedback(user,resource,message,email) VALUES(?,?,?,?)',(uid(),i,required('message',4000),val('email',254)))
        db().commit()
        flash('Your message has been sent to the library administrator.')
        return redirect('/contact')
    return render_template('info.html',topic='Contact')
@app.get('/<any(about,privacy,terms):topic>')
def info(topic): return render_template('info.html',topic=topic.title())
@app.get('/robots.txt')
def robots(): return Response('User-agent: *\nDisallow: /admin\nDisallow: /account\nDisallow: /auth/\nDisallow: /reader/\nDisallow: /file/\n',mimetype='text/plain')
@app.get('/sitemap.xml')
def sitemap():
    base=escape(os.getenv('PUBLIC_URL','http://127.0.0.1:8040').rstrip('/'))
    links=['/','/browse','/categories','/about','/contact']+['/resource/'+str(r['id']) for r in rows(SELECT+' WHERE '+PUBLIC+" AND r.visibility='public'")]
    return Response('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'+''.join('<url><loc>'+base+p+'</loc></url>' for p in links)+'</urlset>',mimetype='application/xml')

