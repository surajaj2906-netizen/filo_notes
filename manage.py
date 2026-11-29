import zipfile
from urllib.parse import urlparse, parse_qs
import csv, datetime, io, re, secrets
from flask import Response, abort, flash, g, redirect, render_template, request
from core import *
from library import SELECT, groups, savepdf, uid, Image, ImageOps
STAFF=protect('admin')

@app.post('/admin/upload/groups/<any(category,subject):kind>')
@protect('admin')
def upload_group(kind):
    action=val('action')
    if action=='add':
        name=required('name',120)
        db().execute('BEGIN IMMEDIATE')
        group=one('SELECT id,name FROM groups WHERE kind=? AND name=? COLLATE NOCASE',(kind,name))
        if not group:
            key=run('INSERT INTO groups(kind,name) VALUES(?,?)',(kind,name)).lastrowid
            log('Created '+kind+' · '+name)
            group=one('SELECT id,name FROM groups WHERE id=?',(key,))
        db().commit()
        return dict(group)
    if action!='delete': abort(400)
    key=request.form.get('id',type=int)
    db().execute('BEGIN IMMEDIATE')
    group=one('SELECT name FROM groups WHERE id=? AND kind=?',(key,kind))
    if not group: return {'error':'This selection no longer exists.'},404
    if one('SELECT 1 FROM resources WHERE subject=? OR category=? LIMIT 1',(key,key)) or one('SELECT 1 FROM groups WHERE parent=? LIMIT 1',(key,)):
        return {'error':'Move the linked resources or child groups before deleting this '+kind+'.'},409
    run('DELETE FROM groups WHERE id=?',(key,))
    log('Deleted '+kind+' · '+group['name'])
    db().commit()
    return {'id':key}
STATES=('draft','published','hidden','archived','deleted')
CHOICES=('study notes','lecture notes','question bank','previous-year paper','important questions','model paper','study guide','reference material','assignment','other')
NAV=[('overview','Dashboard'),('upload','Upload content'),('content','Manage content'),('groups','Categories & subjects'),('home-subjects','Homepage subjects'),('users','User management'),('announcements','Announcements'),('analytics','Analytics'),('feedback','Feedback & reports'),('customize','Website customization'),('security','Security settings'),('settings','General settings'),('activity','Activity logs')]
def timestamp(value,default=None):
    if not value: return default
    try: return datetime.datetime.fromisoformat(value).strftime('%Y-%m-%d %H:%M:%S')
    except ValueError: abort(400,'Choose a valid date and time.')
def custom_cover(field='cover'):
    f=request.files.get(field)
    if not f or not f.filename: return None
    try:
        im=Image.open(f.stream)
        if im.format not in ('JPEG','PNG','WEBP') or im.width*im.height>16000000: raise ValueError()
        im.thumbnail((1200,1200))
        key=secrets.token_hex(24)
        im.convert('RGB').save(STORE/(key+'.webp'),'WEBP')
        return key
    except Exception: abort(400,'Choose a JPEG, PNG or WebP image smaller than 16 megapixels.')
def read_attachment(upload):
    name=Path(upload.filename).name
    ext=Path(name).suffix.lower()
    limit_bytes=int(g.cfg['max_mb'])*1024**2
    content=upload.read(limit_bytes+1)
    if len(content)>limit_bytes: abort(413)
    if not content: abort(400,'Empty attachment.')
    if ext=='.csv':
        try: content.decode('utf-8-sig')
        except UnicodeError: abort(400,'Choose a UTF-8 CSV.')
        if b'\0' in content: abort(400,'Invalid CSV.')
    elif ext=='.pptx':
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                if 'ppt/presentation.xml' not in archive.namelist(): abort(400,'Invalid presentation.')
        except zipfile.BadZipFile: abort(400,'Invalid presentation.')
    elif ext=='.ppt':
        if not content.startswith(bytes.fromhex('d0cf11e0a1b11ae1')): abort(400,'Invalid presentation.')
    elif ext=='.pdf':
        if not content.startswith(b'%PDF-'): abort(400,'Invalid PDF.')
    else: abort(400,'Choose a PDF, CSV, PPT or PPTX.')
    if os.getenv('SCAN_COMMAND'):
        import tempfile, subprocess
        with tempfile.TemporaryDirectory(dir=DATA) as directory:
            candidate=Path(directory)/('upload'+ext)
            candidate.write_bytes(content)
            if subprocess.run([os.environ['SCAN_COMMAND'],str(candidate)],capture_output=True,timeout=90).returncode:
                abort(400,'The file did not pass the security scan.')
    return name,content

def metadata():
    result={k:val(k,8000 if k=='detail' else 1000) for k in ('description','detail','course','branch','semester','chapter','year','type','tags','author')}
    result['title']=val('title',250)
    for key in ('subject','category'):
        i=request.form.get(key,type=int)
        if i and not one('SELECT 1 FROM groups WHERE id=? AND kind=?',(i,key)): abort(400,'Invalid '+key)
        result[key]=i
    result.update({k:int(bool(val(k))) for k in ('download','pinned','featured','member_download')})
    result['status']=val('status') or 'draft'
    result['visibility']=val('visibility') or 'public'
    if result['status'] not in STATES or result['visibility'] not in ('public','members','private'): abort(400)
    result['published']=timestamp(val('published'),datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d %H:%M:%S'))
    return result
@app.route('/admin/upload',methods=['GET','POST'])
@app.route('/admin/edit/<int:i>',methods=['GET','POST'])
@STAFF
def edit(i=None):
    r=one(SELECT+' WHERE r.id=?',(i,)) if i else None
    if i and not r: abort(404)
    if request.method=='GET': return render_template('edit.html',r=r,groups=groups(),attachments=rows('SELECT id,name,label FROM attachments WHERE resource=?',(i,)),types=CHOICES,states=STATES,nav=NAV,section='upload')
    fields=metadata()
    if not i and not fields['type']:
        fields['type']='Repair guide'
    for key in ('model','board','video'):
        if key in request.form: fields[key]=val(key,250)
    if fields.get('video'):
        url=urlparse(fields['video'])
        if url.hostname in ('www.youtube.com','youtube.com','m.youtube.com') and url.path=='/watch':
            video_id=parse_qs(url.query).get('v',[''])[0]
        elif url.hostname in ('youtu.be','www.youtube.com','youtube.com') and (url.hostname=='youtu.be' or url.path.startswith(('/shorts/','/live/','/embed/'))):
            video_id=url.path.rsplit('/',1)[-1]
        else: video_id=''
        if not re.fullmatch('[A-Za-z0-9_-]{11}',video_id): abort(400,'Enter a YouTube video link.')
        fields['video']=video_id
    extras=[f for f in request.files.getlist('attachments') if f.filename]
    cover=custom_cover()
    if cover: fields['cover']=cover
    files=[f for f in request.files.getlist('pdf') if f.filename]
    if (not i and not files and not extras and not fields.get('video')) or (i and len(files)>1): abort(400,'Choose a PDF for each new resource or one replacement file.')
    for f in files or [None]:
        data=fields.copy()
        if f:
            digest=savepdf(f.stream,int(g.cfg['max_mb']))
            if one("SELECT id FROM resources WHERE file=? AND id<>?",(digest,i or 0)): abort(409,'A resource already contains this PDF. Edit the existing resource.')
            data['file']=digest
            if not cover: data['cover']=''
        if not f and not i:
            run("INSERT OR IGNORE INTO files VALUES('no-primary-pdf',0,0)")
            data['file']='no-primary-pdf'
            if not data['title']: abort(400,'Enter a repair title.')
        if not data['title'] or len(files)>1: data['title']=Path(f.filename).stem[:250] if f else r['title']
        if i:
            run('UPDATE resources SET '+','.join(k+'=?' for k in data)+',updated=CURRENT_TIMESTAMP WHERE id=?',(*data.values(),i))
        else:
            new=run('INSERT INTO resources('+','.join(data)+') VALUES('+','.join('?' for k in data)+')',tuple(data.values())).lastrowid
        for upload in extras:
            name,content=read_attachment(upload)
            run('INSERT INTO attachments(resource,name,data) VALUES(?,?,?)',(i or new,name,content))
        if i:
            for existing in rows('SELECT id FROM attachments WHERE resource=?',(i,)):
                key='label_'+str(existing['id'])
                if key in request.form:
                    run('UPDATE attachments SET label=? WHERE id=?',(val(key,180),existing['id']))
            for key in request.form.getlist('remove_attachment'):
                run('DELETE FROM attachments WHERE id=? AND resource=?',(key,i))
        log(('Updated' if i else 'Created')+' resource '+str(i or new)+' · '+data['title'])
    db().commit()
    flash('Resource changes saved.')
    if val('preview'): return redirect('/resource/'+str(i or new))
    return redirect('/admin/content')
@app.post('/admin/purge/<int:i>')
@STAFF
def purge(i):
    if not run("DELETE FROM resources WHERE id=? AND status='deleted'",(i,)).rowcount: abort(409,'Move this resource to recently deleted first.')
    log('Permanently removed resource '+str(i))
    db().commit()
    return redirect('/admin/content?status=deleted')
@app.post('/admin/state/<int:i>')
@STAFF
def state(i):
    target=required('status')
    if target not in STATES or not run('UPDATE resources SET status=?,updated=CURRENT_TIMESTAMP WHERE id=?',(target,i)).rowcount: abort(400)
    log('Resource '+str(i)+' moved to '+target)
    db().commit()
    return redirect('/admin/content?status='+target)
def group_change():
    key=request.form.get('id',type=int)
    if val('action') in ('delete','detach-delete'):
        if not db().in_transaction: db().execute('BEGIN IMMEDIATE')
        group=one('SELECT * FROM groups WHERE id=?',(key,))
        if not group: abort(404,'This group no longer exists.')
        linked=rows('SELECT id,title,status FROM resources WHERE subject=? OR category=? ORDER BY title',(key,key))
        children=rows('SELECT name FROM groups WHERE parent=? ORDER BY name',(key,))
        from library import visible_groups
        hidden=one('SELECT 1 FROM ('+visible_groups()+') WHERE id=?',(key,))
        if linked or children:
            if val('action')!='detach-delete' or children or hidden:
                return render_template('group_delete.html',group=group,linked=linked,children=children,hidden=hidden,section='groups',nav=NAV)
            run('UPDATE resources SET subject=NULL,updated=CURRENT_TIMESTAMP WHERE subject=?',(key,))
            run('UPDATE resources SET category=NULL,updated=CURRENT_TIMESTAMP WHERE category=?',(key,))
        run('DELETE FROM groups WHERE id=?',(key,))
        return
    parent=request.form.get('parent',type=int)
    if key and parent:
        if one('WITH RECURSIVE tree(id) AS (SELECT ? UNION SELECT g.id FROM groups g JOIN tree ON g.parent=tree.id) SELECT id FROM tree WHERE id=?',(key,parent)): abort(400,'Choose a parent outside this branch.')
    kind=required('kind')
    if kind not in ('course','branch','semester','subject','chapter','category','tag'): abort(400)
    data=(required('name',120),kind,parent,request.form.get('position',0,type=int),int(bool(val('visible'))),val('icon',12))
    if key:
        old=one('SELECT kind FROM groups WHERE id=?',(key,))
        if not old or old[0]!=kind: abort(400,'Keep the existing group type.')
        oldname=one('SELECT name FROM groups WHERE id=?',(key,))[0]
        if kind in ('course','branch','semester','chapter'):
            run('UPDATE resources SET '+kind+'=? WHERE '+kind+'=?',(data[0],oldname))
        if kind=='tag' and oldname!=data[0]:
            for r in rows("SELECT id,tags FROM resources WHERE tags<>''"):
                tags=[data[0] if t.strip()==oldname else t.strip() for t in r['tags'].split(',')]
                run('UPDATE resources SET tags=? WHERE id=?',(', '.join(tags),r['id']))
        run('UPDATE groups SET name=?,kind=?,parent=?,position=?,visible=?,icon=? WHERE id=?',(*data,key))
    else: run('INSERT INTO groups(name,kind,parent,position,visible,icon) VALUES(?,?,?,?,?,?)',data)
def user_change():
    i=request.form.get('id',type=int)
    if i==uid(): abort(400,'Your own administrator account is protected.')
    action=required('action')
    if action=='delete': run('DELETE FROM users WHERE id=?',(i,))
    elif action in ('active','blocked','suspended'): run('UPDATE users SET status=?,epoch=epoch+1 WHERE id=?',(action,i))
    elif action in ('student','admin'):
        run('UPDATE users SET role=?,epoch=epoch+1 WHERE id=?',(action,i))
    else: abort(400)
def configure(section):
    keys={'customize':['name','welcome','description','primary','secondary','contact','footer','privacy','terms','social','logo','favicon','banner'],'security':['guest_read','guest_download','downloads','guest_feedback'],'settings':['registration','maintenance','max_mb']}[section]
    for k in keys:
        v=val(k,8000)
        if DEFAULT[k] in ('0','1'): v='1' if v else '0'
        if k=='max_mb' and (not v.isdecimal() or not 1<=int(v)<=250): abort(400,'Choose a file limit between 1 and 250 MB.')
        if k in ('primary','secondary') and not re.fullmatch('#[a-fA-F0-9]{6}',v): abort(400,'Choose a valid color.')
        if k in ('logo','favicon','banner'):
            uploaded=custom_cover(k+'_file')
            if uploaded: v='/branding/'+uploaded
            if v and not re.fullmatch(r'(?:/static/art/[\w.-]+|/branding/[a-f0-9]{48})',v): abort(400,'Choose a library image.')
        if k=='social' and v and not v.startswith('https://'): abort(400,'Use an HTTPS social link.')
        run('INSERT OR REPLACE INTO settings VALUES(?,?)',(k,v))
@app.route('/admin',defaults={'section':'overview'},methods=['GET','POST'])
@app.route('/admin/<section>',methods=['GET','POST'])
@STAFF
def dashboard(section):
    if section not in dict(NAV): abort(404)
    if request.method=='POST':
        if section=='groups':
            review=group_change()
            if review is not None: return review
        elif section=='users': user_change()
        elif section=='announcements':
            if val('action')=='delete': run('DELETE FROM announcements WHERE id=?',(request.form.get('id',type=int),))
            else: run('INSERT INTO announcements(title,body,start,expires,pinned) VALUES(?,?,coalesce(?,CURRENT_TIMESTAMP),?,?)',(required('title',200),required('body',3000),timestamp(val('start')),timestamp(val('expires')),int(bool(val('pinned')))))
        elif section=='feedback': run("UPDATE feedback SET status='resolved' WHERE id=?",(request.form.get('id',type=int),))
        elif section in ('settings','security','customize'): configure(section)
        else: abort(405)
        log(section+' · '+(val('action') or 'saved')+' '+val('id'))
        db().commit()
        flash('Changes saved.')
        return redirect('/admin/'+section)
    period=request.args.get('period','7')
    days=int(period) if period in ('1','7','30') else 7
    data={}
    if section in ('overview','analytics'):
        data['stats']={k:one('SELECT '+sql)[0] for k,sql in {'Registered users':'count(*) FROM users','PDF resources':'count(*) FROM resources','Published':"count(*) FROM resources WHERE status='published' AND published<=CURRENT_TIMESTAMP",'Drafts':"count(*) FROM resources WHERE status='draft'",'PDF views':"count(*) FROM events WHERE kind='read'",'Downloads':"count(*) FROM events WHERE kind='download'",'Library visits':"count(*) FROM events WHERE kind='visit'",'Categories':"count(*) FROM groups WHERE kind='category'",'Stored PDF bytes':'coalesce(sum(size),0) FROM files','Failed uploads':"count(*) FROM events WHERE kind='upload_error'"}.items()}
        data['trend']=rows("SELECT date(created) date,kind,count(*) total FROM events WHERE created>=datetime('now',?) GROUP BY date(created),kind ORDER BY date DESC",('-'+str(days)+' days',))
        data['growth']=rows("SELECT date(created) date,count(*) total FROM users WHERE created>=datetime('now',?) GROUP BY date(created)",('-'+str(days)+' days',))
        data['performance']=rows(SELECT+' ORDER BY views DESC,downloads DESC LIMIT 20')
        data['popular_groups']=rows('SELECT subject_name,category_name,sum(views) reads,sum(downloads) downloads FROM ('+SELECT+') GROUP BY subject_name,category_name ORDER BY reads DESC, downloads DESC LIMIT 20')
        data['recent']=rows('SELECT name,created FROM users ORDER BY id DESC LIMIT 5')
        data['new_resources']=rows('SELECT title,updated FROM resources ORDER BY id DESC LIMIT 5')
        data['logs']=rows('SELECT * FROM audit ORDER BY id DESC LIMIT 10')
    elif section=='content':
        state=request.args.get('status','')
        data['items']=rows(SELECT+' WHERE (?=\'\' OR r.status=?) AND r.title LIKE ? ORDER BY r.id DESC',(state,state,'%'+request.args.get('q','')[:200]+'%'))
    elif section=='groups': data['groups']=groups()
    elif section=='users':
        q='%'+request.args.get('q','')[:200]+'%'
        data['users']=rows('SELECT u.*,(SELECT max(created) FROM events WHERE user=u.id) last_activity FROM users u WHERE name LIKE ? OR email LIKE ? ORDER BY id DESC',(q,q))
    elif section=='feedback': data['feedback']=rows('SELECT * FROM feedback ORDER BY id DESC')
    elif section=='announcements': data['announcements']=rows('SELECT * FROM announcements ORDER BY id DESC')
    elif section=='activity': data['logs']=rows('SELECT * FROM audit ORDER BY id DESC LIMIT 1000')
    return render_template('manage.html',section=section,nav=NAV,states=STATES,days=days,**data)
@app.get('/admin/export/<any(users,analytics):kind>')
@STAFF
def export(kind):
    results=rows('SELECT id,name,email,created,status,role FROM users' if kind=='users' else 'SELECT id,title,subject_name,category_name,views,downloads,size FROM ('+SELECT+')')
    f=io.StringIO()
    writer=csv.writer(f)
    if results: writer.writerow(results[0].keys())
    for row in results: writer.writerow([("'"+v if isinstance(v,str) and v.lstrip().startswith(('=','+','-','@')) else v) for v in row])
    log('Exported '+kind+' report')
    db().commit()
    return Response(f.getvalue(),mimetype='text/csv',headers={'Content-Disposition':'attachment; filename='+kind+'.csv'})


@app.route('/admin/home-subjects',methods=['GET','POST'])
@STAFF
def homepage_subjects():
    if request.method=='POST':
        if 'delete_subject' in request.form:
            key=request.form.get('delete_subject',type=int)
            subject=one("SELECT name FROM groups WHERE id=? AND kind='subject'",(key,))
            if not subject: abort(404,'Subject no longer exists.')
            if one('SELECT 1 FROM resources WHERE subject=? OR category=? LIMIT 1',(key,key)) or one('SELECT 1 FROM groups WHERE parent=? LIMIT 1',(key,)):
                return redirect('/admin/home-subjects?in_use='+str(key))
            else:
                run("DELETE FROM groups WHERE id=? AND kind='subject'",(key,))
                log('Deleted subject · '+subject['name'])
                db().commit()
                flash('Deleted '+subject['name']+'.')
            return redirect('/admin/home-subjects')
        heading=required('heading',100)
        for value in request.form.getlist('id'):
            if not value.isdecimal(): abort(400)
            position=request.form.get('order_'+value,type=int)
            if position is None or not 0<=position<=99999: abort(400,'Enter an order between 0 and 99999.')
            run("UPDATE groups SET homepage=?,homepage_order=? WHERE id=? AND kind='subject'",(int('show_'+value in request.form),position,value))
        run("INSERT OR REPLACE INTO settings VALUES('subjects_heading',?)",(heading,))
        log('Updated homepage subjects')
        db().commit()
        flash('Homepage subjects saved.')
        return redirect('/admin/home-subjects')
    subjects=rows("SELECT * FROM groups WHERE kind='subject' ORDER BY coalesce(homepage_order,position),name")
    key=request.args.get('in_use',type=int)
    linked=rows('SELECT id,title,status FROM resources WHERE subject=? OR category=? ORDER BY title',(key,key)) if key else []
    children=rows('SELECT name FROM groups WHERE parent=? ORDER BY name',(key,)) if key else []
    return render_template('homepage_subjects.html',nav=NAV,section='home-subjects',subjects=subjects,linked=linked,children=children)
